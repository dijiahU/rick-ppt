"""Export a frozen presentation with the local, sandboxed PowerPoint application."""
from contextlib import contextmanager
import fcntl
from functools import lru_cache
import io
import os
from pathlib import Path
import plistlib
import posixpath
import re
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from xml.parsers.expat import ExpatError
import zipfile

from lxml import etree

from office_policy import archive as _open_office_archive, validate_delivery, xml as _parse_office_xml
from progress import read_scoped


POWERPOINT_APP = Path('/Applications/Microsoft PowerPoint.app')
OFFICE_GROUP_CONTAINER = Path.home() / 'Library/Group Containers/UBF8T346G9.Office'
_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_COOLDOWN_SECONDS = 120.0
_UNAVAILABLE_UNTIL = 0.0
_MAX_PDF = 60 * 1024 * 1024
_FONT_ALIASES = (
    ('SimSun', '宋体', '宋體'), ('DengXian', '等线', '等線'),
    ('Microsoft YaHei', '微软雅黑', '微軟雅黑'), ('PingFang SC', '苹方-简'),
    ('Songti SC', '宋体-简'), ('Heiti SC', '黑体-简'), ('STSong', '华文宋体'),
    ('Arial',), ('Times New Roman',), ('Helvetica Neue',), ('Calibri',),
    ('Cambria',), ('Georgia',),
)
_THEME_FONT_SLOTS = {
    '+mj-lt': ('major', 'lt'), '+mn-lt': ('minor', 'lt'),
    '+mj-ea': ('major', 'ea'), '+mn-ea': ('minor', 'ea'),
    '+mj-cs': ('major', 'cs'), '+mn-cs': ('minor', 'cs'),
}
# Resolve the Office dictionary from its bundle even in a background session.
_EXPORT_SCRIPT = '''
on run argv
    set inPath to item 1 of argv
    set outPath to item 2 of argv
    set hfsPath to (POSIX file inPath) as text
    tell application "Microsoft PowerPoint"
        using terms from application "/Applications/Microsoft PowerPoint.app"
            open POSIX file inPath
            set p to active presentation
            if (full name of p) is not in {inPath, hfsPath} then error "Presentation changed"
            try
                save p in POSIX file outPath as save as PDF
            on error messageText number errorNumber
                try
                    close p saving no
                end try
                error messageText number errorNumber
            end try
            close p saving no
        end using terms from
    end tell
end run
'''
# A killed script cannot execute its close statement. Queue a close for this
# unique staged file even if PowerPoint is still finishing the previous event.
_CLOSE_SCRIPT = '''
on run argv
    set inPath to item 1 of argv
    set hfsPath to (POSIX file inPath) as text
    if application "Microsoft PowerPoint" is running then
        tell application "Microsoft PowerPoint"
            using terms from application "/Applications/Microsoft PowerPoint.app"
                ignoring application responses
                    close (first presentation whose full name is inPath or full name is hfsPath) saving no
                end ignoring
            end using terms from
        end tell
    end if
end run
'''


def powerpoint_installed() -> bool:
    return sys.platform == 'darwin' and POWERPOINT_APP.is_dir() and shutil.which('osascript') is not None


def _directory_families(directory):
    from fontTools.ttLib import TTCollection, TTFont, TTLibError

    families = set()
    for path in directory.rglob('*'):
        extension = path.suffix.lower()
        if extension not in {'.otf', '.ttf', '.ttc', '.otc'} or not path.is_file():
            continue
        collection = extension in {'.ttc', '.otc'}
        try:
            # Read only the name tables, including every face of CJK collections.
            with (TTCollection if collection else TTFont)(path, lazy=True) as font:
                for face in (font.fonts if collection else (font,)):
                    for name in face['name'].names:
                        if name.nameID in (1, 16):
                            families.add(name.toUnicode(errors='replace').strip().casefold())
        except (OSError, TTLibError, KeyError, ValueError, EOFError, struct.error):
            continue
    return families


@lru_cache(maxsize=1)
def installed_font_families() -> set[str]:
    families = set()
    fc_list = shutil.which('fc-list')
    if fc_list:
        try:
            env = {k: v for k, v in os.environ.items() if k not in ('FONTCONFIG_FILE', 'FONTCONFIG_PATH')}
            output = subprocess.run([fc_list, ':', 'family'], capture_output=True, check=True,
                                    timeout=1.5, env=env, text=True, errors='replace').stdout
            families.update(name.strip().casefold() for line in output.splitlines()
                            for name in line.split(',') if name.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    if not families:
        for path in (Path('/System/Library/Fonts'), Path('/Library/Fonts'), Path.home() / 'Library/Fonts'):
            families.update(_directory_families(path))
    families.update(_directory_families(POWERPOINT_APP / 'Contents/Resources/DFonts'))
    for group in _FONT_ALIASES:
        names = {name.casefold() for name in group}
        if families.intersection(names):
            families.update(names)
    return families


def _in_cooldown() -> bool:
    with _STATE_LOCK:
        return time.monotonic() < _UNAVAILABLE_UNTIL


def _set_cooldown():
    global _UNAVAILABLE_UNTIL
    with _STATE_LOCK:
        _UNAVAILABLE_UNTIL = max(_UNAVAILABLE_UNTIL, time.monotonic() + _COOLDOWN_SECONDS)


def _safe_for_host_powerpoint(frozen_bytes) -> bool:
    """Enforce standalone single-file safety before opening in network-capable host PowerPoint."""
    if not isinstance(frozen_bytes, (bytes, bytearray)):
        return False
    try:
        validate_delivery(frozen_bytes, single_file=True)
        with _open_office_archive(frozen_bytes) as archive:
            for name in archive.namelist():
                if not name.lower().endswith('.rels'):
                    continue
                tree = _parse_office_xml(archive.read(name))
                for rel in tree:
                    if rel.get('TargetMode', '').strip().lower() != 'external':
                        continue
                    rel_type = rel.get('Type', '').rsplit('/', 1)[-1]
                    if rel_type != 'hyperlink':
                        return False
        return True
    except (ValueError, zipfile.BadZipFile, OSError, etree.Error):
        return False


def _valid_typeface(font) -> bool:
    return bool(font) and len(font) <= 128 and not any(ord(c) < 32 for c in font)


def _han_script_for_lang(lang: str) -> str:
    low = (lang or '').strip().lower()
    if low.startswith('ja'):
        return 'Jpan'
    if low.startswith(('zh-tw', 'zh-hk', 'zh-mo', 'zh-hant')):
        return 'Hant'
    if low.startswith('ko'):
        return 'Hang'
    return 'Hans'


_CS_UNICODE_RANGES = (
    (0x0590, 0x05FF, 'Hebr'),
    (0x0600, 0x06FF, 'Arab'),
    (0x0750, 0x077F, 'Arab'),
    (0x08A0, 0x08FF, 'Arab'),
    (0xFB50, 0xFDFF, 'Arab'),
    (0xFE70, 0xFEFF, 'Arab'),
    (0x0900, 0x097F, 'Deva'),
    (0x0980, 0x09FF, 'Beng'),
    (0x0A00, 0x0A7F, 'Guru'),
    (0x0A80, 0x0AFF, 'Gujr'),
    (0x0B00, 0x0B7F, 'Orya'),
    (0x0B80, 0x0BFF, 'Taml'),
    (0x0C00, 0x0C7F, 'Telu'),
    (0x0C80, 0x0CFF, 'Knda'),
    (0x0D00, 0x0D7F, 'Mlym'),
    (0x0D80, 0x0DFF, 'Sinh'),
    (0x0E00, 0x0E7F, 'Thai'),
    (0x0E80, 0x0EFF, 'Laoo'),
    (0x0F00, 0x0FFF, 'Tibt'),
    (0x10A0, 0x10FF, 'Geor'),
    (0x1200, 0x137F, 'Ethi'),
    (0x1780, 0x17FF, 'Khmr'),
    (0x1800, 0x18AF, 'Mong'),
)


def _detect_scripts(text: str, lang: str, ea_scripts: set[str], cs_scripts: set[str]):
    han_script = _han_script_for_lang(lang)
    for ch in text:
        code = ord(ch)
        if 0x3400 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF:
            ea_scripts.add(han_script)
        elif 0x3040 <= code <= 0x30FF:
            ea_scripts.add('Jpan')
        elif 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:
            ea_scripts.add('Hang')
        else:
            for lo, hi, script in _CS_UNICODE_RANGES:
                if lo <= code <= hi:
                    cs_scripts.add(script)
                    break


def _referenced_theme_parts(archive: zipfile.ZipFile) -> set[str]:
    themes = set()
    rel_prefixes = (
        'ppt/_rels/', 'ppt/slideMasters/_rels/', 'ppt/slideLayouts/_rels/',
        'ppt/slides/_rels/', 'ppt/charts/_rels/',
    )
    for item in archive.infolist():
        name = item.filename
        if not name.endswith('.rels') or not name.startswith(rel_prefixes) or item.file_size > 2 * 1024 * 1024:
            continue
        blob = archive.read(item)
        if b'<!DOCTYPE' in blob.upper() or b'<!ENTITY' in blob.upper():
            raise ValueError('DTD rejected')
        base_dir = posixpath.dirname(posixpath.dirname(name))
        tree = ET.fromstring(blob)
        for rel in tree:
            if rel.get('TargetMode', '').strip().lower() == 'external':
                continue
            target = (rel.get('Target') or '').strip()
            if not target:
                continue
            resolved = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join(base_dir, target))
            if resolved.startswith('ppt/theme/') and resolved.endswith('.xml'):
                themes.add(resolved)
    return themes


def _parse_theme_font_schemes(archive: zipfile.ZipFile, referenced_themes: set[str]) -> list[dict]:
    schemes = []
    for item in archive.infolist():
        name = item.filename
        if not name.startswith('ppt/theme/') or not name.endswith('.xml') or item.file_size > 8 * 1024 * 1024:
            continue
        if referenced_themes and name not in referenced_themes:
            continue
        blob = archive.read(item)
        if b'<!DOCTYPE' in blob.upper() or b'<!ENTITY' in blob.upper():
            raise ValueError('DTD rejected')
        tree = ET.fromstring(blob)
        for node in tree.iter():
            if not node.tag.endswith('fontScheme'):
                continue
            scheme = {
                'major': {'lt': '', 'ea': '', 'cs': '', 'scripts': {}},
                'minor': {'lt': '', 'ea': '', 'cs': '', 'scripts': {}},
            }
            for child in node:
                local = child.tag.rsplit('}', 1)[-1]
                bucket = 'major' if local == 'majorFont' else ('minor' if local == 'minorFont' else None)
                if not bucket:
                    continue
                for spec in child:
                    spec_tag = spec.tag.rsplit('}', 1)[-1]
                    tf = spec.get('typeface', '').strip()
                    if not _valid_typeface(tf):
                        continue
                    if spec_tag == 'latin':
                        scheme[bucket]['lt'] = tf
                    elif spec_tag == 'ea':
                        scheme[bucket]['ea'] = tf
                    elif spec_tag == 'cs':
                        scheme[bucket]['cs'] = tf
                    elif spec_tag == 'font':
                        script = spec.get('script', '').strip()
                        if script:
                            scheme[bucket]['scripts'][script] = tf
            schemes.append(scheme)
    return schemes


def _walk_part_fonts(element, inherited_lang: str, is_content: bool,
                     fonts: set[str], theme_refs: set[str], ea_scripts: set[str], cs_scripts: set[str]):
    lang = element.get('lang') or inherited_lang
    local = element.tag.rsplit('}', 1)[-1]
    # DrawingML puts run language on sibling <a:rPr lang="..."/> under <a:r>/<a:fld>.
    if local in ('r', 'fld'):
        for child in element:
            if child.tag.rsplit('}', 1)[-1] == 'rPr' and child.get('lang'):
                lang = child.get('lang')
                break
    elif local == 'p':
        for child in element:
            clocal = child.tag.rsplit('}', 1)[-1]
            if clocal == 'pPr':
                for sub in child:
                    if sub.tag.rsplit('}', 1)[-1] == 'defRPr' and sub.get('lang'):
                        lang = sub.get('lang')
                        break
            elif clocal == 'endParaRPr' and child.get('lang') and not lang:
                lang = child.get('lang')
    font = element.get('typeface')
    if font and _valid_typeface(font):
        if font.startswith('+'):
            if font in _THEME_FONT_SLOTS:
                theme_refs.add(font)
        else:
            fonts.add(font)
    if is_content and element.text and local in ('t', 'v'):
        _detect_scripts(element.text, lang, ea_scripts, cs_scripts)
    for child in element:
        _walk_part_fonts(child, lang, is_content, fonts, theme_refs, ea_scripts, cs_scripts)


def _active_slide_fonts(frozen_bytes) -> list[str] | None:
    """Extract active slide/chart/diagram/master fonts and resolve referenced theme font slots."""
    if not isinstance(frozen_bytes, (bytes, bytearray)):
        return None
    try:
        fonts = set()
        theme_refs = set()
        used_ea_scripts = set()
        used_cs_scripts = set()
        with zipfile.ZipFile(io.BytesIO(frozen_bytes)) as archive:
            referenced_themes = _referenced_theme_parts(archive)
            schemes = _parse_theme_font_schemes(archive, referenced_themes)
            for item in archive.infolist():
                name = item.filename
                is_content = name.startswith(('ppt/slides/', 'ppt/charts/', 'ppt/diagrams/data'))
                is_style = name.startswith(('ppt/slideLayouts/', 'ppt/slideMasters/')) or name == 'ppt/presentation.xml'
                if not name.endswith('.xml') or not (is_content or is_style):
                    continue
                if item.file_size > 8 * 1024 * 1024:
                    continue
                blob = archive.read(item)
                if b'<!DOCTYPE' in blob.upper() or b'<!ENTITY' in blob.upper():
                    return None
                tree = ET.fromstring(blob)
                _walk_part_fonts(tree, '', is_content, fonts, theme_refs, used_ea_scripts, used_cs_scripts)
        for ref in theme_refs:
            bucket, kind = _THEME_FONT_SLOTS[ref]
            for scheme in schemes:
                entry = scheme[bucket]
                direct = entry[kind]
                if direct:
                    fonts.add(direct)
                elif kind == 'ea':
                    for script in used_ea_scripts:
                        mapped = entry['scripts'].get(script)
                        if mapped:
                            fonts.add(mapped)
                elif kind == 'cs':
                    for script in used_cs_scripts:
                        mapped = entry['scripts'].get(script)
                        if mapped:
                            fonts.add(mapped)
        return sorted(fonts)
    except (zipfile.BadZipFile, ET.ParseError, OSError, ValueError):
        return None


def fonts_supported_by_powerpoint(requested_fonts, job_font_records, *, frozen_bytes=None) -> tuple[bool, str]:
    installed = installed_font_families()
    for record in job_font_records:
        if record['family'].strip().casefold() not in installed:
            return False, 'custom_job_font_requires_libreoffice'
    active = _active_slide_fonts(frozen_bytes)
    check_fonts = active if active is not None else requested_fonts
    for font in check_fonts:
        name = font.strip().casefold()
        if name and name not in installed:
            return False, f'missing_system_font:{font}'
    return True, ''


@contextmanager
def _staging_directory():
    container = OFFICE_GROUP_CONTAINER
    if container.resolve(strict=True) != container or not container.is_dir():
        raise OSError('Unsafe Office group container')
    root = container / '.rick-ppt-render'
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError('Expected a private staging directory')
    stage = root / uuid.uuid4().hex
    stage.mkdir(mode=0o700)
    try:
        yield stage
    finally:
        shutil.rmtree(stage)


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


_COUNT_SCRIPT = 'tell application "Microsoft PowerPoint" to count of presentations'
_QUIT_IDLE_SCRIPT = """
if application "Microsoft PowerPoint" is running then
    tell application "Microsoft PowerPoint"
        if (count of presentations) is not 0 then return "busy"
        quit
    end tell
end if
repeat while application "Microsoft PowerPoint" is running
    delay 0.1
end repeat
return "idle"
"""


def _recover_idle(lock_fd, deadline):
    # All callers hold both export locks. Store monotonic time in the shared
    # lock file so a second worker cannot immediately repeat the recovery.
    now = time.monotonic()
    saved = os.pread(lock_fd, 64, 0)
    if saved:
        try:
            age = now - float(saved)
        except ValueError:
            return False
        if 0 <= age <= 300:
            return False
    os.ftruncate(lock_fd, 0)
    os.pwrite(lock_fd, str(now).encode('ascii'), 0)
    def query(script, cap):
        result = subprocess.run(['osascript', '-e', script], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=min(cap, _remaining(deadline)))
        return result.stdout.strip() if result.returncode == 0 else None
    try:
        return query(_COUNT_SCRIPT, 3) == b'0' and query(_QUIT_IDLE_SCRIPT, 5) == b'idle'
    except (OSError, TimeoutError, subprocess.SubprocessError):
        return False


def _export_once(source, output, deadline, tick):
    command = ['osascript', '-e', _EXPORT_SCRIPT, str(source), str(output)]
    reader, writer = os.pipe()
    tail = bytearray()
    def drain():
        # Continue draining even after the limit so a full pipe cannot stall export.
        for _ in range(32):
            try:
                data = os.read(reader, 4096)
            except BlockingIOError:
                break
            if not data:
                break
            excess = max(0, len(tail) + len(data) - 4096)
            del tail[:excess]
            tail.extend(data)
    try:
        os.set_blocking(reader, False)
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=writer) as process:
            try:
                while True:
                    if tick:
                        tick()
                    drain()
                    try:
                        status = process.wait(timeout=min(.25, _remaining(deadline)))
                    except subprocess.TimeoutExpired:
                        continue
                    if status == 0:
                        return 'ok'
                    drain()
                    match = re.search(rb'\((-?[0-9]{1,9})\)\s*$', tail)
                    return match[1].decode('ascii') if match else 'failed'
            finally:
                status = process.poll()
                if status is None:
                    process.kill()
                if status != 0:
                    try:
                        subprocess.run(['osascript', '-e', _CLOSE_SCRIPT, str(source)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=.75)
                    except (OSError, subprocess.SubprocessError):
                        pass
    finally:
        os.close(reader)
        os.close(writer)


def _render_root() -> Path | None:
    container = OFFICE_GROUP_CONTAINER
    if container.resolve(strict=True) != container or not container.is_dir():
        return None
    root = container / '.rick-ppt-render'
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        return None
    return root


def _read_stamp(path: Path) -> float | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        raw = os.read(fd, 64).decode('ascii', errors='strict').strip()
        return float(raw) if raw else None
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def _write_stamp(root: Path, name: str, value: float) -> None:
    tmp = root / f'.{name}.{uuid.uuid4().hex}.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.write(fd, f'{value:.6f}'.encode('ascii'))
        finally:
            os.close(fd)
        os.replace(tmp, root / name)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def mark_fonts_updated(*, clear_cache: bool = True) -> bool:
    """Signal that new user fonts were synced so idle PowerPoint restarts once before export."""
    if clear_cache:
        installed_font_families.cache_clear()
    try:
        root = _render_root()
        if root is None:
            return False
        _write_stamp(root, '.fonts-updated', time.time())
        return True
    except OSError:
        return False


def _reload_for_new_fonts(render_root: Path, deadline: float) -> bool:
    """Quit an idle PowerPoint once after new user fonts arrive so CoreText picks them up."""
    updated = _read_stamp(render_root / '.fonts-updated')
    if updated is None:
        return False
    loaded = _read_stamp(render_root / '.fonts-loaded')
    if loaded is not None and loaded >= updated:
        return False
    try:
        cap = min(6.0, max(1.0, _remaining(deadline) / 2))
        result = subprocess.run(['osascript', '-e', _QUIT_IDLE_SCRIPT], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=cap)
        if result.returncode == 0 and result.stdout.strip() == b'idle':
            _write_stamp(render_root, '.fonts-loaded', updated)
            installed_font_families.cache_clear()
            return True
    except (OSError, TimeoutError, subprocess.SubprocessError):
        pass
    return False


def _export(source, output, deadline, tick) -> str:
    # Include lock contention in the same budget as the actual Apple events.
    while not _LOCK.acquire(timeout=min(.25, _remaining(deadline))):
        if tick:
            tick()
    try:
        if _in_cooldown():
            return 'cooldown'
        lock_path = source.parent.parent / '.export.lock'
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            # Serialize PowerPoint Apple events across concurrent worker processes too.
            while True:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if tick:
                        tick()
                    time.sleep(min(.15, _remaining(deadline)))
            if _in_cooldown():
                return 'cooldown'
            _reload_for_new_fonts(source.parent.parent, deadline)
            try:
                code = _export_once(source, output, deadline, tick)
                if code == '-9074' and _recover_idle(lock_fd, deadline):
                    output.unlink(missing_ok=True)
                    code = _export_once(source, output, deadline, tick)
                if code != 'ok':
                    _set_cooldown()
                return code
            except (TimeoutError, subprocess.SubprocessError, OSError):
                _set_cooldown()
                raise
        finally:
            os.close(lock_fd)
    finally:
        _LOCK.release()


def render_pdf(frozen_bytes, *, stem, expected_pages, requested_fonts=(), job_font_records=(),
               timeout=20, tick=None) -> tuple[bytes, dict] | tuple[None, str]:
    started = time.monotonic()
    deadline = started + timeout
    try:
        if os.environ.get('PPTX_MACOS_POWERPOINT_RENDER') == '0':
            return None, 'powerpoint_disabled'
        if _in_cooldown():
            return None, 'powerpoint_cooldown'
        if not powerpoint_installed() or not OFFICE_GROUP_CONTAINER.is_dir():
            _set_cooldown()
            return None, 'powerpoint_unavailable'
        if not _safe_for_host_powerpoint(frozen_bytes):
            return None, 'unsafe_for_host_powerpoint'
        supported, reason = fonts_supported_by_powerpoint(requested_fonts, job_font_records, frozen_bytes=frozen_bytes)
        if not supported:
            return None, reason
        if not stem or Path(stem).name != stem:
            return None, 'invalid_stem'
        need_page_check = type(expected_pages) is int and expected_pages > 0
        pdfinfo = shutil.which('pdfinfo') if need_page_check else None
        if need_page_check and not pdfinfo:
            return None, 'pdfinfo_unavailable'
        with _staging_directory() as stage:
            # PowerPoint can also identify an open presentation by its basename.
            source = stage / (stage.name + '.pptx')
            output = stage / (stem + '.pdf')
            with source.open('xb') as stream:
                stream.write(frozen_bytes)
            outcome = _export(source, output, deadline, tick)
            if outcome == 'cooldown':
                return None, 'powerpoint_cooldown'
            if outcome != 'ok':
                _set_cooldown()
                return None, 'osascript_failed:-9074' if outcome == '-9074' else 'osascript_failed'
            try:
                pdf = read_scoped(stage, output.name, _MAX_PDF)
            except (OSError, ValueError):
                return None, 'invalid_pdf'
            if len(pdf) < 100 or not pdf.startswith(b'%PDF-'):
                return None, 'invalid_pdf'
            if need_page_check:
                # Validate the exact bytes that will be published.
                result = subprocess.run([pdfinfo, '-'], input=pdf, capture_output=True,
                                        env={**os.environ, 'LC_ALL': 'C'}, timeout=_remaining(deadline))
                pages = re.search(rb'^Pages:[ \t]+(\d+)[ \t]*$', result.stdout, re.MULTILINE)
                if result.returncode or not pages:
                    return None, 'invalid_pdf'
                if int(pages[1]) != expected_pages:
                    return None, 'page_count_mismatch'
        with (POWERPOINT_APP / 'Contents/Info.plist').open('rb') as stream:
            version = plistlib.load(stream)['CFBundleShortVersionString']
        return pdf, {
            'renderer_image': 'macos-microsoft-powerpoint',
            'renderer_version': version,
            'font_diagnostics': 'Rendered locally via macOS Microsoft PowerPoint; target playback animation is not verified.',
            'powerpoint_pdf_seconds': round(time.monotonic() - started, 4),
        }
    except (TimeoutError, subprocess.TimeoutExpired):
        _set_cooldown()
        return None, 'powerpoint_timeout'
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, plistlib.InvalidFileException, ExpatError):
        _set_cooldown()
        return None, 'powerpoint_unavailable'
