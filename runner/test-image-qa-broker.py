"""Exercise async image QA and task-local publication entirely offline."""
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import claude_vision
from assets import AssetImporter
from image_qa_broker import ImageQABroker, QA_SCHEMA, SharedImageQuota, TOOL


def response(reply):
    return json.loads(reply['contentItems'][0]['text'])


def report(**changes):
    return {'passed': True, 'subject_match': 'exact', 'realism_verdict': 'convincing',
            'mood_match': 'coherent', 'tells': ['A visibly conical crown'],
            'fix': 'Use clearly squared-off tree crowns under soft side light.',
            'fallback_plan': 'Use a two-tone woodcut crop of one square canopy above the sidewalk.',
            **changes}


def png(path, color='cadetblue', size=(1200, 600)):
    with Image.new('RGB', size, color) as image:
        image.save(path, 'PNG')
    return path


class ImageQATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.job = self.temp / 'job'
        self.job.mkdir()
        (self.job / 'assets').mkdir()
        self.existing = {'images': [{'file': 'provided.png', 'sha256': 'before', 'source': 'user'}],
                         'extra': 'preserve'}
        self.index = self.job / 'assets/index.json'
        self.index.write_text(json.dumps(self.existing))
        self.input = png(self.job / 'assets/provided.png')
        self.generated = []
        self.reviewed = []

    def broker(self, cfg=None, **options):
        broker = ImageQABroker(cfg or {}, self.job, **options)
        self.addCleanup(broker.close)
        return broker

    def invoke(self, broker, action, **args):
        return broker.handle({'tool': TOOL, 'arguments': {'action': action, **args}})

    def submit(self, broker, **args):
        data = {'request': 'Wide documentary view of a Cairo street, generous left margin',
                'subject_requirement': 'Cubic tree crowns', 'deck_mood': 'Muted, warm documentary film',
                'page_id': 'opening', **args}
        reply = self.invoke(broker, 'submit', **data)
        self.assertTrue(reply['success'], response(reply))
        self.assertEqual(response(reply)['state'], 'queued')
        return response(reply)['id']

    def wait(self, broker, ident):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            row = response(self.invoke(broker, 'status', id=ident))['jobs'][0]
            if row['state'] not in ('queued', 'generating', 'reviewing'):
                return row
            time.sleep(0.01)
        self.fail('Image QA did not reach a terminal state')

    def get(self, broker, ident):
        reply = self.invoke(broker, 'get', id=ident)
        return reply, response(reply)['jobs'][0]

    def generate(self, request, refs):
        self.generated.append((request, refs))
        if len(self.generated) % 2 == 0:
            return png(self.temp / f'temp-{len(self.generated)}.png', 'chocolate')
        path = f'assets/input-{len(self.generated)}.png'
        png(self.job / path)
        return path

    def review(self, prompt, path, schema):
        self.assertTrue(path.is_file())
        self.assertEqual(schema, QA_SCHEMA)
        self.assertIn('Cubic tree crowns', prompt)
        self.assertIn('Muted, warm documentary film', prompt)
        self.reviewed.append(path)
        return report()

    def test_retry_requires_subject_realism_and_mood_and_keeps_both_drafts(self):
        verdicts = iter((report(subject_match='partial'), report()))

        def review(prompt, path, schema):
            self.review(prompt, path, schema)
            return next(verdicts)

        importer = AssetImporter(self.job)
        broker = self.broker(generator=self.generate, reviewer=review, importer=importer)
        ident = self.submit(broker, reference_files=['assets/provided.png'])
        self.assertEqual(self.wait(broker, ident)['state'], 'ready')
        reply, row = self.get(broker, ident)
        self.assertEqual([attempt['passed'] for attempt in row['attempts']], [False, True])
        self.assertIn('A visibly conical crown', self.generated[1][0])
        self.assertIn('clearly squared-off', self.generated[1][0])
        self.assertEqual(self.generated[0][1], ['assets/provided.png'])
        selected = f'assets/generated-qa-{ident[:8]}-v2.png'
        self.assertEqual(row['selected_file'], selected)
        for n, attempt in enumerate(row['attempts'], 1):
            self.assertEqual(attempt['file'], f'image-qa/drafts/{ident}-attempt-{n}.png')
            self.assertTrue((self.job / attempt['file']).is_file())
        self.assertEqual((self.job / selected).read_bytes(), self.reviewed[1].read_bytes())
        index = json.loads(self.index.read_text())
        self.assertEqual(index['extra'], self.existing['extra'])
        self.assertEqual(index['images'][0], self.existing['images'][0])
        self.assertEqual(index['images'][1], importer.imported[Path(selected).name])
        self.assertEqual(len(index['images']), 2)
        self.assertIn(f'{ident} ready', broker.deliver())
        self.assertEqual(broker.deliver(), '')
        prefix, encoded = reply['contentItems'][1]['imageUrl'].split(',', 1)
        self.assertEqual(prefix, 'data:image/jpeg;base64')
        with io.BytesIO(base64.b64decode(encoded)) as stream, Image.open(stream) as image:
            self.assertEqual((image.format, image.size), ('JPEG', (900, 450)))

    def test_three_failures_publish_best_and_return_last_gemini_fallback(self):
        verdicts = iter((report(passed=False, mood_match='slight_drift'),
                         report(subject_match='partial'),
                         report(realism_verdict='some_tells', mood_match='clashes', tells=['Color clashes'],
                                fallback_plan='Show the hands pruning a square crown, cropped below the skyline.')))
        broker = self.broker(generator=self.generate, reviewer=lambda *_: next(verdicts))
        ident = self.submit(broker)
        self.assertEqual(self.wait(broker, ident)['state'], 'needs_fallback')
        reply, row = self.get(broker, ident)
        self.assertEqual(len(row['attempts']), 3)
        self.assertEqual(row['best_attempt'], 1)
        self.assertTrue(row['best_candidate'].endswith('-v1.png'))
        self.assertEqual(row['tells'], ['Color clashes'])
        self.assertIn('hands pruning', row['fallback_plan'])
        self.assertEqual(len(reply['contentItems']), 2)
        self.assertIn('hands pruning', broker.deliver())
        self.assertEqual(len(list((self.job/'image-qa/drafts').glob('*.png'))), 3)
        self.assertEqual(len(list((self.job/'assets').glob('generated-qa-*.png'))), 1)

    def test_illustration_style_fit_is_allowed_but_photograph_style_fit_fails(self):
        source = report(realism_verdict='style_fit')
        broker = self.broker(generator=self.generate, reviewer=lambda *_: source)
        ill = self.submit(broker, style_mode='editorial_illustration', max_retries=0)
        self.assertEqual(self.wait(broker, ill)['state'], 'ready')
        photo = self.submit(broker, max_retries=0)
        self.assertEqual(self.wait(broker, photo)['state'], 'needs_fallback')

    def test_photorealistic_review_calls_out_artificial_materials_color_and_blank_spines(self):
        review = Mock(side_effect=[report(realism_verdict='some_tells'), report(realism_verdict='obviously_generated'),
                                   report(realism_verdict='style_fit')])
        broker = self.broker(generator=self.generate, reviewer=review)
        for verdict in ('some_tells', 'obviously_generated'):
            ident = self.submit(broker, max_retries=0)
            self.assertEqual(self.wait(broker, ident)['state'], 'needs_fallback')
            _, row = self.get(broker, ident)
            checked = row['attempts'][0]['qa']
            self.assertEqual((checked['realism_verdict'], checked['passed']), (verdict, False))
            prompt, _, schema = review.call_args.args
            self.assertEqual(schema, QA_SCHEMA)
            for rule in ('oil-paint brushstrokes', 'waxy or plastic CGI highlights', 'orange-green or warm amber',
                         'unlettered book spines or packaging', 'set passed=false'):
                self.assertIn(rule, prompt)
        illustration = self.submit(broker, max_retries=0, style_mode='editorial_illustration')
        self.assertEqual(self.wait(broker, illustration)['state'], 'ready')
        self.assertNotIn('oil-paint brushstrokes', review.call_args.args[0])

    def test_unavailable_or_invalid_qa_keeps_first_draft_and_never_redraws(self):
        with patch('image_qa_broker.claude_vision.available', return_value=False):
            broker = self.broker(generator=self.generate)
            ident = self.submit(broker)
            self.assertEqual(self.wait(broker, ident)['state'], 'unreviewed')
        self.assertEqual(len(self.generated), 1)
        self.assertEqual(len(self.get(broker, ident)[0]['contentItems']), 2)
        self.assertEqual(json.loads(self.index.read_text()), self.existing)
        broker.close()
        invalid = self.broker(generator=self.generate, reviewer=lambda *_: report(passed=1))
        ident = self.submit(invalid)
        self.assertEqual(self.wait(invalid, ident)['state'], 'unreviewed')
        self.assertTrue(self.wait(invalid, ident).get('unreviewed_blocked'))
        got = self.get(invalid, ident)[1]
        self.assertTrue(got['unreviewed_blocked'])
        self.assertIsNone(got['selected_file'])
        self.assertIn('blocked', got.get('warning', ''))
        self.assertEqual(len(self.generated), 2)

    def test_image_qa_prefers_dedicated_image_qa_slot_and_timeout(self):
        cfg = {
            'model_slots': {
                'critique': {'adapter': 'agy_cli', 'model': 'gemini-4-neon-high'},
                'image_qa': {'adapter': 'agy_cli', 'model': 'gemini-4-neon-medium'},
            },
            'image_qa_timeout_seconds': 240,
        }
        seen = {}
        def fake_ask(c, prompt, images, schema, *, timeout, slot, trajectory, stage):
            seen.update(slot=slot, timeout=timeout, stage=stage)
            return {'structured': report(passed=True)}
        with patch('image_qa_broker.claude_vision.available', side_effect=lambda c, s: s in ('image_qa', 'critique')), \
             patch('image_qa_broker.claude_vision.ask', side_effect=fake_ask):
            broker = self.broker(cfg, generator=self.generate)
            ident = self.submit(broker)
            self.assertEqual(self.wait(broker, ident)['state'], 'ready')
            broker.close()
        self.assertEqual(seen, {'slot': 'image_qa', 'timeout': 240, 'stage': 'image_qa'})

    def test_default_generator_isolates_every_attempt_and_publishes_only_six(self):
        importer = AssetImporter(self.job)
        importer.imported.update({f'older-{i}': entry for i, entry in enumerate([self.existing['images'][0]] * 12)})
        roots = []
        worker_calls = []

        class FakeTools:
            def __init__(inner, cfg, job, *, tick, trajectory, reporter):
                inner.root = Path(job)
                inner.tick = tick
                roots.append(inner.root)

            def handle(inner, params):
                inner.tick()
                args = params['arguments']
                worker_calls.append(params)
                self.assertEqual(params['tool'], 'pptx_generate_image')
                self.assertEqual((inner.root / args['reference_files'][0]).read_bytes(), self.input.read_bytes())
                filename = 'provider-output.png'
                png(inner.root / 'assets' / filename, size=(30, 20))
                (inner.root / 'assets/index.json').write_text('isolated')
                return {'success': True, 'contentItems': [{'type': 'inputText',
                        'text': json.dumps({'files': [{'file': filename}]})}]}

        with patch('image_qa_broker.AuxiliaryTools', FakeTools):
            broker = self.broker({'image_qa_max_photo_images': 6}, importer=importer,
                                 reviewer=lambda *_: report(subject_match='mismatch'))
            ids = [self.submit(broker, reference_files=['assets/provided.png']) for _ in range(6)]
            rejected = self.invoke(broker, 'submit', request='Image', subject_requirement='Subject')
            self.assertFalse(rejected['success'])
            self.assertIn('limit', response(rejected)['error'])
            for ident in ids:
                self.assertEqual(self.wait(broker, ident)['state'], 'needs_fallback')
            broker.close()
        self.assertEqual(len(set(roots)), 18)
        self.assertTrue(all(path.name.startswith('pptx-image-qa-') and not path.exists() for path in roots))
        self.assertEqual(len(worker_calls), 18)
        self.assertEqual(len(list((self.job/'image-qa/drafts').glob('*.png'))), 18)
        self.assertEqual(len(list((self.job/'assets').glob('generated-qa-*.png'))), 6)
        published = json.loads(self.index.read_text())
        self.assertEqual(published['images'][0], self.existing['images'][0])
        self.assertEqual(len(published['images']), 7)
        self.assertEqual(len({entry['file'] for entry in published['images']}), 7)
        self.assertEqual(len(importer.imported), 18)
        self.assertEqual(len(response(self.invoke(broker, 'status', ids=ids))['jobs']), 6)

    def test_art_session_and_critique_fallback_use_the_strict_schema(self):
        art = Mock()
        art.can_serve.return_value = True
        art.ask.side_effect = [{'structured': report()}, claude_vision.ClaudeUnavailable('session ended')]
        with patch('image_qa_broker.claude_vision.available', return_value=True) as available, \
             patch('image_qa_broker.claude_vision.ask', return_value={'structured': report()}) as ask:
            broker = self.broker(generator=self.generate, art_session=art)
            for _ in range(2):
                ident = self.submit(broker)
                self.assertEqual(self.wait(broker, ident)['state'], 'ready')
            art.can_serve.assert_called_with(broker.cfg, 'critique')
            self.assertEqual(art.ask.call_args.kwargs['schema'], QA_SCHEMA)
            available.assert_called_once_with(broker.cfg, 'critique')
            self.assertEqual(ask.call_args.kwargs['slot'], 'critique')
            self.assertEqual(ask.call_args.args[3], QA_SCHEMA)

    def test_cancel_queued_and_active_with_two_background_workers(self):
        at_capacity = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        started = []

        def generate(request, refs):
            with lock:
                started.append(request)
                if len(started) == 2:
                    at_capacity.set()
            if not release.wait(5):
                raise TimeoutError('test barrier')
            return self.input

        broker = self.broker({'image_qa_max_photo_images': 6}, generator=generate, reviewer=lambda *_: report())
        try:
            first, second, queued = [self.submit(broker) for _ in range(3)]
            self.assertTrue(at_capacity.wait(3))
            self.assertEqual(len(started), 2)
            self.assertEqual(response(self.invoke(broker, 'status', id=queued))['jobs'][0]['state'], 'queued')
            result = self.invoke(broker, 'cancel', ids=[first, queued])
            self.assertEqual([r['state'] for r in response(result)['jobs']], ['cancelled', 'cancelled'])
        finally:
            release.set()
        self.assertEqual(self.wait(broker, second)['state'], 'ready')
        self.assertEqual(len(started), 2)
        self.assertEqual(len(list((self.job/'assets').glob('generated-qa-*.png'))), 1)

    def test_cancel_pending_refunds_only_queued_jobs_and_preserves_ready(self):
        quota = SharedImageQuota(4)
        generating, reviewing, release = threading.Event(), threading.Event(), threading.Event()

        def generate(request, refs):
            if request.startswith('Cancel while generating'):
                generating.set()
                release.wait(3)
            return self.input

        def review(prompt, *_):
            if 'Cancel after draft' in prompt:
                reviewing.set()
                release.wait(3)
            return report()

        broker = self.broker({'image_qa_max_photo_images': 6}, generator=generate, reviewer=review, shared_quota=quota)
        ready = self.submit(broker)
        self.assertEqual(self.wait(broker, ready)['state'], 'ready')
        request = 'Cancel while generating ' + '图' * 160
        subject = '树' * 170
        with patch.object(quota, 'release', wraps=quota.release) as refund:
            try:
                in_flight = self.submit(broker, request=request, subject_requirement=subject)
                drafted = self.submit(broker, request='Cancel after draft')
                self.assertTrue(generating.wait(2))
                self.assertTrue(reviewing.wait(2))
                queued = self.submit(broker, request='Cancel while queued')
                states = {row['id']: row for row in broker.snapshot_summary()}
                self.assertEqual(states[in_flight], dict(
                    id=in_flight, page_id='opening', state='generating', status='generating', attempt_count=0,
                    selected_file=None, best_candidate=None, error=None,
                    request_excerpt=request[:160], subject_excerpt=subject[:160]))
                self.assertEqual(states[drafted]['attempt_count'], 1)
                self.assertEqual(states[queued]['state'], 'queued')
                states[ready]['state'] = 'changed by caller'
                snapshot = broker.cancel_pending()
                self.assertEqual([(row['id'], row['state'], row['attempt_count']) for row in snapshot],
                                 [(ready, 'ready', 1), (in_flight, 'cancelled', 0),
                                  (drafted, 'cancelled', 1), (queued, 'cancelled', 0)])
                self.assertTrue(snapshot[0]['selected_file'])
                # Only the unstarted queued job releases its quota; dispatched generating/reviewing keep theirs.
                self.assertEqual(quota.used, 3)
                self.assertEqual(broker.cancel_pending(), snapshot)
                self.assertTrue(self.invoke(broker, 'cancel', ids=[queued, queued, in_flight, drafted, ready])['success'])
                self.assertEqual(self.wait(broker, ready)['state'], 'ready')
            finally:
                release.set()
            broker.close()
            refund.assert_called_once_with()
        self.assertTrue(self.get(broker, queued)[1]['quota_released'])
        self.assertFalse(self.get(broker, in_flight)[1]['quota_released'])
        self.assertFalse(self.get(broker, drafted)[1]['quota_released'])

    def test_cancel_refunds_once_if_only_the_derived_index_write_fails(self):
        quota = SharedImageQuota(1)
        broker = self.broker(shared_quota=quota)
        with patch.object(broker, '_run'):
            ident = self.submit(broker)
        with patch.object(broker, '_write_index', side_effect=OSError('index unavailable')):
            reply = self.invoke(broker, 'cancel', id=ident)
            self.assertFalse(reply['success'])
        self.assertEqual(quota.used, 0)
        self.assertTrue(quota.reserve())
        broker.cancel_pending()
        self.assertTrue(self.invoke(broker, 'cancel', id=ident)['success'])
        broker.close()
        self.assertEqual(quota.used, 1)

    def test_persisted_receipts_keep_quota_and_delivery_state_on_reopen(self):
        first = self.broker({'image_qa_max_images': 1}, generator=self.generate, reviewer=self.review)
        ident = self.submit(first)
        self.wait(first, ident)
        self.assertIn(ident, first.deliver())
        first.close()
        later = self.broker({'image_qa_max_images': 1}, generator=self.generate, reviewer=self.review)
        self.assertEqual(self.get(later, ident)[1]['state'], 'ready')
        self.assertEqual(later.deliver(), '')
        self.assertFalse(self.invoke(later, 'submit', request='Another image', subject_requirement='Something')['success'])
        index = json.loads((self.job/'image-qa/index.json').read_text())
        receipt = json.loads((self.job/f'image-qa/{ident}.json').read_text())
        self.assertEqual(index['jobs'][0]['id'], receipt['id'])
        self.assertTrue(receipt['delivered'])

    def test_rejects_corrupt_oversized_or_symlinked_png_and_never_reviews(self):
        corrupt = self.job/'assets/corrupt.png'
        damaged = bytearray(self.input.read_bytes())
        damaged[45] ^= 0xFF
        corrupt.write_bytes(damaged)
        oversized = self.job/'assets/oversized.png'
        with oversized.open('wb') as stream:
            stream.truncate(20 * 1024 * 1024 + 1)
        alias = self.job/'assets/link.png'
        alias.symlink_to(self.input)
        reviewer = Mock(side_effect=AssertionError('Invalid image must not be reviewed'))
        files = iter([corrupt, oversized, alias])
        broker = self.broker({'image_qa_max_photo_images': 6}, generator=lambda *_: next(files), reviewer=reviewer)
        for _ in range(3):
            ident = self.submit(broker)
            self.assertEqual(self.wait(broker, ident)['state'], 'failed')
        self.assertEqual(reviewer.call_count, 0)
        self.assertEqual(json.loads(self.index.read_text()), self.existing)
        self.assertEqual(len(broker.deliver().splitlines()), 3)

    def test_state_and_asset_paths_reject_symlink_escape(self):
        outside = self.temp / 'outside'
        outside.mkdir()
        (outside / 'index.json').write_text('untouched')
        folder = self.job / 'image-qa'
        folder.mkdir()
        (folder/'drafts').symlink_to(outside, target_is_directory=True)
        broker = self.broker(generator=lambda *_: self.input, reviewer=self.review)
        ident = self.submit(broker)
        self.assertEqual(self.wait(broker, ident)['state'], 'failed')
        self.assertEqual(list(outside.iterdir()), [outside/'index.json'])
        broker.close()
        other = self.temp / 'job-symlink'
        other.mkdir()
        (other/'image-qa').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'outside task'):
            ImageQABroker({}, other)

    def test_invalid_requests_and_funding_restrictions_do_not_start_workers(self):
        generator = Mock()
        for mode in ('_customer_funded', '_single_codex'):
            broker = self.broker({mode: True}, generator=generator)
            result = self.invoke(broker, 'submit', request='Image', subject_requirement='Subject')
            self.assertFalse(result['success'])
            self.assertRegex(response(result)['error'], r'customer-funded|single-Codex')
        broker = self.broker(generator=generator)
        for args in ({'request': 'Missing subject'}, {'request': 'Image', 'subject_requirement': 'Subject', 'max_retries': 3},
                     {'request': 'Image', 'subject_requirement': 'Subject', 'reference_files': ['assets/../escape.png']}):
            self.assertFalse(self.invoke(broker, 'submit', **args)['success'])
        self.assertFalse(self.invoke(broker, 'get', id='../index.json')['success'])
        generator.assert_not_called()
        self.assertFalse((self.job/'image-qa').exists())

    def test_configurable_max_images_honored_up_to_cap(self):
        self.assertEqual(self.broker({'image_qa_max_images': 12}).max_images, 12)
        self.assertEqual(self.broker({'image_qa_max_images': 99}).max_images, 16)
        self.assertEqual(self.broker({}).max_images, 6)

    def test_spot_art_2x2_cuts_out_and_publishes_four_transparent_assets_as_one_quota_slot(self):
        from PIL import ImageDraw

        def gen_sheet(request, refs):
            if 'Visual medium: spot_art' in request:
                self.assertIn('2x2 grid', request)
                self.assertIn('#FFFFFF', request)
            else:
                self.assertIn('custom editorial background', request)
            im = Image.new('RGB', (200, 200), (255, 255, 255))
            dr = ImageDraw.Draw(im)
            for idx, col in enumerate(((40, 60, 90), (170, 50, 40), (45, 115, 70), (140, 105, 45))):
                r, c = divmod(idx, 2)
                x0, y0 = c * 100 + 20, r * 100 + 20
                dr.rectangle([x0, y0, x0 + 60, y0 + 60], fill=col)
            out = self.temp / 'spot-sheet.png'
            im.save(out, 'PNG')
            return out

        importer = AssetImporter(self.job)
        broker = self.broker({'image_qa_max_images': 2}, generator=gen_sheet,
                             reviewer=lambda *_: report(realism_verdict='style_fit'), importer=importer)
        ident = self.submit(broker, style_mode='spot_art', spot_grid='2x2', max_retries=0)
        self.assertEqual(self.wait(broker, ident)['state'], 'ready')
        reply, row = self.get(broker, ident)
        self.assertEqual(len(row['cutout_files']), 4)
        self.assertEqual(row['selected_file'], row['cutout_files'][0])
        for rel in row['cutout_files']:
            with Image.open(self.job / rel) as cut:
                self.assertEqual(cut.mode, 'RGBA')
                self.assertEqual(cut.getpixel((0, 0))[3], 0)
        # Second job still fits in max_images=2 because the 2x2 sheet counted as 1 job!
        second = self.submit(broker, style_mode='custom_backdrop', max_retries=0)
        self.assertEqual(self.wait(broker, second)['state'], 'ready')
        self.assertEqual(len(reply['contentItems']), 2)
        # spot_grid rejected on non-spot style_mode
        bad = self.invoke(broker, 'submit', request='Backdrop', subject_requirement='Paper',
                          style_mode='custom_backdrop', spot_grid='2x2')
        self.assertFalse(bad['success'])

    def test_spot_art_cutout_runs_outside_broker_lock(self):
        entered = threading.Event()
        release = threading.Event()
        import spot_art as _sa
        real_process = _sa.process_spot_sheet

        def slow_process(*args, **kwargs):
            entered.set()
            release.wait(3.0)
            return real_process(*args, **kwargs)

        def gen_single(request, refs):
            from PIL import ImageDraw
            im = Image.new('RGB', (120, 120), (255, 255, 255))
            ImageDraw.Draw(im).ellipse([20, 20, 100, 100], fill=(160, 40, 30))
            out = self.temp / 'single-spot.png'
            im.save(out, 'PNG')
            return out

        with patch('image_qa_broker.spot_art.process_spot_sheet', side_effect=slow_process):
            broker = self.broker(generator=gen_single, reviewer=lambda *_: report(realism_verdict='style_fit'))
            ident = self.submit(broker, style_mode='spot_art', spot_grid='1x1', max_retries=0)
            self.assertTrue(entered.wait(3.0))
            # While spot cutout is in progress, status() must acquire broker.lock immediately without deadlocking!
            st = response(self.invoke(broker, 'status', id=ident))['jobs'][0]
            self.assertEqual(st['state'], 'reviewing')
            release.set()
            self.assertEqual(self.wait(broker, ident)['state'], 'ready')

    def test_split_photorealistic_quota_caps_photos_but_allows_spot_art_and_backdrops(self):
        from PIL import ImageDraw
        quota = SharedImageQuota(6, photo_limit=2)
        counter = [0]

        def gen_any(request, refs):
            counter[0] += 1
            out = self.temp / f'split-{counter[0]}.png'
            im = Image.new('RGB', (200, 200), (255, 255, 255))
            ImageDraw.Draw(im).ellipse([40, 40, 160, 160], fill=(120, 60, 40))
            im.save(out, 'PNG')
            return out

        broker = self.broker(
            {'image_qa_max_images': 6, 'image_qa_max_photo_images': 2},
            generator=gen_any,
            reviewer=lambda *_: report(realism_verdict='convincing'),
            shared_quota=quota,
        )
        p1 = self.submit(broker, style_mode='photorealistic', max_retries=0)
        p2 = self.submit(broker, style_mode='photorealistic', max_retries=0)
        # 3rd photorealistic call must be rejected with actionable open_images redirect
        blocked = self.invoke(broker, 'submit',
                              request='Wide field engineer fixing solar power grid',
                              subject_requirement='Field engineer',
                              style_mode='photorealistic', max_retries=0)
        self.assertFalse(blocked['success'])
        self.assertIn('open_images', response(blocked)['error'])
        # spot_art and custom_backdrop must still succeed cleanly under the shared deck cap
        s1 = self.submit(broker, style_mode='spot_art', max_retries=0)
        b1 = self.submit(broker, style_mode='custom_backdrop', max_retries=0)
        for ident in (p1, p2, s1, b1):
            self.assertEqual(self.wait(broker, ident)['state'], 'ready')
        self.assertEqual((quota.used, quota.photo_used), (4, 2))

        # Verify default cfg (omitting image_qa_max_photo_images) still enforces photorealistic <= 2 on a fresh job
        fresh_job = self.temp / 'job-default'
        fresh_job.mkdir()
        (fresh_job / 'assets').mkdir()
        default_broker = ImageQABroker({}, fresh_job, generator=gen_any,
                                       reviewer=lambda *_: report(realism_verdict='convincing'))
        self.addCleanup(default_broker.close)
        for _ in range(2):
            self.assertEqual(self.wait(default_broker, self.submit(default_broker, style_mode='photorealistic', max_retries=0))['state'], 'ready')
        blocked_default = self.invoke(default_broker, 'submit',
                                      request='Third realistic photo', subject_requirement='Grid tower',
                                      style_mode='photorealistic', max_retries=0)
        self.assertFalse(blocked_default['success'])
        self.assertIn('open_images', response(blocked_default)['error'])

    def test_cancelling_generating_photo_never_allows_third_photorealistic_generation(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def gen(request, refs):
            calls.append(request)
            if len(calls) == 1:
                started.set()
                release.wait(3)
            return self.input

        fresh_job = self.temp / 'job-cancel-gen'
        fresh_job.mkdir()
        (fresh_job / 'assets').mkdir()
        broker = ImageQABroker({}, fresh_job, generator=gen, reviewer=lambda *_: report(realism_verdict='convincing'))
        self.addCleanup(broker.close)
        try:
            first = self.submit(broker, request='Photo one', style_mode='photorealistic', max_retries=0)
            self.assertTrue(started.wait(3))
            # Cancel while generating BEFORE attempt is recorded
            self.assertTrue(self.invoke(broker, 'cancel', id=first)['success'])
            second = self.submit(broker, request='Photo two', style_mode='photorealistic', max_retries=0)
            self.assertEqual(self.wait(broker, second)['state'], 'ready')
            # Third photorealistic call MUST be rejected so generator never runs 3 times
            third = self.invoke(broker, 'submit', request='Photo three', subject_requirement='Grid',
                                style_mode='photorealistic', max_retries=0)
            self.assertFalse(third['success'])
            self.assertIn('Photorealistic AI image limit reached (2 per deck)', response(third)['error'])
        finally:
            release.set()
        broker.close()
        self.assertEqual(len(calls), 2)

    def test_checked_png_rejects_oversized_pixel_dimensions_before_load(self):
        import image_qa_broker as iqb
        buf = io.BytesIO()
        Image.new('1', (5000, 4000), 1).save(buf, 'PNG')
        raw = buf.getvalue()
        with patch.object(Image.Image, 'load', side_effect=AssertionError('must not decode oversized PNG')):
            with self.assertRaisesRegex(ValueError, 'pixel limit'):
                iqb._checked_png(raw)


if __name__ == '__main__':
    unittest.main()
