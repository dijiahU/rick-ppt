"""Staged and pooled single-slide authoring with one master/checkpoint writer."""
from __future__ import annotations

from collections import deque
from concurrent.futures import (
    FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait as futures_wait, TimeoutError as FutureTimeout,
)
import hashlib
import io
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid
import zipfile

from PIL import Image, ImageDraw, ImageFont

import user_pages
from canvas_snapshot import native_pages
from conversation import Conversation, RevisionPending, TaskPaused
from office_policy import validate_delivery
from progress import read_scoped
from slide_assembler import extract_used_media, graft_single_slide, init_master_skeleton, make_single_slide_seed

MAX_STAGE_PAGES = 4
_CATEGORIES = ('design-web', 'pinterest', 'browse')
_LIMIT = 120 * 1024 * 1024
_GATE_RECEIPT = 'waves/director-gate.json'
_REFERENCE_SPEC_STATUSES = {'scouted', 'approved', 'revised'}
_GLOBAL = re.compile(r'全套|整体|整份|所有页|全部页面|换配色|换字体|大纲|增加一页|加页|删页|删除第|重排顺序|调换顺序|'
                     r'\b(?:all\s+slides|whole\s+deck|entire\s+deck|reorder|global|outline)\b', re.I)
_HOST_PREFIX = 'A user modification request for the presentation follows.'
_VISUAL = '[RICKPPT_VISUAL_EDITS_V1]\n'


def plan_waves(page_count: int, director_brief: dict | None = None, *,
               max_stage_pages: int = MAX_STAGE_PAGES) -> list[dict]:
    if type(page_count) is not int or not 1 <= page_count <= 50:
        raise ValueError('Expected 1 to 50 pages')
    if type(max_stage_pages) is not int:
        raise ValueError('Stage capacity must be an integer')
    cap = max(1, min(max_stage_pages, MAX_STAGE_PAGES))
    brief = director_brief or {}
    waves, seen = [], set()

    def add(pages, name, goal='', note='', limit=cap):
        if not pages:
            return
        groups = (len(pages) + limit - 1) // limit
        size, extra = divmod(len(pages), groups)
        start = 0
        for i in range(groups):
            end = start + size + (i < extra)
            waves.append(dict(stage=len(waves)+1, name=name if groups == 1 else f'{name} ({i+1}/{groups})',
                              pages=pages[start:end], goal=goal, cohesion_note=note))
            start = end

    entries = brief.get('production_waves')
    for entry in entries if isinstance(entries, list) else ():
        if not isinstance(entry, dict) or not isinstance(entry.get('pages'), list):
            continue
        pages = []
        for p in entry['pages']:
            if type(p) is int and 1 <= p <= page_count and p not in seen:
                pages.append(p)
                seen.add(p)
        add(pages, str(entry.get('name') or '制作阶段'), str(entry.get('goal') or ''),
            str(entry.get('cohesion_note') or ''))
    if waves:
        tail = []
        for p in range(1, page_count+2):
            if p <= page_count and p not in seen:
                tail.append(p)
            elif tail:
                add(tail, '补齐章节')
                tail = []
        return waves

    if page_count <= 2:
        add(list(range(1, page_count+1)), '开局与核心')
        return waves
    add([1, 2], '开局样板与定调', '先精雕封面与首张正文页，锁定全套像素级光影、字阶与留白标杆')
    roles = {e['page']: e.get('role') for e in brief.get('page_blueprint') or ()
             if isinstance(e, dict) and type(e.get('page')) is int}
    limit = cap if 'opener' in roles.values() else min(3, cap)
    section = []
    for p in range(3, page_count+1):
        if roles.get(p) == 'opener' or (roles.get(p) == 'closing' and len(section) >= 2):
            add(section, '正文章节', limit=limit)
            section = []
        section.append(p)
    add(section, '正文章节', limit=limit)
    return waves


def _path(root, path):
    root, path = Path(root), Path(path)
    if not path.is_absolute() and path.absolute().is_relative_to(root):
        path = path.absolute()
    rel = path.relative_to(root) if path.is_absolute() else path
    if '..' in rel.parts or root.is_symlink():
        raise ValueError('Unsafe task path')
    current = root
    for name in rel.parts:
        current = current / name
        if current.is_symlink():
            raise ValueError('Task path contains a symlink')
    return current


def _put(root, path, data, mode=0o600):
    dest = _path(root, path)
    relative = dest.relative_to(root)
    if not relative.parts:
        raise ValueError('Expected a task file')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    Path(root).mkdir(parents=True, exist_ok=True)
    directory = os.open(root, flags)
    pending = '.wave-' + uuid.uuid4().hex
    try:
        for name in relative.parts[:-1]:
            try:
                os.mkdir(name, mode=0o700, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(name, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=directory)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, relative.name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(pending, dir_fd=directory)
        except FileNotFoundError:
            pass
        os.close(directory)
    return dest


def _json(root, path, default=None):
    try:
        return json.loads(read_scoped(root, _path(root, path), 8*1024*1024))
    except FileNotFoundError:
        return default


def _save(root, path, obj):
    return _put(root, path, json.dumps(obj, ensure_ascii=False, indent=2).encode())


def _sheet(job, images, dest, *, show_missing=False):
    cells = []
    for page, path in sorted(images.items()):
        path = _path(job, path) if path is not None else None
        if path is not None and path.is_file():
            cells.append((page, path))
        elif show_missing:
            cells.append((page, None))
    if not cells:
        return None
    cols = min(4, len(cells))
    sheet = Image.new('RGB', (cols*400, ((len(cells)+cols-1)//cols)*256), '#f7f7f7')
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype('/System/Library/Fonts/Hiragino Sans GB.ttc', 21)
    except OSError:
        font = ImageFont.load_default()
    for index, (page, path) in enumerate(cells):
        x, y = index % cols * 400, index // cols * 256
        label = f'P{page:02d}'
        if path is None:
            label += '   Preview unavailable'
        else:
            data = read_scoped(job, path, 32*1024*1024)
            with Image.open(io.BytesIO(data)) as pic:
                if pic.format != 'PNG':
                    raise ValueError('Expected a PNG page preview')
                pic.thumbnail((390, 218))
                sheet.paste(pic.convert('RGB'), (x+(400-pic.width)//2, y+30+(218-pic.height)//2))
        draw.text((x+8, y+2), label, font=font, fill='#182737')
    stream = io.BytesIO()
    sheet.save(stream, 'JPEG', quality=88)
    return str(_put(job, dest, stream.getvalue()).relative_to(job))


def build_wave_context(job: Path, master_bytes: bytes, finished_pages: dict[int, Path],
                       next_wave: dict, out_dir: Path, *, used_references: list[str] | None = None,
                       context_stem: str | None = None, exclude_pages: set[int] | None = None) -> dict:
    job = Path(job).absolute()
    stem = context_stem if context_stem is not None else f"wave-{next_wave['stage']:02d}"
    if not stem or Path(stem).name != stem or stem == '..':
        raise ValueError('Invalid wave context filename stem')
    dest = _path(job, out_dir) / stem
    context = {k: next_wave[k] for k in ('stage', 'name', 'goal', 'cohesion_note')}
    excluded = set(next_wave['pages']) if exclude_pages is None else set(exclude_pages)
    context.update(next_pages=list(next_wave['pages']), finished_pages=sorted(finished_pages),
                   contact_sheet=_sheet(job, finished_pages, str(dest)+'-prior.jpg'),
                   used_media=extract_used_media(master_bytes, exclude_pages=excluded),
                   used_references=list(used_references or []))
    _save(job, str(dest)+'-context.json', context)
    return context


def route_user_revision(message_body: str, page_count: int, finished_pages: set[int] | frozenset[int]) -> dict:
    deck = {'scope': 'deck', 'pages': []}
    matched = set()
    if message_body.startswith(_VISUAL):
        try:
            visual = json.loads(message_body.split('\n', 2)[1])
        except (ValueError, IndexError):
            return deck
        if isinstance(visual, dict):
            for change in visual.get('changes') or []:
                if isinstance(change, dict) and type(change.get('page')) is int:
                    matched.add(change['page'])
            for p in visual.get('pages') or []:
                if type(p) is int:
                    matched.add(p)
    if not matched:
        if _GLOBAL.search(message_body):
            return deck
        for match in re.finditer(r'(?<![A-Za-z0-9_])(?:slide\s+|page\s+|p)([0-9]{1,3})(?![A-Za-z0-9_])',
                                 message_body, re.I):
            matched.add(int(match[1]))
        for match in re.finditer(r'第\s*([0-9]+(?:\s*[、,，]\s*[0-9]+)*)\s*页', message_body):
            matched.update(map(int, re.findall(r'[0-9]+', match[1])))
    pages = {p for p in matched if 1 <= p <= page_count}
    return {'scope': 'pages', 'pages': sorted(pages)} if pages and pages <= finished_pages else deck


def _files(root, folder):
    folder = _path(root, folder)
    if folder.is_dir():
        for child in sorted(folder.iterdir()):
            checked = _path(root, child)
            if checked.is_dir():
                yield from _files(root, checked)
            elif checked.is_file():
                yield checked
            else:
                raise ValueError('Expected a regular task file')


def _copy_reference(job, source, dest):
    """Publish without clobbering. On a changed basename retain both versions."""
    from conversation import _publish_task_file
    raw = read_scoped(job, source, _LIMIT)
    original = dest
    counter = 0
    while True:
        dest = _path(job, dest)
        if not dest.exists():
            try:
                _publish_task_file(job, dest.relative_to(job), raw)
                return dest, 1
            except ValueError:
                if not dest.exists():
                    raise
        if read_scoped(job, dest, _LIMIT) == raw:
            return dest, 0
        counter += 1
        suffix = hashlib.sha256(raw).hexdigest()[:12] if counter == 1 else str(counter)
        dest = original.with_name(f'{original.stem}-{suffix}{original.suffix}')


def _rewrite(value, names, job=None):
    if isinstance(value, str):
        path = Path(value)
        if path.parts[:1] == ('references',) and len(path.parts) > 1 and path.parts[1] in _CATEGORIES:
            if '..' in path.parts:
                raise ValueError('Unresolved worker reference path')
            key = path.as_posix()
            if key in names:
                return names[key]
            if job is not None and _path(job, key).is_file():
                return key
            raise ValueError('Unresolved worker reference path')
        return names.get(value, value)
    if isinstance(value, list):
        return [_rewrite(x, names, job) for x in value]
    if isinstance(value, dict):
        return {_rewrite(k, names, job): _rewrite(v, names, job) for k, v in value.items()}
    return value


def _merge_recipes(target, additions, page, page_id):
    if not additions:
        return
    entries = target.setdefault('page_recipes', [])
    entries[:] = [r for r in entries if r.get('page', r.get('page_id')) not in (page, page_id)]
    for recipe in additions:
        if 'page_id' in recipe and 'page' not in recipe:
            entries.append({**recipe, 'page_id': page_id})
        else:
            entries.append({**recipe, 'page': page_id if isinstance(recipe.get('page'), str) else page})


def _read_optional_object(job, path):
    path = _path(job, path)
    if not path.is_file():
        return None
    try:
        raw = read_scoped(job, path, 8*1024*1024)
    except FileNotFoundError:
        return None

    def reject_constant(token):
        raise ValueError(f'Invalid JSON constant: {token}')

    try:
        obj = json.loads(raw, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _art_text(value, limit):
    if not isinstance(value, str):
        return None
    # Bound the stored string, including JSON escaping.
    quoted = json.dumps(value, ensure_ascii=False)[1:-1]
    text = value.encode('utf-8')[:limit].decode('utf-8', errors='ignore')
    if len(quoted.encode('utf-8')) <= limit:
        return value
    while len(json.dumps(text, ensure_ascii=False)[1:-1].encode('utf-8')) > limit:
        text = text[:-1]
    return text


def _art_pack_fields(pack):
    raw_devices = pack.get('mandatory_devices')
    raw_heroes = pack.get('hero_assets')
    devices = []
    for item in (raw_devices if isinstance(raw_devices, list) else [])[:4]:
        name = _art_text(item.get('device') if isinstance(item, dict) else item, 72)
        if name:
            devices.append(name)
    heroes = []
    for item in (raw_heroes if isinstance(raw_heroes, list) else [])[:6]:
        if isinstance(item, dict):
            source = next((_art_text(item[key], 90) for key in (
                'file', 'source_page', 'import_url', 'origin', 'generated_job_id'
            ) if isinstance(item.get(key), str) and item[key]), None)
        else:
            source = _art_text(item, 90)
        if source:
            heroes.append(source)
    return dict(primary_layout_ref=_art_text(pack.get('primary_layout_ref'), 120),
                mandatory_devices=devices, hero_assets=heroes)


def _art_pack_digest(job, folder, page, names):
    pack = _read_optional_object(job, folder/'waves/art-pack.json')
    if pack is None:
        return None
    surface = pack.get('surface_plan')
    surface = surface if isinstance(surface, dict) else {}
    fields = _art_pack_fields(pack)
    primary = fields['primary_layout_ref']
    if primary in names:
        fields['primary_layout_ref'] = _art_text(names[primary], 120)
    return dict(page=page, mode=_art_text(pack.get('mode'), 24) or 'scout',
                surface_type=_art_text(surface.get('surface_type'), 40), bg_hex=_art_text(surface.get('bg_hex'), 8),
                spec_chars=len(pack.get('build_spec_md') or '') if isinstance(pack.get('build_spec_md'), str) else 0,
                **fields)


def merge_slide_study_artifacts(job: Path, slide_dirs: dict[int, Path]) -> dict:
    job = Path(job).absolute()
    plan_path = 'decision-plan.json'
    syn_path, mig_path = ('design-study/'+n+'.json' for n in ('synthesis', 'migrate'))
    plan, syn, mig = (_json(job, path, {}) for path in (plan_path, syn_path, mig_path))
    copied = receipts = recipes = 0
    art_packs = []
    outline = _json(job, 'outline.json', {}).get('slides', [])
    for page, folder in sorted(slide_dirs.items()):
        folder = _path(job, folder)
        names = {}
        for cat in _CATEGORIES:
            base = folder/'references'/cat
            for file in _files(job, base):
                rel = file.relative_to(folder)
                seed = job / rel
                if seed.is_file() and not seed.is_symlink() and read_scoped(job, seed, _LIMIT) == read_scoped(job, file, _LIMIT):
                    names[str(rel)] = str(rel)
                    continue
                dest = job/'references'/cat/f'wave-p{page:02d}'/file.relative_to(base)
                actual, count = _copy_reference(job, file, dest)
                copied += count
                names[str(rel)] = str(actual.relative_to(job))
        local_plan, local_syn, local_mig = (
            val if isinstance(val, dict) else {}
            for val in (_json(job, folder/path, {}) for path in (plan_path, syn_path, mig_path))
        )
        raw_refs = local_plan.get('references', [])
        refs = [r for r in raw_refs if isinstance(r, dict) and isinstance(r.get('id'), str)] if isinstance(raw_refs, list) else []
        page_id = outline[page-1].get('id') if len(outline) >= page and isinstance(outline[page-1], dict) else None
        if not page_id and len(plan.get('pages', [])) >= page and isinstance(plan['pages'][page-1], dict):
            page_id = plan['pages'][page-1].get('id')
        def _entry_ids(raw):
            if isinstance(raw, dict):
                return [k for k in raw if isinstance(k, str)]
            if isinstance(raw, list):
                return [item['id'] for item in raw if isinstance(item, dict) and isinstance(item.get('id'), str)]
            return []
        extra_ref_ids = _entry_ids(local_syn.get('references')) if isinstance(local_syn.get('references'), list) else []
        used_safe: set[str] = set()
        for ident in [r['id'] for r in refs] + extra_ref_ids + _entry_ids(local_syn.get('sources')) + _entry_ids(local_syn.get('files')):
            if ident in names:
                continue
            cleaned = re.sub(r'[^A-Za-z0-9_-]+', '_', ident).strip('_') or 'ref'
            candidate = f'P{page:02d}_{cleaned[:56]}'
            suffix = 2
            while candidate in used_safe:
                tag = f'_{suffix}'
                candidate = f'P{page:02d}_{cleaned[:56 - len(tag)]}{tag}'
                suffix += 1
            used_safe.add(candidate)
            names[ident] = candidate
        for entry in _rewrite(refs, names, job):
            for app in (entry.get('applications') or []):
                if isinstance(app, dict) and app.get('pages') and isinstance(app['pages'], list):
                    if page_id and isinstance(app['pages'][0], str):
                        app['pages'] = [page_id]
                    elif type(app['pages'][0]) is int:
                        app['pages'] = [page]
            prior = plan.setdefault('references', [])
            prior[:] = [r for r in prior if not (isinstance(r, dict) and r.get('id') == entry['id'])]
            prior.append(entry)
        raw_recipes = local_plan.get('page_recipes', [])
        local_recipes = _rewrite(raw_recipes if isinstance(raw_recipes, list) else [], names, job)
        _merge_recipes(plan, local_recipes, page, page_id or page)
        recipes += len(local_recipes)
        _merge_page_assets(job, folder, plan, local_plan, page, page_id)
        local_syn = _rewrite(local_syn, names, job)
        for key, value in local_syn.items():
            if key in ('sources', 'references', 'files') and isinstance(value, dict):
                bucket = syn.get(key)
                if isinstance(bucket, dict):
                    bucket.update(value)
                else:
                    syn[key] = dict(value)
            elif key in ('sources', 'references', 'files') and isinstance(value, list):
                bucket = syn.get(key)
                if isinstance(bucket, dict):
                    for item in value:
                        if isinstance(item, dict):
                            item_key = item.get('evidence') if isinstance(item.get('evidence'), str) and item.get('evidence') else item.get('id')
                            if isinstance(item_key, str) and item_key:
                                bucket[item_key] = item
                else:
                    merged = syn.setdefault(key, [])
                    if isinstance(merged, list):
                        for item in value:
                            if item not in merged:
                                merged.append(item)
            elif key in ('parts', 'recipes') and isinstance(value, list):
                merged = syn.setdefault(key, [])
                if isinstance(merged, list):
                    for item in value:
                        if item not in merged:
                            merged.append(item)
            elif key == 'page_recipes' and isinstance(value, list):
                _merge_recipes(syn, value, page, page_id or page)
                recipes += len(value)
            else:
                syn.setdefault(key, value)
        rows = _rewrite(local_mig, names, job)
        if isinstance(rows, dict):
            mig.update(rows)
            row_keys = {k for k in rows if isinstance(k, str)}
        else:
            row_keys = set()
        syn_refs = local_syn.get('references', {})
        if isinstance(syn_refs, dict):
            syn_ref_keys = {k for k in syn_refs if isinstance(k, str)}
        elif isinstance(syn_refs, list):
            syn_ref_keys = {
                (item.get('evidence') or item.get('id')) if isinstance(item, dict) else item
                for item in syn_refs
                if (isinstance(item, dict) and isinstance(item.get('evidence') or item.get('id'), str))
                or isinstance(item, str)
            }
        else:
            syn_ref_keys = set()
        receipts += len(row_keys | syn_ref_keys)
        art_pack = _art_pack_digest(job, folder, page, names)
        if art_pack is not None:
            art_packs.append(art_pack)
    if plan:
        for row in (plan.get('pages') or []):
            if isinstance(row, dict) and 'reference_ids' in row:
                row['reference_ids'] = [
                    r['id'] for r in (plan.get('references') or [])
                    if isinstance(r, dict) and isinstance(r.get('id'), str)
                    and any(isinstance(a, dict) and isinstance(a.get('pages'), list) and row.get('id') in a['pages']
                            for a in (r.get('applications') or []))
                ]
        _save(job, plan_path, plan)
    if syn:
        _save(job, syn_path, syn)
    if mig:
        _save(job, mig_path, mig)
    if art_packs:
        data = json.dumps({'pages': art_packs}, ensure_ascii=False, separators=(',', ':')).encode()
        _put(job, 'waves/art-packs-digest.json', data)
    return dict(merged_receipts=receipts, copied_references=copied, merged_recipes=recipes)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _merge_page_assets(job: Path, folder: Path, plan: dict, local_plan: dict, page: int, page_id) -> None:
    """Copy resolved worker asset files into job/assets and sync page assets into decision-plan.json."""
    local_pages = local_plan.get('pages')
    main_pages = plan.get('pages')
    if not isinstance(local_pages, list) or not isinstance(main_pages, list) or not local_pages:
        return
    local_row = next(
        (r for r in local_pages if isinstance(r, dict) and ((page_id and r.get('id') == page_id) or r.get('page') == page)),
        None,
    )
    if local_row is None:
        if len(local_pages) == 1 and isinstance(local_pages[0], dict):
            local_row = local_pages[0]
        elif len(local_pages) >= page and isinstance(local_pages[page - 1], dict):
            local_row = local_pages[page - 1]
    if not isinstance(local_row, dict) or not isinstance(local_row.get('assets'), list) or not local_row['assets']:
        return
    target_row = next((r for r in main_pages if isinstance(r, dict) and page_id and r.get('id') == page_id), None)
    if target_row is None and len(main_pages) >= page and isinstance(main_pages[page - 1], dict):
        target_row = main_pages[page - 1]
    if target_row is None:
        return
    merged_assets = []
    for raw_asset in local_row['assets']:
        if not isinstance(raw_asset, dict):
            merged_assets.append(raw_asset)
            continue
        asset = dict(raw_asset)
        if asset.get('status') == 'ready' and isinstance(asset.get('file'), str) and asset['file'].strip():
            rel = Path(asset['file'])
            if rel.is_absolute() or '..' in rel.parts:
                raise ValueError(f'Invalid worker asset path: {asset["file"]}')
            worker_file = _path(job, folder / rel)
            if worker_file.is_file():
                job_seed = _path(job, job / rel)
                if job_seed.is_file() and read_scoped(job, job_seed, _LIMIT) == read_scoped(job, worker_file, _LIMIT):
                    asset['file'] = rel.as_posix()
                else:
                    sub = Path(*rel.parts[1:]) if rel.parts[:1] == ('assets',) and len(rel.parts) > 1 else rel
                    dest = job / 'assets' / f'wave-p{page:02d}' / sub
                    actual, _ = _copy_reference(job, worker_file, dest)
                    asset['file'] = actual.relative_to(job).as_posix()
            elif _path(job, job / rel).is_file():
                asset['file'] = rel.as_posix()
            else:
                raise ValueError(f'Unresolved worker asset path: {asset["file"]}')
        merged_assets.append(asset)
    target_row['assets'] = merged_assets


def _copy_table_styles(candidate: bytes, source: bytes) -> bytes:
    """Restore shared ppt/tableStyles.xml from source package when unification modified it."""
    part = 'ppt/tableStyles.xml'
    with zipfile.ZipFile(io.BytesIO(source)) as sz:
        src_names = set(sz.namelist())
        src_has = part in src_names
        src_raw = sz.read(part) if src_has else None
        src_ct = sz.read('[Content_Types].xml') if src_has else None
    with zipfile.ZipFile(io.BytesIO(candidate)) as cz:
        files = {n: cz.read(n) for n in cz.namelist()}
    ct_tag = '{' + user_pages.CT + '}Override'
    if src_has:
        files[part] = src_raw
        ct_xml = user_pages.xml(files['[Content_Types].xml'])
        if not any(n.tag == ct_tag and n.get('PartName') == '/' + part for n in ct_xml):
            src_ct_xml = user_pages.xml(src_ct)
            src_ov = next((n for n in src_ct_xml if n.tag == ct_tag and n.get('PartName') == '/' + part), None)
            mime = (src_ov.get('ContentType') if src_ov is not None
                    else 'application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml')
            user_pages.E.SubElement(ct_xml, ct_tag, PartName='/' + part, ContentType=mime)
            files['[Content_Types].xml'] = user_pages.E.tostring(
                ct_xml, xml_declaration=True, encoding='UTF-8', standalone=True)
    elif part in files:
        del files[part]
        ct_xml = user_pages.xml(files['[Content_Types].xml'])
        for n in list(ct_xml):
            if n.tag == ct_tag and n.get('PartName') == '/' + part:
                ct_xml.remove(n)
        files['[Content_Types].xml'] = user_pages.E.tostring(
            ct_xml, xml_declaration=True, encoding='UTF-8', standalone=True)
        pres_rels = 'ppt/_rels/presentation.xml.rels'
        if pres_rels in files:
            pr_xml = user_pages.xml(files[pres_rels])
            for rel in list(pr_xml):
                if (rel.get('Type') or '').endswith('/tableStyles') or rel.get('Target') == 'tableStyles.xml':
                    pr_xml.remove(rel)
            files[pres_rels] = user_pages.E.tostring(
                pr_xml, xml_declaration=True, encoding='UTF-8', standalone=True)
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as oz:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            oz.writestr(zi, files[name])
    return out.getvalue()


def _restore_locked(candidate, overlays):
    expected_map = []
    for group in overlays:
        source = group['artifact']
        for p in group['pages']:
            expected = user_pages.fingerprint(source, p)
            expected_map.append((p, expected))
            if user_pages.fingerprint(candidate, p) == expected:
                continue
            # A chart can keep identical XML and rels while its workbook changes.
            # Put that dependency closure at fresh paths on both sides before
            # the host graft restores the user's exact layout/master bindings.
            prefix = f'lock{p:02d}-{expected[:12]}'
            isolated = graft_single_slide(source, source, p, source_page=p, namespace_prefix=prefix)
            candidate = graft_single_slide(candidate, source, p, source_page=p, namespace_prefix=prefix)
            candidate = user_pages.graft(candidate, [dict(artifact=isolated, pages=[p])])
            if user_pages.fingerprint(candidate, p) != expected:
                patched = _copy_table_styles(candidate, source)
                if user_pages.fingerprint(patched, p) == expected:
                    candidate = patched
            if user_pages.fingerprint(candidate, p) != expected:
                raise ValueError(f'Could not restore protected page P{p:02d}')
    for p, expected in expected_map:
        if user_pages.fingerprint(candidate, p) != expected:
            raise ValueError(f'Could not restore protected page P{p:02d}')
    return candidate


def _worker_output(job, folder, path):
    path = Path(path)
    if not path.is_absolute():
        # Accept callback-local names and previously persisted job-relative ones.
        path = job/path if path.is_relative_to(folder.relative_to(job)) else folder/path
    path.relative_to(folder)
    return _path(job, path)


def _current_input_revision(run, task):
    journal = getattr(run, 'journal', None) or getattr(getattr(run, 'conversation', None), 'journal', None)
    state = getattr(journal, 'state', None)
    if isinstance(state, dict) and 'input_revision' in state:
        return state['input_revision']
    if isinstance(task, dict) and 'input_revision' in task:
        return task['input_revision']
    return None


def _extract_revision_body(msg):
    body = msg.get('body', msg.get('text', ''))
    if 'body' not in msg and isinstance(body, str) and body.startswith(_HOST_PREFIX):
        _, sep, body = body.partition('\n\n')
        if not sep:
            return None
    return body


def _pending_revisions_all_page_scoped(run, count: int, completed: set[int]) -> bool:
    journal = getattr(run, 'journal', None) or getattr(getattr(run, 'conversation', None), 'journal', None)
    if journal is None or not hasattr(journal, 'pending_messages'):
        return False
    pending = [m for m in journal.pending_messages()
               if m.get('changes_input', m.get('kind') == 'revision' or 'body' in m)]
    if not pending:
        return False
    for msg in pending:
        body = _extract_revision_body(msg)
        if body is None:
            return False
        if route_user_revision(body, count, completed)['scope'] != 'pages':
            return False
    return True


def _reference_hashes(value):
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(ref for ref in value if isinstance(ref, str)))


def _short_scout_summary(value):
    if isinstance(value, str):
        return value[:2000]
    if isinstance(value, dict):
        try:
            serialized = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError, RecursionError):
            return None
        return value if len(serialized) <= 2000 else serialized[:2000]
    return None


class _Author:
    def __init__(self, run, cfg, task, job, waves, count, reporter, slide_runner, load_locks,
                 publish_page, on_checkpoint, fonts, *, outline_sha=None, with_scout=False, director_brief=None):
        self.run, self.cfg, self.task, self.job = run, cfg, task, Path(job).absolute()
        self.reporter, self.worker = reporter, slide_runner
        self.lock_loader, self.publisher, self.checkpoint = load_locks, publish_page, on_checkpoint
        self.conversation = getattr(run, 'conversation', None)
        self.count = count
        self.with_scout = with_scout
        blueprint = (director_brief or {}).get('page_blueprint')
        self.page_priorities = {}
        for row in blueprint if isinstance(blueprint, list) else []:
            if isinstance(row, dict) and type(row.get('page')) is int:
                intensity = row.get('craft_intensity')
                self.page_priorities[row['page']] = (
                    0 if intensity == 'showcase' or row.get('weight') == 'peak'
                    else 1 if intensity == 'crafted' else 2
                )
        self.outline_sha = outline_sha
        self.cancel_grace = float((cfg or {}).get('wave_cancel_grace_seconds', 15.0))
        self.cancel = threading.Event()
        self.pause_reason = None
        self.master_lock = threading.Lock()
        self.root = _path(self.job, 'waves')
        self.master_path = _path(self.job, self.root/'master.pptx')
        self.state_path = _path(self.job, self.root/'state.json')
        self.seed = _path(self.job, self.root/'seed-1p.pptx')
        self.dirs = {p: self.root/f'p{p:02d}' for p in range(1, count+1)}
        self.completed, self.locked = set(), set()
        self.state = _json(self.job, self.state_path, {})
        current_rev = _current_input_revision(run, task)
        expected = {str(p) for p in self.dirs}
        restore = (self.state.get('version') == 1 and set(self.state.get('pages', {})) == expected
                   and self.master_path.is_file())
        if restore and outline_sha is not None and self.state.get('outline_sha') not in (None, outline_sha):
            restore = False
        if restore and self.state.get('input_revision') != current_rev:
            prior_done = {int(k) for k, v in self.state.get('pages', {}).items()
                          if isinstance(v, dict) and v.get('status') == 'done'}
            if not _pending_revisions_all_page_scoped(run, count, prior_done):
                restore = False
        if restore:
            self.master = read_scoped(self.job, self.master_path, _LIMIT)
            validate_delivery(self.master, single_file=True)
            restore = len(native_pages(self.master)) == count
        if not restore:
            self.master = init_master_skeleton(Path(cfg['blank']).read_bytes(), count, theme_fonts=fonts)
            self.state = dict(version=1, waves=waves, pages={}, master='waves/master.pptx',
                              unify_done=False, input_revision=current_rev, outline_sha=outline_sha)
            _put(self.job, self.master_path, self.master)
            # Remove stale deck-level gate receipt right away; per-page scout/gate
            # artifacts are cleared in _refresh_locks() once user-locked pages are known.
            self._stale_spec_pages = set(self.dirs)
            try:
                gate_file = _path(self.job, self.root / 'director-gate.json')
                if gate_file.is_file() and not gate_file.is_symlink():
                    gate_file.unlink()
            except (OSError, ValueError):
                pass
        else:
            self._stale_spec_pages = set()
            if outline_sha is not None and self.state.get('outline_sha') is None:
                self.state['outline_sha'] = outline_sha
            self.locked.update(self.state.get('locked_pages_preserved', []))
        self.waves = self.state['waves']
        if (sorted(p for w in self.waves for p in w['pages']) != list(self.dirs)
                or any(not 1 <= len(w['pages']) <= MAX_STAGE_PAGES for w in self.waves)):
            raise ValueError('Invalid persisted wave plan')
        for w in self.waves:
            for p in w['pages']:
                row = self.state['pages'].setdefault(str(p), dict(status='pending', pptx=None, png=None,
                    sha256=None, thread_id=None, stage=w['stage'], updated_at=time.time(), error=None))
                if self.with_scout:
                    row.setdefault('spec_status', 'pending')
                if row['status'] == 'done' and row.get('pptx'):
                    try:
                        data = read_scoped(self.job, _path(self.job, row['pptx']), _LIMIT)
                    except FileNotFoundError:
                        data = None
                    if data is not None and _digest(data) == row['sha256']:
                        self.completed.add(p)
                        continue
                row['status'] = 'pending'
                self.state['unify_done'] = False
        if not restore or not self.seed.exists():
            _put(self.job, self.seed, make_single_slide_seed(self.master), 0o400)
        self.reused = set(self.completed)
        self.save()

    def save(self):
        self.state['locked_pages_preserved'] = sorted(self.locked)
        _save(self.job, self.state_path, self.state)

    def images(self):
        pages = self.completed | (self.locked & self.dirs.keys()) if self.with_scout else self.completed
        return {p: self.state['pages'][str(p)]['png'] for p in pages}

    def used_references(self, *, exclude_pages=()):
        pages = self.state['pages']
        eligible = self.completed
        if self.with_scout:
            eligible = eligible | {int(p) for p, row in pages.items()
                                   if row.get('spec_status') in _REFERENCE_SPEC_STATUSES}
        hashes = (ref for p in sorted(eligible.difference(exclude_pages))
                  for ref in _reference_hashes(pages[str(p)].get('selected_reference_hashes')))
        return list(dict.fromkeys(hashes))

    def locks(self):
        if self.lock_loader is not None:
            overlays, locks = self.lock_loader()
        else:
            send = getattr(self.reporter, 'send', None) or getattr(getattr(self.run, 'bridge', None), 'request', None)
            if send is None:
                return [], {}
            overlays, locks = user_pages.load(self.cfg, self.task, send, images=True)
        protected = {row['page']: row.get('png') for row in locks}
        for group in overlays:
            for p in group['pages']:
                protected.setdefault(p, None)
        self.locked.update(protected)
        return overlays, protected

    def lock_images(self, protected):
        for p, png in protected.items():
            if p not in self.completed and not (self.with_scout and p in self.dirs):
                continue
            row = self.state['pages'][str(p)]
            row['png'] = None
            if png is not None:
                path = _put(self.job, self.root/f'locked-p{p:02d}.png', png)
                row['png'] = str(path.relative_to(self.job))

    def poll(self, *, boundary=False):
        if self.cancel.is_set():
            if self.pause_reason is not None:
                raise TaskPaused(str(self.pause_reason)) from self.pause_reason
            raise TaskPaused('Slide authoring paused')
        lease = getattr(self.run, 'lease', None)
        if lease is not None:
            lease.check()
        poll = getattr(self.conversation, 'poll', None)
        if poll:
            if boundary and isinstance(self.conversation, Conversation):
                poll(force=True)
            else:
                poll()

    def prepare(self, page, wave, context, *, context_stem=None):
        folder = _path(self.job, self.dirs[page])
        folder.mkdir(parents=True, exist_ok=True)
        refresh = [self.job/name for name in ('request.json', 'outline.json', 'source-notes.md',
                                              'deck-style.json', 'design-brief.json', 'capabilities.json',
                                              'content-media.json')]
        stem = context_stem if context_stem is not None else f"wave-{wave['stage']:02d}"
        refresh.extend([self.seed, self.root/f'{stem}-context.json'])
        if context['contact_sheet']:
            refresh.append(self.job/context['contact_sheet'])
        for path in refresh:
            if _path(self.job, path).is_file():
                _put(self.job, folder/path.relative_to(self.job), read_scoped(self.job, path, _LIMIT), 0o400)
        if self.with_scout and self.state.get('gate_done'):
            try:
                receipt = read_scoped(self.job, _GATE_RECEIPT, _LIMIT)
            except (OSError, ValueError):
                pass  # The gate's state remains available if its optional copy is unsafe or missing.
            else:
                _put(self.job, folder/_GATE_RECEIPT, receipt, 0o400)
        # Preserve worker-local downloaded fonts/generated assets on retry or revision.
        for name in ('fonts', 'assets'):
            for path in _files(self.job, self.job/name):
                dest = _path(self.job, folder/path.relative_to(self.job))
                if not dest.exists():
                    _put(self.job, dest, read_scoped(self.job, path, _LIMIT), 0o600)
        _path(self.job, folder/'exports')  # Reject a substituted worker output directory.
        return folder

    def publish(self, page, png, path):
        if self.publisher is not None:
            self.publisher(page=page, master_bytes=self.master, png_bytes=png)
        elif self.reporter is not None and png is not None:
            self.reporter.pending[page] = (self.job, Path(path))
            self.reporter.urgent = True
            canvas = getattr(self.reporter, 'canvas', None)
            if canvas:
                sha = _digest(self.master)
                _put(Path(canvas.root), Path('raw-blobs')/sha, self.master)
                getattr(self.reporter, 'canvas_inputs', {}).pop(page, None)
                next_seq = getattr(self.reporter, 'canvas_seq', None)
                if type(next_seq) is int:
                    next_seq += 1
                    self.reporter.canvas_seq = next_seq
                    canvas.offer(page, sha, png, seq=next_seq)
                else:
                    canvas.offer(page, sha, png)
            self.reporter.flush()
        elif self.reporter is not None:
            getattr(self.reporter, 'pending', {}).pop(page, None)
            getattr(self.reporter, 'canvas_inputs', {}).pop(page, None)
            previews = getattr(self.reporter, 'previews', None)
            if isinstance(previews, dict) and page in previews:
                previews.pop(page, None)
                self.reporter.dirty = True
            canvas = getattr(self.reporter, 'canvas', None)
            if canvas is not None:
                lock = getattr(canvas, 'lock', None)
                if lock is not None:
                    with lock:
                        canvas.pending.pop(page, None)
                        canvas.ready.pop(page, None)
                else:
                    canvas.pending.pop(page, None)
                    canvas.ready.pop(page, None)
            if getattr(self.reporter, 'dirty', False):
                self.reporter.flush()

    def accept(self, page, result, revision_id):
        folder = self.dirs[page]
        path = _worker_output(self.job, folder, result['pptx'])
        if 'pptx_bytes' in result and result['pptx_bytes'] is not None:
            body = bytes(result['pptx_bytes'])
            expected_sha = result.get('pptx_sha256')
            if expected_sha and _digest(body) != expected_sha:
                raise ValueError('Verified slide bytes digest mismatch')
            path = _put(self.job, self.root/f'accepted-p{page:02d}.pptx', body, 0o400)
        else:
            body = read_scoped(self.job, path, _LIMIT)
        validate_delivery(body, single_file=True)
        if len(native_pages(body)) != 1:
            raise ValueError('Worker output must contain exactly one slide')
        if 'png_bytes' in result and result['png_bytes'] is not None:
            png = bytes(result['png_bytes'])
            png_path = _put(self.job, self.root/f'accepted-p{page:02d}.png', png, 0o400)
        else:
            png_path = _worker_output(self.job, folder, result['png']) if result.get('png') else None
            png = read_scoped(self.job, png_path, 32*1024*1024) if png_path else None
        references = result.get('selected_reference_hashes')
        summary = _short_scout_summary(result.get('scout_summary'))
        with self.master_lock:
            overlays, protected = self.locks()
            candidate = _restore_locked(self.master, overlays)
            self.lock_images(protected)
            if page not in protected:
                candidate = graft_single_slide(candidate, body, target_page=page)
            else:
                png = protected[page]
                png_path = None
                if png is not None:
                    png_path = _put(self.job, self.root/f'locked-p{page:02d}.png', png)
            self.master = candidate
            _put(self.job, self.master_path, candidate)
            row = self.state['pages'][str(page)]
            row.update(status='done', pptx=str(path.relative_to(self.job)),
                       png=str(png_path.relative_to(self.job)) if png_path else None,
                       sha256=_digest(body), thread_id=result.get('thread_id') or row.get('thread_id'),
                       updated_at=time.time(), error=None, publish_pending=True)
            if isinstance(references, list):
                row['selected_reference_hashes'] = _reference_hashes(references)
            elif not self.with_scout:
                row.pop('selected_reference_hashes', None)
            if summary is not None:
                row['scout_summary'] = summary
            elif not self.with_scout:
                row.pop('scout_summary', None)
            self.completed.add(page)
            self.state['unify_done'] = False
            if revision_id:
                self.mark_revision(revision_id, page)
            self.save()
            self.publish(page, png, row['png'])
            row['publish_pending'] = False
            self.save()
            if self.checkpoint:
                self.checkpoint()

    def replay_publications(self):
        pending = [p for p in sorted(self.completed) if self.state['pages'][str(p)].get('publish_pending')]
        if not pending:
            return
        overlays, protected = self.locks()
        self.master = _restore_locked(self.master, overlays)
        _put(self.job, self.master_path, self.master)
        self.lock_images(protected)
        for p in pending:
            row = self.state['pages'][str(p)]
            png = read_scoped(self.job, row['png'], 32*1024*1024) if row['png'] else None
            self.publish(p, png, row['png'])
            row['publish_pending'] = False
            self.save()
            if self.checkpoint:
                self.checkpoint()

    def mark_revision(self, ident, page):
        pages = self.state.setdefault('revision_pages', {}).setdefault(ident, [])
        if page not in pages:
            pages.append(page)

    def invoke(self, args, runner=None):
        if self.cancel.is_set():
            raise TaskPaused('Slide authoring paused')
        try:
            return (self.worker if runner is None else runner)(**args)
        except TaskPaused as exc:
            self.pause_reason = exc
            self.cancel.set()
            raise

    def _clear_stale_spec_files(self):
        pages = self._stale_spec_pages
        if not pages:
            return
        self._stale_spec_pages = set()
        for p in sorted(pages):
            if p in self.locked:
                continue
            sw = self.dirs[p] / 'waves'
            for stale in (
                sw / 'art-pack.json',
                sw / f'slide-p{p:02d}-spec.md',
                sw / 'scout-fallback-handoff.json',
                sw / 'page-enrichment.json',
                sw / 'director-gate.json',
            ):
                try:
                    checked = _path(self.job, stale)
                    if checked.is_file() and not checked.is_symlink():
                        checked.unlink()
                except (OSError, ValueError):
                    pass

    def _refresh_locks(self):
        overlays, protected = self.locks()
        self._clear_stale_spec_files()
        if overlays or (self.with_scout and protected):
            self.master = _restore_locked(self.master, overlays)
            _put(self.job, self.master_path, self.master)
            self.lock_images(protected)
            self.save()

    def _worker_args(self, page, wave, context, *, notes=None, context_stem=None):
        folder = self.prepare(page, wave, context, context_stem=context_stem)
        row = self.state['pages'][str(page)]
        args = dict(page=page, wave=wave, slide_dir=folder, seed_pptx=folder/'waves'/self.seed.name,
                    wave_context=context, cancel_event=self.cancel, prior_thread_id=row['thread_id'])
        if notes is not None:
            args['revision_notes'] = notes
        return args

    def execute(self, wave, pages, *, notes=None, revision_id=None):
        if not pages:
            return
        self._refresh_locks()
        if not self.with_scout:
            context = build_wave_context(self.job, self.master, self.images(), wave, self.root,
                                         used_references=self.used_references())
        if self.reporter:
            self.reporter.event('working', f"阶段 {wave['stage']}，制作第 {'、'.join(map(str, pages))} 页")
        if self.with_scout:
            jobs = []
            for page in pages:
                stem = f'pool-p{page:02d}'
                context = self._spec_context(page, wave, stem)
                jobs.append((page, self._worker_args(page, wave, context, notes=notes, context_stem=stem)))
        else:
            jobs = [(p, self._worker_args(p, wave, context, notes=notes)) for p in pages]
        self._run_jobs(jobs, len(jobs), revision_id=revision_id)

    def _schedule_key(self, pair):
        page = pair[1]
        return self.page_priorities.get(page, 2), page

    def execute_pool(self, wave_page_pairs, max_workers):
        if not wave_page_pairs:
            return
        self._refresh_locks()

        def jobs():
            # The coordinator takes each snapshot only when a slot is available.
            for wave, page in sorted(wave_page_pairs, key=self._schedule_key):
                self.poll()
                stem = f'pool-p{page:02d}'
                context = build_wave_context(self.job, self.master, self.images(), wave, self.root,
                                             used_references=self.used_references(), context_stem=stem,
                                             exclude_pages={page})
                if self.reporter:
                    self.reporter.event('working', f"阶段 {wave['stage']}，制作第 {page} 页")
                args = self._worker_args(page, wave, context, context_stem=stem)
                self.poll()
                yield page, args

        self._run_jobs(jobs(), max_workers)

    def _gate_notes(self):
        gate = self.state.get('gate_result') or {}
        revs = gate.get('revisions')
        if not isinstance(revs, list):
            return {}
        return {note['page']: note for note in revs
                if isinstance(note, dict) and type(note.get('page')) is int}

    def _spec_context(self, page, wave, stem):
        context = build_wave_context(self.job, self.master, self.images(), wave, self.root,
                                     used_references=self.used_references(exclude_pages={page}),
                                     context_stem=stem, exclude_pages={page})
        if self.state.get('gate_done'):
            gate_res = self.state.get('gate_result') or {}
            rules = gate_res.get('deck_consistency_rules')
            context['director_gate_rules'] = rules if isinstance(rules, list) else []
            note = self._gate_notes().get(page)
            if note is not None:
                instr = note.get('instructions')
                issues = note.get('issues')
                context['director_gate_note'] = (
                    instr if isinstance(instr, str) and instr
                    else '; '.join(str(x) for x in issues) if isinstance(issues, list) else ''
                )
            _save(self.job, self.root/f'{stem}-context.json', context)
        return context

    def _accept_scout(self, page, future, *, revising, original_spec):
        row = self.state['pages'][str(page)]
        try:
            result = future.result()
            mode = result['mode']
            if mode not in ('scout', 'fallback'):
                raise ValueError('Invalid scout mode')
            if revising and mode == 'fallback':
                raise ValueError('Scout revision returned fallback')
            meta = result.get('spec_meta')
            if isinstance(meta, dict):
                json.dumps(meta, ensure_ascii=False, allow_nan=False).encode()
        except TaskPaused:
            raise
        except Exception as error:
            row['spec_error'] = str(error)[:500]
            if original_spec is not None:
                spec_path, spec_bytes = original_spec
                try:
                    _put(self.job, spec_path, spec_bytes)
                except (OSError, ValueError) as restore_error:
                    row['spec_error'] = f'{error}. Could not restore original spec: {restore_error}'[:500]
            if not revising:
                row['scout_mode'] = 'fallback'
            row['spec_status'] = 'revised' if revising else 'fallback'
        else:
            row.pop('spec_error', None)
            row['scout_mode'] = mode
            row['spec_status'] = 'revised' if revising else ('scouted' if mode == 'scout' else 'fallback')
            if isinstance(meta, dict):
                row['spec_meta'] = meta
            if 'selected_reference_hashes' in result:
                row['selected_reference_hashes'] = _reference_hashes(result['selected_reference_hashes'])
            summary = _short_scout_summary(result.get('scout_summary'))
            if summary is not None:
                row['scout_summary'] = summary
        self.save()
        if self.checkpoint is not None:
            self.checkpoint()

    def _run_spec_pools(self, scout_runner, max_workers, *, scouts, builds=(), revising=False, scout_max_workers=None):
        limits = {'build': max_workers, 'scout': max(1, scout_max_workers) if scout_max_workers else max_workers}
        queues = {'build': deque(sorted(builds, key=self._schedule_key)),
                  'scout': deque(sorted(scouts, key=self._schedule_key))}
        active = {'build': {}, 'scout': {}}
        feedback = self._gate_notes() if revising else {}
        pools = {}
        try:
            if queues['build'] or (revising and queues['scout']):
                pools['build'] = ThreadPoolExecutor(max_workers=limits['build'])
            if queues['scout']:
                pools['scout'] = ThreadPoolExecutor(max_workers=limits['scout'])
            while any(queues.values()) or any(active.values()):
                self.poll()
                if any(queues[k] and len(active[k]) < limits[k] for k in pools):
                    self.locks()
                for kind, pool in pools.items():
                    while queues[kind] and len(active[kind]) < limits[kind]:
                        wave, page = queues[kind].popleft()
                        if page in self.locked:
                            continue
                        original_spec = None
                        if kind == 'scout':
                            stem = f'scout-p{page:02d}'
                            context = self._spec_context(page, wave, stem)
                            folder = self.prepare(page, wave, context, context_stem=stem)
                            if revising:
                                meta = self.state['pages'][str(page)].get('spec_meta') or {}
                                relative = meta.get('spec_file')
                                if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
                                    relative = f'waves/slide-p{page:02d}-spec.md'
                                try:
                                    spec_path = folder/relative
                                    original_spec = spec_path, read_scoped(self.job, spec_path, _LIMIT)
                                except (OSError, ValueError):
                                    pass
                            args = dict(page=page, wave=dict(wave, pages=list(wave['pages'])),
                                        slide_dir=folder, seed_pptx=folder/'waves'/self.seed.name,
                                        wave_context=context, cancel_event=self.cancel,
                                        gate_feedback=(feedback.get(page, {}).get('instructions') or '')
                                        if revising else None)
                            runner = scout_runner
                        else:
                            stem = f'pool-p{page:02d}'
                            context = self._spec_context(page, wave, stem)
                            if self.reporter:
                                self.reporter.event('working', f"阶段 {wave['stage']}，制作第 {page} 页")
                            args = self._worker_args(page, dict(wave, pages=list(wave['pages'])), context, context_stem=stem)
                            runner = self.worker
                        self.poll()
                        active[kind][pool.submit(self.invoke, args, runner)] = (wave, page, original_spec)
                pending = [future for group in active.values() for future in group]
                if not pending:
                    break
                done, _ = futures_wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                for kind, group in active.items():
                    for future in tuple(group):
                        if future not in done:
                            continue
                        self.poll()
                        wave, page, original_spec = group.pop(future)
                        if kind == 'scout':
                            if page not in self.locked:
                                self._accept_scout(page, future, revising=revising, original_spec=original_spec)
                                if revising:
                                    queues['build'].append((wave, page))
                                    queues['build'] = deque(sorted(queues['build'], key=self._schedule_key))
                        else:
                            try:
                                self.accept(page, future.result(), None)
                            except TaskPaused:
                                raise
                            except Exception as error:
                                self._record_worker_failure(page, error)
                                raise RuntimeError(f'Slide authoring failed: P{page:02d}: {str(error)[:200]}') from error
            self.poll()
        except BaseException:
            self.cancel.set()
            for group in active.values():
                for future in group:
                    future.cancel()
            raise
        finally:
            pending = [future for group in active.values() for future in group]
            if self.cancel.is_set() and pending and self.cancel_grace > 0:
                futures_wait(pending, timeout=self.cancel_grace)
            for pool in pools.values():
                pool.shutdown(wait=not self.cancel.is_set(), cancel_futures=True)

    def execute_with_scout(self, scout_runner, gate_runner, max_workers, *, scout_max_workers=None):
        self.poll()
        self._refresh_locks()
        pairs = [(wave, p) for wave in self.waves for p in wave['pages'] if p not in self.completed]
        rows = self.state['pages']
        scouts = [(w, p) for w, p in pairs if p not in self.locked and rows[str(p)]['spec_status'] == 'pending']
        self._run_spec_pools(scout_runner, max_workers, scouts=scouts, scout_max_workers=scout_max_workers)

        self._refresh_locks()
        pairs = [(w, p) for w, p in pairs if p not in self.locked]
        if gate_runner is not None and pairs and not self.state.get('gate_done'):
            pages = [p for _, p in pairs]
            self.poll()
            try:
                result = gate_runner(pages=pages, state=self.state, slide_dirs=self.dirs, cancel_event=self.cancel)
                if not isinstance(result, dict):
                    raise ValueError('Director gate returned non-dict result')
            except TaskPaused:
                raise
            except Exception as exc:
                result = dict(schema='rickppt-director-gate/v1', approved_pages=sorted(pages),
                              revisions=[], deck_consistency_rules=[], skipped=True, reason=str(exc)[:300])
                try:
                    _save(self.job, self.root / 'director-gate.json', result)
                except (OSError, ValueError):
                    pass
            raw_revs = result.get('revisions')
            held = {note['page'] for note in (raw_revs if isinstance(raw_revs, list) else ())
                    if isinstance(note, dict) and note.get('severity') == 'must_revise'
                    and type(note.get('page')) is int}
            for page in pages:
                row = rows[str(page)]
                if row['spec_status'] == 'fallback':
                    row.setdefault('scout_mode', 'fallback')
                row['spec_status'] = 'needs_revision' if page in held else 'approved'
            self.state.update(gate_done=True, gate_result=result)
            self.save()
            if self.checkpoint is not None:
                self.checkpoint()

        builds, revisions = [], []
        for wave, page in pairs:
            queue = revisions if rows[str(page)]['spec_status'] == 'needs_revision' else builds
            queue.append((wave, page))
        self._run_spec_pools(scout_runner, max_workers, scouts=revisions, builds=builds,
                             revising=True, scout_max_workers=scout_max_workers)

    def _record_worker_failure(self, page, error):
        row = self.state['pages'][str(page)]
        row.update(error=str(error)[:500], updated_at=time.time())
        if not row.get('publish_pending'):
            row['status'] = 'failed'
            self.completed.discard(page)
        self.save()

    def _run_jobs(self, jobs, max_workers, *, revision_id=None):
        jobs = iter(jobs)
        pool = ThreadPoolExecutor(max_workers=max_workers)
        futures, failures = {}, {}
        try:
            self.poll()
            for p, args in islice(jobs, max_workers):
                futures[pool.submit(self.invoke, args)] = p
            while futures:
                self.poll()
                try:
                    future = next(as_completed(futures, timeout=0.1))
                except FutureTimeout:
                    continue
                p = futures.pop(future)
                try:
                    result = future.result()
                    self.poll()
                    self.accept(p, result, revision_id)
                except TaskPaused:
                    raise
                except Exception as error:
                    failures[p] = error
                    self._record_worker_failure(p, error)
                if not failures:
                    following = next(jobs, None)
                    if following is not None:
                        next_page, args = following
                        futures[pool.submit(self.invoke, args)] = next_page
            self.poll()
            if failures:
                message = ', '.join(f'P{p:02d}: {str(e)[:200]}' for p, e in sorted(failures.items()))
                raise RuntimeError('Slide authoring failed: '+message) from next(iter(failures.values()))
        except BaseException:
            self.cancel.set()
            for future in futures:
                future.cancel()
            raise
        finally:
            if self.cancel.is_set() and futures and self.cancel_grace > 0:
                futures_wait(list(futures), timeout=self.cancel_grace)
            pool.shutdown(wait=not self.cancel.is_set(), cancel_futures=True)

    def _finalize_journal_revision(self, journal, ident: str, pages: list[int]) -> None:
        state = getattr(journal, 'state', None)
        inbox = state.get('inbox') if isinstance(state, dict) else None
        if not isinstance(inbox, dict) or ident not in inbox:
            return
        entry = inbox[ident]
        msg_state = entry.get('state')
        if msg_state == 'accepted' and hasattr(journal, 'begin_delivery') and hasattr(journal, 'acknowledge_message'):
            req_id = f'wave-rev-{re.sub(r"[^A-Za-z0-9._-]", "_", ident)[:40]}-{uuid.uuid4().hex[:8]}'
            thread_id = next(
                (self.state['pages'][str(p)].get('thread_id') for p in sorted(pages)
                 if self.state['pages'].get(str(p), {}).get('thread_id')),
                f'wave-author-{self.count}',
            )
            journal.begin_delivery(ident, req_id, str(thread_id))
            ack = journal.acknowledge_message(ident, request_id=req_id)
            if isinstance(ack, dict) and 'state' in ack:
                msg_state = ack['state']
            else:
                refreshed = getattr(journal, 'state', None)
                msg_state = refreshed.get('inbox', {}).get(ident, {}).get('state') if isinstance(refreshed, dict) else entry.get('state')
        if msg_state == 'acknowledged' and hasattr(journal, 'mark_applied'):
            journal.mark_applied([ident], self.job, artifacts=['waves/master.pptx'])
        if hasattr(self.conversation, 'flush'):
            try:
                self.conversation.flush(force=True)
            except TypeError:
                self.conversation.flush()

    def revisions(self):
        journal = getattr(self.conversation, 'journal', None)
        if journal is None:
            return
        self.poll(boundary=True)
        for msg in journal.pending_messages():
            if not msg.get('changes_input', msg.get('kind') == 'revision' or 'body' in msg):
                continue
            body = _extract_revision_body(msg)
            if body is None:
                raise RevisionPending('User revision requires deck-level reconciliation')
            ident = msg.get('id') or _digest(body.encode())
            routed = route_user_revision(body, self.count, self.completed)
            if routed['scope'] == 'deck':
                self.save()
                raise RevisionPending('User revision requires deck-level reconciliation')
            pending = set(routed['pages']) - set(self.state.get('revision_pages', {}).get(ident, []))
            if pending:
                overlays, protected = self.locks()
                if pending.intersection(protected):
                    self.master = _restore_locked(self.master, overlays)
                    _put(self.job, self.master_path, self.master)
                    for p in pending.intersection(protected):
                        self.mark_revision(ident, p)
                    self.save()
                for wave in self.waves:
                    batch = [p for p in wave['pages'] if p in pending and p not in protected]
                    self.execute(wave, batch, notes=body, revision_id=ident)
            if set(routed['pages']).issubset(set(self.state.get('revision_pages', {}).get(ident, []))):
                self._finalize_journal_revision(journal, ident, routed['pages'])
                current_rev = _current_input_revision(self.run, self.task)
                if current_rev is not None:
                    self.state['input_revision'] = current_rev
                    self.save()

    def finish(self, unify_runner):
        self.poll()
        merge_slide_study_artifacts(self.job, self.dirs)
        overlays, protected = self.locks()
        candidate = _restore_locked(self.master, overlays)
        if unify_runner is not None and not self.state['unify_done']:
            self.lock_images(protected)
            overview = _sheet(self.job, self.images(), self.root/'all-pages-pre-unify.jpg', show_missing=True)
            # An in-place callback must not damage the committed master on failure.
            work = _put(self.job, self.root/'pre-unify.pptx', candidate)
            result = unify_runner(master_path=work, overview_image=self.job/overview,
                                  locked_pages=set(protected), waves=self.waves)
            self.poll()
            if isinstance(result, (bytes, bytearray)):
                candidate = bytes(result)
            else:
                candidate = read_scoped(self.job, _path(self.job, result), _LIMIT)
            validate_delivery(candidate, single_file=True)
            if len(native_pages(candidate)) != self.count:
                raise ValueError('Unification changed the slide count')
            latest, _ = self.locks()
            candidate = _restore_locked(candidate, overlays)
            candidate = _restore_locked(candidate, latest)
            self.state['unify_done'] = True
        validate_delivery(candidate, single_file=True)
        _put(self.job, self.master_path, candidate)
        self.master = candidate
        self.save()
        path = 'exports/wave-final.pptx'
        _put(self.job, path, candidate)
        sha = _digest(candidate)
        _save(self.job, 'delivery.json', dict(path=path, sha256=sha, source='wave_author'))
        return dict(delivery_path=path, sha256=sha, waves=self.waves, completed_pages=sorted(self.completed),
                    locked_pages_preserved=sorted(self.locked), reused_pages=sorted(self.reused))


def run_wave_authoring(run, cfg, task, job, payload, *, outline, base_prompt, author_builder,
                       reporter, art_session=None, director_brief=None, slide_runner=None, unify_runner=None,
                       load_locks=None, publish_page=None, on_checkpoint=None, scout_runner=None, gate_runner=None) -> dict:
    if slide_runner is None:
        raise NotImplementedError('Provide slide_runner callback')
    raw_pool = (cfg or {}).get('wave_pool_concurrency', 0)
    if raw_pool is None:
        raw_pool = 0
    if type(raw_pool) is not int or raw_pool < 0:
        raise ValueError('Pool concurrency must be a non-negative integer')
    max_workers = min(raw_pool, 24)
    raw_scout = (cfg or {}).get('wave_scout_concurrency')
    if raw_scout is not None:
        if type(raw_scout) is not int or raw_scout < 1:
            raise ValueError('Scout concurrency must be a positive integer')
        scout_workers = min(raw_scout, 24)
    else:
        scout_workers = None
    slides = (outline or {}).get('slides')
    count = len(slides) if isinstance(slides, list) else task.get('pages') or (payload or {}).get('pages')
    raw_cap = (cfg or {}).get('wave_max_stage_pages', MAX_STAGE_PAGES)
    max_pages = raw_cap if type(raw_cap) is int and raw_cap >= 1 else MAX_STAGE_PAGES
    waves = plan_waves(count, director_brief, max_stage_pages=max_pages)
    fonts = (payload or {}).get('theme_fonts', cfg.get('theme_fonts'))
    if isinstance(fonts, dict):
        fonts = (fonts.get('latin'), fonts.get('east_asian'))
    elif isinstance(fonts, list):
        fonts = tuple(fonts)
    outline_sha = (_digest(json.dumps(outline, sort_keys=True, ensure_ascii=False).encode())
                   if outline is not None else None)
    author = _Author(run, cfg, task, job, waves, count, reporter, slide_runner, load_locks,
                     publish_page, on_checkpoint, fonts, outline_sha=outline_sha, with_scout=scout_runner is not None,
                     director_brief=director_brief)
    try:
        author.replay_publications()
        if scout_runner is not None:
            author.execute_with_scout(scout_runner, gate_runner, max(1, min(24, max_workers or max_pages)),
                                      scout_max_workers=scout_workers)
            author.revisions()
            return author.finish(unify_runner)
        sliding = max_workers > 0 and len(author.waves) >= 2
        staged = author.waves[:1] if sliding else author.waves
        for wave in staged:
            author.execute(wave, [p for p in wave['pages'] if p not in author.completed])
            author.revisions()
        if sliding:
            remaining = [(wave, p) for wave in author.waves[1:] for p in wave['pages']
                         if p not in author.completed]
            author.execute_pool(remaining, max_workers)
            author.revisions()
        return author.finish(unify_runner)
    except TaskPaused:
        author.cancel.set()
        raise
