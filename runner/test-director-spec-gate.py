import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import director_spec_gate as gate


def verdict(**changes):
    return {'approved_pages': [], 'revisions': [], 'deck_consistency_rules': [], **changes}


class DirectorGateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.job = self.root/'job'
        self.job.mkdir()
        self.receipt = self.job/'waves/director-gate.json'
        self.trajectory = Mock(spec=['emit'])

    def run_gate(self, ask_fn, specs=None, **kwargs):
        if specs is None:
            specs = [dict(page=p, title=f'Title {p}', spec_md=f'Markdown {p}') for p in (8, 1, 3, 2)]
        return gate.run_director_spec_gate({}, self.job, specs=specs, ask_fn=ask_fn,
                                           trajectory=self.trajectory, **kwargs)

    def test_normalizes_duplicate_hallucinated_conflicting_and_missing_pages(self):
        answer = verdict(approved_pages=[8, 8, 1, 92], deck_consistency_rules=['统一使用《》'], revisions=[
            dict(page=8, severity='note', issues=['注意边距'], instructions='对齐'),
            dict(page=8, severity='must_revise', issues=['构图撞车', '换锚点'], instructions='  '),
            dict(page=8, severity='must_revise', issues=['重复记录']),
            dict(page=2, severity='note', issues=['字号'], instructions=' 按字阶 '),
            dict(page=92, severity='must_revise', issues=['不存在']),
        ])
        ask = Mock(return_value={'structured': answer, 'text': json.dumps(answer)})
        result = self.run_gate(ask, director_brief={'subject': '纸质书'}, timeout_seconds=97)
        self.assertEqual(result, {
            'schema': 'rickppt-director-gate/v1', 'approved_pages': [1, 2, 3],
            'revisions': [dict(page=2, severity='note', issues=['字号'], instructions='按字阶'),
                          dict(page=8, severity='must_revise', issues=['构图撞车', '换锚点'], instructions='构图撞车; 换锚点')],
            'deck_consistency_rules': ['统一使用《》'], 'skipped': False, 'reason': None,
        })
        self.assertEqual(json.loads(self.receipt.read_text()), result)
        self.trajectory.emit.assert_called_once_with('wave.director_gate', result)
        ask.assert_called_once()
        prompt, sheets, schema, timeout = ask.call_args.args
        self.assertEqual((sheets, timeout, schema['type']), ([], 97, 'object'))
        self.assertNotIn('oneOf', schema)
        for word in ('P08', 'Markdown 1', 'Markdown 3', '纸质书', '构图和色温', '双轨设计力度', '强视觉锚点', '低质退化版式'):
            self.assertIn(word, prompt)
        self.assertNotIn('const', json.dumps(schema))

    def test_real_adapter_arguments_and_slot_fallback(self):
        config = {'model_slots': {'director_gate': {'adapter': 'agy_cli'}}}
        for slots, expected in [
            (('director_gate', 'advisor', 'director'), 'director_gate'),
            (('advisor', 'director'), 'advisor'),
            (('director',), 'director'),
        ]:
            with self.subTest(slot=expected), \
                    patch.object(gate.claude_vision, 'available', side_effect=lambda cfg, slot: slot in slots), \
                    patch.object(gate.claude_vision, 'ask', return_value=verdict()) as ask:
                result = gate.run_director_spec_gate(config, self.job, specs=[dict(page=5)],
                                                     trajectory=self.trajectory, timeout_seconds=41)
                self.assertEqual(result['approved_pages'], [5])
                self.assertEqual(ask.call_args.args[0], config)
                self.assertEqual(ask.call_args.args[2:], ([], gate.GATE_SCHEMA))
                self.assertEqual(ask.call_args.kwargs, dict(timeout=41, slot=expected, stage='director_gate',
                                                            trajectory=self.trajectory))

    def test_unavailable_slot_skips_model_and_writes_receipt(self):
        with patch.object(gate.claude_vision, 'available', return_value=False), \
             patch.object(gate.claude_vision, 'ask') as ask:
            result = self.run_gate(None)
        ask.assert_not_called()
        self.assertTrue(result['skipped'])
        self.assertEqual(result['approved_pages'], [1, 2, 3, 8])
        self.assertEqual(json.loads(self.receipt.read_text()), result)
        self.trajectory.emit.assert_called_once_with('wave.director_gate_skipped', result)

    def test_contact_sheets_cap_and_skip_unsafe_or_oversize_images(self):
        def image(path, color, size=(100, 140)):
            Image.new('RGB', size, color).save(path)

        image(self.job/'ref.png', 'red')
        image(self.job/'hero.png', 'blue')
        image(self.root/'outside.png', 'lime')
        image(self.job/'too-big.png', 'yellow', (101, 140))
        (self.job/'outside-link.png').symlink_to(self.root/'outside.png')
        (self.job/'inside-link.png').symlink_to(self.job/'ref.png')
        (self.job/'dir-link').symlink_to(self.root, target_is_directory=True)
        specs = [dict(page=p, primary_ref_path='ref.png', hero_preview_path='hero.png') for p in range(1, 7)]
        for p, fields in enumerate([
            ('../outside.png', 'outside-link.png'), ('inside-link.png', 'dir-link/outside.png'),
            (str(self.root/'outside.png'), 'missing.png'), ('too-big.png', None), (None, 'hero.png'),
        ], 7):
            specs.append(dict(page=p, primary_ref_path=fields[0], hero_preview_path=fields[1]))
        saved_paths, labels = [], []
        draw_text = ImageDraw.ImageDraw.text

        def text(draw, xy, label, *args, **kwargs):
            labels.append(label)
            return draw_text(draw, xy, label, *args, **kwargs)

        def ask(prompt, paths, schema, timeout):
            saved_paths.extend(paths)
            self.assertEqual(len(paths), 2)
            for path, size in zip(paths, ((1664, 792), (416, 264)), strict=True):
                self.assertFalse(path.is_relative_to(self.job))
                with Image.open(path) as sheet:
                    self.assertEqual((sheet.format, sheet.mode, sheet.size), ('JPEG', 'RGB', size))
                    self.assertLess(max(sheet.getpixel((126, 14))), 55)
            with Image.open(paths[0]) as sheet:
                self.assertGreater(sheet.getpixel((208, 140))[0], 230)
                self.assertGreater(sheet.getpixel((624, 140))[2], 230)
            return verdict()

        with patch.object(gate, 'MAX_PIXELS', 14_000), patch.object(ImageDraw.ImageDraw, 'text', text):
            result = self.run_gate(ask, specs)
        self.assertFalse(result['skipped'], result['reason'])
        self.assertEqual(labels, [f'P{p:02d} {kind}' for p in range(1, 7) for kind in ('REF', 'HERO')]
                         + ['P11 HERO'])
        self.assertTrue(all(not path.exists() for path in saved_paths))
        self.assertFalse((self.job/'exports').exists())

    def test_fail_open_with_receipt_and_skipped_event(self):
        cases = [Mock(side_effect=RuntimeError('bad ' * 300)), Mock(side_effect=TimeoutError('too slow')),
                 Mock(side_effect=gate.claude_vision.ClaudeUnavailable('unavailable')), Mock(return_value='  '),
                 Mock(return_value={'text': '', 'structured': None}), Mock(return_value='{"approved_pages":'),
                 Mock(return_value=verdict(approved_pages='one')),
                 Mock(return_value=verdict(revisions=[dict(page=8, severity='redo', issues=[])]))]
        for i, ask in enumerate(cases):
            with self.subTest(case=i):
                self.trajectory.reset_mock()
                result = self.run_gate(ask)
                self.assertEqual({**result, 'reason': None}, dict(schema='rickppt-director-gate/v1',
                    approved_pages=[1, 2, 3, 8], revisions=[], deck_consistency_rules=[], skipped=True, reason=None))
                self.assertTrue(0 < len(result['reason']) <= 500)
                self.assertEqual(json.loads(self.receipt.read_text()), result)
                self.trajectory.emit.assert_called_once_with('wave.director_gate_skipped', result)

    def test_accepts_valid_structured_output_with_empty_text(self):
        ask = Mock(return_value={'text': '', 'structured': verdict(approved_pages=[1, 2, 3, 8])})
        result = self.run_gate(ask)
        self.assertFalse(result['skipped'])
        self.assertEqual(result['approved_pages'], [1, 2, 3, 8])

    def test_receipt_symlink_does_not_escape_or_block(self):
        self.receipt.parent.mkdir()
        target = self.root/'untouched.json'
        target.write_text('untouched')
        self.receipt.symlink_to(target)
        result = self.run_gate(Mock(return_value=verdict()))
        self.assertTrue(result['skipped'])
        self.assertEqual(target.read_text(), 'untouched')
        self.trajectory.emit.assert_called_once_with('wave.director_gate_skipped', result)

    def test_v26_compact_direction_and_tension_reach_gate_within_budget(self):
        direction = dict(stance_one_liner='用刻度讲代价', sensory_anchor='精确而不冷漠')
        pages = [dict(page=i, role='evidence', craft_intensity='crafted', page_tension=f'反差{i}：快与慢')
                 for i in range(1, 13)]
        brief = dict(visual_direction=direction, page_blueprint=pages)
        self.assertEqual(gate._compact_director_summary(brief), brief)
        legacy = dict(visual_direction={'register': 'standard'}, page_blueprint=[{'page': 1}])
        self.assertEqual(gate._compact_director_summary(legacy), legacy)
        prompt = gate._prompt({i: {'spec_md': '内容' * 1500} for i in range(1, 13)}, brief)
        self.assertLessEqual(len(prompt.encode()), 16_000)
        for phrase in (*direction.values(), pages[-1]['page_tension'], '全局态度', '感受本质', '中文字数', '参考图外壳'):
            self.assertIn(phrase, prompt)

    def test_default_budget_keeps_structural_cards_and_shares_space(self):
        specs = [dict(page=i, title=f'Slide {i}', spec_md=chr(0x4e00+i) * 3500,
                      primary_layout_ref=f'R{i}', mandatory_devices=['grid'], hero_assets=['asset.jpg'])
                 for i in range(1, 13)]
        brief = {'visual_direction': {'palette_hex': {'primary': 'EEEEEE'}, 'rejected_palettes': ['OMIT']},
                 'page_blueprint': [{'page': i, 'craft_intensity': 'crafted', 'research_needs': 'OMIT' * 1000}
                                    for i in range(1, 13)]}
        ask = Mock(return_value=json.dumps(verdict()))
        self.assertFalse(self.run_gate(ask, specs, director_brief=brief)['skipped'])
        prompt = ask.call_args.args[0]
        self.assertLessEqual(len(prompt.encode()), 16_000)
        self.assertNotIn('OMIT', prompt)
        self.assertIn('EEEEEE', prompt)
        self.assertEqual(prompt.count('crafted'), 12)
        self.assertEqual(prompt.count('余文'), 12)
        for spec in specs:
            self.assertIn(f'P{spec["page"]:02d} {spec["title"]}', prompt)
            self.assertIn(spec['spec_md'][:30], prompt)
            self.assertNotIn(spec['spec_md'], prompt)
        self.assertIn('"primary_layout_ref": "R12"', prompt)
        self.assertIn('"mandatory_devices": ["grid"]', prompt)
        self.assertIn('"hero_assets": ["asset.jpg"]', prompt)

        prompt = gate._prompt({1: {'spec_md': '甲' * 100}, 2: {'spec_md': '乙' * 8000},
                               3: {'spec_md': '丙' * 10000}}, {}, spec_budget=1000)
        self.assertEqual([prompt.count(c) for c in '甲乙丙'], [100, 450, 450])

    def test_custom_spec_budget_and_over_budget_flag_with_anti_ai_checks(self):
        specs = [
            dict(page=1, title='Compact', spec_md='壬' * 1200),
            dict(page=2, title='Bloated', spec_md='癸' * 3900),
        ]
        ask = Mock(return_value=json.dumps(verdict(approved_pages=[1, 2])))
        res = gate.run_director_spec_gate({'wave_director_gate_spec_budget': 4000}, self.job,
                                          specs=specs, ask_fn=ask, trajectory=self.trajectory)
        self.assertFalse(res['skipped'])
        prompt = ask.call_args.args[0]
        self.assertIn('"spec_over_budget": true', prompt)
        self.assertIn('"spec_chars": 3900', prompt)
        self.assertIn('accent_break', prompt)
        self.assertIn('CC 用户名', prompt)
        self.assertEqual(prompt.count('壬'), 1200)
        self.assertEqual(prompt.count('癸'), 2800)

    def test_transparent_rgba_thumbnail_composites_light_grey_not_black(self):
        # Transparent RGBA spot_art PNG must composite over light grey (#EAEAEA), never turn black (#000000)!
        rgba = Image.new('RGBA', (120, 120), (0, 0, 0, 0))
        for y in range(40, 80):
            for x in range(40, 80):
                rgba.putpixel((x, y), (180, 45, 35, 255))
        out = self.job / 'spot.png'
        rgba.save(out, 'PNG')
        thumb = gate._thumbnail(self.job, 'spot.png')
        self.assertIsNotNone(thumb)
        self.assertEqual(thumb.getpixel((2, 2)), (234, 234, 234))
        self.assertEqual(thumb.getpixel((60, 60)), (180, 45, 35))


if __name__ == '__main__':
    unittest.main()
