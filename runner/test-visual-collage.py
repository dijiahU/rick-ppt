"""Offline review transport, frozen evidence, incremental rounds and author tool dispatch."""
import hashlib
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from pptx import Presentation

import design_study
import workflow
from visual_collage import build_labeled_collages


class CollageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.job = self.root / 'author'
        self.job.mkdir()
        self.plugin = self.root / 'plugin'
        self.plugin.mkdir()
        self.cfg = {'plugin': str(self.plugin), 'python': sys.executable,
                    'model_slots': {slot: {'adapter': 'agy_cli'} for slot in ('content_review', 'visual_review')}}
        self.bridge = SimpleNamespace(ROOT=self.root, environment=lambda _: {}, render_requests=Mock(),
                                      prepare=lambda _: Path(tempfile.mkdtemp(dir=self.root)))
        self.run = workflow.Execution(self.bridge, self.cfg, {'id': 'offline'}, self.job, Mock(), Mock(), trace=Mock())
        self.addCleanup(self.run.prefetch.close)

    def test_dimensions_headers_and_transparent_pixels(self):
        image = self.root / 'slide.png'
        Image.new('RGBA', (32, 18), (255, 0, 0, 0)).save(image)
        for n, sizes in [(1, [(960, 568)]), (2, [(1920, 568)]), (4, [(1920, 1136)]),
                         (10, [(1920, 1136), (1920, 1136), (1920, 568)])]:
            with self.subTest(count=n):
                paths = build_labeled_collages([(f'PAGE {i}', image) for i in range(1, n+1)], self.root)
                self.assertEqual([p.name for p in paths], [f'sheet-{i+1}.jpg' for i in range(len(sizes))])
                for path, size in zip(paths, sizes):
                    with Image.open(path) as sheet:
                        self.assertEqual(sheet.size, size)
                        for y in range(0, size[1], 568):
                            for x in range(0, size[0], 960):
                                self.assertEqual(sheet.getpixel((x+400, y+10)), (30, 30, 30))
                                self.assertGreater(sheet.crop((x+5, y+1, x+130, y+26)).convert('L').getextrema()[1], 240)
                                self.assertEqual(sheet.getpixel((x+400, y+100)), (255, 255, 255))

    def test_format_only_uses_no_images_or_inspection_instructions(self):
        previous = {'summary': '已检查'}
        with patch('claude_vision.ask', return_value={'model': 'fake', 'seconds': 0, 'structured': {}}) as ask:
            for source in ('inspect all the images with read_file ' * 1000, 'FORMAT-ONLY CORRECTION. Fix the route.'):
                self.run.claude_review('visual', source, self.root, ['page-1.png'], {}, Mock(),
                                       previous=previous, error='rejected' + 'x' * 1000)
                _, prompt, images, _ = ask.call_args.args
                self.assertEqual(list(images), [])
                self.assertEqual(ask.call_args.kwargs['timeout'], 180)
                self.assertNotIn('read_file', prompt)
                self.assertTrue(prompt.startswith('FORMAT-ONLY CORRECTION'))
                self.assertLess(len(prompt), 1200)
                self.assertNotIn('x' * 800, prompt)
                self.assertTrue(prompt.endswith('\n\nPrevious report:\n' + json.dumps(previous, ensure_ascii=False)))
                if source.startswith('FORMAT-ONLY'):
                    self.assertTrue(prompt.startswith(source))

    def test_review_sheets_preserve_frozen_inputs_including_on_failure(self):
        pages = range(1, 11)
        names = [f'page-{n}.png' for n in pages]
        states = [f'native-state-contact-{n}.jpg' for n in (1, 2, 3)]
        before = ['edit-comparison/original-deadbeef-page-1.png', 'refinement-comparison/before-page-2.png']
        refs = ['design-reference-images/ref1.jpg', 'design-reference-images/ref2.jpg']
        other = ['legend.jpg']
        frozen = self.root / 'frozen'
        originals = names + states + before + refs + other
        for i, name in enumerate(originals, 1):
            path = frozen / name
            path.parent.mkdir(exist_ok=True, parents=True)
            Image.new('RGB', (64, 36), (i*10, 30, 80)).save(path)
        def fingerprint():
            return {str(p.relative_to(frozen)): hashlib.sha256(p.read_bytes()).digest()
                    for p in frozen.rglob('*') if p.is_file()}
        initial = fingerprint()
        temporary = []
        result = {'summary': 'Reviewed.', 'pages_reviewed': list(pages), 'findings': [], 'limitations': []}
        def inspect(_cfg, prompt, paths, schema, **kwargs):
            temporary.append(paths[0].parent)
            self.assertTrue(temporary[-1].name.startswith('pptx-vis-collage-'))
            self.assertFalse(temporary[-1].is_relative_to(frozen))
            self.assertEqual(fingerprint(), initial)
            self.assertIn('FAST COLLAGE INSPECTION', prompt)
            self.assertEqual(paths[-1], frozen / 'legend.jpg')
            self.assertEqual([p.name for p in paths[-4:-1]], ['visual-states-1.jpg', 'visual-before-1.jpg', 'visual-refs-1.jpg'])
            if 'INCREMENTAL VISUAL REVIEW' in prompt:
                self.assertEqual([p.name for p in paths[:2]], ['visual-overview-1.jpg', 'visual-focus-1.jpg'])
                self.assertIn('unchanged_pages=[1, 2, 3, 4, 5, 6, 7, 9, 10]', prompt)
                self.assertIn('focus_pages=[1, 2, 8]', prompt)
                with Image.open(paths[1]) as sheet:
                    self.assertEqual(sheet.size, (1920, 1136))
                    for i, expected in enumerate((10, 20)):
                        self.assertAlmostEqual(sheet.getpixel((960*i+400, 220))[0], expected, delta=2)
                    self.assertAlmostEqual(sheet.getpixel((400, 568 + 220))[0], 80, delta=2)
                raise TimeoutError('interrupted review')
            self.assertEqual([p.name for p in paths[:-4]], [f'visual-pages-{i}.jpg' for i in (1, 2, 3)])
            return {'model': 'fake', 'seconds': 0, 'structured': result}
        sessions = Mock(source_identity=None)
        sessions.role.return_value.cached.return_value = None
        diff = {'unchanged_pages': [p for p in pages if p != 8], 'changed_pages': [8],
                'focus_pages': [2, 8], 'prior_visual_open': []}
        with patch('review_materials.prepare_review_materials', return_value=('', originals)), \
                patch('claude_vision.available', return_value=True), patch('claude_vision.ask', side_effect=inspect):
            for prior in (None, diff):
                def review():
                    self.run.review_pass('visual', 'visual', 'Review', frozen, list(initial), sessions,
                                         lambda: None, 10, round_diff=prior)
                if prior:
                    with self.assertRaisesRegex(TimeoutError, 'interrupted'):
                        review()
                else:
                    review()
                self.assertFalse(temporary[-1].exists())
                self.assertEqual(fingerprint(), initial)
                self.assertEqual(set(sessions.role.call_args.args[2]), set(originals))

    def test_next_round_uses_page_diff_and_prior_open_findings_in_both_roles(self):
        guides = self.plugin / 'skills/pptx/references'
        guides.mkdir(parents=True)
        for name in ('visual-review', 'content-review'):
            (guides / f'{name}.md').write_text('Review policy.')
        packet = self.root / 'packet'
        packet.mkdir()
        numbers = [1, 2, 3, 4]
        def image(folder, name, n):
            path = folder / name
            Image.new('RGB', (64, 36), (n*40, 50, 30)).save(path)
            body = path.read_bytes()
            return {'path': name, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
        index = {'schema': 'native-review-index/v1', 'slides': [{'page': n} for n in numbers],
                 'reading_pages': [dict(image(packet, f'reading-page-{n}.png', n), page=n) for n in numbers],
                 'page_contacts': [image(packet, 'contact.jpg', 1)]}
        (packet / 'review-index.json').write_text(json.dumps(index))
        (packet / 'inventory.json').write_text('{}')
        deck = Presentation()
        page_paths = []
        for n in numbers:
            deck.slides.add_slide(deck.slide_layouts[6])
            page_paths.append(self.root / image(self.root, f'page-{n}.png', n)['path'])
        prompts = {}
        def answer(cfg, prompt, paths, schema, *, slot, **kwargs):
            role = 'visual' if slot == 'visual_review' else 'evidence' if 'SOURCE-EVIDENCE PASS' in prompt else 'blind'
            prompts[role] = (prompt, [p.name for p in paths])
            finding = {'id': role, 'severity': 'required', 'pages': [2], 'observation': role + ' gap',
                       'impact': 'Not legible.', 'recommendation': 'Enlarge label.', 'route': 'native_repair'}
            report = {'summary': 'Reviewed.', 'pages_reviewed': numbers, 'limitations': [], 'findings': [finding]}
            return {'model': 'fixture', 'seconds': 0, 'structured': report}
        def review(n):
            artifact = io.BytesIO()
            deck.save(artifact)
            receipt = self.run.review(artifact.getvalue(), {'pages': page_paths}, packet, {'mode': 'create'}, n)
            self.assertIs(self.run._last_round_review['receipt'], receipt)
            self.assertEqual(self.run._last_round_review['artifact'], artifact.getvalue())
        with patch('workflow.runtime_identity', return_value={}), patch('claude_vision.available', return_value=True), \
                patch('claude_vision.ask', side_effect=answer):
            review(1)
            self.assertNotIn('INCREMENTAL', prompts['visual'][0])
            deck.slides[3].shapes.add_textbox(0, 0, 100000, 100000).text = 'Revised'
            self.cfg['parallel_reviews'] = True
            review(2)
            visual, paths = prompts['visual']
            self.assertEqual(paths, ['contact.jpg', 'visual-focus-1.jpg'])
            for word in ('changed_pages=[4]', 'unchanged_pages=[1, 2, 3]', 'focus_pages=[2, 4]', 'visual gap'):
                self.assertIn(word, visual)
            content = prompts['evidence'][0]
            for word in ('INCREMENTAL CONTENT VERIFICATION (Round 2)', 'changed_pages=[4]', 'unchanged_pages=[1, 2, 3]',
                         'evidence gap', 'recheck every prior open content finding', 'cross-page claim'):
                self.assertIn(word, content)
            self.assertNotIn('visual gap', content)
            self.assertNotIn('INCREMENTAL', prompts['blind'][0])
            self.run.task['input_revision'] = 1
            review(3)
            self.assertNotIn('INCREMENTAL', prompts['visual'][0])
            self.assertNotIn('INCREMENTAL', prompts['evidence'][0])

    def phase_options(self, name):
        class Registered(Exception):
            pass
        with patch('workflow.AppServer', side_effect=Registered) as server, self.assertRaises(Registered):
            self.run.phase(name, 'Build.')
        return server.call_args.kwargs

    def test_slow_study_pumps_render_queue_and_propagates_worker_error(self):
        options = self.phase_options('author')
        rendered = threading.Event()
        self.bridge.render_requests.side_effect = lambda root, **kw: rendered.set()
        main_ident = threading.get_ident()
        def study(params):
            self.assertEqual(threading.get_ident(), main_ident)
            self.assertTrue(rendered.wait(3), 'Renderer was starved by the blocking tool')
            raise LookupError('study failed')
        with patch.object(design_study.DesignStudy, 'handle', side_effect=study), self.assertRaisesRegex(LookupError, 'study failed'):
            options['on_tool_call']({'tool': design_study.TOOL, 'arguments': {}})
        self.bridge.render_requests.assert_called_with(self.job, trajectory=None, tick=self.run.lease.check)
        self.run.lease.check.assert_called()

    def test_pump_lease_error_cancels_art_session_and_joins_before_raising(self):
        from art_director_session import SessionCancelled
        session = Mock()
        self.run._art_director_session = session
        cancelled = threading.Event()
        session.cancel.side_effect = cancelled.set
        self.run.lease.check.side_effect = RuntimeError('lease lost')
        options = self.phase_options('author')
        def study(params):
            self.assertTrue(cancelled.wait(3))
            raise SessionCancelled('agy turn cancelled')
        with patch.object(design_study.DesignStudy, 'handle', side_effect=study), \
                self.assertRaisesRegex(RuntimeError, 'lease lost'):
            options['on_tool_call']({'tool': design_study.TOOL, 'arguments': {}})
        session.cancel.assert_called_once()
        self.assertFalse(any(t.name == 'pptx-render-pump' and t.is_alive() for t in threading.enumerate()))

    def test_repair_effort_and_bonus_apply_only_to_repair(self):
        self.cfg.update(author_reasoning_effort='high', repair_reasoning_effort='medium')
        author = self.phase_options('author')
        self.assertEqual(author['config']['model_reasoning_effort'], 'high')
        critique = self.run._design_critique
        self.assertEqual(critique.repair_bonus, 0)
        repair = self.phase_options('repair-1')
        self.assertEqual(repair['config']['model_reasoning_effort'], 'medium')
        self.assertIs(self.run._design_critique, critique)
        self.assertEqual(critique.repair_bonus, 1)
