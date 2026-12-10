"""Background image generation, independent visual QA, and bounded retries."""
import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import uuid

from PIL import Image

import claude_vision
import spot_art
from assets import AssetImporter
from auxiliary_tools import AuxiliaryTools
from font_assets import publish, scoped
from progress import read_scoped
from trajectory import record
from trajectory_artifacts import directory_lock

TOOL = 'pptx_generate_checked_image'
DEFAULT_MAX_RETRIES = 2
DEFAULT_MAX_IMAGES = 6
DEFAULT_MAX_PHOTO_IMAGES = 2
MAX_IMAGES_CAP = 16
MAX_CONCURRENT = 2
MAX_PNG = 20 * 1024 * 1024
MAX_PNG_PIXELS = 4096 * 4096
ACTIVE = {'queued', 'generating', 'reviewing'}
NOTIFIABLE = {'ready', 'needs_fallback', 'failed'}
STYLES = ('photorealistic', 'editorial_illustration', 'spot_art', 'custom_backdrop')
SPOT_GRIDS = ('1x1', '2x2')
ID = r'[0-9a-f]{32}'
REFERENCE = r'^assets/[^/]+\.png$'
QA_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['passed', 'subject_match', 'realism_verdict', 'mood_match', 'tells', 'fix', 'fallback_plan'],
    'properties': {
        'passed': {'type': 'boolean'},
        'subject_match': {'type': 'string', 'enum': ['exact', 'partial', 'mismatch']},
        'realism_verdict': {'type': 'string', 'enum': ['convincing', 'some_tells', 'obviously_generated', 'style_fit']},
        'mood_match': {'type': 'string', 'enum': ['coherent', 'slight_drift', 'clashes']},
        'tells': {'type': 'array', 'maxItems': 8, 'items': {'type': 'string', 'maxLength': 180}},
        'fix': {'type': 'string', 'maxLength': 600},
        'fallback_plan': {'type': 'string', 'maxLength': 500},
    },
}
GEN_TEXT = {'request': (1, 4000), 'subject_requirement': (1, 400), 'deck_mood': (0, 400), 'page_id': (1, 64)}
GEN_OPTIONS = {*GEN_TEXT, 'style_mode', 'spot_grid', 'reference_files', 'max_retries'}


class _Cancelled(RuntimeError):
    pass


def _bounded(cfg, key, default, *, upper=None):
    value = cfg.get(key, default)
    limit = default if upper is None else upper
    return max(0, min(value, limit)) if type(value) is int else default


def _checked_png(data):
    if not AssetImporter.valid_png(data):
        raise ValueError('Generation requires a valid PNG of at most 20 MB')
    with io.BytesIO(data) as stream, Image.open(stream, formats=('PNG',)) as image:
        if image.width * image.height > MAX_PNG_PIXELS:
            raise ValueError(f'PNG exceeds pixel limit ({image.width}x{image.height})')
        image.verify()
    with io.BytesIO(data) as stream, Image.open(stream, formats=('PNG',)) as image:
        if image.width * image.height > MAX_PNG_PIXELS:
            raise ValueError(f'PNG exceeds pixel limit ({image.width}x{image.height})')
        image.load()
    return data


def _check_review(value):
    if not isinstance(value, dict) or value.keys() != QA_SCHEMA['properties'].keys():
        raise ValueError('Review did not match the QA schema')
    for name, spec in QA_SCHEMA['properties'].items():
        field = value[name]
        if spec['type'] == 'boolean':
            valid = type(field) is bool
        elif spec['type'] == 'array':
            valid = (isinstance(field, list) and len(field) <= spec['maxItems']
                     and all(isinstance(tell, str) and len(tell) <= spec['items']['maxLength'] for tell in field))
        else:
            valid = isinstance(field, str) and (field in spec['enum'] if 'enum' in spec
                                                 else len(field) <= spec['maxLength'])
        if not valid:
            raise ValueError(f'Review returned an invalid {name}')
    return deepcopy(value)


def _passed(review, style):
    realism = ('convincing',) if style == 'photorealistic' else ('convincing', 'style_fit')
    return (review['passed'] is True and review['subject_match'] == 'exact'
            and review['realism_verdict'] in realism and review['mood_match'] != 'clashes')


def _candidate_rank(attempt, style):
    review = attempt['qa']
    realism = {'obviously_generated': 0, 'style_fit': 0, 'some_tells': 1, 'convincing': 2}
    if style != 'photorealistic':
        realism['style_fit'] = 2
    return ({'mismatch': 0, 'partial': 1, 'exact': 2}[review['subject_match']],
            realism[review['realism_verdict']],
            {'clashes': 0, 'slight_drift': 1, 'coherent': 2}[review['mood_match']], attempt['attempt'])


class SharedImageQuota:
    """Thread-safe whole-deck counter capping total and photorealistic AI generation across parallel workers."""

    def __init__(self, limit, *, photo_limit=None):
        self.limit = max(0, int(limit))
        self.photo_limit = None if photo_limit is None else max(0, int(photo_limit))
        self.used = 0
        self.photo_used = 0
        self.lock = threading.Lock()

    def reserve(self, style_mode='photorealistic'):
        with self.lock:
            if self.used >= self.limit:
                return False
            if style_mode == 'photorealistic' and self.photo_limit is not None and self.photo_used >= self.photo_limit:
                return False
            self.used += 1
            if style_mode == 'photorealistic':
                self.photo_used += 1
            return True

    def release(self, style_mode='photorealistic'):
        with self.lock:
            if self.used > 0:
                self.used -= 1
            if style_mode == 'photorealistic' and self.photo_used > 0:
                self.photo_used -= 1

    def restore_usage(self, used: int, photo_used: int) -> None:
        """Seed counters from persisted per-page receipts when resuming a wave run."""
        with self.lock:
            self.used = max(self.used, max(0, int(used)))
            self.photo_used = max(self.photo_used, max(0, int(photo_used)))


class ImageQABroker:
    """Callbacks for offline use: generator(request, reference_files) -> PNG path,
    and reviewer(prompt, image_path, schema) -> QA dict or a slot-like structured reply.
    Callback reference paths are relative to the job, and image_path is a Path.
    """

    def __init__(self, cfg, job, *, importer=None, tick=None, trajectory=None, reporter=None,
                 art_session=None, generator=None, reviewer=None, shared_quota=None):
        self.cfg, self.job = cfg, Path(job).resolve(strict=True)
        self.importer, self.tick, self.trajectory, self.reporter = importer, tick, trajectory, reporter
        self.art_session, self.generator, self.reviewer = art_session, generator, reviewer
        self.shared_quota = shared_quota
        self.max_retries = _bounded(cfg, 'image_qa_max_retries', DEFAULT_MAX_RETRIES)
        self.max_images = _bounded(cfg, 'image_qa_max_images', DEFAULT_MAX_IMAGES, upper=MAX_IMAGES_CAP)
        self.max_photo_images = _bounded(cfg, 'image_qa_max_photo_images', DEFAULT_MAX_PHOTO_IMAGES, upper=MAX_IMAGES_CAP)
        self.lock = threading.RLock()
        self.jobs, self.running = {}, {}
        self.closed = False
        self._restore()
        self.pool = ThreadPoolExecutor(max_workers=MAX_CONCURRENT, thread_name_prefix='pptx-image-qa')

    def specs(self):
        identifier = {'type': 'string', 'pattern': '^' + ID + '$'}
        return [{'type': 'function', 'name': TOOL,
                 'description': ('Generate one task-specific image in the background and review subject accuracy, '
                                 'realism and mood. Submit and continue working. Use status, get, or cancel with '
                                 'the returned IDs. The review can prompt up to two redraws.'),
                 'inputSchema': {
                     'type': 'object', 'additionalProperties': False, 'required': ['action'],
                     'properties': {
                         'action': {'type': 'string', 'enum': ['submit', 'status', 'get', 'cancel']},
                         **{key: {'type': 'string', 'minLength': low, 'maxLength': high}
                            for key, (low, high) in GEN_TEXT.items()},
                         'style_mode': {'type': 'string', 'enum': list(STYLES), 'default': STYLES[0]},
                         'spot_grid': {'type': 'string', 'enum': list(SPOT_GRIDS), 'default': SPOT_GRIDS[0]},
                         'reference_files': {'type': 'array', 'maxItems': 3,
                                             'items': {'type': 'string', 'pattern': REFERENCE}},
                         'max_retries': {'type': 'integer', 'minimum': 0, 'maximum': DEFAULT_MAX_RETRIES},
                         'id': identifier,
                         'ids': {'type': 'array', 'minItems': 1, 'maxItems': 12, 'items': identifier},
                     },
                     'if': {'properties': {'action': {'const': 'submit'}}},
                     'then': {'required': ['request', 'subject_requirement'],
                              'not': {'anyOf': [{'required': ['id']}, {'required': ['ids']}]}},
                     'else': {'oneOf': [{'required': ['id']}, {'required': ['ids']}]},
                 }}]

    def _write_json(self, name, value):
        publish(self.job, name, (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode())

    @staticmethod
    def _summary(row, *, excerpts=False):
        result = {key: row.get(key) for key in ('id', 'page_id', 'state', 'selected_file', 'best_candidate', 'error')}
        if excerpts:
            result.update(request_excerpt=row.get('request', '')[:160],
                          subject_excerpt=row.get('subject_requirement', '')[:160])
        if row['state'] == 'unreviewed':
            result['selected_file'] = None
            result['best_candidate'] = None
            result['unreviewed_blocked'] = True
        elif row.get('cutout_files'):
            result['cutout_files'] = list(row['cutout_files'])
        return {**result, 'status': row['state'], 'attempt_count': len(row['attempts'])}

    def snapshot_summary(self) -> list[dict]:
        """Return detached summaries of the broker's current jobs."""
        with self.lock:
            return [self._summary(row, excerpts=True) for row in self.jobs.values()]

    def cancel_pending(self) -> list[dict]:
        """Cancel active jobs and return the complete post-cancellation snapshot."""
        with self.lock:
            pending = [ident for ident, row in self.jobs.items() if row['state'] in ACTIVE]
            for ident in pending:
                self._cancel(ident)
            return self.snapshot_summary()

    def _write_index(self):
        self._write_json('image-qa/index.json', {'version': 1, 'jobs': [self._summary(row) for row in self.jobs.values()]})

    def _save(self, row):
        scoped(self.job, 'image-qa/index.json')
        self._write_json(f"image-qa/{row['id']}.json", row)
        self.jobs[row['id']] = row
        self._write_index()

    def _restore(self):
        directory = scoped(self.job, 'image-qa')
        interrupted = []
        if not directory.exists():
            return
        for path in sorted(directory.iterdir()):
            if path.suffix != '.json' or not re.fullmatch(ID, path.stem):
                continue
            row = json.loads(read_scoped(self.job, f'image-qa/{path.name}', 128 * 1024))
            if not isinstance(row, dict) or row.get('id') != path.stem or not isinstance(row.get('attempts'), list):
                raise ValueError(f'Invalid image QA receipt {path.name}')
            self.jobs[path.stem] = row
            if row['state'] in ACTIVE:
                interrupted.append({**row, 'state': 'failed', 'error': 'Image QA was interrupted before completion'})
        for row in interrupted:
            self._save(row)
        # The per-job receipts remain authoritative if the index write was interrupted.
        if self.jobs and not interrupted:
            self._write_index()

    @staticmethod
    def _reply(ok, value, previews=()):
        items = [{'type': 'inputText', 'text': json.dumps(value, ensure_ascii=False)}]
        items.extend({'type': 'inputImage', 'imageUrl': 'data:image/jpeg;base64,' + base64.b64encode(image).decode()}
                     for image in previews)
        return {'success': ok, 'contentItems': items}

    def _submit_args(self, args):
        if args.keys() - GEN_OPTIONS - {'action'}:
            raise ValueError('Invalid submit arguments')
        values = {}
        for key, (low, high) in GEN_TEXT.items():
            value = args.get(key, '')
            if key == 'page_id' and key not in args:
                continue
            if not isinstance(value, str) or not low <= len(value) <= high or (low and not value.strip()):
                raise ValueError(f'Invalid {key}')
            values[key] = value
        style = args.get('style_mode', STYLES[0])
        retries = args.get('max_retries', self.max_retries)
        references = args.get('reference_files', [])
        if style not in STYLES or type(retries) is not int or not 0 <= retries <= DEFAULT_MAX_RETRIES:
            raise ValueError('Invalid style mode or retry count')
        spot_grid = args.get('spot_grid', SPOT_GRIDS[0])
        if 'spot_grid' in args and style != 'spot_art':
            raise ValueError('spot_grid is only supported when style_mode is spot_art')
        if spot_grid not in SPOT_GRIDS:
            raise ValueError('Invalid spot_grid (use 1x1 or 2x2)')
        if (not isinstance(references, list) or len(references) > 3
                or any(not isinstance(path, str) or not re.fullmatch(REFERENCE, path) for path in references)
                or len(set(references)) != len(references)):
            raise ValueError('Use up to three distinct task-local assets/*.png references')
        extra = {'spot_grid': spot_grid} if style == 'spot_art' else {}
        return {**values, 'style_mode': style, **extra, 'max_retries': retries, 'reference_files': references[:]}

    def _submit(self, args):
        values = self._submit_args(args)
        with self.lock:
            if self.closed:
                raise ValueError('Image QA broker is closed')
            style = values['style_mode']
            if len(self.jobs) >= self.max_images:
                raise ValueError(f'Image QA task limit reached ({self.max_images} per deck)')
            if style == 'photorealistic' and self.max_photo_images is not None:
                photo_count = sum(
                    1 for item in self.jobs.values()
                    if item.get('style_mode', 'photorealistic') == 'photorealistic'
                    and not item.get('quota_released')
                )
                if photo_count >= self.max_photo_images:
                    raise ValueError(
                        f'Photorealistic AI image limit reached ({self.max_photo_images} per deck). '
                        'Use open_images for real photography (people, engineering, hardware, landscapes), '
                        "or submit style_mode='spot_art' / 'custom_backdrop' / 'editorial_illustration'."
                    )
            has_photo_cap = type(getattr(self.shared_quota, 'photo_limit', None)) is int
            reserved = (
                self.shared_quota.reserve(style) if has_photo_cap else self.shared_quota.reserve()
            ) if self.shared_quota is not None else True
            if not reserved:
                if (style == 'photorealistic' and has_photo_cap
                        and self.shared_quota.photo_used >= self.shared_quota.photo_limit):
                    raise ValueError(
                        f'Shared deck photorealistic AI limit reached ({self.shared_quota.photo_limit} per deck). '
                        'Use open_images for real photography (people, engineering, hardware, landscapes), '
                        "or submit style_mode='spot_art' / 'custom_backdrop' / 'editorial_illustration'."
                    )
                raise ValueError(f'Shared deck Image QA task limit reached ({self.shared_quota.limit} per deck)')
            ident = uuid.uuid4().hex
            row = {**values, 'id': ident, 'state': 'queued', 'attempts': [],
                   'delivered': False, 'quota_released': False}
            try:
                self._save(row)
            except Exception:
                if ident in self.jobs:
                    self._cancel(ident)
                elif self.shared_quota is not None:
                    if has_photo_cap:
                        self.shared_quota.release(style)
                    else:
                        self.shared_quota.release()
                raise
            stop = threading.Event()
            future = self.pool.submit(self._run, ident, values, stop)
            self.running[ident] = (future, stop)
            future.add_done_callback(lambda _: self._forget(ident))
            record(self.trajectory, 'emit', 'image_qa.submitted', self._summary(row))
            return self._reply(True, self._summary(row))

    def _forget(self, ident):
        with self.lock:
            self.running.pop(ident, None)

    def _cancel(self, ident):
        with self.lock:
            row = self.jobs[ident]
            if row['state'] not in ACTIVE:
                return row
            unstarted_queued = (row['state'] == 'queued'
                                and not row['attempts'] and not row.get('quota_released'))
            release = self.shared_quota is not None and unstarted_queued
            cancelled = {**row, 'state': 'cancelled', 'quota_released': bool(unstarted_queued or row.get('quota_released'))}
            running = self.running.get(ident)
            if running:
                running[1].set()
            try:
                self._save(cancelled)
            finally:
                # A job receipt may persist even if rewriting the derived index fails.
                if release and self.jobs[ident] is cancelled:
                    if type(getattr(self.shared_quota, 'photo_limit', None)) is int:
                        self.shared_quota.release(row.get('style_mode', 'photorealistic'))
                    else:
                        self.shared_quota.release()
                if running:
                    running[0].cancel()
            return cancelled

    @staticmethod
    def _check_stop(stop):
        if stop.is_set():
            raise _Cancelled('Image QA cancelled')

    def _make_request(self, values, previous):
        style = values['style_mode']
        prefix = ''
        if style == 'spot_art':
            if values.get('spot_grid') == '2x2':
                prefix = (
                    'Create ONE square 1:1 isolated spot-graphic sprite sheet arranged in a clean 2x2 grid '
                    'on a completely flat, uniform pure solid white #FFFFFF background. Zero grid lines, '
                    'zero dividing borders, zero boxes, zero cast shadows, zero text or letters anywhere. '
                    'Keep wide >=18% pure-white empty margins between all 4 items and around outer edges '
                    'so each item sits cleanly inside its own quadrant. All 4 items must share one unified style.\n'
                )
            else:
                prefix = (
                    'Create ONE single isolated spot graphic, badge, or physical specimen centered on a '
                    'completely flat, uniform pure solid white #FFFFFF background with generous >=15% '
                    'pure-white margin on all sides. Zero background scenery, zero border/box, zero floor '
                    'cast shadow, zero text or letters anywhere.\n'
                )
        elif style == 'custom_backdrop':
            prefix = (
                'Create ONE full-bleed 16:9 custom editorial background texture or atmospheric light field '
                'with calm, low-clutter negative space suitable for crisp foreground slide typography. '
                'Zero text, zero letters, zero logos, zero people, zero watermarks.\n'
            )
        text = (f"{prefix}{values['request']}\nRequired subject: {values['subject_requirement']}\n"
                f"Visual medium: {style}. Generate exactly ONE single PNG image. No text or watermarks in the image.")
        if values['deck_mood']:
            text += f"\nDeck mood: {values['deck_mood']}"
        if previous:
            tells = '\n'.join('- ' + tell for tell in previous['tells'])
            text += (f"\nCreate a fresh version. Prior QA: subject {previous['subject_match']}, "
                     f"realism {previous['realism_verdict']}, mood {previous['mood_match']}. "
                     f"Correct these visible problems:\n{tells}\nRedraw instructions: {previous['fix']}")
        return text

    def _read_generated(self, path):
        path = Path(path)
        if not path.is_absolute():
            return read_scoped(self.job, path, MAX_PNG)
        # The trusted callback may return an external temporary file. Preserve
        # no-follow traversal for the portion below the known host temp root.
        roots = (self.job, Path(tempfile.gettempdir()), Path('/tmp'))
        for root in roots:
            real_root = root.resolve()
            for alias in (root, real_root):
                if path.is_relative_to(alias):
                    return read_scoped(real_root, path.relative_to(alias), MAX_PNG)
        raise ValueError('Generator must return a task-local or temporary PNG path')

    def _generate_default(self, request, references, stop):
        with tempfile.TemporaryDirectory(prefix='pptx-image-qa-') as temp:
            stage = Path(temp).resolve(strict=True)
            (stage / 'assets').mkdir()
            for path in references:
                publish(stage, path, _checked_png(read_scoped(self.job, path, MAX_PNG)))
            tool = AuxiliaryTools(self.cfg, stage, tick=lambda: self._check_stop(stop),
                                  trajectory=self.trajectory, reporter=self.reporter)
            result = tool.handle({'tool': 'pptx_generate_image',
                                  'arguments': {'request': request, 'reference_files': references}})
            self._check_stop(stop)
            raw = result['contentItems'][0]['text']
            if not result['success']:
                raise ValueError(raw[:300])
            outputs = []
            for item in json.loads(raw)['files']:
                name = item.get('file', '')
                relative = name if name.startswith('assets/') else 'assets/' + name
                if re.fullmatch(REFERENCE, relative):
                    data = read_scoped(stage, relative, MAX_PNG)
                    if item.get('sha256') and hashlib.sha256(data).hexdigest() != item['sha256']:
                        raise ValueError('Generated PNG differs from its import receipt')
                    outputs.append(data)
            if not outputs:
                raise ValueError('Generator returned no task-local PNG')
            return outputs

    def _review_slot(self):
        configured = self.cfg.get('model_slots') or {}
        if 'image_qa' in configured and claude_vision.available(self.cfg, 'image_qa'):
            return 'image_qa'
        return 'critique'

    def _review_timeout(self):
        raw = self.cfg.get('image_qa_timeout_seconds', 240)
        try:
            value = int(raw) if raw is not None and type(raw) is not bool else 240
        except (TypeError, ValueError, OverflowError):
            value = 240
        return max(30, min(600, value))

    def _review_default(self, prompt, image):
        slot = self._review_slot()
        timeout = self._review_timeout()
        if slot == 'critique' and self.art_session is not None and self.art_session.can_serve(self.cfg, 'critique'):
            try:
                return self.art_session.ask(prompt, [image], schema=QA_SCHEMA, stage='image_qa', timeout=timeout)
            except claude_vision.ClaudeUnavailable:
                pass
        if not claude_vision.available(self.cfg, slot):
            raise claude_vision.ClaudeUnavailable(f'No {slot} slot available')
        return claude_vision.ask(self.cfg, prompt, [image], QA_SCHEMA, timeout=timeout, slot=slot,
                                 trajectory=self.trajectory, stage='image_qa')

    def _review(self, values, draft, data):
        photo_rules = ''
        if values['style_mode'] == 'photorealistic':
            photo_rules = (
                'Treat smeared oil-paint brushstrokes, waxy or plastic CGI highlights, a strong frame-wide '
                'orange-green or warm amber movie-poster color cast, and rows of completely blank, unlettered '
                'book spines or packaging as visible artificial tells. If any is visible, cite it in tells, '
                'rate realism some_tells or obviously_generated by severity, and set passed=false.\n'
            )
        elif values['style_mode'] == 'spot_art':
            grid_note = ('Check that all 4 items occupy cleanly separated quadrants with wide pure-white gaps, '
                         'zero dividing lines/boxes, and one cohesive art style. '
                         if values.get('spot_grid') == '2x2' else 'Check that the single object is cleanly centered with pure-white surround. ')
            photo_rules = (
                'This is an isolated spot graphic/icon/specimen intended for automatic white-background cutout. '
                + grid_note +
                'Verify a flat uniform pure-white #FFFFFF surround, zero drop shadows/grey gradients/stray text, '
                'and zero clipped edges. Use style_fit for crisp editorial illustrations or convincing for macro specimens.\n'
            )
        elif values['style_mode'] == 'custom_backdrop':
            photo_rules = (
                'This is a custom full-bleed slide background texture or atmosphere. Verify calm visual hierarchy '
                'with generous copy-safe contrast space, rich natural material/light quality, and zero stray text, '
                'logos, watermarks, or distracting central clutter. Use style_fit or convincing when appropriate.\n'
            )
        prompt = (
            'Inspect the supplied generated image. Judge only visible evidence. Compare the exact required '
            'subject (including shape, objects and relationships), the requested medium, and the deck tone. '
            'For a photograph, look for synthetic lighting, implausible materials, anatomy, geometry and '
            'overprocessed color. For an editorial illustration, judge whether its medium is coherent and '
            'the subject is clear. Require exact subject accuracy and explain specific visible tells. On every '
            'failed result give concrete redraw instructions and a concrete alternative for this subject. '
            'A partial or mismatched subject, unsuitable realism verdict, or clashing mood is a failed result. '
            'Describe the framing and medium of an illustration or print, the exact object or detail to isolate, '
            'or the elements of a typography-led layout.\n'
            f'{photo_rules}'
            f"Brief: {values['request']}\nRequired subject: {values['subject_requirement']}\n"
            f"Medium: {values['style_mode']}\nDeck mood: {values['deck_mood'] or 'unspecified'}"
        )
        if self.reviewer is not None:
            answer = self.reviewer(prompt, self.job / draft, deepcopy(QA_SCHEMA))
        else:
            with tempfile.TemporaryDirectory(prefix='pptx-image-qa-review-') as temp:
                image = Path(temp) / 'candidate.png'
                image.write_bytes(data)
                answer = self._review_default(prompt, image)
        if isinstance(answer, dict) and 'structured' in answer:
            answer = answer['structured']
        review = _check_review(answer)
        if values['style_mode'] == 'photorealistic' and review['realism_verdict'] in ('some_tells', 'obviously_generated'):
            review['passed'] = False
        return review

    def _prepare_publish(self, ident, attempt, *, style_mode='photorealistic', spot_grid='1x1'):
        data = read_scoped(self.job, attempt['file'], MAX_PNG)
        if hashlib.sha256(data).hexdigest() != attempt['sha256']:
            raise ValueError('Reviewed PNG changed before publication')
        if style_mode == 'spot_art':
            cutouts = spot_art.process_spot_sheet(data, grid=spot_grid)
            if len(cutouts) == 1 and spot_grid == '1x1':
                return [(f"generated-qa-{ident[:8]}-v{attempt['attempt']}.png", cutouts[0])]
            return [(f"generated-qa-{ident[:8]}-v{attempt['attempt']}-{idx}.png", body)
                    for idx, body in enumerate(cutouts, 1)]
        return [(f"generated-qa-{ident[:8]}-v{attempt['attempt']}.png", data)]

    def _commit_publish(self, items, *, style_mode='photorealistic'):
        assets = scoped(self.job, 'assets')
        assets.mkdir(mode=0o700, exist_ok=True)
        with directory_lock(assets):
            try:
                index = json.loads(read_scoped(self.job, 'assets/index.json', 2 * 1024 * 1024))
            except FileNotFoundError:
                index = {'images': []}
            if not isinstance(index, dict) or not isinstance(index.get('images'), list):
                raise ValueError('Invalid task asset index')
            images = index['images']
            qa_jobs = set()
            existing_names = set()
            for item in images:
                if isinstance(item, dict) and isinstance(item.get('file'), str):
                    existing_names.add(item['file'])
                    m = re.fullmatch(r'(generated-qa-[0-9a-f]{8})-v[1-3](?:-[1-4])?\.png', item['file'])
                    if m:
                        qa_jobs.add(m.group(1))
            if len(qa_jobs) >= self.max_images:
                raise ValueError('Image QA publication limit reached')
            new_entries = []
            relatives = []
            for name, body in items:
                relative = 'assets/' + name
                if name in existing_names or scoped(self.job, relative).exists():
                    raise ValueError('Image QA asset already exists')
                digest = hashlib.sha256(body).hexdigest()
                entry = {'file': name, 'sha256': digest, 'source': 'built-in image generation'}
                publish(self.job, relative, body)
                new_entries.append(entry)
                relatives.append(relative)
            self._write_json('assets/index.json', {**index, 'images': [*images, *new_entries]})
            if self.importer is not None:
                for entry in new_entries:
                    self.importer.imported[entry['file']] = entry
        return (relatives[0], relatives) if style_mode == 'spot_art' else (relatives[0], [])

    def _publish_final(self, ident, attempt, *, style_mode='photorealistic', spot_grid='1x1'):
        items = self._prepare_publish(ident, attempt, style_mode=style_mode, spot_grid=spot_grid)
        return self._commit_publish(items, style_mode=style_mode)

    def _run(self, ident, values, stop):
        previous = None
        draft_budget = values['max_retries'] + 1
        draft_count = 0
        try:
            while draft_count < draft_budget:
                with self.lock:
                    self._check_stop(stop)
                    self._save({**self.jobs[ident], 'state': 'generating'})
                request = self._make_request(values, previous)
                refs = values['reference_files'][:]
                if self.generator is None:
                    raw_batch = self._generate_default(request, refs, stop)
                else:
                    for reference in refs:
                        _checked_png(read_scoped(self.job, reference, MAX_PNG))
                    raw_out = self.generator(request, refs)
                    raw_paths = raw_out if isinstance(raw_out, (list, tuple)) else [raw_out]
                    raw_batch = [self._read_generated(p) for p in raw_paths]
                if not raw_batch:
                    raise ValueError('Generator returned no task-local PNG')
                remaining = draft_budget - draft_count
                batch = raw_batch[:remaining]
                if len(raw_batch) > remaining:
                    # Reject surplus beyond the strict per-job draft ceiling after keeping up to budget.
                    overflow_note = f'Generator emitted {len(raw_batch)} PNGs with {remaining} draft slot(s) left; capped at {draft_budget}.'
                else:
                    overflow_note = None
                for raw_data in batch:
                    data = _checked_png(raw_data)
                    draft_count += 1
                    draft = f'image-qa/drafts/{ident}-attempt-{draft_count}.png'
                    attempt = {'attempt': draft_count, 'file': draft, 'sha256': hashlib.sha256(data).hexdigest(), 'qa': None}
                    with self.lock:
                        self._check_stop(stop)
                        if scoped(self.job, draft).exists():
                            raise ValueError('Image QA draft already exists')
                        publish(self.job, draft, data)
                        row = self.jobs[ident]
                        self._save({**row, 'state': 'reviewing', 'attempts': [*row['attempts'], attempt]})
                    self._check_stop(stop)
                    try:
                        review = self._review(values, draft, data)
                    except (claude_vision.ClaudeUnavailable, OSError, ValueError) as error:
                        with self.lock:
                            self._check_stop(stop)
                            self._save({**self.jobs[ident], 'state': 'unreviewed', 'error': str(error)[:300]})
                        return
                    previous = review
                    passed = _passed(review, values['style_mode'])
                    with self.lock:
                        self._check_stop(stop)
                        row = self.jobs[ident]
                        attempts = [*row['attempts'][:-1], {**attempt, 'qa': review, 'passed': passed}]
                        self._save({**row, 'attempts': attempts})
                    if passed:
                        prepared = self._prepare_publish(
                            ident, attempts[-1], style_mode=values['style_mode'],
                            spot_grid=values.get('spot_grid', '1x1'))
                        with self.lock:
                            self._check_stop(stop)
                            row = self.jobs[ident]
                            selected, cutouts = self._commit_publish(prepared, style_mode=values['style_mode'])
                            extra = {'cutout_files': cutouts} if cutouts else {}
                            self._save({**row, 'state': 'ready', 'selected_file': selected, **extra})
                        return
                    if draft_count >= draft_budget:
                        best = max(attempts, key=lambda entry: _candidate_rank(entry, values['style_mode']))
                        prepared = self._prepare_publish(
                            ident, best, style_mode=values['style_mode'],
                            spot_grid=values.get('spot_grid', '1x1'))
                        with self.lock:
                            self._check_stop(stop)
                            row = self.jobs[ident]
                            selected, cutouts = self._commit_publish(prepared, style_mode=values['style_mode'])
                            extra = {'cutout_files': cutouts} if cutouts else {}
                            error = overflow_note or (None if review['fallback_plan'].strip() else 'Critique did not supply a fallback plan')
                            self._save({**row, 'state': 'needs_fallback', 'best_candidate': selected, **extra,
                                        'best_attempt': best['attempt'], 'tells': review['tells'],
                                        'fallback_plan': review['fallback_plan'], 'error': error})
                        return
        except _Cancelled:
            return
        except Exception as error:
            with self.lock:
                if not stop.is_set():
                    self._save({**self.jobs[ident], 'state': 'failed', 'error': str(error)[:300] or type(error).__name__})

    def _thumbnail(self, row):
        cutouts = row.get('cutout_files') or []
        if cutouts and row['state'] != 'unreviewed':
            try:
                pngs = [read_scoped(self.job, p, MAX_PNG) for p in cutouts[:4]]
                return spot_art.render_cutout_preview_jpeg(pngs, max_edge=900)
            except (OSError, ValueError):
                pass
        path = row.get('selected_file') or row.get('best_candidate')
        if path is None and row['state'] == 'unreviewed' and row['attempts']:
            path = row['attempts'][-1]['file']
        if path is None:
            return None
        try:
            data = read_scoped(self.job, path, MAX_PNG)
            with io.BytesIO(data) as source, Image.open(source, formats=('PNG',)) as image:
                image.thumbnail((900, 900))
                if 'A' in image.getbands() or 'transparency' in image.info:
                    rgba = image.convert('RGBA')
                    rgb = Image.alpha_composite(Image.new('RGBA', rgba.size, (234, 234, 234, 255)), rgba).convert('RGB')
                else:
                    rgb = image.convert('RGB')
                with rgb, io.BytesIO() as out:
                    rgb.save(out, 'JPEG', quality=87)
                    return out.getvalue()
        except (OSError, ValueError):
            return None

    def handle(self, params):
        args = params.get('arguments')
        if params.get('tool') != TOOL or params.get('namespace') is not None:
            return self._reply(False, {'error': 'Unsupported image QA tool'})
        if self.cfg.get('_single_codex'):
            return self._reply(False, {'error': 'Image generation is disabled in single-Codex mode'})
        if self.cfg.get('_customer_funded') or (self.cfg.get('_model_profile') or {}).get('customer_funded'):
            return self._reply(False, {'error': 'Image generation is unavailable in customer-funded mode'})
        if not isinstance(args, dict):
            return self._reply(False, {'error': 'Invalid image QA arguments'})
        if self.tick is not None:
            self.tick()
        action = args.get('action')
        try:
            if action == 'submit':
                return self._submit(args)
            if action not in ('status', 'get', 'cancel') or args.keys() - {'action', 'id', 'ids'}:
                raise ValueError('Use submit, status, get or cancel')
            if ('ids' in args) == ('id' in args):
                raise ValueError('Provide either id or ids')
            ids = args['ids'] if 'ids' in args else [args['id']]
            if (not isinstance(ids, list) or not 1 <= len(ids) <= 12
                    or any(not isinstance(ident, str) or not re.fullmatch(ID, ident) for ident in ids)):
                raise ValueError('Provide 1–12 valid image QA IDs')
            with self.lock:
                unknown = [ident for ident in ids if ident not in self.jobs]
                if unknown:
                    raise ValueError('Unknown image QA IDs: ' + ', '.join(unknown))
                if action == 'cancel':
                    for ident in ids:
                        self._cancel(ident)
                rows = [deepcopy(self.jobs[ident]) for ident in ids]
            if action == 'get':
                previews = [image for row in rows if (image := self._thumbnail(row))]
                payload_jobs = []
                for row in rows:
                    item = {**row, 'status': row['state'], 'unreviewed_blocked': row['state'] == 'unreviewed'}
                    if item['unreviewed_blocked']:
                        item['selected_file'] = None
                        item['best_candidate'] = None
                        item['warning'] = (
                            'QA review failed or timed out; raw draft is blocked from silent delivery. '
                            'Prefer a verified real photo via open_images before considering any fallback.'
                        )
                    payload_jobs.append(item)
                return self._reply(True, {'jobs': payload_jobs}, previews)
            return self._reply(True, {'jobs': [self._summary(row) for row in rows]})
        except (OSError, ValueError) as error:
            return self._reply(False, {'error': str(error)[:400]})

    def deliver(self):
        """Drain completed, undelivered jobs as a text block with one line per job."""
        with self.lock:
            lines = []
            for row in list(self.jobs.values()):
                state = row['state']
                if state not in NOTIFIABLE or row['delivered']:
                    continue
                detail = row.get('fallback_plan') or row.get('selected_file') or row.get('error') or ''
                lines.append(f"Image QA {row['id']} {state}: {' '.join(detail.split())}")
                self._save({**row, 'delivered': True})
            return '\n'.join(lines)

    def close(self):
        try:
            with self.lock:
                self.closed = True
                for _, stop in self.running.values():
                    stop.set()
                self.cancel_pending()
        finally:
            self.pool.shutdown(wait=True, cancel_futures=True)
