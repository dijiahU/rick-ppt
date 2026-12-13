"""Workflow callbacks connecting wave_author to isolated single-slide Codex phases."""
from __future__ import annotations

import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor

from canvas_snapshot import native_pages
from conversation import TaskPaused
import design_director
import font_assets
from office_policy import validate_delivery
from progress import read_scoped
from resilience import HeartbeatLost, WorkerHTTPError
import wave_author

_JOB_FONT_LOCK = threading.Lock()
_HELPER_FILES = (
    'ANIMATION.md', 'FONTS.md', 'PREFETCH.md', 'PROGRESS.md', 'WEB-MEDIA.md',
    'imagegen-skill.md', 'font-catalog.json', 'font-proxy.py', 'media-embed.py',
    'outline.py', 'prefetch-proxy.py', 'public-progress.py', 'soffice-proxy.py',
    'web-media-proxy.py', 'deck-plan.json',
)
_REF_CATEGORIES = ('design-web', 'pinterest', 'browse')
_ENRICHMENT = 'waves/page-enrichment.json'


def _assert_active(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise TaskPaused('Slide authoring paused')


def _ensure_no_symlink_under(root: Path, target: Path, *, create_parents: bool = False) -> Path:
    """Verify every path component from root to target is regular/real (never a symlink)."""
    base = Path(root).absolute()
    if base.is_symlink():
        raise ValueError(f'Refusing symlink root: {base}')
    cand = Path(target)
    cand = cand.absolute() if cand.is_absolute() else (base / cand)
    rel = cand.relative_to(base)
    if '..' in rel.parts:
        raise ValueError(f'Path escapes root: {target}')
    cur = base
    parts = rel.parts
    for idx, part in enumerate(parts):
        cur = cur / part
        is_parent = idx < len(parts) - 1
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            if is_parent and create_parents:
                os.mkdir(cur, 0o700)
                continue
            return cand
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f'Refusing symlink component: {cur}')
        if is_parent and not stat.S_ISDIR(st.st_mode):
            raise ValueError(f'Expected directory component: {cur}')
    return cand


def _open_dir_nofollow(root: Path, rel_parts: tuple[str, ...], *, create: bool = False) -> int:
    """Walk directory components strictly via dir_fd + O_NOFOLLOW to eliminate TOCTOU races."""
    base = Path(root).absolute()
    if base.is_symlink():
        raise ValueError(f'Refusing symlink root: {base}')
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_DIRECTORY', 0)
    dfd = os.open(base, flags)
    try:
        if not stat.S_ISDIR(os.fstat(dfd).st_mode):
            raise ValueError(f'Expected directory root: {base}')
        for part in rel_parts:
            if part in ('', '.', '..') or '/' in part:
                raise ValueError(f'Invalid path component: {part!r}')
            try:
                nxt = os.open(part, flags, dir_fd=dfd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=dfd)
                except FileExistsError:
                    pass
                nxt = os.open(part, flags, dir_fd=dfd)
            except OSError as exc:
                raise ValueError(f'Refusing symlink or non-directory component: {part}') from exc
            os.close(dfd)
            dfd = nxt
            if not stat.S_ISDIR(os.fstat(dfd).st_mode):
                raise ValueError(f'Expected directory component: {part}')
        return dfd
    except Exception:
        os.close(dfd)
        raise


def _safe_copy_file(src: Path, dst: Path, *, src_root: Path | None = None,
                    dst_root: Path | None = None, executable: bool = False) -> None:
    s_root = Path(src_root).absolute() if src_root is not None else Path(src).absolute().parent
    d_root = Path(dst_root).absolute() if dst_root is not None else Path(dst).absolute().parent
    s_cand = Path(src).absolute() if Path(src).is_absolute() else (s_root / src)
    d_cand = Path(dst).absolute() if Path(dst).is_absolute() else (d_root / dst)
    s_rel = s_cand.relative_to(s_root)
    d_rel = d_cand.relative_to(d_root)
    if '..' in s_rel.parts or not s_rel.parts:
        raise ValueError(f'Source escapes root: {src}')
    if '..' in d_rel.parts or not d_rel.parts:
        raise ValueError(f'Destination escapes root: {dst}')
    try:
        s_dfd = _open_dir_nofollow(s_root, s_rel.parts[:-1], create=False)
    except FileNotFoundError:
        return
    try:
        try:
            rfd = os.open(s_rel.parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=s_dfd)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise ValueError(f'Refusing symlink source: {src}') from exc
        try:
            if not stat.S_ISREG(os.fstat(rfd).st_mode):
                return
            with os.fdopen(rfd, 'rb') as rstream:
                data = rstream.read()
            rfd = -1
        finally:
            if rfd >= 0:
                os.close(rfd)
    finally:
        os.close(s_dfd)
    d_dfd = _open_dir_nofollow(d_root, d_rel.parts[:-1], create=True)
    dst_name = d_rel.parts[-1]
    tmp_name = f'.tmp-{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex[:6]}-{dst_name}'
    try:
        try:
            dst_st = os.lstat(dst_name, dir_fd=d_dfd)
            if stat.S_ISLNK(dst_st.st_mode):
                raise ValueError(f'Refusing symlink destination: {dst}')
        except FileNotFoundError:
            pass
        mode = 0o700 if executable else 0o600
        wfd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=d_dfd)
        with os.fdopen(wfd, 'wb') as stream:
            stream.write(data)
        os.replace(tmp_name, dst_name, src_dir_fd=d_dfd, dst_dir_fd=d_dfd)
    finally:
        try:
            os.unlink(tmp_name, dir_fd=d_dfd)
        except FileNotFoundError:
            pass
        os.close(d_dfd)


def _blueprint_pages(brief):
    pages = (brief or {}).get('page_blueprint')
    return {row['page']: row for row in (pages if isinstance(pages, list) else [])
            if isinstance(row, dict) and type(row.get('page')) is int}


def _bootstrap_slide_workspace(cfg: dict, job: Path, slide_dir: Path, seed_pptx: Path, *, page: int | None = None) -> None:
    """Populate proxy scripts, queues, blank seed, and read-only refs inside slide_dir."""
    _ensure_no_symlink_under(job, slide_dir, create_parents=True)
    for sub in ('exports', 'font-requests', 'media-requests', 'render-requests', 'prefetch-requests', 'tmp'):
        sub_path = _ensure_no_symlink_under(slide_dir, slide_dir / sub, create_parents=True)
        sub_path.mkdir(mode=0o700, exist_ok=True)
    for name in _HELPER_FILES:
        src = job / name
        if src.is_file() and not src.is_symlink():
            dst = _ensure_no_symlink_under(slide_dir, slide_dir / name)
            if not dst.exists() or name == 'deck-plan.json':
                _safe_copy_file(src, dst, src_root=job, dst_root=slide_dir, executable=name.endswith('.py'))
    if seed_pptx.is_file() and not (slide_dir / 'blank.pptx').exists():
        _safe_copy_file(seed_pptx, slide_dir / 'blank.pptx', src_root=job, dst_root=slide_dir)
    # Copy Wave-0 user attachments & seed references (skip already copied files).
    ref_root = job / 'references'
    if ref_root.is_dir() and not ref_root.is_symlink():
        for child in sorted(ref_root.iterdir()):
            if child.is_symlink():
                continue
            if child.is_file():
                dst = _ensure_no_symlink_under(slide_dir, slide_dir / 'references' / child.name)
                if not dst.exists():
                    _safe_copy_file(child, dst, src_root=job, dst_root=slide_dir)
            elif child.is_dir() and child.name in _REF_CATEGORIES:
                for item in sorted(child.rglob('*')):
                    if item.is_symlink() or not item.is_file():
                        continue
                    rel = item.relative_to(ref_root)
                    if len(rel.parts) > 1 and rel.parts[1].startswith('wave-p'):
                        continue
                    dst = _ensure_no_symlink_under(slide_dir, slide_dir / 'references' / rel)
                    if not dst.exists():
                        _safe_copy_file(item, dst, src_root=job, dst_root=slide_dir)
    # Copy Wave-0 seed design-study & decision-plan snapshots (read-only context).
    seed_syn = job / 'design-study' / 'synthesis.json'
    if seed_syn.is_file() and not (slide_dir / 'waves' / 'seed-synthesis.json').exists():
        _safe_copy_file(seed_syn, slide_dir / 'waves' / 'seed-synthesis.json', src_root=job, dst_root=slide_dir)
    seed_plan = job / 'decision-plan.json'
    if seed_plan.is_file() and not (slide_dir / 'waves' / 'seed-decision-plan.json').exists():
        _safe_copy_file(seed_plan, slide_dir / 'waves' / 'seed-decision-plan.json', src_root=job, dst_root=slide_dir)
    brief = design_director.read_director_brief(job)
    if page is None:
        match = re.fullmatch(r'p([0-9]{1,2})', slide_dir.name)
        if match is not None:
            page = int(match[1])
    if brief is not None and page is not None:
        sliced = {key: brief[key] for key in ('visual_direction', 'expectations', 'wrong_looks', 'subject', 'audience',
                                            'feeling', 'narrative_arc') if key in brief}
        pages = _blueprint_pages(brief)
        fields = ('page', 'role', 'surface_mood', 'craft_intensity', 'accent_break', 'unique_subject')
        sliced['page_blueprint'] = [
            pages[number] if number == page else {key: pages[number][key] for key in fields if key in pages[number]}
            for number in (page-1, page, page+1) if number in pages
        ]
        wave_author._save(slide_dir, 'design-brief.json', sliced)
    # Ensure slide_dir/fonts.conf points to slide_dir/fonts, not parent job/fonts.
    if (slide_dir / 'fonts' / 'index.json').is_file():
        font_assets.configure(slide_dir)
    from tool_preparation import prepare_tool_manifest
    prepare_tool_manifest(cfg, slide_dir)


def _sync_worker_fonts_back(job: Path, slide_dir: Path) -> None:
    """Copy any newly acquired fonts from slide_dir/fonts back into job/fonts."""
    if not (slide_dir / 'fonts' / 'index.json').is_file():
        return
    with _JOB_FONT_LOCK:
        try:
            existing = {f['id'] for f in font_assets.manifest(job).get('fonts', [])}
            worker_fonts = font_assets.manifest(slide_dir).get('fonts', [])
            new_ids = [f['id'] for f in worker_fonts if f.get('id') and f['id'] not in existing]
            if new_ids:
                font_assets.copy_fonts(slide_dir, job, new_ids)
        except (OSError, ValueError, KeyError):
            pass


def _is_temp_export_name(name: str) -> bool:
    low = name.casefold()
    return name.startswith('.') or low.startswith('pptx-export-') or '.pptx-export-' in low or '.tmp-' in low


def _snapshot_exports(slide_dir: Path) -> dict[str, tuple[int, int, str]]:
    """Record existing slide PPTX files and delivery.json before a worker attempt."""
    snap: dict[str, tuple[int, int, str]] = {}

    def record_file(path: Path, key: str | None = None) -> None:
        if path.is_symlink() or not path.is_file():
            return
        try:
            raw = read_scoped(slide_dir, path, 80 * 1024 * 1024)
            st = path.stat()
            rel = key or path.relative_to(slide_dir).as_posix()
            snap[rel] = (st.st_mtime_ns, len(raw), hashlib.sha256(raw).hexdigest())
        except (OSError, ValueError):
            pass

    exports = slide_dir / 'exports'
    if exports.is_dir() and not exports.is_symlink():
        for p in exports.glob('*.pptx'):
            if not _is_temp_export_name(p.name):
                record_file(p)
    delivery = slide_dir / 'delivery.json'
    if delivery.is_file() and not delivery.is_symlink():
        try:
            d_raw = read_scoped(slide_dir, delivery, 256 * 1024)
            st = delivery.stat()
            snap['__delivery__'] = (st.st_mtime_ns, len(d_raw), hashlib.sha256(d_raw).hexdigest())
            declared = json.loads(d_raw.decode('utf-8')).get('path')
            if isinstance(declared, str) and declared.strip():
                p = _ensure_no_symlink_under(slide_dir, slide_dir / declared)
                record_file(p)
        except (OSError, ValueError):
            pass
    # Also snapshot any pre-existing top-level/nested .pptx files outside waves/ so an old file
    # referenced by a stale or rewritten delivery.json cannot masquerade as a new export.
    for p in slide_dir.rglob('*.pptx'):
        if p.is_symlink():
            continue
        try:
            rel = p.relative_to(slide_dir)
        except ValueError:
            continue
        if rel.parts[:1] == ('waves',) or _is_temp_export_name(p.name):
            continue
        if rel.as_posix() not in snap:
            record_file(p, rel.as_posix())
    return snap


def _find_single_slide_pptx(slide_dir: Path, page: int, *, expected_rel: str | None = None,
                            before_snapshot: dict[str, tuple[int, int, str]] | None = None,
                            validator_fn=None, salvage: bool = False) -> tuple[Path, bytes]:
    candidates: list[tuple[Path, str | None]] = []
    seen_paths: set[Path] = set()

    def add_candidate(path: Path, expected_sha: str | None = None) -> None:
        if path in seen_paths or path.is_symlink() or not path.is_file():
            return
        if _is_temp_export_name(path.name) or path.suffix.lower() != '.pptx':
            return
        seen_paths.add(path)
        candidates.append((path, expected_sha))

    if expected_rel:
        exp = _ensure_no_symlink_under(slide_dir, slide_dir / expected_rel)
        add_candidate(exp)
    delivery = slide_dir / 'delivery.json'
    if delivery.is_file() and not delivery.is_symlink():
        try:
            d_raw = read_scoped(slide_dir, delivery, 256 * 1024)
            d_sha = hashlib.sha256(d_raw).hexdigest()
            delivery_fresh = (before_snapshot is None
                              or before_snapshot.get('__delivery__', (0, 0, ''))[2] != d_sha)
            meta = json.loads(d_raw.decode('utf-8'))
            declared = meta.get('path') if isinstance(meta, dict) else None
            declared_sha = meta.get('sha256') if isinstance(meta, dict) and isinstance(meta.get('sha256'), str) else None
            if isinstance(declared, str) and declared.strip() and (delivery_fresh or not salvage):
                p = _ensure_no_symlink_under(slide_dir, slide_dir / declared)
                rel_parts = p.relative_to(slide_dir).parts
                in_exports = len(rel_parts) == 2 and rel_parts[0] == 'exports'
                if in_exports or (delivery_fresh and rel_parts[:1] != ('waves',) and p.name != 'blank.pptx'):
                    add_candidate(p, declared_sha if delivery_fresh else None)
        except (OSError, ValueError):
            pass
    preferred = slide_dir / 'exports' / f'slide-p{page:02d}.pptx'
    add_candidate(preferred)
    exports = slide_dir / 'exports'
    if exports.is_dir() and not exports.is_symlink():
        for p in sorted(exports.glob('*.pptx'), key=lambda item: item.stat().st_mtime_ns, reverse=True):
            add_candidate(p)
    for path, declared_sha in candidates:
        try:
            if path.is_symlink() or _is_temp_export_name(path.name):
                continue
            raw = read_scoped(slide_dir, path, 80 * 1024 * 1024)
            digest = hashlib.sha256(raw).hexdigest()
            if declared_sha and digest != declared_sha:
                continue
            rel = path.relative_to(slide_dir).as_posix()
            if before_snapshot is not None:
                prior = before_snapshot.get(rel)
                if prior is not None and prior[2] == digest:
                    continue
                if salvage:
                    # During timeout salvage, reject exact byte copies of ANY pre-existing file
                    # from before this attempt (even if copied verbatim onto expected_rel).
                    prior_hashes = {v[2] for k, v in before_snapshot.items() if k != '__delivery__'}
                    if digest in prior_hashes:
                        continue
            validate_delivery(raw, single_file=True)
            if len(native_pages(raw)) != 1:
                continue
            if validator_fn is not None:
                validator_fn(path, raw)
            return path, raw
        except (OSError, ValueError):
            continue
    raise ValueError(f'Slide worker P{page:02d} produced no fresh valid 1-slide PPTX in exports/')


def _check_worker_slide_guards(cfg: dict, slide_dir: Path, pptx_path: Path, job: Path,
                               *, raw: bytes | None = None) -> None:
    """Enforce copyright reference hash guard, level-2 validation, and no full-slide click overlays."""
    scripts = str(Path(cfg['plugin']) / 'skills/pptx/scripts')
    if scripts not in sys.path:
        sys.path.append(scripts)
    import candidate_save
    from pptx_core import validator

    if raw is None:
        raw = read_scoped(slide_dir, pptx_path, 120 * 1024 * 1024)
    with tempfile.TemporaryDirectory(prefix='v17-slide-check-') as td:
        tdp = Path(td)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            zf.extractall(tdp)
        val = validator.validate(tdp, level=2)
        if val.errors:
            raise ValueError(f'Slide OOXML validation failed: {val.errors[0]}')
        overlays = candidate_save.find_full_slide_click_overlays(tdp)
        if overlays:
            raise ValueError(f'Full-slide opaque click overlay blocked: {overlays[0]}')
        ref_digests = {}
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            checker = getattr(candidate_save, 'find_embedded_references', None)
            for root in (job, slide_dir):
                if callable(checker):
                    hits = checker(root, archive)
                    if hits:
                        first = hits[0]
                        raise ValueError(f"Copyrighted reference image embedded: {first.get('media')} matches {first.get('references')}")
                ref_digests.update(candidate_save.reference_digests(root))
            if ref_digests:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    digest = hashlib.sha256(archive.read(info.filename)).hexdigest()
                    if digest in ref_digests:
                        raise ValueError(f'Copyrighted reference image embedded: {info.filename} matches {ref_digests[digest]}')


def _render_single_slide_png(pptx_path: Path, slide_dir: Path, page: int,
                             *, raw: bytes | None = None, cancel_event=None) -> tuple[Path | None, bytes | None]:
    """Render slide 1 strictly from the verified PPTX bytes (never pick arbitrary workspace PNGs)."""
    _assert_active(cancel_event)
    out_png = _ensure_no_symlink_under(slide_dir, slide_dir / 'exports' / f'slide-p{page:02d}.png')
    src_bytes = raw if raw is not None else read_scoped(slide_dir, pptx_path, 120 * 1024 * 1024)
    pdftoppm = shutil.which('pdftoppm')
    if not pdftoppm:
        return None, None

    def _pdf_to_png(pdf_bytes: bytes) -> tuple[Path | None, bytes | None]:
        with tempfile.TemporaryDirectory(prefix='v18-png-') as td:
            tdp = Path(td)
            pdf_file = tdp / 's.pdf'
            pdf_file.write_bytes(pdf_bytes)
            prefix = tdp / 'page'
            subprocess.run([pdftoppm, '-png', '-r', '150', '-singlefile', str(pdf_file), str(prefix)],
                           check=True, capture_output=True, timeout=30)
            _assert_active(cancel_event)
            rendered = tdp / 'page.png'
            if rendered.is_file():
                png_bytes = rendered.read_bytes()
                _safe_copy_file(rendered, out_png, src_root=tdp, dst_root=slide_dir)
                return out_png, png_bytes
        return None, None

    try:
        import macos_powerpoint_render as mpr
        pdf, _ = mpr.render_pdf(src_bytes, stem=f'wave-p{page:02d}', expected_pages=1, timeout=45)
        _assert_active(cancel_event)
        if pdf is not None:
            result = _pdf_to_png(pdf)
            if result[1] is not None:
                return result
    except TaskPaused:
        raise
    except Exception:
        pass
    # Never run un-sandboxed host LibreOffice or scan arbitrary workspace PNGs (which could leak
    # Scout reference/contact sheets); leave preview empty until isolated freeze() renders it.
    return None, None


def _slim_pptx_bytes(cfg: dict, pptx_bytes: bytes, task_root: Path) -> bytes:
    """Run V16 export auto-slim (orphan cleanup, dedup, opaque PNG->JPEG) on assembled deck."""
    scripts = str(Path(cfg['plugin']) / 'skills/pptx/scripts')
    if scripts not in sys.path:
        sys.path.append(scripts)
    from pptx_core import package as pkg
    with tempfile.TemporaryDirectory(prefix='v17-slim-') as td:
        tdp = Path(td)
        unpacked = tdp / 'ws'
        with zipfile.ZipFile(io.BytesIO(pptx_bytes)) as zf:
            zf.extractall(unpacked)
        pkg.slim_workspace_media(unpacked, task_root=task_root)
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as zf:
            for item in sorted(unpacked.rglob('*')):
                if item.is_file():
                    rel = item.relative_to(unpacked).as_posix()
                    zi = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zf.writestr(zi, item.read_bytes())
        result = out.getvalue()
        validate_delivery(result, single_file=True)
        return result


def _slide_prompt(*, page: int, total: int, wave: dict, outline: dict, director_brief: dict | None,
                  wave_context: dict, skill: Path, revision_notes: str | None = None,
                  out_rel: str | None = None, art_pack: dict | None = None,
                  spec_md: str | None = None, fallback_handoff: dict | None = None,
                  enrichment: dict | None = None) -> str:
    export_target = out_rel or f'exports/slide-p{page:02d}.pptx'
    slides = (outline or {}).get('slides') or []
    slide_meta = slides[page - 1] if 1 <= page <= len(slides) else {'id': f'page-{page}', 'title': f'Slide {page}'}
    bp_row = next((r for r in ((director_brief or {}).get('page_blueprint') or [])
                   if isinstance(r, dict) and r.get('page') == page), None)
    direction = (director_brief or {}).get('visual_direction')
    anchors = ''
    if isinstance(direction, dict):
        for key, label in (('stance_one_liner', '全局态度'), ('sensory_anchor', '感受锚点')):
            value = direction.get(key)
            if isinstance(value, str) and value.strip():
                anchors += f"- {label} ({key}) {' '.join(value.split())}\n"
    prior_sheet = wave_context.get('contact_sheet')
    used_media = wave_context.get('used_media') or []
    used_summary = ', '.join(f"P{m['page']:02d}:{Path(m['file']).name}" for m in used_media[:24]) or 'none yet'
    gate_rules = wave_context.get('director_gate_rules') or []
    gate_note = wave_context.get('director_gate_note')
    gate_block = ''
    if gate_rules or gate_note:
        lines = []
        if gate_rules:
            lines.append('Whole-deck consistency rules locked by Director Spec Gate:')
            lines.extend(f'- {rule}' for rule in gate_rules[:12] if isinstance(rule, str) and rule.strip())
        if isinstance(gate_note, str) and gate_note.strip():
            lines.append(f'Director note specifically for Slide {page}: {gate_note.strip()}')
        if lines:
            gate_block = '\n## Director Pre-Build Gate Decisions\n' + '\n'.join(lines) + '\n'
    rev_block = (
        f'\n\n# URGENT USER REVISION REQUEST FOR PAGE {page}\n'
        f'Apply the user request below carefully while keeping visual craft and locked deck style:\n{revision_notes}\n'
    ) if revision_notes else ''
    if isinstance(art_pack, dict):
        selected_files = [r.get('file') for r in (art_pack.get('selected_references') or []) if isinstance(r, dict) and r.get('file')]
        selected_note = ', '.join(f'`{f}`' for f in selected_files[:5]) or 'see `waves/art-pack.json`'
        primary_ref = art_pack.get('primary_layout_ref')
        primary_line = (f'以主参考 **`{primary_ref}`** 的感受本质与重构机制为锚点，统一构图，禁抄外壳。'
                        '其他参考仅借指定维度。\n') if primary_ref else ''
        compact_meta = {
            'primary_layout_ref': primary_ref,
            'surface_plan': art_pack.get('surface_plan'),
            'selected_references': [
                {k: (r[k][:80] if k == 'sensation_essence' and isinstance(r[k], str)
                     else r[k][:140] if k == 'recombined_form' and isinstance(r[k], str)
                     else r[k])
                 for k in ('id', 'file', 'aspect', 'sensation_essence', 'recombined_form')
                 if r.get(k) is not None}
                for r in (art_pack.get('selected_references') or []) if isinstance(r, dict)
            ],
            'hero_assets': art_pack.get('hero_assets') or [],
            'mandatory_devices': art_pack.get('mandatory_devices') or [],
        }
        spec_text = (spec_md or art_pack.get('build_spec_md') or '').strip()
        if spec_text:
            spec_section = (
                f'### Approved Concrete Slide Build Spec (`waves/slide-p{page:02d}-spec.md`)\n'
                f'{spec_text[:7000]}\n\n'
                f'### Machine Reference & Asset Index (from `waves/art-pack.json`)\n'
                f'```json\n{json.dumps(compact_meta, ensure_ascii=False, indent=2)[:3500]}\n```\n'
            )
        else:
            spec_section = f'```json\n{json.dumps(art_pack, ensure_ascii=False, indent=2)[:5500]}\n```\n'
        loop_block = (
            '\n## V19 Locked Gemini Art Blueprint (PURE BUILDER MODE — Do NOT Browse for References!)\n'
            'Your Art Director (Gemini 4 Neon xhigh) has **ALREADY searched, cleaned out search-page screenshots/404/templates, '
            'inspected contact sheets (and any generated hero image pixels), and locked this slide\'s exact blueprint** at '
            f'**`waves/slide-p{page:02d}-spec.md`** & **`waves/art-pack.json`** (with pre-written `design-study/{{synthesis,migrate,curation}}.json` receipts!).\n'
            + primary_line
            + spec_section
            + f'1. **Inspect Selected References Directly**: Call `read_file` in parallel on {selected_note} (and any pre-downloaded `assets/...` in `hero_assets`) to internalize exact visual proportions, light, and framing. '
            '**Do NOT search for more reference inspiration or call `curate`/`synthesize` again! NEVER embed copyrighted `references/...` files!**\n'
            '2. **Execute EVERY Spec Element, Device & Tactile Surface**:\n'
            '   - **Two-Track Craft Execution (Zero Cliché Anchoring)**: Match the deck\'s craft track strictly from this slide\'s approved spec, topic world, and selected references (never import canned ornamental clichés from unrelated genres). For default non-formal decks (talks, teaching, culture, brand, storytelling, art), deliver **rich, unmistakable, visibly designed native OOXML craftsmanship**—put craft into **logic structure itself** (semantic diagrams & layered encoding) on knowledge/mechanism/breakdown slides, and into **photographic tension, dramatic crop, font pairing/scale, tonal contrast & breathing room** on story/emotion/real-photo slides (**never** paste fake creases, book spines, seams, stamps, or decorative corner brackets on top of real full-bleed photos!). For strictly formal academic papers, research reports, or executive/official briefings (or explicit user minimalism), keep visuals quiet and information-first—**yet still craft refined, subtle micro-design** (crisp proportion, alignment, layered ground, structural cues, bespoke encoding) rather than bare empty slides.\n'
            '   - **Use Specified Role Fonts (`font-catalog.json` / `font-proxy.py`)**: If the spec or `design-brief.json` names open-source role fonts (e.g. `LXGW WenKai`, `ZCOOL XiaoWei`, `Cormorant Garamond`, `Playfair Display`, `Space Grotesk`, `JetBrains Mono`), fetch/verify them via `font-proxy.py` and render with them—do NOT silently fall back to plain Noto Serif + Noto Sans everywhere (keep **<= 3 CJK font families** on a single slide; honor dramatic display-type scale contrast when planned!).\n'
            '   - **Avoid SaaS Bento Card Fallback & Accent-Bar Spam**: On photo-free expressive concept/comparison slides, do NOT regress from the curated editorial reference into generic symmetric bordered white cards + thick top color bar + rounded pill tags + bottom grey takeaway strip; keep open, borderless editorial hierarchy and avoid stamping left vertical accent bars onto every block. Unify black levels across side-by-side monochrome archival portraits via `photo_grade.py`; on dark grounds verify colored CJK text stays bright and legible, and clear underlines/brackets away from Latin descenders (`g/j/p/q/y`).\n'
        '   - Build **EVERY** functional element in `slide-pXX-spec.md` and `mandatory_devices` natively in editable OOXML (`native_batch` + raw DrawingML `op="xml"` / `lxml` `custGeom`). Treat macro proportions in the spec as structural guidance and refine exact pixel spacing from your own rendered PNG (do **NOT** blindly keep overlapping boxes or omit a specified diagram/matrix for a trivial shortcut!).\n'
            '   - Honour `surface_plan` (`surface_type`, `bg_hex`, `depth_and_shadow`) using the deck\'s locked dark/light hex and unified eyebrow motif. Avoid cold flat `#FFFFFF` frames or cliché L-corner brackets on warm paper, and avoid staggered bordered/shadowed horizontal bars pretending to be book spines.\n'
            f'   - For matte paper or solid tinted grounds that risk looking like flat digital plastic, you may generate a subtle micro-grain tile via `python {skill.parent}/scripts/photo_grade.py --paper-grain --base-hex <HEX> --intensity 0.03 --output assets/grain-p{page:02d}.png` and embed/tile it gently behind content.\n'
            '3. **Prepare Chosen Assets (`hero_assets`) & Tonal Discipline**:\n'
            '   - For entries with local `file` (`assets/...`), verify and embed directly.\n'
            '   - For entries with `import_url` (pre-verified `embeddable: true`), download via `web-media-proxy.py MEDIA_URL --source-page SOURCE_PAGE --purpose ...` into `assets/`.\n'
            '   - For entries with `generated_job_id`, collect status/result via `pptx_generate_checked_image(action="get", id=...)`. **CRITICAL**: if `state == "unreviewed"` or `unreviewed_blocked: true`, do **NOT** silently embed `image-qa/drafts/*.png`! Replace it with a verified real photo via `pptx_open_images`.\n'
            f'   - Whenever `grade_mode` != `"none"` on a mismatched stock photo, run `python {skill.parent}/scripts/photo_grade.py INPUT --mode monochrome|cool_desat|warm_film|match_palette --output assets/graded-p{page:02d}.jpg --preview tmp/grade-prev.jpg` and inspect the preview. **Do NOT apply `--mode warm_film` on top of an already warm-lit AI-generated image (`generated-qa-*.png`)!**\n'
            '   - *Escape valve ONLY*: if a chosen `import_url` fails to download, you may call `pptx_open_images` at most **once** (or `pptx_generate_checked_image(action="submit")` if no real photo works). **NEVER insert a bare black/grey missing-photo placeholder box!**\n'
        )
    else:
        handoff_note = ''
        if isinstance(fallback_handoff, dict):
            existing_refs = fallback_handoff.get('references') or []
            qa_jobs = fallback_handoff.get('image_qa_jobs') or []
            parts = []
            if existing_refs:
                parts.append(
                    f'- **Already-downloaded references on disk ({len(existing_refs)} files — REUSE these first instead of repeating identical queries!)**: '
                    + ', '.join(f'`{r}`' for r in existing_refs[:18])
                )
            if qa_jobs:
                parts.append(
                    '- **Already-submitted Image QA jobs from interrupted Scout (inspect with `pptx_generate_checked_image(action="get", id=...)` before spending extra quota!)**: '
                    + json.dumps(qa_jobs[:6], ensure_ascii=False)
                )
            if parts:
                handoff_note = '\n' + '\n'.join(parts) + '\n'
        loop_block = (
            '\n## Per-Slide Borrow-and-Craft Loop (Fallback Curation Mode — Gemini MUST Pick Refs!)\n'
            + handoff_note
            + '1. **Reuse Existing Refs + Focused Search (0–3 calls max) + MANDATORY `curate`**: Reuse valid local `references/` first; only fetch missing angles across '
            '`pinterest` (`https://www.pinterest.com/search/pins/?q=...`), `filmgrab`, `fontsinuse`, `itsnicethat`, `drawpaint`, `pudding.cool`, or `informationisbeautifulawards` '
            '(**NEVER include search-page screenshots with nav bars or old `references/library/*template*` placeholders!**). '
            'Then call **`pptx_study_reference(curate=...)`** ONCE so Gemini inspects the 9-grid contact sheet, locks **1 primary layout backbone**, picks the top 3–5 non-conflicting refs, and writes **1–2 concrete physical visual devices** that you MUST actually build in OOXML (never empty "whitespace/restraint" alone; NEVER embed copyrighted references!).\n'
            '2. **Visual Assets, Grading & Authenticity Discipline**:\n'
            '   - **Two-Track Craft Execution**: For default non-formal decks, deliver **rich, unmistakable, visibly designed native OOXML craftsmanship and cohesive micro-details** born freshly from THIS topic and your curated references (never recycled generic templates or plain empty text splits). Only strictly formal academic papers, research reports, or executive/official briefings take a restrained register—and even then, restraint demands quiet, refined micro-design rather than bare, lazy slides.\n'
            '   - Execute the blueprint\'s `surface_mood` using the deck\'s locked canonical dark/light hex and unified eyebrow motif. Avoid flat digital plastic (`photo_grade.py --paper-grain` available for subtle matte paper texture).\n'
            '   - Check real photos (`pptx_open_images` / `web-media-proxy.py`) AND `assets/` (including any ready `generated-qa-*.png` above) FIRST. Do NOT apply `--mode warm_film` on already warm-lit AI renders.\n'
            f'   - Grade mismatched stock photos offline via `python {skill.parent}/scripts/photo_grade.py INPUT --mode monochrome|cool_desat|warm_film|match_palette --output assets/graded-p{page:02d}.jpg --preview tmp/grade-prev.jpg`.\n'
            '   - If no clean real photo exists, call **`pptx_generate_checked_image(action="submit")`** asynchronously (avoid blank wordless book-spine spam or uniform orange-green dyeing). **NEVER insert a bare black/grey missing-photo placeholder box!**\n'
        )
    return (
        f'# Single-Slide Specialist Assignment — Slide {page} of {total}\n'
        f'Stage {wave["stage"]}: **{wave["name"]}** (stage pages: {wave["pages"]})\n'
        f'Stage goal: {wave.get("goal") or "Deliver high-craft cohesive pages matching the deck direction."}\n'
        + (f'Stage cohesion note: {wave["cohesion_note"]}\n' if wave.get('cohesion_note') else '')
        + f'\nYou are crafting **EXACTLY ONE standalone 16:9 slide** (Slide {page}/{total}) inside this isolated workspace, '
        f'to the SAME museum/cinema-grade craft standard as a dedicated 1-page showcase!\n'
        f'Read `{skill}` and `references/art-direction.md` for full craft rules.\n\n'
        f'## Target Slide Spec (from outline.json)\n{json.dumps(slide_meta, ensure_ascii=False, indent=2)}\n'
        + (f'\n## Art Director Blueprint Row for Slide {page}\n{json.dumps(bp_row, ensure_ascii=False, indent=2)}\n' if bp_row else '')
        + gate_block
        + (f'\nRead `{_ENRICHMENT}` first for verified facts, exact source wording, PDF page locators and authentic case images. '
           'Use verified corrections there when the draft spec or outline differs.\n'
           if enrichment and not enrichment.get('skipped') else '')
        + f'\n## Shared Deck World & Prior-Slide Continuity\n'
        + anchors
        + f'- Start strictly from `./blank.pptx` (1-slide seed inheriting the locked deck slide size, master, and theme fonts). '
        f'**Do NOT add a 2nd slide and do NOT change slide width/height or master theme!**\n'
        f'- Read `deck-style.json`, the local `design-brief.json` and `fonts/index.json`. '
        'When `source-notes.md` exceeds 10 KB, extract only the entries for this page and its sources.\n'
        '- **Hard canvas-bounds & craft check**: NEVER place any text box or decorative giant numeral outside the 16:9 slide bounds (`left < 0`, `left + width > 13.33"`, `top < 0`, or `top + height > 7.5"`) — only full-bleed photos and background fills may touch canvas edges. If `waves/art-pack.json` includes `spot_art` transparent PNG cutouts (`assets/generated-qa-*.png`), embed them cleanly on the slide at natural aspect ratio without adding boxes or frames around them.\n'
        '- Read `tool-quickstart.md`; never cat the full `tool-manifest.json`. Use `jq` for individual keys when needed. '
        'Batch related shell reads, script writes, renders and checks into as few calls as practical. Aim for 20–30 turns.\n'
        f'Reuse the deck\'s curated font pairing & canonical palette tokens (`deck-style.json`) so Slide {page} belongs seamlessly to the same publication.\n'
        + (f'- **Inspect finished peer slides FIRST**: call `read_file` on `{prior_sheet}` to match real rendered pixel lighting, '
           f'type weight/scale, margin rhythm, and avoid repeating a neighbor\'s layout skeleton!\n'
           if prior_sheet else '- You are establishing the rendered visual standard—deliver crisp editorial craft, clean hierarchy, and zero AI-template shortcuts!\n')
        + f'- **Already-used photos in other finished slides (NEVER duplicate unless intentional closing filmstrip callback)**: {used_summary}\n'
        + loop_block
        + '4. **Copy & Content Boundaries (Follow Approved Spec Copy Faithfully)**:\n'
        '   - Keep stage copy faithful to the approved blueprint & source transcript (zero invented claims; route statistical scope caveats, archive notes, and **ALL CC attribution usernames / URLs / raw filenames** strictly into **speaker notes (`notesSlide`)**, NEVER printed on screen!). On non-bilingual `zh-CN` slides, do **NOT** sprinkle stray decorative English tags/labels that add no meaning.\n'
        '   - Check consistent punctuation across parallel items (e.g. matching book-title marks `《》`, unified eyebrow marker, and **NO spaces around middle dot `·` in translated Chinese names** like `亚当·格兰特` — use `｜` or `—` between separate metadata fields!).\n'
        '   - No bare single-sentence solid/split slides (`bare_slide`); no full-slide opaque click overlays (`>= 65%` area).\n'
        f'5. **Build Rich Native Editable OOXML, Critique, Mandatory Fix Verification, & Export**:\n'
        f'   - Build with clean Python/OOXML (`native_batch` + raw DrawingML `op="xml"` / `lxml` `custGeom`) + clean native `click_reveal` where pacing benefits. Keep page number cleanly marked as `{page:02d}` if deck uses page numbers (skip on P01 cover if cleaner).\n'
        f'   - Render slide 1 via `pptx.py render`, inspect the PNG closely, then call **`pptx_design_critique` (`pages=[{page}]`, `wait=true`)** (always pass the deck slide number `pages=[{page}]` so the critic loads `waves/slide-p{page:02d}-spec.md` Done checklist; **budget: up to 2 calls** — Round 1 catches hard defects & AI-taste issues, Round 2 verifies fixes only).\n'
        f'   - **HARD VERIFICATION RULE**: If Critique #1 returns **ANY actionable `FIX_NOW` item** (missing functional device, skipped checklist item, tight/overlapping text, fake overlay clutter on a real photo, or weak substitute shape), you **MUST** implement the exact requested fix (never swap a requested dot matrix/diagram for a tiny placeholder wave!), re-render, and call **`pptx_design_critique` (`pages=[{page}]`, `wait=true`) a 2nd time** to verify every `FIX_NOW` item actually landed before exporting! If Critique #1 returns `FIX_NOW: None`, export directly without burning Round 2. If a critique call ever fails/returns `success: false`, retry once.\n'
        f'   - Export your **1-slide** final `.pptx` to **`{export_target}`** using `pptx.py export`.\n'
        '   - Save `decision-plan.json` with your applied external references (matching `design-study/synthesis.json`), `page_recipes`, AND resolved page `assets` '
        '(`{"pages": [{"id": "<slide_id>", "assets": [{"route": "...", "kind": "...", "status": "ready", "file": "assets/...", "origin": "..."}]}], "references": [...], "page_recipes": [...]}` — check `waves/seed-decision-plan.json` so every `planned` asset for this slide is resolved to `status: "ready"` or updated accurately).\n'
        + rev_block
    )


def _unify_prompt(*, master_rel: str, overview_rel: str, locked_pages: set[int], waves: list[dict],
                  page_count: int, skill: Path, out_rel: str = 'exports/wave-unified.pptx',
                  digest_rel: str | None = None) -> str:
    locked_text = ', '.join(f'P{p:02d}' for p in sorted(locked_pages)) if locked_pages else 'none'
    digest_line = (
        f'   - Read **`{digest_rel}`** for surfaces, layout references, devices and hero assets across pages.\n'
    ) if digest_rel else ''
    return (
        f'# Pre-Review Whole-Deck Unification Pass ({page_count} slides — Main Art Director)\n'
        f'All slides have finished across {len(waves)} narrative acts and been grafted into **`{master_rel}`**.\n'
        f'1. Call `read_file` on **`{overview_rel}`** FIRST to inspect ALL {page_count} slides side-by-side.\n'
        '   - Read the full `design-brief.json` when present for deck-wide direction and page roles.\n'
        + digest_line
        + '2. Run **ONE focused cohesion critique pass**: submit the full overview (and key act-transition pairs) to **`pptx_design_critique` with `wait=true`** (connected to the **continuous main Art Director session**) focusing specifically on the **6 whole-deck dimensions single-slide workers cannot see alone** (apply targeted fixes and export once — do not loop endlessly on minor cosmetic tweaks):\n'
        '   - **(a) 起承转合与叙事衔接 (Narrative Arc & Flow)**: verify opening hook → rising escalation → emotional turn → breathing pause → climax → resolution genuinely read in sequence; tighten cross-page kickers/transition subtitles and remove repeated claims across neighbors;\n'
        '   - **(b) 明暗情绪曲线 (Polarity & Surface Curve)**: verify smooth light↔dark transitions (e.g. entering/leaving a heavy documentary turn) and **break any 3+ consecutive flat cold-white/grey slides** by elevating one slide\'s surface (tinted band, deeper ground, subtle studio lighting, or fuller photo bleed);\n'
        '   - **(c) 邻页版式去连撞 (Anti-Adjacent-Clone)**: if two adjacent slides share the same composition skeleton (e.g. two left-text/right-image splits in a row), mirror, rebalance scale, or adjust framing on one;\n'
        '   - **(d) 首尾视觉母题呼应 (Opening↔Closing Callback)**: verify the cover\'s signature visual motif, accent color, or graphic mark echoes deliberately in the closing slide;\n'
        f'   - **(e) 全套色温与素材统一 (Tonal Harmony & Zero Dupes)**: grade any single jarring photo with `python {skill.parent}/scripts/photo_grade.py` without discarding strong documentary photos; eliminate accidental duplicate hero photos or bare black/grey placeholder boxes;\n'
        '   - **(f) 排版标尺与干净舞台文案 (Baseline & Stage Copy)**: align page numbers, eyebrow baselines, and outer margins; move any cold AI audit disclaimers into speaker notes (`notesSlide`).\n'
        f'3. **USER-LOCKED PAGES (DO NOT MODIFY under any circumstances)**: {locked_text}.\n'
        f'4. Unpack `{master_rel}`, apply only surgical cross-page fixes needed (preserve every slide\'s rich native vector craft, animations, and speaker notes!), '
        f'verify every asset in `decision-plan.json` is `status: "ready"` (matching embedded bytes) alongside references/receipts & `design_references.py`, '
        f'and export the unified `{page_count}`-slide deck to **`{out_rel}`** via `pptx.py export` (auto-slim enabled).\n'
        f'   - Make sure the final slide count stays **exactly {page_count}**.\n'
        f'   - If every page is already cohesive and nothing requires changing, still verify `decision-plan.json` and export/copy to `{out_rel}`.\n'
    )


def _restore_shared_image_quota(job_dir, quota) -> None:
    """Seed deck-wide SharedImageQuota from persisted per-page image-qa receipts on resume."""
    if job_dir is None or quota is None:
        return
    try:
        from image_qa_broker import ID as _QA_ID
        root = Path(job_dir).resolve(strict=True)
    except (OSError, ValueError, ImportError):
        return
    used = photo_used = 0
    qa_dirs = []
    if (root / 'image-qa').is_dir() and not (root / 'image-qa').is_symlink():
        qa_dirs.append(root / 'image-qa')
    pages_dir = root / 'pages'
    if pages_dir.is_dir() and not pages_dir.is_symlink():
        for entry in sorted(pages_dir.iterdir()):
            if entry.is_symlink() or not entry.is_dir():
                continue
            cand = entry / 'image-qa'
            if cand.is_dir() and not cand.is_symlink():
                qa_dirs.append(cand)
    for qa_dir in qa_dirs:
        for receipt_path in sorted(qa_dir.iterdir()):
            if receipt_path.is_symlink() or receipt_path.suffix != '.json' or not re.fullmatch(_QA_ID, receipt_path.stem):
                continue
            try:
                rel = receipt_path.relative_to(root)
                row = json.loads(read_scoped(root, rel, 128 * 1024))
            except (OSError, ValueError):
                continue
            if not isinstance(row, dict) or row.get('quota_released'):
                continue
            used += 1
            if row.get('style_mode', 'photorealistic') == 'photorealistic':
                photo_used += 1
    if used or photo_used:
        quota.restore_usage(used, photo_used)


def _make_worker_exec(run, phase_name: str, slide_dir: Path):
    """Clone Execution with isolated AdminTrace + Trajectory so parallel workers never collide."""
    import copy
    import uuid
    if not hasattr(run, 'trace') or not hasattr(run, 'task'):
        return run, False
    from admin_trace import AdminTrace
    from image_qa_broker import SharedImageQuota, _bounded as _qa_bounded, DEFAULT_MAX_IMAGES as _QA_DEF, MAX_IMAGES_CAP as _QA_CAP
    from trajectory import Trajectory, record
    from workflow import _QuietReporter
    lock = getattr(run, '_state_lock', _JOB_FONT_LOCK)
    with lock:
        if getattr(run, '_image_qa_quota', None) is None:
            quota = SharedImageQuota(
                _qa_bounded(run.cfg, 'image_qa_max_images', _QA_DEF, upper=_QA_CAP),
                photo_limit=_qa_bounded(run.cfg, 'image_qa_max_photo_images', 2, upper=_QA_CAP),
            )
            _restore_shared_image_quota(getattr(run, 'job', None), quota)
            run._image_qa_quota = quota
    child = copy.copy(run)
    child.cfg = {**run.cfg}
    child.stages = []
    child.logs = []
    child.threads = []
    child.images = {}
    child.journal = None
    child.conversation = None
    child.reporter = _QuietReporter()
    trace_dir = slide_dir / 'tmp' / f'trace-{phase_name}-{uuid.uuid4().hex[:8]}'
    trace_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    child.trace = AdminTrace(run.cfg, run.task, lambda *a, **k: {'ok': True}, trace_dir)
    child.trajectory = None
    parent_traj = getattr(run, 'trajectory', None)
    if parent_traj is not None:
        lock = getattr(run, '_state_lock', _JOB_FONT_LOCK)
        with lock:
            child.trajectory = Trajectory(run.cfg, run.task, parent_traj.root.parent.parent, trace=child.trace)
            record(child.trajectory, 'emit', 'wave.parent', {'run_id': parent_traj.run_id, 'phase': phase_name})
            record(parent_traj, 'emit', 'wave.child', {'run_id': child.trajectory.run_id, 'phase': phase_name})
    return child, True


def _merge_worker_exec(run, child, *, succeeded: bool, cancel_event=None) -> None:
    """Fold isolated worker stage metadata, trace events, and trajectory seal back into parent."""
    from trajectory import record
    if cancel_event is not None and cancel_event.is_set():
        try:
            child.trace.close()
        except OSError:
            pass
        if child.trajectory is not None:
            record(child.trajectory, 'finish', 'interrupted')
        return
    lock = getattr(run, '_state_lock', _JOB_FONT_LOCK)
    with lock:
        if cancel_event is not None and cancel_event.is_set():
            try:
                child.trace.close()
            except OSError:
                pass
            if child.trajectory is not None:
                record(child.trajectory, 'finish', 'interrupted')
            return
        run.stages.extend(child.stages)
        run.logs.extend(child.logs)
        run.threads.extend(child.threads)
        try:
            for line in child.trace.path.read_text(encoding='utf-8').splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                run.trace.stage = event['stage']
                run.trace.emit(
                    event['kind'], event['label'], state=event['state'],
                    **{k: event[k] for k in ('command', 'output', 'detail') if k in event},
                    item_id=event.get('itemId'), exit_code=event.get('exitCode'),
                )
        except (OSError, ValueError, KeyError):
            pass
        try:
            child.trace.close()
        except OSError:
            pass
        if child.trajectory is not None:
            record(child.trajectory, 'finish', 'complete' if succeeded else 'interrupted')
        run.trace.flush(force=True)


def _read_optional_json(root: Path, rel: str, limit: int = 2 * 1024 * 1024) -> dict | None:
    try:
        data = json.loads(read_scoped(root, rel, limit))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _read_optional_text(root: Path, rel: str, limit: int = 256 * 1024) -> str | None:
    try:
        return read_scoped(root, rel, limit).decode('utf-8', errors='replace')
    except (OSError, ValueError):
        return None


def _list_local_references(slide_dir: Path) -> list[str]:
    found: list[str] = []
    for cat in _REF_CATEGORIES:
        cat_dir = slide_dir / 'references' / cat
        if cat_dir.is_symlink() or not cat_dir.is_dir():
            continue
        for item in sorted(cat_dir.iterdir()):
            if item.is_symlink() or not item.is_file():
                continue
            if item.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp'):
                found.append(f'references/{cat}/{item.name}')
    return found


def _write_fallback_handoff(slide_dir: Path, scout_qa, reason: str) -> dict:
    qa_jobs = []
    if scout_qa is not None:
        try:
            if hasattr(scout_qa, 'cancel_pending'):
                qa_jobs = scout_qa.cancel_pending()
            elif hasattr(scout_qa, 'snapshot_summary'):
                qa_jobs = scout_qa.snapshot_summary()
        except Exception:
            qa_jobs = []
    payload = {
        'reason': str(reason)[:300],
        'references': _list_local_references(slide_dir)[:40],
        'image_qa_jobs': qa_jobs,
    }
    try:
        wave_author._put(slide_dir, slide_dir / 'waves' / 'scout-fallback-handoff.json',
                         (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    except (OSError, ValueError):
        pass
    return payload


def _resolve_gate_preview_paths(job: Path, slide_dir: Path, art_pack: dict | None) -> tuple[str | None, str | None]:
    if not isinstance(art_pack, dict):
        return None, None
    primary_rel = None
    refs = [r for r in (art_pack.get('selected_references') or []) if isinstance(r, dict) and isinstance(r.get('file'), str)]
    want_id = art_pack.get('primary_layout_ref')
    chosen_ref = next((r for r in refs if want_id and r.get('id') == want_id), refs[0] if refs else None)
    if chosen_ref:
        try:
            p = _ensure_no_symlink_under(slide_dir, slide_dir / chosen_ref['file'])
            if p.is_file():
                primary_rel = p.relative_to(job).as_posix()
        except ValueError:
            pass
    hero_rel = None
    for hero in (art_pack.get('hero_assets') or []):
        if not isinstance(hero, dict):
            continue
        candidates = []
        if isinstance(hero.get('file'), str) and hero['file'].strip():
            candidates.append(hero['file'].strip())
        jid = hero.get('generated_job_id')
        if isinstance(jid, str) and jid.strip():
            rec = _read_optional_json(slide_dir, f'image-qa/{jid.strip()}.json')
            if isinstance(rec, dict):
                if rec.get('style_mode') == 'spot_art' and len(rec.get('cutout_files') or []) > 1:
                    stem = 'job-' + hashlib.sha256(jid.strip().encode()).hexdigest()
                    inspect_dir = slide_dir / 'tmp' / 'scout-inspect'
                    if inspect_dir.is_dir() and not inspect_dir.is_symlink():
                        for preview in sorted(inspect_dir.glob(f'{stem}-*.jpg')):
                            if preview.is_file() and not preview.is_symlink():
                                candidates.insert(0, preview.relative_to(slide_dir).as_posix())
                                break
                for key in ('selected_file', 'best_candidate'):
                    val = rec.get(key)
                    if isinstance(val, str) and val.strip():
                        candidates.append(val.strip())
        for rel in candidates:
            try:
                p = _ensure_no_symlink_under(slide_dir, slide_dir / rel)
                if p.is_file():
                    hero_rel = p.relative_to(job).as_posix()
                    break
            except ValueError:
                continue
        if hero_rel:
            break
    return primary_rel, hero_rel


def _summarize_art_pack(art_pack: dict | None) -> dict | None:
    if not isinstance(art_pack, dict):
        return None
    raw_sp = art_pack.get('surface_plan')
    sp = raw_sp if isinstance(raw_sp, dict) else {}
    devs = [d.get('device', '') for d in (art_pack.get('mandatory_devices') or []) if isinstance(d, dict)][:4]
    refs = [r.get('file', '') for r in (art_pack.get('selected_references') or []) if isinstance(r, dict)][:5]
    return {
        'rounds_used': art_pack.get('rounds_used'),
        'primary_layout_ref': art_pack.get('primary_layout_ref'),
        'spec_file': art_pack.get('spec_file'),
        'surface_type': sp.get('surface_type'),
        'bg_hex': sp.get('bg_hex'),
        'devices': devs,
        'refs': refs,
    }


def _config_int(cfg, key, default, *, minimum=1):
    value = cfg.get(key, default)
    try:
        return max(minimum, int(value)) if type(value) is not bool else default
    except (TypeError, ValueError, OverflowError):
        return default


def _intensity_option(cfg, key, blueprint):
    options = cfg.get(key)
    intensity = blueprint.get('craft_intensity')
    if isinstance(options, dict) and isinstance(intensity, str):
        value = options.get(intensity)
        return value if isinstance(value, str) and value else None
    return None


def _content_media_for_page(media, page):
    items = media.get('items')
    return [item for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict) and isinstance(item.get('page_hints'), list)
            and any(type(hint) is int and hint == page for hint in item['page_hints'])]


def _source_only(*records):
    for record in records:
        if (record.get('source_only') is True or record.get('web_search') is False
                or record.get('source_policy') in ('source_only', 'supplied_only') or record.get('research') == 'supplied_only'):
            return True
        for key in ('title', 'brief', 'purpose', 'summary', 'source_policy', 'research_needs'):
            value = record.get(key)
            if isinstance(value, str) and re.search(
                    r'(?:仅|只)(?:限|用|能|许|允许|依|按|根据|基于|使用|参考|依据|核对){0,2}(?:我|用户|本次|这里)?(?:所给|提供|上传|附带|附上|给定|提交)?(?:的)?\s*(?:原稿|原文|原始材料|原始文档|附件|材料|资料|文档|文件|PDF|PPTX?|DOCX?)'
                    r'|(?:禁止|严禁|不得|不要|不可|请勿|切勿|勿|别|不允许|无需|不准|不要去|不要再?)(?:上网|联网|连网|检索外部|搜外部|外部(?:资料|来源|搜索|检索|信息|数据)|网上(?:搜索|查找|查资料))'
                    r'|(?:不|未)(?:联网|上网|使用外部(?:资料|来源)|搜索网络)'
                    r'|(?:严格|完全)(?:按照|遵循|基于|依据)(?:我|所给|提供|上传)?(?:的)?\s*(?:原稿|原文|附件|PDF|材料|文档)'
                    r'|\bsource[_ -]only\b|\b(?:no|without|do not|don\'t|never|avoid)\s+(?:search(?:ing)?\s+(?:online|the web|externally)|(?:use\s+)?(?:external|web|online|internet)\s+(?:sources?|search(?:ing)?|research|browsing|lookup))\b'
                    r'|\b(?:use\s+only|(?:only|strictly|exclusively)\s+(?:use|rely on|based on|from))\s+(?:the\s+)?(?:supplied|provided|uploaded|original|attached)\s+(?:sources?|materials?|pdfs?|documents?|files?)\b',
                    value, re.IGNORECASE):
                return True
    return False


def _run_page_enrich(worker, cfg, slide_dir, page, slide_meta, blueprint, *, source_only, cancel_event):
    _assert_active(cancel_event)
    roles = ('cover', 'divider', 'section_break', 'thanks', 'thank_you', 'acknowledgments', 'acknowledgements')
    title = str(slide_meta.get('title') or '').strip().lower().rstrip('!！。.')
    thanks = title in ('谢谢', '致谢', '感谢观看', '感谢聆听', 'thank you', 'acknowledgments', 'acknowledgements')
    structural = thanks or any(row.get('role') in roles for row in (slide_meta, blueprint))
    needs = {'', 'none', 'n/a', 'no research needed', '无', '无需补查', '无需研究', '无需额外研究'}
    if structural and all(
            str(row.get('research_needs') or '').strip().lower().rstrip('。.') in needs
            and not any(row.get(key) for key in ('data', 'facts', 'claims', 'evidence', 'source_requirements'))
            for row in (slide_meta, blueprint)):
        result = {'page': page, 'skipped': True, 'reason': 'structural_cover_or_divider'}
        wave_author._save(slide_dir, _ENRICHMENT, result)
        return result

    scope = (
        'Use only the supplied PDFs. Verify the exact wording and record PDF file names and physical page numbers. '
        'No web search, downloads, external sources or invented evidence.'
        if source_only else
        'Verify the page’s facts and data against original material or first-party web sources. '
        'Use web search and pptx_open_images where useful for authentic evidence and real case/product photos.'
    )
    prompt = (
        f'Content verification for slide {page}. {scope}\n'
        'Do not design the layout, select fonts, generate images or search for design references. '
        'Read only relevant passages in source-notes.md and the original evidence. '
        f'Save `{_ENRICHMENT}` with page={page}, verified_facts (exact claims/quotes, sources, locators), '
        'case_images (local file or licensed source and locator), and unresolved questions. '
        'Use compact entries and distinguish unresolved claims from verified ones.\n'
        + json.dumps(slide_meta, ensure_ascii=False)
    )
    worker.phase(f'enrich-p{page:02d}', prompt, root=slide_dir, content=True, public=False, slide_worker=True,
                 timeout=_config_int(cfg, 'wave_page_enrich_timeout_seconds', 180, minimum=30),
                 reasoning_effort=cfg.get('wave_page_enrich_reasoning_effort', 'medium'),
                 disable_reference_browsing=True, cancel_event=cancel_event)
    result = _read_optional_json(slide_dir, _ENRICHMENT, 512 * 1024)
    if result is None or type(result.get('page')) is not int or result['page'] != page:
        result = {'page': page, 'skipped': True, 'reason': 'invalid_enrichment_output'}
        wave_author._save(slide_dir, _ENRICHMENT, result)
    return result


def run_staged_waves(run, cfg: dict, task: dict, job: Path, payload: dict, *,
                     outline: dict, base_prompt: str, author_builder, reporter,
                     art_session=None, skill: Path) -> dict:
    """Execute staged parallel per-slide authoring with Gemini Art Scout, Director Gate & deck unification."""
    from repair_inputs import StageDeadline
    from trajectory import record as traj_record

    brief = design_director.read_director_brief(job)
    blueprint = _blueprint_pages(brief)
    raw_outline = _read_optional_json(job, 'outline.json', 512 * 1024) or {}
    research_slides = raw_outline.get('slides')
    planning = _read_optional_json(job, 'decision-plan.json') or {}
    task_policy = planning.get('task')
    task_policy = task_policy if isinstance(task_policy, dict) else {}
    media = _read_optional_json(job, 'content-media.json', 512 * 1024) or {}
    total_pages = len((outline or {}).get('slides') or []) or _config_int(task, 'pages', 0, minimum=0)
    per_slide_timeout = _config_int(cfg, 'wave_slide_timeout_seconds', 2400, minimum=30)
    scout_timeout = _config_int(cfg, 'wave_scout_timeout_seconds', 900)
    raw_gate_t = cfg.get('wave_director_gate_timeout_seconds', 420)
    try:
        gate_timeout = max(30, min(1800, int(raw_gate_t) if raw_gate_t is not None and type(raw_gate_t) is not bool else 420))
    except (TypeError, ValueError, OverflowError):
        gate_timeout = 420
    unify_timeout = _config_int(cfg, 'wave_unify_timeout_seconds', 1800, minimum=30)
    scout_enabled = bool(cfg.get('wave_gemini_scout', True))
    prebuild_gate_enabled = bool(cfg.get('wave_prebuild_gate', True)) and scout_enabled
    slides_list = (outline or {}).get('slides') or []

    def enrichment_worker(page, slide_dir, slide_meta, cancel_event):
        worker, isolated = _make_worker_exec(run, f'enrich-p{page:02d}', slide_dir)
        plan = blueprint.get(page, {})
        source_only = _source_only(payload, raw_outline, slide_meta, plan, task_policy)
        if isolated:
            worker.cfg['_page_enrich_source_only'] = source_only
        succeeded = False
        try:
            result = _run_page_enrich(worker, cfg, slide_dir, page, slide_meta, plan,
                                      source_only=source_only, cancel_event=cancel_event)
            succeeded = not result.get('skipped')
            return result
        except (TaskPaused, HeartbeatLost, WorkerHTTPError):
            raise
        except Exception as error:
            _assert_active(cancel_event)
            result = {'page': page, 'skipped': True, 'reason': 'enrichment_failed'}
            wave_author._save(slide_dir, _ENRICHMENT, result)
            traj_record(getattr(worker, 'trajectory', None), 'emit', 'wave.page_enrich_failed',
                        {'page': page, 'reason': type(error).__name__})
            return result
        finally:
            if isolated:
                _merge_worker_exec(run, worker, succeeded=succeeded, cancel_event=cancel_event)

    qa_lock = threading.Lock()
    qa_brokers: dict[int, object] = {}

    def _get_or_create_qa(page: int, slide_dir: Path, trajectory):
        qa_allowed = (not cfg.get('_single_codex') and not cfg.get('_customer_funded')
                      and not (cfg.get('_model_profile') or {}).get('customer_funded'))
        if not qa_allowed:
            return None
        with qa_lock:
            existing = qa_brokers.get(page)
            if existing is not None and not getattr(existing, 'closed', False):
                existing.trajectory = trajectory
                return existing
            from image_qa_broker import ImageQABroker, _bounded as _qa_bounded, DEFAULT_MAX_IMAGES as _QA_DEF, MAX_IMAGES_CAP as _QA_CAP
            deck_limit = _qa_bounded(cfg, 'image_qa_max_images', _QA_DEF, upper=_QA_CAP)
            raw_slide_cap = cfg.get('wave_slide_max_images', 1)
            try:
                slide_img_cap = max(1, min(3, int(raw_slide_cap) if raw_slide_cap is not None and type(raw_slide_cap) is not bool else 1))
            except (TypeError, ValueError, OverflowError):
                slide_img_cap = 1
            scout_qa_cfg = {**cfg, 'image_qa_max_images': min(slide_img_cap, deck_limit)}
            broker = ImageQABroker(
                scout_qa_cfg, slide_dir, trajectory=trajectory,
                art_session=None, shared_quota=getattr(run, '_image_qa_quota', None),
            )
            qa_brokers[page] = broker
            return broker

    def _pop_qa(page: int):
        with qa_lock:
            return qa_brokers.pop(page, None)

    def _clear_stale_scout_files(slide_dir: Path, page: int) -> None:
        for rel in ('waves/art-pack.json', f'waves/slide-p{page:02d}-spec.md', 'waves/scout-fallback-handoff.json'):
            try:
                target = _ensure_no_symlink_under(slide_dir, slide_dir / rel)
                if target.is_file() and not target.is_symlink():
                    target.unlink()
            except (OSError, ValueError):
                pass

    def _run_scout_for_slide(*, page: int, slide_dir: Path, wave_context: dict, cancel_event,
                             worker_exec, revision_notes=None, gate_feedback=None):
        from gemini_art_scout import ScoutUnavailable, run_slide_art_scout
        from claude_vision import available
        if gate_feedback is None:
            _clear_stale_scout_files(slide_dir, page)
            saved = _ensure_no_symlink_under(slide_dir, slide_dir / _ENRICHMENT)
            saved.unlink(missing_ok=True)
        scout_qa = _get_or_create_qa(page, slide_dir, getattr(worker_exec, 'trajectory', None))
        slide_meta = slides_list[page - 1] if 1 <= page <= len(slides_list) else {'id': f'page-{page}', 'title': f'Slide {page}'}
        if isinstance(research_slides, list) and 1 <= page <= len(research_slides):
            raw_slide = research_slides[page - 1]
            if isinstance(raw_slide, dict):
                slide_meta = {**raw_slide, **slide_meta}
        deck_style = _read_optional_json(slide_dir, 'deck-style.json')
        rounds = 2 if gate_feedback is not None else _config_int(cfg, 'wave_scout_max_rounds', 4)
        slot = _intensity_option(cfg, 'scout_spec_slot_by_intensity', blueprint.get(page, {}))
        page_source_only = _source_only(payload, raw_outline, slide_meta, blueprint.get(page, {}), task_policy)
        optional = {
            'content_media': _content_media_for_page(media, page),
            'spec_slot_override': slot if slot and available(cfg, slot) else None,
            'source_only': page_source_only,
        }
        try:
            params = inspect.signature(run_slide_art_scout).parameters
        except (TypeError, ValueError):
            params = {}
        accepts_kwargs = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = None
                if cfg.get('wave_page_enrich', True):
                    if gate_feedback is None:
                        future = pool.submit(enrichment_worker, page, slide_dir, slide_meta, cancel_event)
                    else:
                        future = Future()
                        future.set_result(_read_optional_json(slide_dir, _ENRICHMENT, 512 * 1024))
                optional['enrichment_future'] = future
                try:
                    pack = run_slide_art_scout(
                        cfg, slide_dir, page=page, total_pages=total_pages,
                        slide_meta=slide_meta, director_brief=brief,
                        wave_context=wave_context, deck_style=deck_style,
                        revision_notes=revision_notes,
                        gate_feedback=gate_feedback,
                        max_rounds=rounds,
                        timeout_seconds=scout_timeout,
                        cancel_event=cancel_event,
                        browse_lock=None,  # Multi-tab concurrency is governed inside cdp_browser.
                        image_qa=scout_qa,
                        trajectory=getattr(worker_exec, 'trajectory', None),
                        **{key: value for key, value in optional.items() if accepts_kwargs or key in params},
                    )
                finally:
                    if future is not None:
                        future.result()
                return pack, scout_qa, None
        except ScoutUnavailable as exc:
            reason = str(exc)[:300]
            traj_record(getattr(worker_exec, 'trajectory', None), 'emit', 'wave.scout_fallback',
                        {'page': page, 'reason': reason, 'phase': 'gate_revision' if gate_feedback is not None else 'initial'})
            if gate_feedback is None:
                _write_fallback_handoff(slide_dir, scout_qa, reason)
            return None, scout_qa, reason

    def scout_runner(*, page, wave, slide_dir, seed_pptx, wave_context, cancel_event, gate_feedback=None):
        _assert_active(cancel_event)
        _bootstrap_slide_workspace(cfg, job, slide_dir, seed_pptx, page=page)
        _assert_active(cancel_event)
        phase_name = f'scout-p{page:02d}-rev' if gate_feedback is not None else f'scout-p{page:02d}'
        worker_exec, isolated = _make_worker_exec(run, phase_name, slide_dir)
        succeeded = False
        try:
            pack, _, err = _run_scout_for_slide(
                page=page, slide_dir=slide_dir, wave_context=wave_context,
                cancel_event=cancel_event, worker_exec=worker_exec, gate_feedback=gate_feedback,
            )
            succeeded = pack is not None
            if pack is not None:
                return {
                    'mode': 'scout',
                    'selected_reference_hashes': list(pack.get('selected_reference_hashes') or []),
                    'scout_summary': _summarize_art_pack(pack),
                    'spec_meta': {'spec_file': pack.get('spec_file') or f'waves/slide-p{page:02d}-spec.md'},
                }
            if gate_feedback is not None:
                # Preserve the existing pre-revision art pack if the single revision pass failed.
                existing = _read_optional_json(slide_dir, 'waves/art-pack.json')
                if existing is not None:
                    return {
                        'mode': 'scout',
                        'selected_reference_hashes': list(existing.get('selected_reference_hashes') or []),
                        'scout_summary': _summarize_art_pack(existing),
                        'error': err,
                    }
            return {'mode': 'fallback', 'selected_reference_hashes': [], 'scout_summary': None, 'error': err}
        finally:
            if isolated:
                _merge_worker_exec(run, worker_exec, succeeded=succeeded, cancel_event=cancel_event)

    def gate_runner(*, pages, state, slide_dirs, cancel_event):
        _assert_active(cancel_event)
        try:
            import director_spec_gate
            specs = []
            for p in sorted(pages):
                sdir = Path(slide_dirs[p])
                slide_meta = slides_list[p - 1] if 1 <= p <= len(slides_list) else {'title': f'Slide {p}'}
                handoff = _read_optional_json(sdir, 'waves/scout-fallback-handoff.json')
                pack = None if handoff is not None else _read_optional_json(sdir, 'waves/art-pack.json')
                spec_text = None if handoff is not None else _read_optional_text(sdir, f'waves/slide-p{p:02d}-spec.md')
                if not spec_text and isinstance(pack, dict):
                    spec_text = str(pack.get('build_spec_md') or '')
                if not spec_text:
                    spec_text = f'(Fallback mode — no pre-build art pack yet; outline title: {slide_meta.get("title", "")})'
                primary_rel, hero_rel = _resolve_gate_preview_paths(job, sdir, pack)
                raw_sp = pack.get('surface_plan') if isinstance(pack, dict) else None
                sp = raw_sp if isinstance(raw_sp, dict) else {}
                specs.append({
                    'page': p,
                    'title': str(slide_meta.get('title') or f'Slide {p}'),
                    'spec_md': spec_text,
                    'primary_ref_path': primary_rel,
                    'hero_preview_path': hero_rel,
                    'mode': 'scout' if isinstance(pack, dict) else 'fallback',
                    'surface_type': sp.get('surface_type'),
                    'bg_hex': sp.get('bg_hex'),
                    **(wave_author._art_pack_fields(pack) if isinstance(pack, dict) else {}),
                })
            return director_spec_gate.run_director_spec_gate(
                cfg, job, specs=specs, director_brief=brief,
                timeout_seconds=gate_timeout, trajectory=getattr(run, 'trajectory', None),
            )
        except TaskPaused:
            raise
        except Exception as exc:
            reason = str(exc)[:300]
            fallback = {
                'schema': 'rickppt-director-gate/v1',
                'approved_pages': sorted(pages),
                'revisions': [],
                'deck_consistency_rules': [],
                'skipped': True,
                'reason': reason,
            }
            try:
                wave_author._save(job, job / 'waves' / 'director-gate.json', fallback)
            except (OSError, ValueError):
                pass
            traj_record(getattr(run, 'trajectory', None), 'emit', 'wave.director_gate_skipped', fallback)
            return fallback

    def slide_runner(*, page, wave, slide_dir, seed_pptx, wave_context, cancel_event,
                     prior_thread_id=None, revision_notes=None):
        _assert_active(cancel_event)
        _bootstrap_slide_workspace(cfg, job, slide_dir, seed_pptx, page=page)
        _assert_active(cancel_event)
        out_rel = f'exports/slide-p{page:02d}-{uuid.uuid4().hex[:8]}.pptx'
        before_snap = _snapshot_exports(slide_dir)
        phase_name = f'slide-p{page:02d}' if not revision_notes else f'slide-p{page:02d}-rev'
        worker_exec, isolated = _make_worker_exec(run, phase_name, slide_dir)

        art_pack = None
        scout_qa = _pop_qa(page)
        if scout_qa is not None:
            scout_qa.trajectory = getattr(worker_exec, 'trajectory', None)
        try:
            existing_handoff = _read_optional_json(slide_dir, 'waves/scout-fallback-handoff.json')
            existing_pack = None if existing_handoff is not None else _read_optional_json(slide_dir, 'waves/art-pack.json')
            if prebuild_gate_enabled and existing_handoff is not None:
                art_pack = None
            elif existing_pack is not None and (prebuild_gate_enabled or revision_notes):
                art_pack = existing_pack
            elif scout_enabled and existing_pack is None:
                art_pack, scout_qa, _ = _run_scout_for_slide(
                    page=page, slide_dir=slide_dir, wave_context=wave_context,
                    cancel_event=cancel_event, worker_exec=worker_exec, revision_notes=revision_notes,
                )
                _pop_qa(page)
                if art_pack is None:
                    existing_handoff = _read_optional_json(slide_dir, 'waves/scout-fallback-handoff.json')
            elif existing_pack is not None:
                art_pack = existing_pack
            spec_md = None if art_pack is None else _read_optional_text(slide_dir, f'waves/slide-p{page:02d}-spec.md')
            _assert_active(cancel_event)
            prompt = _slide_prompt(
                page=page, total=total_pages, wave=wave, outline=outline,
                director_brief=brief, wave_context=wave_context, skill=skill,
                revision_notes=revision_notes, out_rel=out_rel, art_pack=art_pack,
                spec_md=spec_md, fallback_handoff=existing_handoff if art_pack is None else None,
                enrichment=(_read_optional_json(slide_dir, _ENRICHMENT, 512 * 1024)
                            if scout_enabled and cfg.get('wave_page_enrich', True) else None),
            )
            succeeded = False
            salvaged = None
            active_thread = prior_thread_id
            try:
                phase_kwargs = dict(
                    root=slide_dir, public=False, thread=prior_thread_id,
                    timeout=per_slide_timeout, slide_worker=True, cancel_event=cancel_event,
                )
                if art_pack is not None:
                    phase_kwargs['disable_reference_browsing'] = True
                if scout_qa is not None:
                    phase_kwargs['external_image_qa'] = scout_qa
                effort = _intensity_option(cfg, 'wave_slide_effort_by_intensity', blueprint.get(page, {}))
                if effort is not None:
                    phase_kwargs['reasoning_effort'] = effort
                _, active_thread = worker_exec.phase(phase_name, prompt, **phase_kwargs)
                succeeded = True
            except StageDeadline as deadline_exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise TaskPaused('Slide authoring paused')
                try:
                    cand_path, cand_bytes = _find_single_slide_pptx(
                        slide_dir, page, expected_rel=out_rel, before_snapshot=before_snap,
                        validator_fn=lambda p, b: _check_worker_slide_guards(cfg, slide_dir, p, job, raw=b),
                        salvage=True,
                    )
                    salvaged = (cand_path, cand_bytes)
                    succeeded = True
                    traj_record(getattr(worker_exec, 'trajectory', None), 'emit', 'wave.slide_timeout_salvaged',
                                {'page': page, 'path': cand_path.relative_to(slide_dir).as_posix(), 'bytes': len(cand_bytes)})
                except Exception:
                    raise deadline_exc from None
            finally:
                if isolated:
                    _merge_worker_exec(run, worker_exec, succeeded=succeeded, cancel_event=cancel_event)
            _assert_active(cancel_event)
            _sync_worker_fonts_back(job, slide_dir)
            _assert_active(cancel_event)
            if salvaged is not None:
                pptx_path, pptx_bytes = salvaged
            else:
                pptx_path, pptx_bytes = _find_single_slide_pptx(
                    slide_dir, page, expected_rel=out_rel, before_snapshot=before_snap,
                )
                _assert_active(cancel_event)
                _check_worker_slide_guards(cfg, slide_dir, pptx_path, job, raw=pptx_bytes)
            png_path, png_bytes = _render_single_slide_png(
                pptx_path, slide_dir, page, raw=pptx_bytes, cancel_event=cancel_event,
            )
            _assert_active(cancel_event)
            ref_hashes = (list(art_pack.get('selected_reference_hashes') or [])
                          if isinstance(art_pack, dict) else [])
            return {
                'pptx': pptx_path,
                'pptx_bytes': pptx_bytes,
                'pptx_sha256': hashlib.sha256(pptx_bytes).hexdigest(),
                'png': png_path,
                'png_bytes': png_bytes,
                'thread_id': active_thread,
                'selected_reference_hashes': ref_hashes,
                'scout_summary': _summarize_art_pack(art_pack),
            }
        finally:
            if scout_qa is not None:
                try:
                    scout_qa.close()
                except Exception:
                    pass

    def unify_runner(*, master_path, overview_image, locked_pages, waves):
        master_rel = Path(master_path).relative_to(job).as_posix()
        overview_rel = Path(overview_image).relative_to(job).as_posix()
        digest_file = job / 'waves' / 'art-packs-digest.json'
        digest_rel = 'waves/art-packs-digest.json' if digest_file.is_file() and not digest_file.is_symlink() else None
        out_rel = f'exports/wave-unified-{uuid.uuid4().hex[:8]}.pptx'
        prompt = _unify_prompt(
            master_rel=master_rel, overview_rel=overview_rel,
            locked_pages=locked_pages, waves=waves, page_count=total_pages,
            skill=skill, out_rel=out_rel, digest_rel=digest_rel,
        )
        try:
            _, unify_thread = run.phase('author-unify', prompt, root=job, public=False, timeout=unify_timeout,
                                        slide_worker=True, reasoning_effort=cfg.get('wave_unify_reasoning_effort', 'high'))
            if unify_thread:
                run.author_thread = unify_thread
        except StageDeadline:
            unified_cand = _ensure_no_symlink_under(job, job / out_rel)
            salvaged_raw = None
            if unified_cand.is_file() and not unified_cand.is_symlink():
                try:
                    cand_raw = read_scoped(job, unified_cand, 120 * 1024 * 1024)
                    validate_delivery(cand_raw, single_file=True)
                    if len(native_pages(cand_raw)) == total_pages:
                        _check_worker_slide_guards(cfg, job, unified_cand, job, raw=cand_raw)
                        salvaged_raw = cand_raw
                except Exception:
                    salvaged_raw = None
            if salvaged_raw is not None:
                traj_record(getattr(run, 'trajectory', None), 'emit', 'wave.unify_timeout_salvaged',
                            {'path': out_rel, 'bytes': len(salvaged_raw)})
                return _slim_pptx_bytes(cfg, salvaged_raw, job)
            fallback_raw = read_scoped(job, Path(master_path), 120 * 1024 * 1024)
            validate_delivery(fallback_raw, single_file=True)
            if len(native_pages(fallback_raw)) != total_pages:
                raise ValueError(f'Unification fallback slide count mismatch: expected {total_pages}')
            traj_record(getattr(run, 'trajectory', None), 'emit', 'wave.unify_timeout_fallback',
                        {'path': master_rel, 'bytes': len(fallback_raw)})
            return _slim_pptx_bytes(cfg, fallback_raw, job)
        unified = _ensure_no_symlink_under(job, job / out_rel)
        chosen = unified if unified.is_file() else Path(master_path)
        raw = read_scoped(job, chosen, 120 * 1024 * 1024)
        validate_delivery(raw, single_file=True)
        if len(native_pages(raw)) != total_pages:
            raise ValueError(f'Unification altered slide count: expected {total_pages}')
        if unified.is_file():
            _check_worker_slide_guards(cfg, job, unified, job, raw=raw)
        return _slim_pptx_bytes(cfg, raw, job)

    def on_checkpoint():
        if run.journal:
            try:
                run.journal.checkpoint(job, reason='wave_slide_done')
            except Exception:
                pass

    try:
        wave_kwargs = dict(
            outline=outline, base_prompt=base_prompt, author_builder=author_builder,
            reporter=reporter, art_session=art_session, director_brief=brief,
            slide_runner=slide_runner, unify_runner=unify_runner,
            on_checkpoint=on_checkpoint,
        )
        if prebuild_gate_enabled:
            wave_kwargs['scout_runner'] = scout_runner
            wave_kwargs['gate_runner'] = gate_runner
        return wave_author.run_wave_authoring(run, cfg, task, job, payload, **wave_kwargs)
    finally:
        with qa_lock:
            leftover = list(qa_brokers.values())
            qa_brokers.clear()
        for broker in leftover:
            try:
                broker.close()
            except Exception:
                pass
