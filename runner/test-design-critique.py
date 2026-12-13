"""Offline: critique tool validation, prompt/images handed to a fresh thread, call limit."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import design_critique as dc


class FakeServer:
    seen = {}
    def __init__(self, cwd, config, **kwargs): self.cwd = cwd; FakeServer.seen['config'] = config
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def start_thread(self): return {'thread': {'id': 't'}}
    def start_turn(self, thread, prompt, images=None):
        FakeServer.seen.update(prompt=prompt, images=[Path(i).name for i in images]); return {'id': 'u'}
    def wait_turn(self, *a, **k): return {'status': 'completed'}
    def result_text(self, *a): return 'DECK DIRECTION: use the mural palette.\nPage 1: 6/10\n1. Enlarge the mural to full bleed.'


class Tests(unittest.TestCase):
    def test_codex_session_collage_uses_attachments_without_file_instructions(self):
        from PIL import Image
        for n in (1, 2):
            Image.new('RGB', (32, 18), 'white').save(self.job / f'r/page-{n}.png')
        session = Mock(lock=threading.RLock(), has_director_brief=True, config={'adapter': 'codex_cli'})
        self.tool.art_session = session
        session.ask.return_value = {'model': 'fixture', 'adapter': 'codex_cli', 'text': 'FIX_NOW: None'}
        self.assertTrue(self.call(images=['r/page-1.png', 'r/page-2.png'], pages=[1, 2])['success'])
        prompt, images = session.ask.call_args.args
        self.assertEqual(len(images), 1)
        self.assertIn('PAGE N', prompt)
        self.assertNotIn('read_file', prompt)

    def test_session_collages_roll_up_only_actionable_fixes_and_restore_originals_on_fallback(self):
        from PIL import Image
        import claude_vision
        for n in range(1, 7):
            Image.new('RGB', (32, 18), 'white').save(self.job / f'r/page-{n}.png')
        self.tool.folder.mkdir()
        (self.tool.folder / 'older.json').write_text(json.dumps({'pages': [1, 2], 'critique':
            'PAGE 1\nFIX_NOW: None\nPAGE 2\n**FIX_NOW:**\n1. Move the caption left.\nAHEAD_TIP: Next chapter.'}))
        (self.tool.folder / 'other.json').write_text(json.dumps({'pages': [3], 'critique': 'FIX_NOW: 无'}))
        session = Mock(lock=threading.RLock(), has_director_brief=True)
        self.tool.art_session = session
        def inspect(prompt, images, **kwargs):
            self.assertIn('Page 2: Move the caption left.', prompt)
            for unwanted in ('Page 1: None', 'Page 3: 无', 'Next chapter.'):
                self.assertNotIn(unwanted, prompt)
            sizes = []
            for path in images:
                with Image.open(path) as im:
                    sizes.append(im.size)
            self.assertEqual(sizes, [(2880, 1136), (1920, 568)])  # Page sheet precedes reference sheet.
            return {'model': 'fake', 'text': 'FIX_NOW: None'}
        session.ask.side_effect = inspect
        args = dict(images=[f'r/page-{n}.png' for n in range(1, 7)], pages=list(range(1, 7)),
                    reference_images=['r/page-1.png', 'r/page-2.png'])
        self.assertTrue(self.call(**args)['success'])
        session.ask.side_effect = claude_vision.ClaudeUnavailable('offline')
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', return_value={'model': 'fake', 'text': 'ok'}) as once:
            self.assertTrue(self.call(**args)['success'])
            self.assertEqual([p.name for p in once.call_args.args[2]], [f'{i:02d}.png' for i in range(8)])
        self.assertLessEqual(len(self.tool._prior_fix_now_summary(max_chars=12)), 12)

    def test_empty_critique_text_triggers_fallback_and_never_succeeds_blank(self):
        import claude_vision
        self.tool.art_session = Mock(lock=threading.RLock(), has_director_brief=True)
        self.tool.art_session.ask.return_value = {'model': 'fake-session', 'text': '   ', 'seconds': 151.0}
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', return_value={'model': 'fake-slot', 'text': '', 'seconds': 157.1}), \
                patch.object(dc, 'record') as events:
            reply = self.call(images=['r/page-1.png'], pages=[10])
        self.assertTrue(reply['success'])
        self.assertIn('DECK DIRECTION', reply['contentItems'][0]['text'])
        emitted = [c.args[2] for c in events.call_args_list if len(c.args) >= 3]
        self.assertGreaterEqual(emitted.count('design_critique.empty'), 2)
        self.tool.art_session = None
        self.tool.started = 0
        before_receipts = set(self.tool.folder.glob('*.json')) if self.tool.folder.exists() else set()
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', return_value={'model': 'fake-slot', 'text': ''}), \
                patch.object(FakeServer, 'result_text', return_value='  \n  '):
            blank_reply = self.call(images=['r/page-1.png'], pages=[10])
        self.assertFalse(blank_reply['success'])
        after_receipts = set(self.tool.folder.glob('*.json')) if self.tool.folder.exists() else set()
        self.assertEqual(before_receipts, after_receipts)

    def test_slide_build_spec_md_is_injected_into_critique_prompt(self):
        import claude_vision
        waves = self.job / 'waves'
        waves.mkdir(parents=True, exist_ok=True)
        (waves / 'slide-p08-spec.md').write_text('## 5. Done 验收清单\n- [ ] 右下角必须画出 3x3 原生圆点对位矩阵\n', encoding='utf-8')
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', return_value={'model': 'fake', 'text': 'FIX_NOW: None'}) as once:
            reply = self.call(images=['r/page-1.png'], pages=[8])
        self.assertTrue(reply['success'])
        prompt = once.call_args.args[1]
        self.assertIn('slide-p08-spec.md', prompt)
        self.assertIn('3x3 原生圆点对位矩阵', prompt)
        self.assertNotIn('VERIFICATION-ONLY PASS', prompt)
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', return_value={'model': 'fake', 'text': 'FIX_NOW: None'}) as twice:
            reply2 = self.call(images=['r/page-1.png'], pages=[8])
        self.assertTrue(reply2['success'])
        self.assertIn('VERIFICATION-ONLY PASS', twice.call_args.args[1])

    def test_single_page_first_pass_and_background_verification_use_distinct_slots(self):
        import claude_vision
        self.tool.cfg.update(design_critique_hard_cap=2, model_slots={'critique_verify': {'adapter': 'agy_cli'}})
        self.tool.trajectory = Mock()
        answer = {'model': 'fixture', 'text': 'FIX_NOW: None'}
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', return_value=answer) as ask:
            self.submit([1], wait=False)
            second = self.submit([1], wait=True)
        self.assertEqual([call.kwargs['slot'] for call in ask.call_args_list], ['critique', 'critique_verify'])
        self.assertIn('[HOST] Round-1 visual critique passed', second['contentItems'][0]['text'])
        self.assertEqual(second['contentItems'][0]['text'].count('[HOST] Round-1'), 1)
        for call in ask.call_args_list:
            self.assertEqual(call.kwargs['stage'], 'critique')
            self.assertIs(call.kwargs['trajectory'], self.tool.trajectory)

    def test_prior_low_score_or_preflight_blocker_keeps_round2_on_high_critique_slot(self):
        import claude_vision
        from PIL import Image, ImageDraw
        # Create a real right-heavy empty-bottom-left render so programmatic preflight triggers a blocking void
        img_path = self.job / 'r/page-1.png'
        im = Image.new('RGB', (320, 180), '#efefe9')
        dr = ImageDraw.Draw(im)
        dr.rectangle((140, 72, 290, 168), fill='#52463a')
        dr.rectangle((176, 16, 290, 64), fill='#2a2a28')
        dr.rectangle((26, 24, 128, 56), fill='#1c1c1a')
        im.save(img_path, 'PNG')
        self.tool.cfg.update(design_critique_hard_cap=2, model_slots={'critique_verify': {'adapter': 'agy_cli'}})
        replies = [
            {'model': 'high-model', 'text': '评分：7/10\n- FIX_NOW:\n  1. Expand artwork left.'},
            {'model': 'high-model', 'text': 'FIX_NOW: None'},
        ]
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', side_effect=replies) as ask:
            self.submit([1], wait=True)
            self.submit([1], wait=True)
        # Round 2 MUST stay on full-strength `critique` slot (never downgraded to `critique_verify`)
        self.assertEqual([call.kwargs['slot'] for call in ask.call_args_list], ['critique', 'critique'])
        self.assertIn('[PROGRAMMATIC HARD DEFECT - MUST FIX]', ask.call_args_list[0].args[1])
        self.assertIn('quadrant_empty_void', ask.call_args_list[0].args[1])

    def test_preflight_audits_matching_slide_index_rejects_symlinks_and_checks_multipage_prior_scores(self):
        from pptx import Presentation
        from pptx.util import Inches
        # 1. Multi-page PPTX: slide 1 clean, slide 2 has OOB text -> auditing page 2 must catch it!
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
        s1 = prs.slides.add_slide(prs.slide_layouts[6])
        s1.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1)).text_frame.text = 'Clean Slide 1'
        s2 = prs.slides.add_slide(prs.slide_layouts[6])
        s2.shapes.add_textbox(Inches(12.5), Inches(1), Inches(3), Inches(1)).text_frame.text = 'Clipped Slide 2'
        exports = self.job / 'exports'
        exports.mkdir()
        prs.save(exports / 'deck.pptx')
        txt1, blk1 = dc._run_preflight_audit(self.job, [self.job / 'r/page-1.png'], [1])
        txt2, blk2 = dc._run_preflight_audit(self.job, [self.job / 'r/page-2.png'], [2])
        self.assertFalse(blk1)
        self.assertTrue(blk2)
        self.assertIn('oob_text', txt2)
        # 2. Symlink pointing outside job MUST be ignored by _latest_candidate_pptx_bytes
        outside = self.job.parent / 'outside-secret.pptx'
        prs.save(outside)
        (exports / 'deck.pptx').unlink()
        (exports / 'escape.pptx').symlink_to(outside)
        self.assertIsNone(dc._latest_candidate_pptx_bytes(self.job))
        # 3. Prior multi-page receipt [1, 2] with 7/10 OR backticked `FIX_NOW` keeps round 2 on page 2 at high tier
        self.tool.folder.mkdir(exist_ok=True)
        (self.tool.folder / 'prior.json').write_text(json.dumps({'pages': [1, 2], 'critique': 'PAGE 2 (7/10): needs work'}))
        self.assertTrue(dc._prior_needs_high_critique(self.tool.folder, self.job, 2))
        (self.tool.folder / 'prior.json').write_text(json.dumps({'pages': [1, 2], 'critique': 'PAGE 2: 8/10\n- `FIX_NOW`: 修复被裁切的图表'}))
        self.assertTrue(dc._prior_needs_high_critique(self.tool.folder, self.job, 2))
        # 4. Stale export older than prior critique receipt is ignored; live workspace behind renders/ IS audited
        import os, zipfile
        old_pptx = exports / 'old.pptx'
        prs.save(old_pptx)
        prior_mtime = (self.tool.folder / 'prior.json').stat().st_mtime
        os.utime(old_pptx, (prior_mtime - 60, prior_mtime - 60))
        _, blk_stale = dc._run_preflight_audit(self.job, [self.job / 'r/page-2.png'], [2], folder=self.tool.folder)
        self.assertFalse(blk_stale)
        ws_home = self.job / 'projects' / 'deck'
        ws_dir = ws_home / 'workspace'
        renders_dir = ws_home / 'renders' / 'r1'
        ws_dir.mkdir(parents=True)
        renders_dir.mkdir(parents=True)
        with zipfile.ZipFile(old_pptx, 'r') as zf:
            zf.extractall(ws_dir)
        render_img = renders_dir / 'page-2.png'
        render_img.write_bytes(b'\x89PNG')
        txt_ws, blk_ws = dc._run_preflight_audit(self.job, [render_img], [2], folder=self.tool.folder)
        self.assertTrue(blk_ws)
        self.assertIn('oob_text', txt_ws)

    def test_verify_unavailable_or_failed_uses_critique_slot(self):
        import claude_vision
        self.tool.cfg.update(design_critique_hard_cap=2, model_slots={'critique_verify': {'adapter': 'agy_cli'}})
        self.tool.previous = 1
        regular = {'model': 'fixture', 'text': 'READY'}
        for available in (False, True):
            self.tool.started = 0
            replies = [claude_vision.ClaudeUnavailable('offline'), regular] if available else [regular]
            with patch.object(claude_vision, 'available', side_effect=lambda cfg, slot: slot == 'critique' or available), \
                    patch.object(claude_vision, 'ask', side_effect=replies) as ask:
                result = self.submit([1], wait=True)
            self.assertTrue(result['success'])
            self.assertNotIn('[HOST]', result['contentItems'][0]['text'])
            self.assertEqual([call.kwargs['slot'] for call in ask.call_args_list],
                             ['critique_verify', 'critique'] if available else ['critique'])

    def test_round_one_pass_hint_obeys_blockers_and_opt_out(self):
        import claude_vision
        self.tool.cfg['design_critique_hard_cap'] = 2
        for result, opt_in, want in [('READY', True, True), ('通过', True, True), ('READY. 必改', True, False),
                                     ('PASS\nBLOCKER: clipping', True, False), ('FIX_NOW: none', False, False)]:
            self.tool.started = 0
            self.tool.cfg['wave_slide_critique_stop_on_pass'] = opt_in
            with patch.object(claude_vision, 'available', return_value=True), \
                    patch.object(claude_vision, 'ask', return_value={'model': 'fixture', 'text': result}):
                reply = self.submit([1], wait=True)
            self.assertEqual('[HOST]' in reply['contentItems'][0]['text'], want)

    def test_v26_round_one_blockers_override_positive_signals(self):
        import claude_vision
        blocked = (
            'VERDICT: revise\nFIX_NOW: None', 'READY\n**Verdict**：REVISE',
            'PASS\n- **FIX_NOW:**\n1. Reframe the hero.', '通过 | `FIX_NOW`：重构标题',
            'PASS\nFIX_NOW\n移动主图', 'READY\nFIX_NOW: None\nFIX_NOW: 1) Move the label.',
            'FIX_NOW: None\n1. Expand the crop.', 'PASS\nPAGE 1 (7/10)\nFIX_NOW: None',
            'READY 6/10', '通过，评分：7/10', 'PASS\nScore: 7.0 / 10', 'PASS\nPAGE 1 (7.5/10)\nFIX_NOW: None',
            'PASS\nFIX_NOW: Page 1: Move the title left.', 'PASS\nFIX_NOW 1. 缩小主图', 'PASS\n仅7/10\nFIX_NOW: None',
            'READY 半成品打回',
            '退回重构\nFIX_NOW: None', 'BLOCKER: clipping\nFIX_NOW: None', 'FIX_NOW: None\n必改',
        )
        accepted = ('**FIX_NOW:** `None`', '通过\nFIX_NOW：无。', 'PASS\nFIX_NOW:\nNone\nAHEAD_TIP: Next',
                    'VERDICT: pass\nPAGE 1 (8/10)\n- FIX_NOW: None',
                    'PASS\nno blockers\nFIX_NOW: None',
                    'Prior FIX_NOW items resolved.\nPAGE 1 (8.5/10)\n- FIX_NOW: None', 'READY 10/10')
        self.tool.cfg['design_critique_hard_cap'] = 2
        for result in (*blocked, *accepted):
            self.tool.started = 0
            with self.subTest(result=result), patch.object(claude_vision, 'available', return_value=True), \
                    patch.object(claude_vision, 'ask', return_value={'model': 'fixture', 'text': result}):
                reply = self.submit([1], wait=True)
                self.assertTrue(reply['success'])
                self.assertEqual('[HOST]' in reply['contentItems'][0]['text'], result in accepted)

    def test_v26_rejects_average_showcases_across_critique_and_visual_review(self):
        prompts = dc.design_prompts
        for prompt in (prompts.build_persistent_critique_prompt(pages='1'), prompts.CRITIQUE_PROMPT_TEMPLATE):
            for term in ('零重叠零报错', 'stance_one_liner', 'sensory_anchor', 'sensation_essence',
                         'over_copied', 'generic', '全网平均值', '封面/高潮/showcase', '半成品打回',
                         '>= 8/10', 'FIX_NOW: None', '结构级改动', '秩序与克制'):
                self.assertIn(term, prompt)
        vr = prompts.build_visual_review_addon(page_count=1, deck_anchors='DECK SOUL ANCHORS (stance_one_liner: 真实克制).')
        for term in ('零重叠零报错', 'stance_one_liner', 'sensory_anchor', 'sensation_essence',
                     'over_copied', 'generic', '全网平均值', '封面/高潮/showcase', '半成品打回',
                     'visual_expression >= 8', 'needs_revision', 'required finding', '秩序与克制', '真实克制'):
            self.assertIn(term, vr)
        self.assertNotIn('FIX_NOW: None', vr)

    def test_repair_grant_admits_exactly_one_additional_call(self):
        self.tool.cfg['design_critique_max_calls'] = 1
        args = {'images': ['r/page-1.png']}
        self.assertTrue(self.call(**args)['success'])
        self.assertFalse(self.call(**args)['success'])
        self.tool.grant_repair_call()
        self.assertTrue(self.call(**args)['success'])
        self.assertFalse(self.call(**args)['success'])
        self.tool = dc.DesignCritique(self.tool.cfg, self.job)
        self.assertFalse(self.call(**args)['success'])
        self.tool.grant_repair_call()
        self.assertTrue(self.call(**args)['success'])

    def test_session_prompt_contains_promises_and_only_the_next_three_pages(self):
        session = Mock(lock=threading.RLock(), has_director_brief=False)
        session.ask.return_value = {'text': 'AHEAD_TIP: label the route', 'model': 'fixture', 'adapter': 'agy_cli'}
        self.tool.art_session = session
        outline = [{'id': f'p{i}', 'title': f'Outline title {i}'} for i in range(1, 6)]
        (self.job / 'outline.json').write_text(json.dumps({'slides': outline}))
        (self.job / 'page-plans.json').write_text(json.dumps({'p1': {
            'detail_watch': 'Check the baseline', 'average': 'Flat grid', 'form': 'Survey map',
            'hero': 'River', 'reading_order': ['River', 'Caption'], 'visual_idea': 'Flood detail'}}))
        (self.job / 'design-brief.json').write_text(json.dumps({'page_blueprint': [
            {'page': 2, 'role': 'evidence', 'intent': 'Compare bridges'}], 'feeling': 'curious'}))
        (self.job / 'deck-plan.json').write_text(json.dumps({'occasion': 'classroom',
                                                          'audience': 'new students'}))
        with patch('claude_vision.ask') as once:
            reply = self.call(images=['r/page-1.png'], pages=[1])
            once.assert_not_called()
        self.assertTrue(reply['success'])
        self.assertTrue(reply['contentItems'][0]['text'].startswith('ART DIRECTOR CRITIQUE'))
        prompt, copies = session.ask.call_args.args
        self.assertEqual(session.ask.call_args.kwargs, {'stage': 'critique', 'timeout': 180})
        self.assertEqual([p.name for p in copies], ['00.png'])
        for text in ('Check the baseline', 'Flat grid', 'Survey map', 'River', 'Caption', 'Flood detail',
                     'MID-BUILD CHECKPOINT', 'AHEAD_TIP', 'Compare bridges', 'evidence', 'Outline title 4',
                     '初二历史课件', 'new students', 'curious'):
            self.assertIn(text, prompt)
        self.assertNotIn('Outline title 5', prompt)

    def test_async_checkpoint_rolls_up_numbered_fallback_instructions(self):
        self.tool.folder.mkdir()
        (self.tool.folder / 'fallback.json').write_text(json.dumps({
            'pages': [1], 'critique': 'Page 1: 6/10\n1. Align the label.\nAHEAD_TIP:\n1. Plan the next chapter.'}))
        session = Mock(lock=threading.RLock(), has_director_brief=True)
        session.ask.return_value = {'model': 'fixture', 'text': 'FIX_NOW: None'}
        self.tool.art_session = session
        self.assertTrue(self.submit([2], wait=False)['success'])
        for thread in tuple(self.tool.threads):
            thread.join(2)
        prompt = session.ask.call_args.args[0]
        self.assertIn('Page 1: Align the label.', prompt)
        self.assertNotIn('Plan the next chapter.', prompt)
        self.assertNotIn('初二历史课件', prompt)
        self.assertTrue(self.tool.deliver().startswith('ART DIRECTOR CRITIQUE'))

    def test_configured_critique_timeout_and_lower_bound(self):
        session = Mock(lock=threading.RLock(), has_director_brief=True)
        session.ask.return_value = {'text': 'FIX_NOW: None', 'model': 'offline'}
        self.tool.art_session = session
        for configured, expected in [('245', 245), (5, 30), (None, 180), ('bad', 180), (True, 180), (float('inf'), 180), ('nan', 180)]:
            self.tool.started = 0
            self.tool.cfg['design_critique_timeout_seconds'] = configured
            self.assertTrue(self.call(images=['r/page-1.png'])['success'])
            self.assertEqual(session.ask.call_args.kwargs['timeout'], expected)

    def test_session_failure_restores_full_prompt_for_both_fallbacks(self):
        import claude_vision
        self.tool.art_session = Mock(lock=threading.RLock(), has_director_brief=True)
        self.tool.art_session.ask.side_effect = claude_vision.ClaudeUnavailable('offline')
        for available in (True, False):
            with patch.object(claude_vision, 'available', return_value=available), \
                    patch.object(claude_vision, 'ask', return_value={'model': 'fixture', 'text': 'full review'}) as once, \
                    patch.object(dc, 'record') as events:
                reply = self.call(images=['r/page-1.png'], pages=[1])
            self.assertTrue(reply['success'])
            prompt = once.call_args.args[1] if available else FakeServer.seen['prompt']
            self.assertIn('初二历史课件', prompt)
            self.assertNotIn('MID-BUILD CHECKPOINT', prompt)
            self.assertIn('design_critique.session_fallback', [call.args[2] for call in events.call_args_list])

    def test_fifo_backpressure_outside_lock_and_collect_once(self):
        entered, release, joined = threading.Event(), threading.Event(), threading.Event()
        active, order, replies = [], [], []
        def run(images, refs, pages, tick, **kwargs):
            if kwargs.get('report') is False:
                active.append(pages[0])
                order.append(tuple(active))
                if pages == [1]:
                    entered.set()
                    release.wait(3)
                active.remove(pages[0])
            return self.tool.reply(True, f'feedback-{pages[0]}')
        for n in (3, 4):
            (self.job / f'r/page-{n}.png').touch()
        with patch.object(self.tool, '_run', side_effect=run):
            self.submit([1], wait=False)
            self.assertTrue(entered.wait(1))
            self.submit([2], wait=False)
            oldest = self.tool.pending[0]
            real_join = oldest.join
            def join(timeout=None):
                joined.set()
                return real_join(timeout)
            with patch.object(oldest, 'join', side_effect=join):
                caller = threading.Thread(target=lambda: replies.append(self.submit([3], wait=False)))
                caller.start()
                try:
                    self.assertTrue(joined.wait(1))
                    with self.tool.lock:
                        self.assertEqual(len(self.tool.pending), 2)
                    self.assertTrue(caller.is_alive())
                    with patch.object(dc, 'BACKGROUND_WAIT_SECONDS', 0):
                        self.assertFalse(self.submit([4], wait=False)['success'])
                finally:
                    release.set()
                caller.join(2)
            replies.append(self.submit([4], wait=True))
        self.assertEqual(order, [(1,), (2,), (3,)])
        self.assertTrue(all(r['success'] for r in replies))
        combined = '\n'.join(r['contentItems'][0]['text'] for r in replies)
        for n in range(1, 5):
            self.assertEqual(combined.count(f'feedback-{n}'), 1)
        self.assertEqual(self.tool.deliver(), '')
        self.tool.close()
        self.tool.close()
        self.assertFalse(self.submit([1], wait=False)['success'])

    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.job = Path(t.name).resolve()
        (self.job / 'request.json').write_text(json.dumps({'title': '丝绸之路', 'brief': '初二历史课件', 'language': 'zh-CN', 'pages': 5}))
        (self.job / 'r').mkdir()
        for n in (1, 2): (self.job / f'r/page-{n}.png').write_bytes(b'\x89PNG')
        self.tool = dc.DesignCritique({}, self.job)

    def call(self, **args):
        args.setdefault('wait', True)
        with patch.object(dc, 'AppServer', FakeServer):
            return self.tool.handle({'tool': dc.TOOL, 'arguments': args})

    def test_returns_instructions_and_records_them(self):
        reply = self.call(images=['r/page-1.png', 'r/page-2.png'], pages=[1, 2])
        self.assertTrue(reply['success']); self.assertIn('Enlarge the mural', reply['contentItems'][0]['text'])
        self.assertIn('初二历史课件', FakeServer.seen['prompt']); self.assertIn('Simplified Chinese', FakeServer.seen['prompt'])
        self.assertIn('SimSun for Chinese', FakeServer.seen['prompt']); self.assertIn('DengXian', FakeServer.seen['prompt']); self.assertIn('declared background', FakeServer.seen['prompt'])
        self.assertIn('restrained genres', FakeServer.seen['prompt'])
        self.assertNotIn('occasion and audience sheet (deck-plan.json)', FakeServer.seen['prompt'])
        self.assertIn('Start with "DECK DIRECTION": is the register right', FakeServer.seen['prompt'])
        self.assertEqual(FakeServer.seen['images'], ['00.png', '01.png'])
        self.assertEqual(FakeServer.seen['config']['tools']['web_search'] if 'tools' in FakeServer.seen['config'] else 'disabled', 'disabled')
        self.assertEqual(len(list((self.job / 'design-critique').glob('*.json'))), 1)

    def test_background_critique_returns_at_once_and_is_delivered_later(self):
        import time
        with patch.object(dc, 'AppServer', FakeServer):
            reply = self.tool.handle({'tool': dc.TOOL, 'arguments': {'images': ['r/page-1.png'], 'pages': [1]}})
            self.assertTrue(reply['success']); self.assertIn('started in the background', reply['contentItems'][0]['text'])
            for _ in range(100):
                text = self.tool.deliver()
                if text:break
                time.sleep(0.02)
        self.assertIn('Enlarge the mural', text); self.assertIn('[pages 1]', text)
        self.assertEqual(self.tool.deliver(), '')  # delivered once

    def test_spec_matches_the_shape_app_server_accepts(self):
        import asset_libraries
        reference = asset_libraries.AssetLibraries({}, self.job).specs()[0]
        spec = self.tool.specs()[0]
        self.assertEqual(set(spec), set(reference))
        self.assertEqual(spec['type'], 'function')

    def test_registered_reference_works_are_attached_automatically(self):
        (self.job / 'references').mkdir(); (self.job / 'references/ref.png').write_bytes(b'\x89PNG')
        (self.job / 'decision-plan.json').write_text(json.dumps({'references': [
            {'id': 'R1', 'inspection': 'local_image', 'evidence': 'references/ref.png'},
            {'id': 'R2', 'inspection': 'read_text', 'evidence': 'references/notes.md'}]}))
        self.assertTrue(self.call(images=['r/page-1.png'])['success'])
        self.assertEqual(FakeServer.seen['images'], ['00.png', '01.png'])
        self.assertIn('reference images hidden', FakeServer.seen['prompt'])

    def test_deck_style_reaches_the_critic(self):
        (self.job / 'deck-style.json').write_text(json.dumps({'register': 'restrained', 'colors': {'primary': '1F5FBF'}}))
        self.call(images=['r/page-1.png'])
        self.assertIn('register restrained', FakeServer.seen['prompt']); self.assertIn('1F5FBF', FakeServer.seen['prompt'])

    def test_deck_plan_reaches_the_critic_with_an_image_only_audience_check(self):
        plan = {'occasion': '初二历史课，教室投影', 'audience': '跟随老师读图的初二学生', 'feeling': '好奇、惊叹',
                'expectations': ['历史商队穿过绿洲的情景', '地图上清楚的驿站路线'], 'wrong_looks': ['商务汇报风']}
        (self.job / 'deck-plan.json').write_text(json.dumps({**plan, 'subject': '真实的丝路商队', 'references': []}))
        reply = self.call(images=['r/page-1.png'])
        self.assertTrue(reply['success']); self.assertIn('DECK DIRECTION: use the mural palette.', reply['contentItems'][0]['text'])
        prompt = FakeServer.seen['prompt']
        self.assertIn(json.dumps(plan, ensure_ascii=False), prompt)
        self.assertIn('any design sheet below states intent, not proof', prompt)
        self.assertIn('In the first sentence of "DECK DIRECTION", answer based only on the attached rendered pages', prompt)
        self.assertIn('makes this audience feel the intended feeling, shows what is in expectations, and falls into any of wrong_looks', prompt)
        self.assertIn('With three or more pages add "RHYTHM"', prompt)

    def test_submitted_page_design_sheet_reaches_the_critic(self):
        (self.job / 'outline.json').write_text(json.dumps({'slides': [{'id': 'intro'}, {'id': 'trade-routes'}]}))
        plan = {'kind': 'key', 'takeaway': '丝绸在绿洲接力', 'relationship': '地图', 'steps': '先路线后驿站',
                'hero': '路线占 70%', 'reading_order': ['路线', '驿站'], 'cut': '古国年表',
                'visual_idea': '让路线在每个绿洲驿站换色表示商帮接力', 'rejected': '改用时间线会让读者看不出路线'}
        (self.job / 'page-plans.json').write_text(json.dumps({'intro': {'takeaway': '未提交点评的封面'}, 'trade-routes': plan}))
        reply = self.call(images=['r/page-2.png'], pages=[2])
        self.assertTrue(reply['success'])
        prompt = FakeServer.seen['prompt']
        self.assertIn(json.dumps({2: plan}, ensure_ascii=False), prompt)
        self.assertIn('answer whether visual_idea is actually visible in the image', prompt)
        self.assertNotIn('未提交点评的封面', prompt)

    def test_rejects_files_outside_task_and_enforces_limit(self):
        self.assertFalse(self.call(images=['../../etc/hosts'])['success'])
        self.assertFalse(self.call(images=[])['success'])
        for _ in range(dc.MAX_CALLS): self.assertTrue(self.call(images=['r/page-1.png'])['success'])
        self.assertIn('limit', self.call(images=['r/page-1.png'])['contentItems'][0]['text'])

    def test_director_summary_and_custom_call_budget(self):
        self.tool.cfg['design_critique_max_calls'] = 1
        (self.job / 'design-brief.json').write_text(json.dumps({'feeling': '惊喜', 'director_meta': {'model': 'private'}}))
        self.assertTrue(self.call(images=['r/page-1.png'])['success'])
        self.assertIn('惊喜', FakeServer.seen['prompt'])
        self.assertNotIn('director_meta', FakeServer.seen['prompt'])
        self.assertFalse(self.call(images=['r/page-2.png'])['success'])
        self.assertIs(dc.PROMPT, dc.design_prompts.CRITIQUE_PROMPT_TEMPLATE)
        self.assertEqual(dc.MAX_CALLS, 6)

    def test_early_page_sync_respects_explicit_wait_and_page_selection(self):
        self.tool.cfg['critique_sync_early_pages'] = True
        for page, wait, sync in [(2, None, True), (1, False, False), (3, None, False), (3, True, True)]:
            args = {'images': ['r/page-1.png'], 'pages': [page]}
            if wait is not None:
                args['wait'] = wait
            with self.subTest(page=page, wait=wait), patch.object(self.tool, '_run', return_value=dc.DesignCritique.reply(True, 'done')) as run, \
                    patch.object(dc.threading, 'Thread') as thread:
                self.tool.handle({'arguments': args})
                self.assertEqual(run.called, sync)
                self.assertEqual(thread.return_value.start.called, not sync)

    def schedule(self):
        first = {'after_page': 2, 'pages': [1, 2], 'mode': 'async', 'focus': 'Check cover contrast.'}
        final = {'after_page': 4, 'pages': [3, 4], 'mode': 'sync', 'focus': 'Check rhythm.'}
        (self.job / 'design-brief.json').write_text(json.dumps({'critique_checkpoints': [final, first]}))
        for n in (3, 4):
            (self.job / f'r/page-{n}.png').touch()
        return first, final

    def submit(self, pages, **kwargs):
        return self.tool.handle({'arguments': {'pages': pages, 'images': [f'r/page-{n}.png' for n in pages],
                                                **kwargs}})

    def test_live_schedule_submission_and_final_join(self):
        first, final = self.schedule()
        self.tool.cfg.update(design_critique_max_calls=1, critique_sync_early_pages=True)
        self.assertIn('At most 2', self.tool.specs()[0]['description'])
        self.assertEqual(self.tool.scheduled_checkpoints(), [first, final])
        self.assertIsNone(self.tool.due_checkpoint(2))
        self.assertEqual(self.tool.due_checkpoint(3), first)
        entered, release, final_entered = threading.Event(), threading.Event(), threading.Event()
        order = []
        def run(images, refs, pages, tick, report=True, *, checkpoint_focus, call_number):
            order.append(('start', tuple(pages)))
            if pages == [1, 2]:
                entered.set()
                if not release.wait(3):
                    raise RuntimeError('test timeout')
            else:
                final_entered.set()
            order.append(('end', tuple(pages)))
            return self.tool.reply(True, checkpoint_focus)
        replies = []
        with patch.object(self.tool, '_run', side_effect=run):
            try:
                started = self.submit([1, 2])
                self.assertIn('started in the background', started['contentItems'][0]['text'])
                self.assertTrue(entered.wait(1))
                self.assertEqual(self.tool.submitted_pages, {1, 2})
                self.assertIsNone(self.tool.due_checkpoint(3))
                self.assertEqual(self.tool.due_checkpoint(5), final)
                self.assertEqual(self.tool.deliver(), '')
                finishing = threading.Thread(target=lambda: replies.append(self.submit([3, 4])))
                finishing.start()
                time.sleep(0.05)
                self.assertFalse(final_entered.is_set())
                self.assertTrue(finishing.is_alive())
            finally:
                release.set()
            finishing.join(2)
        self.assertFalse(finishing.is_alive())
        self.assertEqual(order, [('start', (1, 2)), ('end', (1, 2)), ('start', (3, 4)), ('end', (3, 4))])
        combined = replies[0]['contentItems'][0]['text']
        self.assertIn(first['focus'], combined)
        self.assertIn(final['focus'], combined)
        self.assertEqual(self.tool.deliver(), '')
        self.assertIsNone(self.tool.due_checkpoint(5))
        self.assertFalse(self.submit([1], wait=True)['success'])

    def test_close_prevents_queued_background_critique_from_starting(self):
        entered, release = threading.Event(), threading.Event()
        ran = []
        def run(images, refs, pages, tick, report=True, *, checkpoint_focus, call_number):
            ran.append(tuple(pages))
            if pages == [1]:
                entered.set()
                release.wait(3)
            return self.tool.reply(True, 'ok')
        with patch.object(self.tool, '_run', side_effect=run):
            self.assertTrue(self.submit([1], wait=False)['success'])
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.submit([2], wait=False)['success'])
            closer = threading.Thread(target=self.tool.close)
            closer.start()
            time.sleep(0.05)
            release.set()
            closer.join(2)
        self.assertEqual(ran, [(1,)])

    def test_explicit_mode_overrides_schedule_and_partial_submissions(self):
        first, final = self.schedule()
        with patch.object(dc, 'AppServer', FakeServer):
            self.assertTrue(self.submit([1], wait=True)['success'])
            self.assertEqual(self.tool.due_checkpoint(3), first)
            reply = self.submit([2, 1], wait=True)
            self.assertNotIn('started in the background', reply['contentItems'][0]['text'])
            self.assertIn('CHECKPOINT FOCUS:\n' + first['focus'], FakeServer.seen['prompt'])
            self.assertIsNone(self.tool.due_checkpoint(3))
            reply = self.submit([3, 4], wait=False)
            self.assertIn('started in the background', reply['contentItems'][0]['text'])
            with self.tool.lock:
                pending = tuple(self.tool.threads)
            for thread in pending:
                thread.join(2)
            self.assertIn('CHECKPOINT FOCUS:\n' + final['focus'], FakeServer.seen['prompt'])

    def test_recovery_from_receipts_and_invalid_submissions(self):
        first, final = self.schedule()
        folder = self.job / 'design-critique'
        folder.mkdir()
        (folder / 'previous.json').write_text(json.dumps({'pages': [1, 2], 'critique': 'earlier'}))
        (folder / 'malformed.json').write_text('{')
        (folder / 'wrong.json').write_text('{"pages":"not a group"}')
        tool = dc.DesignCritique({}, self.job)
        self.assertEqual(tool.submitted_pages, {1, 2})
        self.assertEqual(tool.due_checkpoint(5), final)
        for pages, images in [([3, 4], ['r/page-3.png']), ([3], ['missing.png']),
                              ([3, 3], ['r/page-3.png', 'r/page-4.png'])]:
            self.assertFalse(tool.handle({'arguments': {'pages': pages, 'images': images}})['success'])
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError('unavailable')):
            reply = tool.handle({'arguments': {'pages': [3], 'images': ['r/page-3.png'], 'wait': False}})
            self.assertFalse(reply['success'])
        self.assertEqual(tool.submitted_pages, {1, 2})
        self.assertEqual(tool.started, 0)

    def test_bounded_wait_preserves_late_feedback(self):
        self.schedule()
        release = threading.Event()
        def run(images, refs, pages, tick, **kwargs):
            if pages == [1, 2]:
                release.wait(3)
            return self.tool.reply(True, f'notes for {pages}')
        with patch.object(dc, 'BACKGROUND_WAIT_SECONDS', 0), patch.object(self.tool, '_run', side_effect=run):
            try:
                self.submit([1, 2])
                reply = self.submit([3, 4], wait=True)
                self.assertIn('still pending', reply['contentItems'][0]['text'])
                with self.tool.lock:
                    pending = tuple(self.tool.threads)
            finally:
                release.set()
            for thread in pending:
                thread.join(2)
        self.assertIn('notes for [1, 2]', self.tool.deliver())
        self.assertEqual(self.tool.deliver(), '')

    def test_applied_reference_images_and_verbatim_advisor_migration(self):
        (self.job / 'outline.json').write_text('{"slides":[{"id":"z-cover"},{"id":"a-body"},{"id":"end"}]}')
        folder = self.job / 'references'
        folder.mkdir()
        refs, receipts = [], {}
        for i in range(5):
            evidence = f'references/ref{i}.png'
            (self.job / evidence).write_bytes(str(i).encode())
            refs.append({'id': f'R{i}', 'inspection': 'local_image', 'evidence': './' + evidence,
                         'source': f'https://example.test/{i}', 'distance': 'middle', 'principle': 'paraphrased',
                         'applications': [{'pages': ['a-body', 'end'] if i == 4 else ['z-cover']}]})
            receipts[evidence] = {'principle': f'原句 {i} — keep exactly.',
                                  'migrations': [{'distance': d, 'page': f'{d}方案{i}'} for d in ('near', 'middle', 'far')]}
        (self.job / 'decision-plan.json').write_text(json.dumps({'references': refs}))
        (self.job / 'design-study').mkdir()
        (self.job / 'design-study/migrate.json').write_text(json.dumps(receipts))
        self.assertEqual(self.tool._registered_references(pages=[2]), [folder / 'ref4.png'])
        self.assertEqual(self.tool._registered_references(pages=[5]), [folder / f'ref{i}.png' for i in range(3)])
        self.assertTrue(self.call(images=['r/page-2.png'], pages=[2])['success'])
        prompt = FakeServer.seen['prompt']
        self.assertEqual(FakeServer.seen['images'], ['00.png', '01.png'])
        rows, _ = json.JSONDecoder().raw_decode(prompt.split('APPLIED BORROWING PRINCIPLES:\n', 1)[1])
        self.assertEqual(rows, [{'id': 'R4', 'pages': [2], 'principle': '原句 4 — keep exactly.',
                                 'distance': 'middle', 'migration_page': 'middle方案4', 'evidence': './references/ref4.png'}])
        for excluded in ('paraphrased', 'near方案', 'far方案', '原句 0'):
            self.assertNotIn(excluded, prompt)

    def test_synthesis_shows_preconditions_and_recipe_for_reviewed_page(self):
        folder = self.job / 'design-study'
        folder.mkdir()
        row = {'take': [{'aspect': 'color_ratio', 'detail': 'gold accents'}], 'leave': ['poster title'],
               'why_it_works': 'matte paper', 'adaptation': 'boost projection contrast'}
        (folder / 'synthesis.json').write_text(json.dumps({'references': {'ref.jpg': row},
            'deck_synthesis': {'rhythm_plan': 'alternate near and wide views'},
            'page_recipes': [{'page': 1, 'synthesis_idea': 'wrong page'}, {'page': 2, 'synthesis_idea': 'actual bowl'}]}))
        report = self.tool._borrowing_principles([({'id': 'R1', 'evidence': './ref.jpg'}, [2])])
        for phrase in ('gold accents', 'poster title', 'matte paper', 'boost projection contrast',
                       'alternate near and wide views', 'actual bowl'):
            self.assertIn(phrase, report)
        self.assertNotIn('wrong page', report)


if __name__ == '__main__': unittest.main()
