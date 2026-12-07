"""Export a fresh complete candidate and atomically declare its exact file.

Reuses native export/render and the existing authored decision check. This is a
candidate checkpoint, not independent review, aesthetic approval or delivery.
"""
import argparse
from contextlib import contextmanager
import errno
import hashlib
try:
    from pptx_core import portable_lock as fcntl
except ImportError:
    from .pptx_core import portable_lock as fcntl
import json
import math
import os
from pathlib import Path
import re
import stat
import uuid
import zipfile

from lxml import etree

if __package__:
    from . import deck_style
    from .page_design import scoped, read
    from .pptx_core.common import NS, PptxError, parse, part_path, sha256
    from .pptx_core.package import select, export
    from .pptx_core.relationships import relationships, rels_part, resolve_target, slide_parts
    from .workflow_decisions import validate_plan, MAX_PLAN_BYTES
    from .layout_checks import LAYOUT_CLUE_KINDS, background, is_cream, plain_pages, slide_size, surface_audit, layout_clues, _box, _overlap
else:
    import deck_style
    from page_design import scoped, read
    from pptx_core.common import NS, PptxError, parse, part_path, sha256
    from pptx_core.package import select, export
    from pptx_core.relationships import relationships, rels_part, resolve_target, slide_parts
    from workflow_decisions import validate_plan, MAX_PLAN_BYTES
    from layout_checks import LAYOUT_CLUE_KINDS, background, is_cream, plain_pages, slide_size, surface_audit, layout_clues, _box, _overlap

ALLOW_CREAM = ('米白', '奶油', '象牙', '米色', 'cream', 'ivory', 'beige')
# Fonts that ship with Windows and Office for Mac (fonts.md); anything else falls back on recipients' machines.
SHIPPED_FONTS = {'times new roman', 'simsun', '宋体', 'dengxian', 'dengxian light', '等线', '等线 light', 'arial', 'arial black',
                 'microsoft yahei', 'microsoft yahei light', '微软雅黑', '微软雅黑 light', 'simhei', '黑体', 'kaiti', '楷体',
                 'fangsong', '仿宋', 'calibri', 'calibri light', 'cambria', 'cambria math', 'georgia', 'century gothic',
                 'verdana', 'tahoma', 'wingdings', 'wingdings 2', 'wingdings 3', 'webdings', 'symbol'}
# A draft label starts a line. Spoken text such as "点击之后…" can remain.
NOTE_LABEL = re.compile(r'(?:设计参考|Design references?|'
                        r'阅读顺序|Reading order|点击\s*\d*|Click\s*\d*|备注|Notes?|TODO)\s*[：:]', re.I)
NOTE_SOURCE = re.compile(r'(?:来源|出处|Sources?|Credits?|Photo(?: credit)?|图片来源|许可|Licen[cs]e)\s*[：:]', re.I)
NOTE_LINK = re.compile(r'https?://', re.I)
NOTE_MARKER = re.compile(r'\[PPTX-', re.I)
HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ebef\U0002f800-\U0002fa1f\U00030000-\U000323af]')
ENGLISH_WORD = re.compile(r"[a-z]+(?:['’-][a-z]+)*", re.I | re.ASCII)
MINIMAL_NOTES = re.compile(
    r'(?:无|无需|不需要|不用|不要|不写|不加|省略|极简)\s*(?:写|附上|提供|添加)?\s*(?:演讲稿|讲稿|(?:演讲者?|讲者)?备注)'
    r'(?!.{0,6}(?:出现|放|摆|写|塞|堆|铺|显示|呈现|留|上屏)(?:在|到|进|于)?\s*(?:页面|页内|幻灯片|正文|画面|屏|图))'
    r'|\b(?:no|minimal)\s+speaker\s+notes\b'
    r'|\b(?:omit|skip|(?:do not|don’t|don\'t)\s+(?:include|write|add))\s+speaker\s+notes\b', re.I)
FULL_NOTES_REQUESTED = re.compile(
    r'(?:演讲稿|讲稿|讲解词|演讲词|口播稿?|逐字稿|台词).{0,18}(?:放|写|放进|写入|置于|留在|放在).{0,8}(?:演讲者?|讲者)?备注'
    r'|\b(?:put|place|keep|write)\s+(?:the\s+)?(?:full\s+)?(?:script|talk\s+track|narration)\s+in\s+(?:the\s+)?speaker\s+notes\b', re.I)


def minimal_notes_requested(request):
    texts = [request.get(k) for k in ('brief', 'style') if isinstance(request.get(k), str)]
    if any(FULL_NOTES_REQUESTED.search(text) for text in texts):
        return False
    for text in texts:
        for match in MINIMAL_NOTES.finditer(text):
            # “不能不写讲稿” and “do not use minimal speaker notes” both request the opposite.
            if not re.search(r'(?:不能|不要|并非|避免|禁止|\b(?:not|never|avoid)(?:\s+(?:use|write|include))?)\s*$',
                             text[:match.start()], re.I):
                return True
    return False


def check_speaker_notes(archive, slides, *, allow_short=False):
    names = set(archive.namelist())
    def relations(part):
        path = rels_part(part)
        return etree.fromstring(archive.read(path)) if path in names else []

    targets = {rel.get('Id'): rel.get('Target') for rel in relations('ppt/presentation.xml')}
    errors = []
    for number, slide in enumerate(slides, 1):
        part = resolve_target('ppt/presentation.xml', targets[slide.get('{%s}id' % NS['r'])])
        note = next((rel for rel in relations(part) if rel.get('Type', '').endswith('/notesSlide')
                     and rel.get('TargetMode') != 'External'), None)
        lines = []
        if note is not None:
            note_part = resolve_target(part, note.get('Target'))
            tree = etree.fromstring(archive.read(note_part))
            web_links = {rel.get('Id') for rel in relations(note_part) if NOTE_LINK.match(rel.get('Target', ''))}
            for shape in tree.findall('.//p:sp', NS):
                if shape.find('p:nvSpPr/p:nvPr/p:ph[@type="body"]', NS) is None:
                    continue
                for paragraph in shape.findall('p:txBody/a:p', NS):
                    line, linked = '', False
                    for node in paragraph:
                        if node.tag == '{%s}br' % NS['a']:
                            lines.append((line, linked))
                            line, linked = '', False
                        else:
                            line += node.findtext('a:t', '', NS)
                            linked |= any(link.get('{%s}id' % NS['r']) in web_links
                                          for tag in ('hlinkClick', 'hlinkMouseOver')
                                          for link in node.iter('{%s}%s' % (NS['a'], tag)))
                    lines.append((line, linked))
        lines = [(line, linked) for text, linked in lines for line in text.splitlines()]
        speech = '\n'.join(line for line, _ in lines if not NOTE_SOURCE.match(line.lstrip()))
        reasons = []
        if not allow_short:
            if not speech.strip():
                reasons.append('缺少讲稿备注')
            elif len(HAN.findall(speech)) < 60 and len(ENGLISH_WORD.findall(speech)) < 25:
                reasons.append('讲稿过短，至少需要 60 个汉字或 25 个英文单词')
        for line, _ in lines:
            match = NOTE_LABEL.match(line.lstrip())
            if match:
                reasons.append(f'含非讲稿行首标签「{match.group().rstrip("：: ")}」')
                break
        if any((linked or NOTE_LINK.search(line)) and not NOTE_SOURCE.match(line.lstrip()) for line, linked in lines):
            reasons.append('含 HTTP/HTTPS 链接')
        if any(NOTE_MARKER.search(line) for line, _ in lines):
            reasons.append('含 [PPTX- 标记')
        if reasons:
            errors.append(f'第 {number} 页（' + '、'.join(reasons) + '）')
    if errors:
        raise ValueError('；'.join(errors) + '。备注可写讲稿及简短的来源和许可。'
                         '设计记录写在 decision-plan.json 或 page-plans.json。')


def unshipped_fonts(artifact):
    """Text fonts used in the deck that recipients do not have (2026-11-21: a template's 思源黑体 Heavy
    title rendered thin in the renderer and on Windows, and the review missed why)."""
    found = {}
    pattern = re.compile(r'<a:(?:latin|ea|cs)\b[^>]*?typeface="([^"]*)"')
    with zipfile.ZipFile(artifact) as archive:
        for name in archive.namelist():
            if re.match(r'ppt/(slides/slide|slideLayouts/slideLayout|slideMasters/slideMaster|theme/theme)\d+\.xml$', name):
                for family in pattern.findall(archive.read(name).decode('utf-8', 'ignore')):
                    if family and not family.startswith('+') and family.lower() not in SHIPPED_FONTS:
                        found[family] = found.get(family, 0) + 1
    return dict(sorted(found.items(), key=lambda kv: -kv[1]))


CHINESE_FACES = {'simsun', '宋体', 'nsimsun', 'dengxian', 'dengxian light', '等线', '等线 light', 'microsoft yahei',
                 'microsoft yahei light', '微软雅黑', 'simhei', '黑体', 'kaiti', '楷体', 'fangsong', '仿宋', 'songti sc',
                 'pingfang sc', 'noto serif cjk sc', 'noto sans cjk sc', 'source han serif sc', 'source han sans sc'}


def font_report(root, artifact, language):
    """Fonts used per slot, faces the preview cannot find, and Japanese text set in Chinese faces
    (2026-11-26: font choice is open; a Japanese deck shipped in SimSun/DengXian)."""
    import shutil
    import subprocess
    used, wrong_script = {}, set()
    pattern = re.compile(r'<a:(latin|ea|cs)\b[^>]*?typeface="([^"]*)"')
    with zipfile.ZipFile(artifact) as archive:
        for name in archive.namelist():
            if re.match(r'ppt/(slides/slide|slideLayouts/slideLayout|slideMasters/slideMaster|theme/theme)\d+\.xml$', name):
                for slot, family in pattern.findall(archive.read(name).decode('utf-8', 'ignore')):
                    if not family or family.startswith('+'):
                        continue
                    used[family] = used.get(family, 0) + 1
                    if slot == 'ea' and str(language).startswith('ja') and family.lower() in CHINESE_FACES:
                        wrong_script.add(family)
    missing = []
    fc = shutil.which('fc-match') or next((p for p in ('/opt/homebrew/bin/fc-match', '/usr/bin/fc-match')
                                           if Path(p).is_file()), None)
    conf = Path(root) / 'fonts.conf'
    if fc and conf.is_file():
        for family in list(used)[:24]:
            try:
                got = subprocess.run([fc, '-f', '%{family}', family], capture_output=True, text=True, timeout=20,
                                     env={**os.environ, 'FONTCONFIG_FILE': str(conf)}).stdout
            except (OSError, subprocess.SubprocessError):
                break
            names = {n.strip().lower() for n in got.split(',')}
            if got and family.lower() not in names and not any(family.lower() in n or n in family.lower() for n in names if n):
                missing.append({'family': family, 'preview_uses': got.split(',')[0]})
    return {'fonts_used': dict(sorted(used.items(), key=lambda kv: -kv[1])), 'preview_missing': missing,
            'wrong_script': sorted(wrong_script)}


def director_warm_ground(root):
    try:
        brief = json.loads(read(root, 'design-brief.json'))
    except (OSError, ValueError):
        return set()
    direction = brief.get('visual_direction') if isinstance(brief, dict) else None
    if not isinstance(direction, dict) or direction.get('allow_warm_ground') is not True:
        return set()
    palettes = [direction.get('palette_hex')]
    try:
        curation = json.loads(read(root, 'design-study/curation.json'))
    except (OSError, ValueError):
        curation = None
    if isinstance(curation, dict):
        palettes.append(curation.get('refined_palette'))
    return {color.upper() for palette in palettes if isinstance(palette, dict)
            for field in ('background', 'muted', 'primary', 'accent', 'panel')
            if isinstance(color := palette.get(field), str) and re.fullmatch('[a-fA-F0-9]{6}', color)}


def template_grounds(root):
    """Background colours carried by template decks copied into this task (references/templates)."""
    found = set()
    folder = Path(root) / 'references' / 'templates'
    if not folder.is_dir():
        return found
    for path in folder.glob('*.pptx'):
        try:
            for _, colour in cream_slides(path, every=True):
                found.add(colour.upper())
        except Exception:
            continue
    return found


def template_surfaces(root):
    """Panel colours carried by template decks copied into this task (references/templates)."""
    found = set()
    folder = Path(root) / 'references' / 'templates'
    for path in (folder.glob('*.pptx') if folder.is_dir() else []):
        try:
            with zipfile.ZipFile(path) as archive:
                found |= {c.upper() for _, c, _ in surface_audit(archive)['cream_surfaces']}
        except Exception:
            continue
    return found


def surfaces(artifact):
    try:
        with zipfile.ZipFile(artifact) as archive:
            return surface_audit(archive)
    except Exception:
        return {'cream_surfaces': [], 'card_pages': {}, 'muted_cool_share': 0.0, 'muted_colours': []}


def cream_slides(artifact, every=False):
    """Slide numbers whose visible background (slide, else layout, else master) is cream."""
    import posixpath
    rel_ns = '{http://schemas.openxmlformats.org/package/2006/relationships}'
    with zipfile.ZipFile(artifact) as archive:
        names = set(archive.namelist())
        load = lambda part: etree.fromstring(archive.read(part))
        def related(part, kind):
            rels = posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels')
            if rels not in names:
                return None
            for rel in load(rels).iter(rel_ns + 'Relationship'):
                if rel.get('Type', '').endswith('/' + kind):
                    return posixpath.normpath(posixpath.join(posixpath.dirname(part), rel.get('Target')))
            return None
        size = slide_size(load('ppt/presentation.xml'))
        pres_rels = {r.get('Id'): r.get('Target') for r in load('ppt/_rels/presentation.xml.rels').iter(rel_ns + 'Relationship')}
        found = []
        ids = load('ppt/presentation.xml').findall('p:sldIdLst/p:sldId', NS)
        for number, sid in enumerate(ids, 1):
            part = posixpath.normpath(posixpath.join('ppt', pres_rels[sid.get('{%s}id' % NS['r'])]))
            colour, current = None, part
            for kind in (None, 'slideLayout', 'slideMaster'):
                current = current if kind is None else (related(current, kind) if current else None)
                if not current or current not in names:
                    break
                colour = background(load(current), size)
                if colour:
                    break
            if colour and (every or is_cream(colour)):
                found.append((number, colour))
        return found


def _layout_report(artifact, *, check_units):
    try:
        from .layout_checks import check
    except ImportError:
        from layout_checks import check
    units, clues = [], []
    with zipfile.ZipFile(artifact) as archive:
        size = slide_size(etree.fromstring(archive.read('ppt/presentation.xml')))
        for number, part in enumerate(_slide_order(archive), 1):
            tree = etree.fromstring(archive.read(part))
            if check_units:
                objects = [item['object'] for item in check(tree, size, number=number)
                           if item['kind'] == 'unit_over_number']
                if objects:
                    units.append({'slide': number, 'objects': objects})
            clues.extend({'slide': number, **item} for item in layout_clues(tree, size, number)
                         if item['kind'] in LAYOUT_CLUE_KINDS)
    return units, clues


def unit_collisions(artifact):
    try:
        return _layout_report(artifact, check_units=True)[0]
    except (KeyError, OSError, TypeError, ValueError, etree.XMLSyntaxError, zipfile.BadZipFile):
        return []


BLANK_RUN = re.compile(r'_{3,}|＿{2,}|（\s*）|\(\s{2,}\)')


def blank_fields(artifact):
    """Pages whose text holds fill-in blanks (2026-11-22: a brand deck shown on screen carried
    ____ in every formula slot and empty form lines; reviewers called them a practical form)."""
    found = []
    try:
        with zipfile.ZipFile(artifact) as z:
            for name in z.namelist():
                match = re.fullmatch(r'ppt/slides/slide(\d+)\.xml', name)
                if not match:
                    continue
                text = ''.join(etree.fromstring(z.read(name)).itertext())
                if BLANK_RUN.search(text):
                    found.append(int(match.group(1)))
    except Exception:
        return []
    return sorted(found)


def _declare(root, value, previous):
    target = scoped(root, 'delivery.json')
    current = read(root, 'delivery.json', 10000) if target.exists() else None
    if current != previous:
        raise ValueError('Delivery declaration changed while saving candidate')
    pending = root / ('.delivery-' + uuid.uuid4().hex + '.json')
    try:
        with pending.open('xb') as stream:
            stream.write((json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)


def _slide_order(archive):
    tree = etree.fromstring(archive.read('ppt/presentation.xml'))
    rels = etree.fromstring(archive.read('ppt/_rels/presentation.xml.rels'))
    targets = {r.get('Id'): r.get('Target') for r in rels}
    rid = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
    return [resolve_target('ppt/presentation.xml', targets[s.get(rid)])
            for s in tree.findall('p:sldIdLst/p:sldId', NS)]


REFERENCE_FOLDERS = ('pinterest', 'design-web', 'browse')
MAX_REFERENCE_BYTES = 30 * 1024 * 1024
_HAS_POSIX_DIR_FD = all(hasattr(os, name) for name in ('fwalk', 'O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK'))
DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)


@contextmanager
def _task_directory(root, parts):
    fd = os.open(root, DIRECTORY_FLAGS)
    try:
        for name in parts:
            child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _reference_tree_error(error):
    if error.errno not in (errno.ENOENT, errno.ENOTDIR, getattr(errno, 'ELOOP', errno.ENOENT)):
        raise error


def _reference_digest_path(file_path):
    try:
        info = os.lstat(file_path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REFERENCE_BYTES:
            return None
        with open(file_path, 'rb') as stream:
            finfo = os.fstat(stream.fileno())
            if not stat.S_ISREG(finfo.st_mode) or finfo.st_size > MAX_REFERENCE_BYTES:
                return None
            data = stream.read(MAX_REFERENCE_BYTES + 1)
    except OSError as error:
        _reference_tree_error(error)
        return None
    return hashlib.sha256(data).hexdigest() if len(data) <= MAX_REFERENCE_BYTES else None


def _reference_digest(fd, name):
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REFERENCE_BYTES:
            return None
        child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except OSError as error:
        _reference_tree_error(error)
        return None
    with os.fdopen(child, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REFERENCE_BYTES:
            return None
        data = stream.read(MAX_REFERENCE_BYTES + 1)
    return hashlib.sha256(data).hexdigest() if len(data) <= MAX_REFERENCE_BYTES else None


def reference_digests(root):
    """Map SHA-256 hex digest -> relative paths for all regular non-symlink reference-only files."""
    references = {}
    root_path = Path(root)
    for sub in REFERENCE_FOLDERS:
        if _HAS_POSIX_DIR_FD:
            try:
                with _task_directory(root, ('references', sub)) as folder:
                    for directory, _, files, fd in os.fwalk('.', dir_fd=folder, follow_symlinks=False,
                                                            onerror=_reference_tree_error):
                        for name in files:
                            digest = _reference_digest(fd, name)
                            if digest is not None:
                                path = (Path('references') / sub / directory / name).as_posix()
                                references.setdefault(digest, []).append(path)
            except OSError as error:
                _reference_tree_error(error)
        else:
            refs_root = root_path / 'references'
            sub_root = refs_root / sub
            if refs_root.is_symlink() or not refs_root.is_dir() or sub_root.is_symlink() or not sub_root.is_dir():
                continue
            for directory, dirnames, files in os.walk(sub_root, followlinks=False):
                dir_p = Path(directory)
                dirnames[:] = [d for d in dirnames if not (dir_p / d).is_symlink()]
                rel_dir = dir_p.relative_to(sub_root)
                for name in files:
                    digest = _reference_digest_path(dir_p / name)
                    if digest is not None:
                        path = (Path('references') / sub / rel_dir / name).as_posix()
                        references.setdefault(digest, []).append(path)
    return {digest: sorted(paths) for digest, paths in references.items()}


def find_embedded_references(root, archive):
    """Find any binary package part (including ppt/media/ and non-standard paths like ppt/images/) matching a reference-only file."""
    references = reference_digests(root)
    if not references:
        return []

    matches = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        low = info.filename.lower()
        if low.endswith(('.xml', '.rels')):
            continue
        with archive.open(info) as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest in references:
            matches[info.filename] = {'media': info.filename, 'pages': [], 'references': sorted(references[digest])}
    if not matches:
        return []

    names = set(archive.namelist())
    for page, slide in enumerate(_slide_order(archive), 1):
        part = rels_part(slide)
        if part not in names:
            continue
        targets = {resolve_target(slide, rel.get('Target')) for rel in etree.fromstring(archive.read(part))
                   if rel.get('Target') and rel.get('TargetMode') != 'External'}
        for media in targets & matches.keys():
            matches[media]['pages'].append(page)
    return [matches[media] for media in sorted(matches)]


def skeleton_report(artifact):
    """Consecutive pages with the same skeleton and the most common page opener (2026-11-26:
    four seasonal pages and most report pages repeated one layout)."""
    a, p = NS['a'], NS['p']
    with zipfile.ZipFile(artifact) as archive:
        size = etree.fromstring(archive.read('ppt/presentation.xml')).find('p:sldSz', NS)
        sw, sh = int(size.get('cx')), int(size.get('cy'))
        sigs, openers = [], []
        for name in _slide_order(archive):
            tree = etree.fromstring(archive.read(name))
            pictures, texts, rules = [], [], 0
            for shape in tree.find('p:cSld/p:spTree', NS):
                off = shape.find('.//a:xfrm/a:off', NS); ext = shape.find('.//a:xfrm/a:ext', NS)
                if off is None or ext is None:
                    continue
                x, y, w, h = (int(off.get('x')) / sw, int(off.get('y')) / sh, int(ext.get('cx')) / sw, int(ext.get('cy')) / sh)
                if w * h < 0.0005 and not (y < 0.25 and (w > 0.05 or h > 0.05)):
                    continue
                is_picture = shape.tag == f'{{{p}}}pic' or shape.find('.//a:blipFill', NS) is not None
                text = ''.join(shape.itertext()).strip() if shape.find('.//a:t', NS) is not None else ''
                if is_picture and w * h > 0.06:
                    pictures.append((round(x * 5), round(w * 5), round(y * 4), round(h * 4)))
                elif text:
                    sizes = [int(r.get('sz')) for r in shape.iter(f'{{{a}}}rPr') if r.get('sz')]
                    texts.append((y, x, max(sizes or [1800]), w * h, w))
                elif y < 0.25 and (h < 0.012 or w < 0.012):
                    rules += 1
            texts.sort()
            big = sorted(texts, key=lambda t: -t[2])[:2]
            # A mirrored copy (picture left on one page, right on the next) is the same skeleton.
            flip = bool(pictures) and max(pictures, key=lambda r: r[1] * r[3])[0] + max(pictures, key=lambda r: r[1] * r[3])[1] / 2 > 2.5
            mirror = (lambda gx, gw: 5 - gx - gw) if flip else (lambda gx, gw: gx)
            centre = (lambda t: round((1 - t[1] - t[4] / 2) * 5)) if flip else (lambda t: round((t[1] + t[4] / 2) * 5))
            sigs.append((tuple(sorted((mirror(px, pw), pw, py, ph) for px, pw, py, ph in pictures)),
                         tuple((centre(t), round(t[0] * 5), round(t[3] * 10)) for t in big)))
            top = [t for t in texts if t[0] < 0.3][:2]
            openers.append(tuple((round(t[1] * 10), round(t[0] * 10), t[2] // 800) for t in top))
    runs, start = [], 0
    for i in range(1, len(sigs) + 1):
        if i == len(sigs) or sigs[i] != sigs[start]:
            if i - start >= 3:
                runs.append(list(range(start + 1, i + 1)))
            start = i
    body = openers[1:-1] if len(openers) > 2 else []
    common = max(set(body), key=body.count) if body else None
    share = body.count(common) / len(body) if body else 0
    same_opener = [i + 2 for i, o in enumerate(body) if o == common] if len(body) >= 6 and share > 0.8 and len(common) >= 2 else []
    return {'runs': runs, 'same_opener': same_opener}


def upscaled_pictures(artifact, slide_px=1920, limit=1.5):
    """Pictures shown well beyond their source pixels (2026-11-26: a 250 px reproduction
    stretched to half a slide went out blurred)."""
    import io as _io
    from PIL import Image
    r_ns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    found = []
    with zipfile.ZipFile(artifact) as archive:
        size = etree.fromstring(archive.read('ppt/presentation.xml')).find('p:sldSz', NS)
        sw = int(size.get('cx'))
        for number, name in enumerate(_slide_order(archive), 1):
            tree = etree.fromstring(archive.read(name))
            rels_name = name.replace('slides/', 'slides/_rels/') + '.rels'
            if rels_name not in archive.namelist():
                continue
            rels = {r.get('Id'): r.get('Target') for r in etree.fromstring(archive.read(rels_name))}
            for pic in tree.iter(f'{{{NS["p"]}}}pic'):
                blip = pic.find('.//a:blip', NS); ext = pic.find('.//a:xfrm/a:ext', NS)
                if blip is None or ext is None or blip.get(f'{{{r_ns}}}embed') not in rels:
                    continue
                target = rels[blip.get(f'{{{r_ns}}}embed')]
                media = 'ppt/' + target.replace('../', '') if not target.startswith('/') else target.lstrip('/')
                if media not in archive.namelist() or not media.lower().endswith(('.png', '.jpg', '.jpeg', '.webp')):
                    continue
                try:
                    with Image.open(_io.BytesIO(archive.read(media))) as image:
                        width = image.size[0]
                except OSError:
                    continue
                crop = pic.find('.//a:srcRect', NS)
                keep = 1.0
                if crop is not None:
                    keep -= (int(crop.get('l', 0)) + int(crop.get('r', 0))) / 100000
                shown = int(ext.get('cx')) / sw * slide_px
                source = width * max(keep, 0.01)
                if shown > 360 and shown / source > limit:
                    found.append({'page': number, 'media': media.split('/')[-1], 'source_px': round(source),
                                  'shown_px_at_1920': round(shown), 'scale': round(shown / source, 1)})
    return found


def generic_palette(root):
    """Dark navy/teal plus an orange/coral accent: the most common generated palette."""
    import colorsys
    path = Path(root) / 'deck-style.json'
    try:
        colors = json.loads(path.read_text()).get('colors') or {}
    except (OSError, ValueError):
        return None
    hls = []
    for value in colors.values():
        if isinstance(value, str) and re.fullmatch(r'#?[0-9A-Fa-f]{6}', value.strip()):
            v = value.strip().lstrip('#')
            r, g, b = (int(v[i:i + 2], 16) / 255 for i in (0, 2, 4))
            hls.append((value, *colorsys.rgb_to_hls(r, g, b)))
    navy = [c for c, h, l, s in hls if 0.5 <= h <= 0.67 and l < 0.32 and s > 0.25]
    orange = [c for c, h, l, s in hls if (h <= 0.1 or h >= 0.97) and 0.3 < l < 0.72 and s > 0.45]
    return {'dark': navy[:2], 'accent': orange[:2]} if navy and orange else None


def outside_reference_missing(plan):
    """True when every applied reference is a library template or the user's own attachment
    (2026-11-26: decks borrowed only from commercial templates read as templates)."""
    refs = [r for r in plan.get('references') or [] if isinstance(r, dict) and r.get('applications')]
    if not refs:
        return False
    def outside(r):
        source = str(r.get('source') or '')
        if r.get('kind') == 'supplied_system':
            return False
        return not source.startswith(('references/library/', 'references/templates/'))
    return not any(outside(r) for r in refs)


RECEIPTS = 'design-study/migrate.json'


def _reference_key(value):
    import posixpath
    raw = str(value or '').replace('\\', '/')
    if '://' in raw:
        return raw.strip()
    norm = posixpath.normpath(raw)
    while norm.startswith('./'):
        norm = norm[2:]
    return norm


def _receipt_key(ref, seen):
    source = ref.get('source') if isinstance(ref.get('source'), str) and ref['source'].strip() else ''
    evidence = ref.get('evidence') if isinstance(ref.get('evidence'), str) and ref['evidence'].strip() else ''
    ident = ref.get('id') if isinstance(ref.get('id'), str) and ref['id'].strip() else ''
    if source:
        if '://' in source:
            keys = [_reference_key(v) for v in (evidence, source, ident) if v]
            return next((k for k in keys if k in seen), keys[0] if keys else '')
        return _reference_key(source)
    for value in (evidence, ident):
        if value:
            return _reference_key(value)
    return ''


def unreviewed_references(plan, root):
    """Applied references with no advisor record (2026-11-29: migrate existed and was never called;
    every recorded decision was a relation that would fit any page).

    Returns (missing, fallback): references never sent to the advisor, and references whose
    advisor record came back as the self-work fallback rather than a real reading."""
    refs = [r for r in plan.get('references') or [] if isinstance(r, dict) and r.get('applications')]
    if not refs:
        return [], []
    seen = {}
    for name in (RECEIPTS, 'design-study/synthesis.json'):
        try:
            rows = json.loads(read(root, name, 4 * 1024 * 1024))
        except (OSError, ValueError):
            continue
        if name.endswith('synthesis.json') and isinstance(rows, dict):
            rows = rows.get('references', {})
        if isinstance(rows, dict):
            seen.update({_reference_key(k): v for k, v in rows.items() if isinstance(v, dict)
                         and (v.get('status') == 'reviewed' or _reference_key(k) not in seen)})
    missing, fallback = [], []
    for ref in refs:
        source = _receipt_key(ref, seen)
        row = seen.get(source)
        if row is None:
            missing.append(source)
        elif row.get('status') != 'reviewed':
            fallback.append(source)
    return missing, fallback


def _flat(text):
    """Whitespace and punctuation carry no meaning in a copied principle."""
    return ''.join(ch for ch in str(text or '') if ch.isalnum() or '\u4e00' <= ch <= '\u9fff')


def paraphrased_principles(plan, root):
    """Applied references whose recorded principle is not the advisor's sentence (2026-11-29).

    The record used to be a summary, and a summary strips exactly the differential: "the
    container swallows the hero" became "a big illustration beside a title". The page then
    implemented the summary. This check refuses that compression."""
    refs = [r for r in plan.get('references') or [] if isinstance(r, dict) and r.get('applications')]
    path = scoped(root, RECEIPTS)
    if not refs or not path.exists():
        return []
    try:
        rows = json.loads(read(root, RECEIPTS, 400000))
    except (OSError, ValueError):
        return []
    seen = {_reference_key(k): v for k, v in rows.items() if isinstance(v, dict)}
    problems = []
    for ref in refs:
        source = _receipt_key(ref, seen)
        row = seen.get(source) or {}
        truth = _flat(row.get('principle'))
        said = _flat(ref.get('principle'))
        if not truth:
            continue
        if not said:
            problems.append(source + ' (no principle recorded)')
        elif said not in truth and truth not in said:
            problems.append(source + ' (recorded principle is a paraphrase)')
    return problems


def research_searches(plan):
    """Whether the plan says research was allowed to look outside the supplied material.
    Only then can an outside reference be required (2026-11-27)."""
    return (plan.get('task') or {}).get('research') in ('targeted_verification', 'topic_research')


def poster_move_gaps(root, count):
    """Cover and closing pages should name the page's poster move (2026-11-24)."""
    path = Path(root) / 'design-task.json'
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    gaps = []
    for page in data.get('pages') or []:
        if not isinstance(page, dict) or page.get('page') not in (1, count):
            continue
        move = (page.get('handoff') or {}).get('poster_move')
        if not (isinstance(move, str) and move.strip()):
            gaps.append(page['page'])
    return sorted(set(gaps))


def _click_entrances(tree):
    """Map shape/group IDs to their first entrance in the main click sequence."""
    steps = {}
    main = tree.find('.//p:timing//p:cTn[@nodeType="mainSeq"]/p:childTnLst', NS)
    if main is None:
        return steps
    click = 0
    for group in main:
        effects = group.xpath('descendant-or-self::p:cTn[@presetClass]', namespaces=NS)
        if any(e.get('nodeType') == 'clickEffect' for e in effects):
            click += 1
        for effect in effects:
            if effect.get('presetClass') == 'entr':
                for target in effect.findall('.//p:spTgt', NS):
                    if target.find('p:txEl', NS) is None:  # A paragraph entrance does not reveal its shape fill.
                        steps.setdefault(target.get('spid'), click)
    return steps


def _opaque_rectangle(shape):
    props = shape.find('p:spPr', NS)
    if props is None or props.find('a:custGeom', NS) is not None:
        return False
    geometry = props.find('a:prstGeom', NS)
    if geometry is not None and geometry.get('prst') != 'rect':
        return False
    solid = props.find('a:solidFill', NS)
    colors = [solid] if solid is not None else props.findall('a:gradFill/a:gsLst/a:gs', NS)
    for color in colors:
        if not len(color):
            return False
        alpha = 100000
        for transform in color[0]:
            if transform.tag == '{%s}alpha' % NS['a']:
                alpha = int(transform.get('val'))
            elif transform.tag == '{%s}alphaMod' % NS['a']:
                alpha = min(100000, alpha * int(transform.get('val')) / 100000)
            elif transform.tag == '{%s}alphaOff' % NS['a']:
                alpha = min(100000, max(0, alpha + int(transform.get('val'))))
        if alpha < 90000:
            return False
    return bool(colors)


def _inherited_boxes(root, slide):
    """Placeholder geometry may live on the layout or its master."""
    part = slide
    layouts = {}
    masters = {}
    for kind, placeholders in (('slideLayout', layouts), ('slideMaster', masters)):
        part = next((r['resolved'] for r in relationships(root, part)
                     if not r['external'] and r['type'].endswith('/' + kind)), None)
        if part is None:
            break
        for sp in parse(part_path(root, part)).findall('p:cSld/p:spTree/p:sp', NS):
            ph = sp.find('p:nvSpPr/p:nvPr/p:ph', NS)
            if ph is not None:
                role = ph.get('type', 'obj')
                key = ph.get('idx', '0') if kind == 'slideLayout' else role
                placeholders[key] = (_box(sp), role)
    return {idx: box or masters.get(role, (None,))[0] for idx, (box, role) in layouts.items()}


def _rotate_points(points, transform, box):
    if transform is None:
        return points
    angle = math.radians(int(transform.get('rot', '0')) / 60000)
    flip_x = -1 if transform.get('flipH') in ('1', 'true') else 1
    flip_y = -1 if transform.get('flipV') in ('1', 'true') else 1
    if not angle and flip_x == flip_y == 1:
        return points
    mx, my = box[0] + box[2] / 2, box[1] + box[3] / 2
    c, s = math.cos(angle), math.sin(angle)
    return [(mx + (x-mx)*flip_x*c - (y-my)*flip_y*s, my + (x-mx)*flip_x*s + (y-my)*flip_y*c)
            for x, y in points]


def _signed_area(poly):
    return 0.5 * sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                     for i in range(len(poly))) if len(poly) >= 3 else 0.0


def _ccw(poly):
    return list(reversed(poly)) if _signed_area(poly) < 0 else list(poly)


def _clip_convex(subject, clipper):
    """Exact Sutherland-Hodgman intersection of two convex polygons."""
    out = _ccw(subject)
    clip = _ccw(clipper)
    for i in range(len(clip)):
        if not out:
            return []
        ax, ay = clip[i]
        bx, by = clip[(i + 1) % len(clip)]
        ex, ey = bx - ax, by - ay
        inp = out
        out = []
        s = inp[-1]
        s_in = ex * (s[1] - ay) - ey * (s[0] - ax) >= 0
        for e in inp:
            e_in = ex * (e[1] - ay) - ey * (e[0] - ax) >= 0
            if e_in:
                if not s_in:
                    dx, dy = e[0] - s[0], e[1] - s[1]
                    denom = ex * dy - ey * dx
                    if denom:
                        t = (ex * (ay - s[1]) - ey * (ax - s[0])) / denom
                        out.append((s[0] + t * dx, s[1] + t * dy))
                out.append(e)
            elif s_in:
                dx, dy = e[0] - s[0], e[1] - s[1]
                denom = ex * dy - ey * dx
                if denom:
                    t = (ex * (ay - s[1]) - ey * (ax - s[0])) / denom
                    out.append((s[0] + t * dx, s[1] + t * dy))
            s, s_in = e, e_in
    return out


def _poly_overlap(poly_a, poly_b):
    return abs(_signed_area(_clip_convex(poly_a, poly_b)))


def _overlay_shapes(shapes, clicks, root, slide):
    inherited = None
    for node in shapes.iter('{%s}sp' % NS['p'], '{%s}pic' % NS['p']):
        info = node.find('*/p:cNvPr', NS)
        if info is None:
            continue
        box = _box(node)
        if box is None:
            ph = node.find('*/p:nvPr/p:ph', NS)
            if ph is None:
                continue
            if inherited is None:
                inherited = _inherited_boxes(root, slide)
            box = inherited.get(ph.get('idx', '0'))
        if box is None or min(box[2:]) <= 0:
            continue
        x, y, w, h = box
        points = _rotate_points([(x,y), (x+w,y), (x+w,y+h), (x,y+h)], node.find('p:spPr/a:xfrm', NS), box)
        area = w * h
        step = clicks.get(info.get('id'), 0)
        for group in node.iterancestors('{%s}grpSp' % NS['p']):
            parent = group.find('p:nvGrpSpPr/p:cNvPr', NS)
            if parent is not None:
                step = max(step, clicks.get(parent.get('id'), 0))
            xf = group.find('p:grpSpPr/a:xfrm', NS)
            outer = _box(group)
            if xf is None or outer is None:
                continue
            off, ext = xf.find('a:chOff', NS), xf.find('a:chExt', NS)
            if off is None or ext is None or min(int(ext.get('cx')), int(ext.get('cy'))) <= 0:
                continue
            sx, sy = outer[2] / int(ext.get('cx')), outer[3] / int(ext.get('cy'))
            points = [(outer[0] + (px-int(off.get('x'))) * sx, outer[1] + (py-int(off.get('y'))) * sy)
                      for px, py in points]
            points = _rotate_points(points, xf, outer)
            area *= sx * sy
        xs, ys = zip(*points)
        bounds = (min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys))
        if min(bounds[2:]) > 0 and area > 0:
            yield node, info, step, points, area


def _full_slide_overlays(workspace):
    root = Path(workspace) if isinstance(workspace, (str, os.PathLike)) else workspace.root
    size = slide_size(parse(part_path(root, 'ppt/presentation.xml')))
    frame_poly = [(0.0, 0.0), (float(size[0]), 0.0), (float(size[0]), float(size[1])), (0.0, float(size[1]))]
    for page, part in enumerate(slide_parts(root), 1):
        tree = parse(part_path(root, part))
        clicks = _click_entrances(tree)
        shapes = tree.find('p:cSld/p:spTree', NS)
        if not clicks or shapes is None:
            continue
        earlier = []
        for shape, info, click, points, area in _overlay_shapes(shapes, clicks, root, part):
            sid = info.get('id')
            is_shape = shape.tag == '{%s}sp' % NS['p']
            coverage = _poly_overlap(points, frame_poly) / (size[0] * size[1])
            if click and is_shape and coverage >= 0.65 and _opaque_rectangle(shape):
                covered = [(picture, chars) for step, e_pts, e_area, picture, chars in earlier
                           if step < click and _poly_overlap(e_pts, points) >= e_area * 0.5]
                if any(pic for pic, _ in covered) or len(covered) >= 2 or any(ch >= 6 for _, ch in covered):
                    yield click, {'slide': page, 'shape_id': sid, 'name': info.get('name') or sid,
                                  'coverage': round(coverage, 3), 'occluded_count': len(covered)}
            picture = shape.tag == '{%s}pic' % NS['p']
            chars = sum(len(''.join((t.text or '').split())) for t in shape.findall('.//a:t', NS)) if is_shape else 0
            if picture or chars > 0:
                earlier.append((click, points, area, picture, chars))


def find_full_slide_click_overlays(workspace):
    return [hit for _, hit in _full_slide_overlays(workspace)]


def save_candidate(task_root, workspace, output, *, allow_legacy=False):
    root = Path(task_root).resolve(strict=True)
    ws = select(scoped(root, workspace))
    scoped(root, ws.home)
    scoped(root, ws.root)
    destination = scoped(root, output)
    declaration = scoped(root, 'delivery.json')
    lock = scoped(root, '.candidate-save.lock')
    with os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600), 'r+') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        previous = read(root, 'delivery.json', 10000) if declaration.exists() else None
        request = json.loads(read(root, 'request.json')) if scoped(root, 'request.json').exists() else {}
        has_plan = scoped(root, 'decision-plan.json').exists()
        has_outline = scoped(root, 'outline.json').exists()
        if has_plan != has_outline:
            raise ValueError('Retain and reconcile both outline and decision plan before declaring a candidate')
        plan = json.loads(read(root, 'decision-plan.json', MAX_PLAN_BYTES)) if has_plan else {}
        mode = request.get('mode') or plan.get('task', {}).get('operation') or 'create'
        new_deck = mode == 'create' and not allow_legacy
        if new_deck:
            scoped(root, deck_style.FILE)
            deck_style.load(root, require_quiet=True)
        overlays = find_full_slide_click_overlays(ws.root)
        if overlays:
            click_numbers = {(h['slide'], h['shape_id']): n for n, h in _full_slide_overlays(ws.root)}
            raise ValueError('；'.join(
                f"第 {h['slide']} 页对象 {h['name']} 的不透明遮罩覆盖 {h['coverage']:.1%}，"
                f"请将第 {click_numbers[h['slide'], h['shape_id']]} 击内容拆分为独立一页" for h in overlays))
        # A new path is created by native export; existing exports are immutable.
        artifact = export(ws, destination)
        with artifact.open('rb') as stream, zipfile.ZipFile(stream) as archive:
            embedded_refs = find_embedded_references(root, archive)
            artifact_stat = os.fstat(stream.fileno())
        if embedded_refs:
            try:
                if _HAS_POSIX_DIR_FD:
                    with _task_directory(root, artifact.parent.relative_to(root).parts) as folder:
                        current = os.stat(artifact.name, dir_fd=folder, follow_symlinks=False)
                        if os.path.samestat(artifact_stat, current):
                            os.unlink(artifact.name, dir_fd=folder)
                else:
                    current = os.lstat(artifact)
                    if os.path.samestat(artifact_stat, current):
                        artifact.unlink()
            except OSError as error:
                _reference_tree_error(error)
            violations = '; '.join(f"pages {item['pages']}, {item['media']} matches {item['references']}"
                                   for item in embedded_refs)
            raise ValueError('Reference-only media embedded in candidate: ' + violations + '. '
                             'Use pptx_open_images with embeddable=true, user attachments, or original topic photos.')
        plain = []
        with zipfile.ZipFile(artifact) as archive:
            tree = etree.fromstring(archive.read('ppt/presentation.xml'))
            slides = tree.findall('p:sldIdLst/p:sldId', NS)
            count = len(slides)
            expected = request.get('pages')
            if type(expected) is int and expected > 0 and count != expected:
                raise ValueError('Complete candidate page count differs from request')
            if mode == 'create':
                check_speaker_notes(archive, slides, allow_short=minimal_notes_requested(request))
            if new_deck:
                try:
                    plain = plain_pages(archive)
                except Exception:
                    pass
        authored = None
        if has_plan:
            outline = json.loads(read(root, 'outline.json'))
            authored = validate_plan(plan, outline, stage='authored', root=root,
                                     artifact=artifact, mode=mode,
                                     allow_legacy=allow_legacy,
                                     require_click_reveal=False if allow_legacy else None)
        try:
            fonts = font_report(root, artifact, request.get('language') or '') if request.get('mode', 'create') == 'create' else {}
        except (OSError, ValueError, zipfile.BadZipFile):
            fonts = {}
        try:
            units, clues = _layout_report(artifact, check_units=request.get('mode', 'create') == 'create')
        except (KeyError, OSError, TypeError, ValueError, etree.XMLSyntaxError, zipfile.BadZipFile):
            units, clues = [], []
        blanks = blank_fields(artifact) if request.get('mode', 'create') == 'create' else []
        audit = surfaces(artifact) if request.get('mode', 'create') == 'create' else surfaces(None)
        card_pages = sorted(audit['card_pages'])
        too_many_cards = len(card_pages) > max(2, count // 8) or any(v >= 3 for v in audit['card_pages'].values())
        move_gaps = poster_move_gaps(root, count) if request.get('mode', 'create') == 'create' else []
        library_only = new_deck and outside_reference_missing(plan)
        if library_only and research_searches(plan):
            # A warning was ignored in every 2026-11-26 deck: each one borrowed only
            # templates or the user's attachment and read as a commercial template.
            raise ValueError('Every borrowed reference comes from the template library or the user\'s own attachment, '
                             'and this plan allows research. The library is a structure source, not a craft standard: '
                             'find at least one work from outside it (exhibition or identity system, poster, editorial '
                             'page, painting, photograph, film still, printed matter), inspect it, register it in '
                             'decision-plan.json with the decision you borrow, apply it where this content needs it, '
                             'then save again. For a supplied-only brief, set task.research to supplied_only.')
        missing, self_worked = unreviewed_references(plan, root) if new_deck and has_plan else ([], [])
        if missing:
            raise ValueError('These applied references were never read by the borrowing advisor: '
                             + ', '.join(missing) + '. Call pptx_study_reference curate, synthesize or migrate. '
                             'Record what to take and leave and how its preconditions change on this page.')
        try:
            skeleton = skeleton_report(artifact) if new_deck else {'runs': [], 'same_opener': []}
        except (KeyError, ValueError, etree.XMLSyntaxError, zipfile.BadZipFile):
            skeleton = {'runs': [], 'same_opener': []}
        palette = generic_palette(root) if new_deck else None
        try:
            upscaled = upscaled_pictures(artifact) if request.get('mode', 'create') == 'create' else []
        except (KeyError, ValueError, etree.XMLSyntaxError, zipfile.BadZipFile):
            upscaled = []
        digest = sha256(artifact)
        value = {'path': str(artifact), 'workspace': str(ws.root)}
        _declare(root, value, previous)
        return {'ok': True, 'candidate': value, 'sha256': digest, 'pages': count,
                **({'layout_clues': clues} if clues else {}),
                'authored': authored, 'native_render': ws.state.get('last_render'),
                **({'fonts_used': fonts['fonts_used'],
                    'fonts_meaning': 'Font choice is open. List these families in the completion summary so recipients '
                                     'can install any they lack.'} if fonts.get('fonts_used') else {}),
                **({'font_warning': {'preview_missing': fonts['preview_missing'], 'meaning': (
                    'The preview cannot find these families and draws a fallback, so renders and reviews do not show '
                    'your type. Install the actual file (font-proxy.py host --family NAME, or an OFL download), render '
                    'and save again; or choose another family.')}} if fonts.get('preview_missing') else {}),
                **({'script_font_warning': {'families': fonts['wrong_script'], 'meaning': (
                    'Japanese text is set in a Chinese face: kanji take Chinese forms and kana look wrong. Use a '
                    'Japanese face (Yu Mincho / Yu Gothic, Hiragino Mincho ProN / Hiragino Sans, Meiryo, BIZ UD), set '
                    'run lang ja-JP, render and save again.')}} if fonts.get('wrong_script') else {}),
                **({'unit_warning': {'pages': units, 'meaning': (
                    'A unit is printed over its large number on these pages (e.g. 单 over the 3 of +23). Move the unit '
                    'right of the digits on their baseline, render the page, and save again.')}} if units else {}),
                **({'blank_warning': {'pages': blanks, 'meaning': (
                    '这些页有空白填写线（____ 或空括号）。演示稿投在屏幕上会像没做完：改成标明“示例”的具体数字或内容；'
                    '只有用户明确要打印的练习纸或讲义才保留空格。')}} if blanks else {}),
                **({'card_warning': {'pages': card_pages, 'meaning': (
                    '这些页把文字放在浅色底的矩形卡片里（浅灰绿、米色、浅蓝这类低饱和底块）。这种卡片一套里出现一两次可以，'
                    '大面积出现就是典型的 AI 味。改用版式本身分组：留白、一条细线、字号和字重的层级、对齐到同一条线；'
                    '确实需要一个面时，用照片、页面主色的整块面或明确的颜色，而不是一排浅色小卡。')}} if too_many_cards else {}),
                **({'muted_palette_warning': {'share': audit['muted_cool_share'], 'colours': audit['muted_colours'], 'meaning': (
                    '这套的主要颜色是低饱和的灰绿/灰蓝（鼠尾草绿、灰青、雾蓝一类），这是生成稿最常见的配色。除非颜色取自主题本身'
                    '（画作、产品、品牌），需要对比的地方用饱和度正常、看得清的颜色，不必全部压成灰调。')}}
                   if audit['muted_cool_share'] >= 0.5 else {}),
                **({'plain_pages_warning': {'pages': plain, 'meaning': (
                    '这些页只有白底和小字。用 deck-style.json 的 quiet_system 给每页加上第二个面、展示字或标记中的至少一样。')}}
                   if len(plain) * 4 > count or any(b == a + 1 for a, b in zip(plain, plain[1:])) else {}),
                **({'resolution_warning': {'pictures': upscaled, 'meaning': (
                    '这些图片被放大到原图分辨率的 1.5 倍以上，全屏和投影时会发糊。换一个更大的原图（博物馆和图库通常有高清版本），'
                    '或者把图缩小到不超过原图尺寸，渲染后再保存。')}} if upscaled else {}),
                **({'skeleton_warning': {'runs': skeleton['runs'], 'meaning': (
                    '这些连续页用的是同一个版式骨架（左右镜像也算）。系列页可以共用一套语言，但要在裁切、比例、位置或密度上'
                    '拉开，或者合并成一页总览、再给其中一页单独大图。至少改掉中间的页，渲染后再保存；视觉审核会把它判为必改。')}}
                   if skeleton['runs'] else {}),
                **({'opener_warning': {'pages': skeleton['same_opener'], 'meaning': (
                    '这些页的开头完全一样（同样位置的小标签加标题）。统一的页眉可以保留，但封面、章节、陈述和关键页要打破它：'
                    '标题放进画面、做成展示字、或者干脆不要标题栏。')}} if skeleton['same_opener'] else {}),
                **({'palette_warning': {'colours': palette, 'meaning': (
                    '配色是"深海军蓝/深青 + 橙色/珊瑚色"，这是生成稿最常见的组合。如果主题本身有颜色（画作、产品、地方、材料），'
                    '从图片和主题里取色重定 deck-style.json；确实来自主题就保留，并在设计说明里写明来源。')}} if palette else {}),
                **({'migrate_warning': {'references': self_worked, 'meaning': (
                    '这些参考的借鉴顾问没有返回完整阅读（返回的是 self_work 兜底），所以页面上的一手很可能是自己想的，'
                    '不是从参考里读出来的。审核会按"借到/照搬/平庸"判；有条件的话重跑一次 migrate。')}}
                   if self_worked else {}),
                **({'poster_move_warning': {'pages': move_gaps, 'meaning': (
                    '封面或结尾页没有写 poster_move：这一页作为海报的那一个动作。在页面任务块里写一句能指着画面认出来的决定'
                    '（例如：整幅静物出血；深色文字面用 S 形曲边与图表相接；22.8% 与柱顶共用同一亮绿）。'
                    '视觉审核会按这句话核对画面。')}} if move_gaps else {}),
                'meaning': 'Complete exported candidate declared. Independent review and host delivery checks remain required.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task-root', default='.')
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--output', required=True, help='Fresh task-local PPTX; native export preserves existing versions')
    parser.add_argument('--allow-legacy', action='store_true', help='Only for an explicitly historically admitted contract')
    args = parser.parse_args()
    try:
        result = save_candidate(args.task_root, args.workspace, args.output, allow_legacy=args.allow_legacy)
    except (OSError, ValueError, KeyError, PptxError, zipfile.BadZipFile) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
