"""Early independent art-direction critique of rendered pages, inside the author phase.

The author calls pptx_design_critique with a few page renders (and optional real
reference examples). A fresh model context judges the pictures and returns
concrete, executable revisions: page-specific questions, a detail decision and
numbered changes, not a generic checklist. This moves the proven "detailed external
critique -> execute" loop to the start of the deck, before a style propagates.

The answering model is the `critique` slot in model_slots (settings.local.json), so it
may be Claude (`claude_cli`, the legacy `critique_backend: "claude"`), any
OpenAI-compatible endpoint (`openai_api`), or another installed CLI (`cli`); the author
backend is the fallback.
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import design_director
import design_prompts
from design_inputs import outline_pages, read_deck_plan, read_page_plans, write_plan_file
from durable import AppServer, task_configuration
from model_backend import DEFAULT_TASK_MODEL
from progress import read_scoped
from trajectory import record
from visual_collage import build_labeled_collages

TOOL = 'pptx_design_critique'
MAX_CALLS = 6
BACKGROUND_WAIT_SECONDS = 360
MAX_IMAGES = 6
IMAGE_TYPES = ('.png', '.jpg', '.jpeg', '.webp')

PROMPT = design_prompts.CRITIQUE_PROMPT_TEMPLATE


def _critique_timeout(cfg, default=180):
    import math
    raw = cfg.get('design_critique_timeout_seconds', default) if isinstance(cfg, dict) else default
    if raw is None or isinstance(raw, bool):
        return default
    try:
        numeric = float(raw)
        if not math.isfinite(numeric):
            return default
        value = int(numeric)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(30, value)


def enabled(cfg):
    return cfg.get('design_critique', True) is not False and not cfg.get('_customer_funded')


def _read_object(job, name):
    try:
        data = json.loads(read_scoped(job, name, 2 * 1024 * 1024))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


_SCORE_RE = re.compile(r'(?:评分|score)[^\n0-9]{0,16}(\d+(?:\.\d+)?)\s*/\s*10|(?<![0-9.])(\d+(?:\.\d+)?)\s*/\s*10(?![0-9.])', re.IGNORECASE)


def _round_one_passed(text):
    text = text.replace('**', '').replace('__', '').replace('`', '')
    if re.search(r'(?<!\bno\s)(?<!\bzero\s)(?:MUST FIX|BLOCKER|必改|挡上线|半成品打回|退回重构)|VERDICT\s*[:：]\s*revise', text, re.I):
        return False
    if any(float(m[1] or m[2]) < 8.0 for m in _SCORE_RE.finditer(text)):
        return False
    passed = bool(re.search(r'\b(?:PASS|READY)\b|通过', text, re.I))
    # A pass or an empty FIX_NOW cannot override an actionable item elsewhere.
    for match in re.finditer(r'\bFIX_NOW\b(\s*[:：\-—]|\s*\n|\s+(?=\d+[.)、]))([ \t]*\n?[ \t]*)([^\n|]*)', text, re.I):
        sep, gap, raw_item = match[1], match[2], match[3]
        item = raw_item.strip()
        crossed_newline = '\n' in sep or '\n' in gap
        if not item:
            continue
        if crossed_newline and re.match(r'^[-*•+]?\s*(?:AHEAD_TIP|VERDICT|DECK DIRECTION|PAGE \d+)\b', item, re.I):
            continue
        if not re.fullmatch(r'[-*•+]?\s*(?:\d+[.)、]\s*)?(?:none|无)[.。!！]?', item, re.I):
            return False
        if re.match(r'\s*(?:[-*•+]\s*)?\d+[.)、]\s*\S', text[match.end():]):
            return False
        passed = True
    return passed


def _prior_needs_high_critique(folder: Path, job: Path, target_page: int) -> bool:
    """Keep Round 2+ on full-strength critique whenever any prior pass covering target_page scored <8/10 or raised FIX_NOW."""
    if not folder.is_dir():
        return False
    for path in folder.glob('*.json'):
        receipt = _read_object(job, path.relative_to(job))
        rec_pages = receipt.get('pages')
        if not isinstance(rec_pages, list) or target_page not in rec_pages:
            continue
        text = str(receipt.get('critique') or '')
        for match in _SCORE_RE.finditer(text):
            raw = match.group(1) or match.group(2)
            try:
                if raw is not None and float(raw) < 8.0:
                    return True
            except ValueError:
                pass
        lines = text.splitlines()
        for idx, line in enumerate(lines):
            cleaned = line.replace('**', '').replace('__', '').replace('`', '').strip().lstrip('#').strip()
            heading = re.match(r'^[-*•+]?\s*(?:\d+[.)]\s*)?FIX_NOW\b\s*[:：\-—]?\s*(.*)', cleaned, re.I)
            if heading:
                tail = heading.group(1).strip()
                if tail and not re.fullmatch(r'(?:none|无)[.。!]?', tail, re.I):
                    return True
                if not tail:
                    for nxt in lines[idx + 1:]:
                        s = nxt.replace('**', '').replace('__', '').replace('`', '').strip()
                        if not s:
                            continue
                        if not re.fullmatch(r'[-*•+]?\s*(?:\d+[.)]\s*)?(?:none|无)[.。!]?', s, re.I):
                            return True
                        break
    return False


def _workspace_pptx_bytes_for_images(job: Path, images: list[Path]) -> bytes | None:
    """When rendered images live under `<ws_home>/renders/...`, pack live `<ws_home>/workspace` in memory safely."""
    from io import BytesIO
    import zipfile
    job_root = job.resolve(strict=True)
    ws_dir = None
    for img in images:
        try:
            rel_parts = img.resolve(strict=True).relative_to(job_root).parts
        except (OSError, ValueError):
            continue
        for idx, part in enumerate(rel_parts):
            if part == 'renders' and idx >= 1:
                cand = job_root.joinpath(*rel_parts[:idx], 'workspace')
                if cand.is_dir() and not cand.is_symlink() and (cand / 'ppt' / 'presentation.xml').is_file():
                    ws_dir = cand
                    break
        if ws_dir is not None:
            break
    if ws_dir is None:
        return None
    buf = BytesIO()
    files_added = 0
    total_bytes = 0
    try:
        with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_STORED) as zf:
            for dirpath, dirnames, filenames in os.walk(ws_dir, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_symlink())
                for fn in sorted(filenames):
                    path = Path(dirpath) / fn
                    if path.is_symlink():
                        continue
                    rel_job = path.relative_to(job_root)
                    raw = read_scoped(job_root, rel_job, 16 * 1024 * 1024)
                    files_added += 1
                    total_bytes += len(raw)
                    if files_added > 600 or total_bytes > 64 * 1024 * 1024:
                        return None
                    zf.writestr(path.relative_to(ws_dir).as_posix(), raw)
        return buf.getvalue() if files_added else None
    except (OSError, ValueError):
        return None


def _latest_candidate_pptx_bytes(job: Path, *, min_mtime_ns: int = 0) -> bytes | None:
    """Safely read the newest in-job candidate PPTX via read_scoped (refuses symlinks/escapes and stale exports)."""
    job_root = job.resolve(strict=True)
    candidates = []
    for sub in ('exports', 'projects'):
        root = job_root / sub
        if not root.is_dir() or root.is_symlink():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
            for fn in filenames:
                if not fn.lower().endswith('.pptx'):
                    continue
                if fn.lower() in ('blank.pptx', 'seed-1p.pptx') or 'backup' in fn.lower():
                    continue
                path = Path(dirpath) / fn
                if path.is_symlink():
                    continue
                try:
                    mtime_ns = path.lstat().st_mtime_ns
                    if min_mtime_ns and mtime_ns < min_mtime_ns:
                        continue
                    rel = path.relative_to(job_root)
                    candidates.append((mtime_ns, rel))
                except (OSError, ValueError):
                    continue
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, rel in candidates:
        try:
            return read_scoped(job_root, rel, 80 * 1024 * 1024)
        except (OSError, ValueError):
            continue
    return None


def _run_preflight_audit(job: Path, images: list[Path], pages: list[int], *, folder: Path | None = None) -> tuple[str, bool]:
    """Run deterministic PPTX geometry + rendered balance audit for critique prompt injection."""
    try:
        import slide_preflight_audit as spa
    except Exception:
        return '', False
    has_blocking = False
    pptx_bytes = _workspace_pptx_bytes_for_images(job, images)
    if pptx_bytes is None:
        min_mtime_ns = 0
        if folder is not None and folder.is_dir():
            try:
                mtimes = [p.lstat().st_mtime_ns for p in folder.glob('*.json') if not p.is_symlink()]
                if mtimes:
                    min_mtime_ns = max(mtimes)
            except OSError:
                min_mtime_ns = 0
        pptx_bytes = _latest_candidate_pptx_bytes(job, min_mtime_ns=min_mtime_ns)
    slide_count = spa.safe_pptx_slide_count(pptx_bytes) if pptx_bytes is not None else 0
    page_entries = []
    for page, img in zip(pages, images):
        pptx_audit = render_audit = None
        if pptx_bytes is not None and slide_count >= 1:
            if slide_count == 1 and len(pages) == 1:
                s_idx = 0
            elif type(page) is int and 1 <= page <= slide_count:
                s_idx = page - 1
            else:
                s_idx = None
            if s_idx is not None:
                try:
                    pptx_audit = spa.audit_slide_pptx(pptx_bytes, slide_index=s_idx)
                except Exception:
                    pptx_audit = None
        if not img.is_symlink():
            try:
                render_audit = spa.audit_slide_render_balance(img)
            except Exception:
                render_audit = None
        if pptx_audit and not pptx_audit.get('ok', True):
            has_blocking = True
        if render_audit and not render_audit.get('ok', True):
            has_blocking = True
        page_entries.append((page, pptx_audit, render_audit))
    if len(page_entries) == 1:
        _, p_aud, r_aud = page_entries[0]
        body = spa.format_audit_for_critique(p_aud, r_aud)
        return (f'Page {page_entries[0][0]} programmatic preflight:\n{body}' if body else ''), has_blocking
    return spa.format_deck_preflight(page_entries, max_chars=2400), has_blocking


_ACTIVE_CRITIQUE = threading.local()


class DesignCritique:
    def __init__(self, cfg, job, *, tick=None, trajectory=None, reporter=None, art_session=None):
        self.cfg = cfg; self.job = Path(job).resolve(strict=True)
        self.tick = tick; self.trajectory = trajectory; self.reporter = reporter
        self.folder = self.job / 'design-critique'
        self.lock = threading.Lock(); self.started = 0; self.ready = []
        self.repair_bonus = 0
        self.art_session = art_session
        self.condition = threading.Condition(self.lock)
        self.pending = deque()
        self.threads = self.pending
        self.next_ticket = self.serving_ticket = 0
        self.closed = False
        self.submitted_pages = set()
        receipts = list(self.folder.glob('*.json'))
        self.previous = len(receipts)
        for path in receipts:
            pages = _read_object(self.job, path.relative_to(self.job)).get('pages')
            if isinstance(pages, list):
                self.submitted_pages.update(p for p in pages if type(p) is int and p > 0)

    def scheduled_checkpoints(self):
        brief = design_director.read_director_brief(self.job) or {}
        if not brief.get('critique_checkpoints'):
            return []
        total = _read_object(self.job, 'request.json').get('pages')
        return design_director.normalize_checkpoints(brief['critique_checkpoints'], total)

    def due_checkpoint(self, next_page_number):
        checkpoints = self.scheduled_checkpoints()
        with self.lock:
            return next((cp for cp in checkpoints if cp['after_page'] < next_page_number
                         and not self.submitted_pages.issuperset(cp['pages'])), None)

    def _call_limit(self, checkpoints):
        with self.lock:
            hard_cap = self.cfg.get('design_critique_hard_cap')
            if type(hard_cap) is int and hard_cap >= 0:
                return max(hard_cap, self.previous) + self.repair_bonus
            # A recovered task may already have receipts for an earlier repair's bonus call.
            return max(int(self.cfg.get('design_critique_max_calls', MAX_CALLS)),
                       len(checkpoints), self.previous) + self.repair_bonus

    def grant_repair_call(self):
        with self.lock:
            self.repair_bonus += 1

    def _prior_fix_now_summary(self, *, max_chars=1600) -> str:
        fixes = []
        for path in sorted(self.folder.glob('*.json'), key=lambda p: (p.stat().st_mtime_ns, p.name)):
            receipt = _read_object(self.job, path.relative_to(self.job))
            pages = ', '.join(map(str, receipt.get('pages') or []))
            lines = [line.replace('**', '').strip().lstrip('#').strip()
                     for line in str(receipt.get('critique') or '').splitlines()]
            heading_pattern = r'^[-*]?\s*FIX_NOW\b\s*[:：-]?\s*(.*)'
            fallback = not any(re.match(heading_pattern, line, re.I) for line in lines)
            collecting = after_ahead_tip = False
            for line in lines:
                page = re.match(r'^[-*]?\s*PAGE\s+(\d+)\b', line, re.I)
                listed_fix = collecting and re.match(r'^[-*]\s*PAGE\s+\d+[:：]\s*\S', line, re.I)
                if page and not listed_fix:
                    pages = page[1]
                    collecting = after_ahead_tip = False
                elif re.match(r'^[-*]?\s*(?:AHEAD_TIP|VERDICT|DECK DIRECTION)\b', line, re.I):
                    collecting = False
                    after_ahead_tip = bool(re.match(r'^[-*]?\s*AHEAD_TIP\b', line, re.I))
                heading = re.match(heading_pattern, line, re.I)
                if heading:
                    collecting = True
                    item = heading[1]
                elif collecting and re.match(r'^(?:[-*]|\d+[.)、])\s*', line):
                    item = line
                elif fallback and not after_ahead_tip and re.match(r'^\d+[.)、]\s+\S', line):
                    item = line
                else:
                    if line:
                        collecting = False
                    continue
                item = re.sub(r'^(?:[-*]|\d+[.)、])\s*', '', item).strip()
                if item and not re.fullmatch(r'(?:none|无)[.。!]?', item, re.I):
                    fixes.append(f'Page {pages}: {item}' if pages else item)
        return '\n'.join(dict.fromkeys(fixes))[:max_chars]

    def specs(self):
        reviewer = ('the task’s art director in the ongoing session'
                    if self.art_session is not None and self.art_session.can_serve(self.cfg, 'critique')
                    else 'a fresh reviewer')
        return [{'type': 'function', 'name': TOOL, 'description': (
            f'Art-director critique of rendered pages by {reviewer}. Pass task-local render images and '
            'optionally real reference examples of this genre. By default it runs in the background and returns at once: '
            'keep working, and the finished instructions arrive with your next pptx_page_design_context result (or the '
            'next study or critique call). Follow the director checkpoint groups when scheduled: submit all listed '
            'renders in page order, continue after async submission, and use wait=true on the final group to '
            'collect pending feedback. '
            f'At most {self._call_limit(self.scheduled_checkpoints())} requests per task.'),
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['images'], 'properties': {
                'images': {'type': 'array', 'minItems': 1, 'maxItems': MAX_IMAGES, 'items': {'type': 'string'},
                           'description': 'Task-relative paths of page renders, in page order.'},
                'pages': {'type': 'array', 'items': {'type': 'integer'},
                          'description': 'Page numbers of those renders. Pass these when reviewing a subset so the critic receives the matching design sheets.'},
                'reference_images': {'type': 'array', 'maxItems': 3, 'items': {'type': 'string'},
                                     'description': 'Optional task-relative images of real examples to compare against.'},
                'wait': {'type': 'boolean', 'description': 'Override the checkpoint mode. True also collects pending background feedback.'}}}}]

    def deliver(self):
        """Finished background critiques not yet handed to the author, as one text block."""
        with self.lock:
            return self._take_ready()

    def _take_ready(self):
        """Caller holds the lock while draining the one-shot feedback queue."""
        ready, self.ready = self.ready, []
        running = len(self.threads)
        if not ready:
            return ''
        ids = []
        blocks = []
        for entry in ready:
            if isinstance(entry, tuple) and len(entry) == 2:
                cid, block = entry
                if cid:
                    ids.append(cid)
                blocks.append(block)
            else:
                blocks.append(entry)
        if ids:
            record(self.trajectory, 'emit', 'design_critique.delivered',
                   {'ids': ids, 'delivery': 'background_piggyback'})
        text = '\n\n'.join(blocks)
        tail = f' {running} more critique(s) still running.' if running else ''
        return ('ART DIRECTOR CRITIQUE (arrived in the background; apply with edit_objects and render the affected '
                'pages again):' + tail + '\n\n' + text)

    @staticmethod
    def reply(ok, text):
        return {'success': ok, 'contentItems': [{'type': 'inputText', 'text': text}]}

    def _image(self, name):
        path = (self.job / name).resolve(strict=True)
        if not path.is_relative_to(self.job) or path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
            raise ValueError(f'{name}: use a task-local PNG/JPEG/WebP file')
        return path

    def _reference_applications(self, pages):
        outline = outline_pages(self.job)
        numbers = {outline[p - 1]['id']: p for p in pages if 1 <= p <= len(outline)}
        plan = _read_object(self.job, 'decision-plan.json')
        applications = []
        refs = plan.get('references')
        if not isinstance(refs, list):
            return applications
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            targets = set()
            apps = ref.get('applications')
            for app in apps if isinstance(apps, list) else ():
                if isinstance(app, dict) and isinstance(app.get('pages'), list):
                    targets.update(numbers[p] for p in app['pages'] if isinstance(p, str) and p in numbers)
            applications.append((ref, sorted(targets)))
        return applications

    def _registered_references(self, pages=None, *, applications=None):
        if applications is None:
            applications = self._reference_applications(pages or [])
        matching, fallback = [], []
        for ref, targets in applications:
            if ref.get('inspection') != 'local_image' or not isinstance(ref.get('evidence'), str):
                continue
            try:
                path = self._image(ref['evidence'])
            except (OSError, ValueError):
                continue
            group = matching if targets else fallback
            if path not in group:
                group.append(path)
        return (matching or fallback)[:3]

    def _borrowing_principles(self, applications):
        synthesis = _read_object(self.job, 'design-study/synthesis.json')
        if synthesis:
            references = synthesis.get('references') or {}
            pages = {page for _, targets in applications for page in targets}
            rows = []
            for ref, targets in applications:
                receipt = next((references[path] for field in ('evidence', 'source')
                                if isinstance(ref.get(field), str)
                                and (path := os.path.normpath(ref[field].replace('\\', '/'))) in references), {})
                if targets and receipt.get('take'):
                    rows.append({'id': ref.get('id'), 'pages': targets,
                                 **{k: receipt[k] for k in ('take', 'leave', 'why_it_works', 'adaptation',
                                                           'recipes', 'files', 'page_job') if k in receipt}})
            report = {'deck_synthesis': synthesis.get('deck_synthesis', {}),
                      'page_recipes': [r for r in synthesis.get('page_recipes', [])
                                       if not pages or r.get('page') in pages],
                      'sources': synthesis.get('sources', {}), 'references': rows}
            return 'APPLIED BORROWING PARTS:\n' + json.dumps(report, ensure_ascii=False) + '\n\n'
        receipts = _read_object(self.job, 'design-study/migrate.json')
        def key(path):
            return os.path.normpath(path.replace('\\', '/')) if isinstance(path, str) else None
        by_path = {key(path): row for path, row in receipts.items() if isinstance(row, dict)}
        rows = []
        for ref, targets in applications:
            if not targets:
                continue
            receipt = by_path.get(key(ref.get('evidence'))) or by_path.get(key(ref.get('source'))) or {}
            principle, distance = receipt.get('principle'), ref.get('distance')
            if not isinstance(principle, str) or not principle.strip():
                continue
            migrations = receipt.get('migrations')
            migration = next((m.get('page') for m in migrations if isinstance(m, dict) and m.get('distance') == distance),
                             None) if isinstance(migrations, list) else None
            rows.append({'id': ref.get('id'), 'pages': targets, 'distance': distance, 'principle': principle,
                         'migration_page': migration, 'evidence': ref.get('evidence')})
        return 'APPLIED BORROWING PRINCIPLES:\n' + json.dumps(rows, ensure_ascii=False) + '\n\n' if rows else ''

    def handle(self, params):
        args = params.get('arguments') or {}
        schedule = self.scheduled_checkpoints()
        wait = args.get('wait')
        try:
            images = [self._image(n) for n in args.get('images') or []][:MAX_IMAGES]
            references = [self._image(n) for n in args.get('reference_images') or []][:3]
            if not images:
                raise ValueError('Pass at least one rendered page image.')
            pages = args.get('pages', list(range(1, len(images) + 1)))
            if (not isinstance(pages, list) or len(pages) != len(images)
                    or any(type(p) is not int or p < 1 for p in pages) or len(set(pages)) != len(pages)):
                raise ValueError('Pass one distinct positive page number for each submitted render.')
        except (OSError, ValueError, TypeError) as error:
            reply = self.reply(False, str(error))
        else:
            checkpoint = next((cp for cp in schedule if cp['pages'] == sorted(pages)), None)
            if wait is None:
                wait = (checkpoint['mode'] == 'sync' if checkpoint else
                        self.cfg.get('critique_sync_early_pages', False) and any(p in (1, 2) for p in pages))
            reply = self._submit(images, references, pages, wait, self._call_limit(schedule),
                                 checkpoint['focus'] if checkpoint else '')
        return self._collect_background(reply) if wait else reply

    def _submit(self, images, references, pages, wait, limit, focus):
        def background():
            with self.condition:
                self.condition.wait_for(lambda: self.closed or ticket == self.serving_ticket)
                if self.closed:
                    try:
                        self.pending.remove(thread)
                    except ValueError:
                        pass
                    self.condition.notify_all()
                    return
            text = None
            _ACTIVE_CRITIQUE.last_id = None
            try:
                reply = self._run(images, references, pages, None, report=False, checkpoint_focus=focus,
                                  call_number=call_number)
                text = reply['contentItems'][0]['text']
            except Exception as error:  # a failed critique must never break authoring
                text = f'Critique of pages {pages} failed ({type(error).__name__}); continue with your own render check.'
            finally:
                cid = getattr(_ACTIVE_CRITIQUE, 'last_id', None)
                _ACTIVE_CRITIQUE.last_id = None
                with self.condition:
                    if text is not None:
                        self.ready.append((cid, f'[pages {", ".join(map(str, pages))}]\n' + text))
                    try:
                        self.pending.remove(thread)
                    except ValueError:
                        pass
                    self.serving_ticket += 1
                    self.condition.notify_all()

        deadline = time.monotonic() + BACKGROUND_WAIT_SECONDS
        while True:
            with self.lock:
                if self.closed:
                    return self.reply(False, 'Design critique closed for this task.')
                if self.previous + self.started >= limit:
                    return self.reply(False, 'Design critique limit reached for this task; apply the earlier instructions.')
                if wait or len(self.pending) < 2:
                    if not wait:
                        ticket = self.next_ticket
                        thread = threading.Thread(target=background, name='pptx-design-critique', daemon=True)
                        try:
                            thread.start()
                        except RuntimeError as error:
                            return self.reply(False, f'Could not start background critique: {error}. Retry submission.')
                        self.next_ticket += 1
                        self.pending.append(thread)
                        earlier = self._take_ready()
                    self.started += 1
                    call_number = self.previous + self.started
                    self.submitted_pages.update(pages)
                    break
                oldest = self.pending[0]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return self.reply(False, 'Background critique queue is full. Retry when a critique finishes.')
            oldest.join(timeout=remaining)
        if not wait:
            return self.reply(True, (earlier + '\n\n' if earlier else '') + f'Critique of pages {pages} started in the background. '
                              'Keep working; its instructions will arrive with your next page context, study or critique call.')
        # Drain queued background groups strictly before running the sync critique so wait=true never overtakes earlier groups.
        with self.lock:
            queued = tuple(self.pending)
        for thread in queued:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        with self.lock:
            if self.closed:
                return self.reply(False, 'Design critique closed for this task.')
        return self._run(images, references, pages, self.tick, checkpoint_focus=focus, call_number=call_number)

    def _collect_background(self, reply):
        with self.lock:
            pending = tuple(self.threads)
        deadline = time.monotonic() + BACKGROUND_WAIT_SECONDS
        for thread in pending:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        with self.lock:
            earlier = self._take_ready()
            remaining = len(self.threads)
        if earlier:
            reply['contentItems'][0]['text'] = earlier + '\n\n' + reply['contentItems'][0]['text']
        if remaining:
            reply['contentItems'][0]['text'] += f'\n{remaining} background critique(s) still pending after the wait.'
        return reply

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
            pending = tuple(self.pending)
        deadline = time.monotonic() + BACKGROUND_WAIT_SECONDS
        for thread in pending:
            thread.join(timeout=max(0, deadline - time.monotonic()))

    def _upcoming_pages(self, pages):
        outline = outline_pages(self.job)
        brief = design_director.read_director_brief(self.job) or {}
        blueprint = brief.get('page_blueprint')
        planned = {row['page']: row for row in blueprint if isinstance(row, dict) and type(row.get('page')) is int
                   } if isinstance(blueprint, list) else {}
        rows = []
        for n in range(max(pages) + 1, max(pages) + 4):
            slide = outline[n - 1] if n <= len(outline) else {}
            design = planned.get(n, {})
            if slide or design:
                row = {'page': n, 'role': design.get('role') or slide.get('role') or slide.get('kind'),
                       'title': slide.get('title') or design.get('title'),
                       'intent': design.get('intent') or slide.get('summary')}
                rows.append({key: value for key, value in row.items() if value})
        return json.dumps(rows, ensure_ascii=False) if rows else ''

    def _run(self, images, references, pages, tick, report=True, *, checkpoint_focus='', call_number=1):
        hard_cap = self.cfg.get('design_critique_hard_cap')
        single_page = len(pages) == 1 and type(hard_cap) is int and hard_cap >= 0
        request = json.loads(read_scoped(self.job, 'request.json', 200000))
        brief = json.dumps({k: request.get(k) for k in ('title', 'brief', 'style', 'pages', 'language') if request.get(k)},
                           ensure_ascii=False)[:6000]
        language = {'zh-CN': 'Simplified Chinese'}.get(request.get('language'), 'the deck language')
        ident = uuid.uuid4().hex; started = time.monotonic()
        record(self.trajectory, 'emit', 'design_critique.request', {'id': ident, 'images': [str(p.relative_to(self.job)) for p in images]})
        if self.reporter and report:
            self.reporter.event('working', 'Design critique of the first rendered pages', state='started', category='review')
        applications = self._reference_applications(pages)
        if not references:
            references = self._registered_references(pages, applications=applications)
        with tempfile.TemporaryDirectory(prefix='pptx-critique-') as temp:
            work = Path(temp).resolve()
            copies = []; copies_source = []
            for i, path in enumerate(images + references):
                target = work / f'{i:02d}{path.suffix.lower()}'; shutil.copyfile(path, target); copies.append(target)
                copies_source.append((path, target.name))
            observed = []
            if self.trajectory is not None:
                try:
                    for page, source, staged in zip(pages, images, copies[:len(images)]):
                        with staged.open('rb') as stream:
                            observed.append({'page': page, 'source_path': source.relative_to(self.job).as_posix(),
                                             'sha256': hashlib.file_digest(stream, 'sha256').hexdigest()})
                except OSError:
                    record(self.trajectory, 'gap', 'critique_input_hash_unavailable', ident)
            ref_text = (f'Judge the first {len(images)} page image(s) independently with the remaining '
                        'reference images hidden, then inspect those references.\n\n') if references else ''
            if references:
                ref_text += 'Reference images in attachment order: ' + json.dumps(
                    [str(p.relative_to(self.job)) for p in references], ensure_ascii=False) + '.\n\n'
            style = ''
            try:
                deck = json.loads(read_scoped(self.job, 'deck-style.json', 20000))
                style = ('The designer\'s deck-style.json: register ' + str(deck.get('register')) + ', colours '
                         + json.dumps(deck.get('colors'), ensure_ascii=False)
                         + ((', planned rhythm ' + json.dumps(deck['rhythm'], ensure_ascii=False)) if isinstance(deck.get('rhythm'), dict) else '')
                         + ((', graphic devices ' + json.dumps(deck['devices'], ensure_ascii=False)) if isinstance(deck.get('devices'), dict) else '')
                         + '. Point out pages that drift from it.\n\n')
            except (OSError, ValueError):
                pass
            deck_plan = audience_check = ''
            try:
                saved = read_deck_plan(self.job)
                if saved:
                    deck_plan = ('The author\'s occasion and audience sheet (deck-plan.json):\n'
                                 + json.dumps({field: saved.get(field) for field in (
                                     'occasion', 'audience', 'feeling', 'expectations', 'wrong_looks')}, ensure_ascii=False)
                                 + '\n\n')
                    audience_check = ('In the first sentence of "DECK DIRECTION", answer based only on the attached rendered pages whether the deck '
                                      'makes this audience feel the intended feeling, shows what is in expectations, and falls into '
                                      'any of wrong_looks. ')
            except (OSError, ValueError):
                pass
            plans = ''
            try:
                saved = read_page_plans(self.job)
                if saved:
                    outline = outline_pages(self.job)
                    selected = {n: saved[outline[n - 1]['id']] for n in pages[:len(images)]
                                if type(n) is int and 1 <= n <= len(outline) and outline[n - 1]['id'] in saved}
                    if selected:
                        plans = ('Saved design sheets by slide number:\n' + json.dumps(selected, ensure_ascii=False)
                                 + '\nKeep GLANCE based on the picture alone. In the existing critique for each page '
                                   'with a visual_idea, answer whether visual_idea is actually visible in the image '
                                   'and name the visual evidence.\n\n')
            except (OSError, ValueError):
                pass
            spec_blocks = []
            for n in pages[:len(images)]:
                if type(n) is not int or n < 1:
                    continue
                spec_rel = f'waves/slide-p{n:02d}-spec.md'
                try:
                    raw_spec = read_scoped(self.job, spec_rel, 24000).decode('utf-8', errors='replace').strip()
                except (OSError, ValueError):
                    continue
                if raw_spec:
                    spec_blocks.append(f'--- Slide {n:02d} ({spec_rel}) ---\n{raw_spec[:6000]}')
            if spec_blocks:
                plans += (
                    'Approved per-slide build spec(s) (check EVERY concrete graphic device and Done checklist item '
                    'against the rendered pixels; if any planned device is missing, flattened, or replaced with an '
                    'unapproved shortcut, list it explicitly under FIX_NOW):\n'
                    + '\n\n'.join(spec_blocks) + '\n\n'
                )
            from font_assets import deployment_defaults
            fonts = deployment_defaults()
            effective_focus = checkpoint_focus
            preflight_text, has_blocking_preflight = _run_preflight_audit(self.job, images, pages, folder=self.folder)
            if preflight_text:
                effective_focus = (effective_focus + '\n' + preflight_text).strip() if effective_focus else preflight_text
            prior_needs_high = False
            if len(images) == 1 and len(pages) == 1 and self.folder.is_dir():
                target_page = pages[0]
                prior_same = sum(
                    1 for path in self.folder.glob('*.json')
                    if _read_object(self.job, path.relative_to(self.job)).get('pages') == [target_page]
                )
                prior_needs_high = _prior_needs_high_critique(self.folder, self.job, target_page)
                if prior_same >= 1:
                    verify_note = (
                        'VERIFICATION-ONLY PASS (Round 2+ for this single slide): Check strictly whether earlier '
                        'FIX_NOW hard defects (overlap, clipping, contrast, missing functional structure, AI-taste tells, '
                        'empty quadrant voids, or [PROGRAMMATIC HARD DEFECT] findings) are ACTUALLY resolved in the pixels. '
                        'If ANY hard defect or programmatic blocking issue remains, keep it in FIX_NOW; otherwise output `FIX_NOW: None`.'
                    )
                    effective_focus = (effective_focus + '\n' + verify_note).strip() if effective_focus else verify_note
            common = dict(pages='pages ' + ', '.join(map(str, pages)), references=ref_text, language=language,
                style=style, plans=plans,
                fonts=f"defaults {fonts['east_asian']} for Chinese and {fonts['latin']} for Latin, DengXian and Arial for display",
                checkpoint_focus=('CHECKPOINT FOCUS:\n' + effective_focus + '\n\n') if effective_focus else '',
                borrowing_principles=self._borrowing_principles(applications))
            text = backend = None
            # A second model's eye (2026-11-21): the configured critique model answers when
            # available; the author backend is the fallback.
            import claude_vision
            answer = None
            session_answer = False
            verify = (single_page and call_number >= 2 and not has_blocking_preflight and not prior_needs_high
                      and 'critique_verify' in (self.cfg.get('model_slots') or {})
                      and claude_vision.available(self.cfg, 'critique_verify'))
            director = design_director.format_director_brief_for_prompt(self.job)
            director_brief = ('Art director brief (design-brief.json):\n' + director + '\n\n') if director else ''
            if not verify and self.art_session is not None and self.art_session.can_serve(self.cfg, 'critique'):
                session_images = copies
                session_common = common
                collage_mode = len(images) >= 2
                if collage_mode:
                    page_copies, ref_copies = copies[:len(images)], copies[len(images):]
                    if ref_copies:
                        session_common = {**common, 'references': 'Judge the labeled PAGE tiles first. Reference images follow: '
                                          + json.dumps([str(p.relative_to(self.job)) for p in references], ensure_ascii=False)}
                    if len(ref_copies) >= 2:
                        ref_copies = build_labeled_collages(
                            [(f'REF {i}', path) for i, path in enumerate(ref_copies, 1)], work, prefix='critique-refs')
                        session_common = {**common, 'references': 'After the independent canvas review, inspect the final reference tiles in order: ' +
                                          json.dumps([str(p.relative_to(self.job)) for p in references], ensure_ascii=False)}
                    session_images = build_labeled_collages(
                        [(f'PAGE {n}', p) for n, p in zip(pages, page_copies)], work, prefix='critique-pages',
                        cols=3 if len(page_copies) > 4 else 2) + ref_copies
                    if (getattr(self.art_session, 'config', None) or {}).get('adapter') == 'codex_cli':
                        # The standard collage prompt asks agy to open files. Codex receives the pixels directly.
                        collage_mode = False
                        session_common = {**session_common, 'references':
                            'Inspect every labeled PAGE N tile in the attached collages. ' + session_common['references']}
                try:
                    timeout = _critique_timeout(self.cfg)
                    with self.art_session.lock:
                        if self.art_session.has_director_brief is not True:
                            session_common = {**session_common, 'checkpoint_focus':
                                f'TASK REQUIREMENTS:\n{brief}\n\n' + deck_plan + director_brief
                                + audience_check + '\n\n' + session_common['checkpoint_focus']}
                        prompt = design_prompts.build_persistent_critique_prompt(
                            **session_common, upcoming_pages=self._upcoming_pages(pages), collage_mode=collage_mode,
                            unclosed_fixes=self._prior_fix_now_summary())
                        answer = self.art_session.ask(prompt, session_images, timeout=timeout, stage='critique')
                        if answer is not None and not str(answer.get('text') or '').strip():
                            record(self.trajectory, 'emit', 'design_critique.empty',
                                   {'id': ident, 'source': 'session', 'seconds': answer.get('seconds')})
                            answer = None
                        session_answer = answer is not None
                except claude_vision.ClaudeUnavailable as error:
                    record(self.trajectory, 'emit', 'design_critique.session_fallback', {'id': ident, 'reason': str(error)})
            if answer is None:
                prompt = design_prompts.build_critique_prompt(**common, brief=brief, deck_plan=deck_plan, audience_check=audience_check,
                    director_brief=director_brief)
                for slot in (('critique_verify', 'critique') if verify else ('critique',)):
                    if slot == 'critique' and not claude_vision.available(self.cfg, slot):
                        continue
                    try:
                        answer = claude_vision.ask(self.cfg, prompt, copies, slot=slot, timeout=_critique_timeout(self.cfg),
                                                   trajectory=self.trajectory, stage='critique')
                        if answer is not None and not str(answer.get('text') or '').strip():
                            record(self.trajectory, 'emit', 'design_critique.empty',
                                   {'id': ident, 'source': 'slot', 'seconds': answer.get('seconds')})
                            answer = None
                    except claude_vision.ClaudeUnavailable as error:
                        record(self.trajectory, 'emit', 'design_critique.fallback', {'id': ident, 'reason': str(error)})
                    if answer is not None:
                        break
            if answer is not None:
                candidate_text = str(answer.get('text') or '')[:20000]
                if candidate_text.strip():
                    text, backend = candidate_text, str(answer.get('adapter') or 'claude') + ':' + answer['model']
                    record(self.trajectory, 'emit', 'design_critique.claude', {'id': ident, 'usage': answer.get('usage'),
                                                                               'seconds': answer.get('seconds')})
                else:
                    record(self.trajectory, 'emit', 'design_critique.empty',
                           {'id': ident, 'source': 'claude', 'seconds': answer.get('seconds')})
        if text is None:
          with tempfile.TemporaryDirectory(prefix='pptx-critique-gpt-') as temp:
            work = Path(temp).resolve()
            for path in copies_source:
                shutil.copyfile(path[0], work / path[1])
            copies = [work / name for _, name in copies_source]
            config = task_configuration(work, web_search='disabled')
            config['model'] = self.cfg.get('default_model', DEFAULT_TASK_MODEL)
            # Runs in the background, so a deeper look costs the author no waiting.
            config['model_reasoning_effort'] = self.cfg.get('critique_reasoning_effort', 'high')
            from model_slots import pin_codex_session
            pin_codex_session(self.cfg, config)
            from model_backend import apply_service_tier
            apply_service_tier(config, self.cfg, task_only=True)
            meter = self.cfg.get('_usage_ledger')
            usage = {'on_usage': meter.codex_sink(self.cfg.get('_usage_stage', 'author') + '.design_critique', config['model'],
                                                  service_tier=config.get('service_tier'))} if meter else {}
            with AppServer(cwd=work, config=config, tick=tick, **usage) as server:
                thread = server.start_thread()['thread']['id']
                turn = server.start_turn(thread, prompt, images=copies)['id']
                result = server.wait_turn(thread, turn, timeout=300)
                if result.get('status') != 'completed':
                    return self.reply(False, 'Design critique did not complete; continue with your own render check.')
                text = str(server.result_text(thread, turn) or '')[:20000]
                if not text.strip():
                    record(self.trajectory, 'emit', 'design_critique.empty', {'id': ident, 'source': 'gpt'})
                    return self.reply(False, 'Design critique returned empty feedback; retry or inspect the render directly.')
            backend = 'gpt:' + config['model']
        self.folder.mkdir(exist_ok=True)
        receipt = {'pages': pages, 'critique': text, 'backend': backend, 'seconds': round(time.monotonic() - started, 1)}
        write_plan_file(self.folder, f'{ident}.json', json.dumps(receipt, ensure_ascii=False, indent=1).encode('utf-8'))
        _ACTIVE_CRITIQUE.last_id = ident
        mode = 'sync' if report else 'background'
        record(self.trajectory, 'emit', 'design_critique.result', {'id': ident, 'pages': pages, 'chars': len(text),
               'mode': mode, 'images': observed, 'text_ref': record(self.trajectory, 'text_ref', text)})
        if report:
            record(self.trajectory, 'emit', 'design_critique.delivered', {'ids': [ident], 'delivery': 'sync'})
        if self.reporter and report:
            self.reporter.event('edited', 'Design critique returned', state='completed', category='review')
        prefix = 'ART DIRECTOR CRITIQUE\n\n' if session_answer and report else ''
        feedback = (prefix + text + '\n\nApply these instructions (edit_objects, then render and check again); carry '
                    'deck-direction changes into all later pages.')
        if (single_page and call_number == 1 and self.cfg.get('wave_slide_critique_stop_on_pass', True)
                and _round_one_passed(text)):
            feedback += ('\n\n[HOST] Round-1 visual critique passed with no blocking defects; apply any tiny polish '
                         'if desired and finish without calling design_critique a second time.')
        return self.reply(True, feedback)
