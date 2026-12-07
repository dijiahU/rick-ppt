"""Workflow callbacks connecting wave_author to isolated single-slide Codex phases."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile

from canvas_snapshot import native_pages
from conversation import TaskPaused
import design_director
import font_assets
from office_policy import validate_delivery
from progress import read_scoped
import wave_author

_JOB_FONT_LOCK = threading.Lock()
_HELPER_FILES = (
    'ANIMATION.md', 'FONTS.md', 'PREFETCH.md', 'PROGRESS.md', 'WEB-MEDIA.md',
    'imagegen-skill.md', 'font-catalog.json', 'font-proxy.py', 'media-embed.py',
    'outline.py', 'prefetch-proxy.py', 'public-progress.py', 'soffice-proxy.py',
    'web-media-proxy.py', 'deck-plan.json',
)
_REF_CATEGORIES = ('design-web', 'pinterest', 'browse')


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


def _bootstrap_slide_workspace(cfg: dict, job: Path, slide_dir: Path, seed_pptx: Path) -> None:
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


def _snapshot_exports(slide_dir: Path) -> dict[str, tuple[int, int, str]]:
    """Record existing slide PPTX files before a worker attempt so stale outputs are rejected."""
    snap: dict[str, tuple[int, int, str]] = {}
    exports = slide_dir / 'exports'
    if exports.is_dir() and not exports.is_symlink():
        for p in exports.glob('*.pptx'):
            if p.is_symlink():
                continue
            try:
                raw = read_scoped(slide_dir, p, 80 * 1024 * 1024)
                st = p.stat()
                snap[p.relative_to(slide_dir).as_posix()] = (st.st_mtime_ns, len(raw), hashlib.sha256(raw).hexdigest())
            except (OSError, ValueError):
                continue
    return snap


def _find_single_slide_pptx(slide_dir: Path, page: int, *, expected_rel: str | None = None,
                            before_snapshot: dict[str, tuple[int, int, str]] | None = None) -> tuple[Path, bytes]:
    candidates: list[Path] = []
    if expected_rel:
        exp = _ensure_no_symlink_under(slide_dir, slide_dir / expected_rel)
        if exp.is_file():
            candidates.append(exp)
    delivery = slide_dir / 'delivery.json'
    if delivery.is_file() and not delivery.is_symlink():
        try:
            declared = json.loads(read_scoped(slide_dir, delivery, 256 * 1024).decode('utf-8')).get('path')
            if isinstance(declared, str) and declared.strip():
                p = _ensure_no_symlink_under(slide_dir, slide_dir / declared)
                if p.is_file() and p not in candidates:
                    candidates.append(p)
        except (OSError, ValueError):
            pass
    preferred = slide_dir / 'exports' / f'slide-p{page:02d}.pptx'
    if preferred.is_file() and preferred not in candidates:
        candidates.append(preferred)
    exports = slide_dir / 'exports'
    if exports.is_dir() and not exports.is_symlink():
        for p in sorted(exports.glob('*.pptx'), key=lambda item: item.stat().st_mtime_ns, reverse=True):
            if p not in candidates:
                candidates.append(p)
    for path in candidates:
        try:
            if path.is_symlink():
                continue
            raw = read_scoped(slide_dir, path, 80 * 1024 * 1024)
            rel = path.relative_to(slide_dir).as_posix()
            if before_snapshot is not None and rel != expected_rel:
                prior = before_snapshot.get(rel)
                if prior is not None and prior[2] == hashlib.sha256(raw).hexdigest():
                    continue
            validate_delivery(raw, single_file=True)
            if len(native_pages(raw)) == 1:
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
    """Render slide 1 from verified bytes to a crisp PNG via macOS PowerPoint (fallback to worker PNG)."""
    _assert_active(cancel_event)
    out_png = _ensure_no_symlink_under(slide_dir, slide_dir / 'exports' / f'slide-p{page:02d}.png')
    try:
        import macos_powerpoint_render as mpr
        src_bytes = raw if raw is not None else read_scoped(slide_dir, pptx_path, 120 * 1024 * 1024)
        pdf, _ = mpr.render_pdf(src_bytes, stem=f'wave-p{page:02d}', expected_pages=1, timeout=45)
        _assert_active(cancel_event)
        if pdf is not None:
            pdftoppm = shutil.which('pdftoppm')
            if pdftoppm:
                with tempfile.TemporaryDirectory(prefix='v17-png-') as td:
                    tdp = Path(td)
                    pdf_file = tdp / 's.pdf'
                    pdf_file.write_bytes(pdf)
                    prefix = tdp / 'page'
                    subprocess.run([pdftoppm, '-png', '-r', '150', '-singlefile', str(pdf_file), str(prefix)],
                                   check=True, capture_output=True, timeout=30)
                    _assert_active(cancel_event)
                    rendered = tdp / 'page.png'
                    if rendered.is_file():
                        png_bytes = rendered.read_bytes()
                        _safe_copy_file(rendered, out_png, src_root=tdp, dst_root=slide_dir)
                        return out_png, png_bytes
    except TaskPaused:
        raise
    except Exception:
        pass
    _assert_active(cancel_event)
    # Fallback to newest rendered slide PNG written by worker inside slide_dir.
    pngs = [p for p in slide_dir.rglob('*.png')
            if not p.is_symlink() and 'assets' not in p.parts and 'image-qa' not in p.parts
            and 'fonts' not in p.parts and 'references' not in p.parts]
    if pngs:
        newest = max(pngs, key=lambda p: p.stat().st_mtime)
        png_bytes = read_scoped(slide_dir, newest, 32 * 1024 * 1024)
        _safe_copy_file(newest, out_png, src_root=slide_dir, dst_root=slide_dir)
        return out_png, png_bytes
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
                  out_rel: str | None = None) -> str:
    export_target = out_rel or f'exports/slide-p{page:02d}.pptx'
    slides = (outline or {}).get('slides') or []
    slide_meta = slides[page - 1] if 1 <= page <= len(slides) else {'id': f'page-{page}', 'title': f'Slide {page}'}
    bp_row = next((r for r in ((director_brief or {}).get('page_blueprint') or [])
                   if isinstance(r, dict) and r.get('page') == page), None)
    prior_sheet = wave_context.get('contact_sheet')
    used_media = wave_context.get('used_media') or []
    used_summary = ', '.join(f"P{m['page']:02d}:{Path(m['file']).name}" for m in used_media[:24]) or 'none yet'
    rev_block = (
        f'\n\n# URGENT USER REVISION REQUEST FOR PAGE {page}\n'
        f'Apply the user request below carefully while keeping visual craft and locked deck style:\n{revision_notes}\n'
    ) if revision_notes else ''
    return (
        f'# Single-Slide Specialist Assignment — Slide {page} of {total}\n'
        f'Stage {wave["stage"]}: **{wave["name"]}** (parallel pages in this stage: {wave["pages"]})\n'
        f'Stage goal: {wave.get("goal") or "Deliver high-craft cohesive pages matching the deck direction."}\n'
        + (f'Stage cohesion note: {wave["cohesion_note"]}\n' if wave.get('cohesion_note') else '')
        + f'\nYou are crafting **EXACTLY ONE standalone 16:9 slide** (Slide {page}/{total}) inside this isolated workspace, '
        f'to the SAME museum/cinema-grade craft standard as a dedicated 1-page showcase!\n'
        f'Read `{skill}` and `references/art-direction.md` for full craft rules.\n\n'
        f'## Target Slide Spec (from outline.json)\n{json.dumps(slide_meta, ensure_ascii=False, indent=2)}\n'
        + (f'\n## Art Director Blueprint Row for Slide {page}\n{json.dumps(bp_row, ensure_ascii=False, indent=2)}\n' if bp_row else '')
        + f'\n## Shared Deck World & Prior-Stage Continuity\n'
        f'- Start strictly from `./blank.pptx` (1-slide seed inheriting the locked deck slide size, master, and theme fonts). '
        f'**Do NOT add a 2nd slide and do NOT change slide width/height or master theme!**\n'
        f'- Read `deck-style.json`, `design-brief.json`, `source-notes.md`, and `fonts/index.json` first. '
        f'Reuse the deck\'s locked font pairing & palette tokens (`deck-style.json`) so Slide {page} belongs seamlessly to the same publication.\n'
        + (f'- **Inspect prior completed stages FIRST**: call `read_file` on `{prior_sheet}` to match real rendered pixel lighting, '
           f'type weight/scale, margin rhythm, and avoid repeating a neighbor\'s layout skeleton!\n'
           if prior_sheet else '- You are in **Stage 1 (Visual Benchmark)**: your rendered pixels become the visual anchor for every later stage—set an unforgettable standard!\n')
        + f'- **Already-used photos in other finished slides (NEVER duplicate unless intentional closing filmstrip callback)**: {used_summary}\n'
        + '\n## Per-Slide Borrow-and-Craft Loop (Mandatory Single-Page Rigor)\n'
        '1. **Targeted Inspiration & Multi-Ref Synthesis**: Fetch **2–4 fresh targeted references** (`pptx_inspiration` / `pptx_browse`) '
        f'specifically suited to Slide {page}\'s job (layout, mood/light, framing, typography interplay, info encoding, graphic device), '
        'and call **`pptx_study_reference(synthesize=...)`** combining chosen aspects (`13` aspects + `other`) with explicit '
        '`take` / `leave` / `why_it_works` / `adaptation` (NEVER `distance: "near"` literal copying; NEVER embed copyrighted references!).\n'
        '2. **Visual Assets, Grading & Appetite/Mood Discipline**:\n'
        '   - Check real photos (`pptx_open_images` / `web-media-proxy.py`) AND `assets/` first. Only embed photos whose **subject, color, appetite, and emotion** genuinely match THIS slide.\n'
        '   - If a real photo is accurate in subject but clashes in color temperature or saturation (e.g. sunny bright-blue street photo inside a monochrome deck, or cold white phone-snap in a warm food deck), '
        f'grade it offline via `python {skill.parent}/scripts/photo_grade.py INPUT --mode monochrome|cool_desat|warm_film|match_palette --output assets/graded-p{page:02d}.jpg --preview tmp/grade-prev.jpg` and inspect the preview.\n'
        '   - If no clean, accurate, tone-fitting real photo exists, call **`pptx_generate_checked_image(action="submit")`** asynchronously (automatic Gemini realism + mood QA via the shared Art Director!). '
        '**NEVER insert a bare black/grey missing-photo placeholder box or a white-box 3D stock cutout with visible rectangular borders!**\n'
        '3. **Clean Stage Copy vs. Speaker Notes**: Keep on-slide copy crisp, human, and audience-facing. Put statistical scope caveats, '
        'transcript-vs-archive notes, and diagram reading explanations (`"原稿未注明统计年份/样本口径未详"`, `"箭头示意…"`, `"上轨引入…"`) in **speaker notes (`notesSlide`)**, NEVER printed on screen! '
        'No bare single-sentence solid/split slides (`bare_slide`); no full-slide opaque click overlays (`>= 65%` area).\n'
        f'4. **Build Rich Native Editable OOXML**: Use `native_batch` primitives + raw DrawingML (`op="xml"` / `lxml` `custGeom`) whenever bespoke vector framing, arches, wordmarks, seals, maps, or data visuals elevate the slide. Include clean native `click_reveal` where multi-step pacing helps. Keep page number cleanly marked as `{page:02d}` if deck uses page numbers (skip on P01 cover if cleaner).\n'
        f'5. **Render, Inspect & Export**: Render slide 1 via `pptx.py render`, inspect the actual PNG closely, fix any layout/contrast/crop flaw, '
        f'and export your **1-slide** final `.pptx` to **`{export_target}`** using `pptx.py export`.\n'
        '   - Also save `decision-plan.json` with your applied external references, `page_recipes`, AND resolved page `assets` '
        '(`{"pages": [{"id": "<slide_id>", "assets": [{"route": "...", "kind": "...", "status": "ready", "file": "assets/...", "origin": "..."}]}], "references": [...], "page_recipes": [...]}` — check `waves/seed-decision-plan.json` so every `planned` asset for this slide is resolved to `status: "ready"` or updated accurately).\n'
        + rev_block
    )


def _unify_prompt(*, master_rel: str, overview_rel: str, locked_pages: set[int], waves: list[dict],
                  page_count: int, skill: Path, out_rel: str = 'exports/wave-unified.pptx') -> str:
    locked_text = ', '.join(f'P{p:02d}' for p in sorted(locked_pages)) if locked_pages else 'none'
    return (
        f'# Pre-Review Whole-Deck Unification Pass ({page_count} slides)\n'
        f'All {len(waves)} production stages have finished and been grafted into **`{master_rel}`**.\n'
        f'1. Call `read_file` on **`{overview_rel}`** FIRST to inspect ALL {page_count} slides together side-by-side.\n'
        '2. Submit the overview (or key transition pairs) to `pptx_design_critique` with `wait=true` focusing strictly on **cross-page deck cohesion**:\n'
        f'   - Any single photo whose color temperature/saturation breaks the deck\'s world (fix immediately with `python {skill.parent}/scripts/photo_grade.py` without discarding good documentary photos!);\n'
        '   - Accidental duplicate hero photos across body slides or bare black/grey missing-photo placeholder tiles;\n'
        '   - Page-number / footer baseline / outer margin drift across independently crafted pages;\n'
        '   - Dark↔light or quiet↔dense pacing imbalances (e.g. 2+ consecutive sparse white slides on an expressive deck);\n'
        '   - Any cold AI audit disclaimer text printed on screen (move into speaker notes!).\n'
        f'3. **USER-LOCKED PAGES (DO NOT MODIFY under any circumstances)**: {locked_text}.\n'
        f'4. Unpack `{master_rel}`, apply only surgical cross-page fixes needed (preserve every slide\'s rich native vector craft, animations, and speaker notes!), '
        f'verify every asset in `decision-plan.json` is `status: "ready"` (matching embedded bytes) alongside references/receipts & `design_references.py`, '
        f'and export the unified `{page_count}`-slide deck to **`{out_rel}`** via `pptx.py export` (auto-slim enabled).\n'
        f'   - Make sure the final slide count stays **exactly {page_count}**.\n'
        f'   - If every page is already cohesive and nothing requires changing, still verify `decision-plan.json` and export/copy to `{out_rel}`.\n'
    )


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
            run._image_qa_quota = SharedImageQuota(
                _qa_bounded(run.cfg, 'image_qa_max_images', _QA_DEF, upper=_QA_CAP)
            )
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


def run_staged_waves(run, cfg: dict, task: dict, job: Path, payload: dict, *,
                     outline: dict, base_prompt: str, author_builder, reporter,
                     art_session=None, skill: Path) -> dict:
    """Execute staged parallel per-slide authoring with pre-review deck unification."""
    brief = design_director.read_director_brief(job)
    total_pages = len((outline or {}).get('slides') or []) or int(task.get('pages') or 0)
    per_slide_timeout = int(cfg.get('wave_slide_timeout_seconds', 1500))
    unify_timeout = int(cfg.get('wave_unify_timeout_seconds', 1200))

    def slide_runner(*, page, wave, slide_dir, seed_pptx, wave_context, cancel_event,
                     prior_thread_id=None, revision_notes=None):
        _assert_active(cancel_event)
        _bootstrap_slide_workspace(cfg, job, slide_dir, seed_pptx)
        _assert_active(cancel_event)
        out_rel = f'exports/slide-p{page:02d}-{uuid.uuid4().hex[:8]}.pptx'
        before_snap = _snapshot_exports(slide_dir)
        prompt = _slide_prompt(
            page=page, total=total_pages, wave=wave, outline=outline,
            director_brief=brief, wave_context=wave_context, skill=skill,
            revision_notes=revision_notes, out_rel=out_rel,
        )
        phase_name = f'slide-p{page:02d}' if not revision_notes else f'slide-p{page:02d}-rev'
        worker_exec, isolated = _make_worker_exec(run, phase_name, slide_dir)
        succeeded = False
        try:
            _, active_thread = worker_exec.phase(
                phase_name, prompt, root=slide_dir, public=False,
                thread=prior_thread_id, timeout=per_slide_timeout,
                slide_worker=True, cancel_event=cancel_event,
            )
            succeeded = True
        finally:
            if isolated:
                _merge_worker_exec(run, worker_exec, succeeded=succeeded, cancel_event=cancel_event)
        _assert_active(cancel_event)
        _sync_worker_fonts_back(job, slide_dir)
        _assert_active(cancel_event)
        pptx_path, pptx_bytes = _find_single_slide_pptx(
            slide_dir, page, expected_rel=out_rel, before_snapshot=before_snap,
        )
        _assert_active(cancel_event)
        _check_worker_slide_guards(cfg, slide_dir, pptx_path, job, raw=pptx_bytes)
        png_path, png_bytes = _render_single_slide_png(
            pptx_path, slide_dir, page, raw=pptx_bytes, cancel_event=cancel_event,
        )
        _assert_active(cancel_event)
        return {
            'pptx': pptx_path,
            'pptx_bytes': pptx_bytes,
            'pptx_sha256': hashlib.sha256(pptx_bytes).hexdigest(),
            'png': png_path,
            'png_bytes': png_bytes,
            'thread_id': active_thread,
        }

    def unify_runner(*, master_path, overview_image, locked_pages, waves):
        master_rel = Path(master_path).relative_to(job).as_posix()
        overview_rel = Path(overview_image).relative_to(job).as_posix()
        out_rel = f'exports/wave-unified-{uuid.uuid4().hex[:8]}.pptx'
        prompt = _unify_prompt(
            master_rel=master_rel, overview_rel=overview_rel,
            locked_pages=locked_pages, waves=waves, page_count=total_pages,
            skill=skill, out_rel=out_rel,
        )
        _, unify_thread = run.phase('author-unify', prompt, root=job, public=False, timeout=unify_timeout, slide_worker=True)
        if unify_thread:
            run.author_thread = unify_thread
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

    return wave_author.run_wave_authoring(
        run, cfg, task, job, payload,
        outline=outline, base_prompt=base_prompt, author_builder=author_builder,
        reporter=reporter, art_session=art_session, director_brief=brief,
        slide_runner=slide_runner, unify_runner=unify_runner,
        on_checkpoint=on_checkpoint,
    )
