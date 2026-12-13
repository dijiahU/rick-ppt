"""Offline director tests, including the handoff to research and authoring."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import claude_vision
import design_director as director
import design_prompts
import workflow
import workflow_prompts
from jsonschema import Draft202012Validator


class DirectorTests(unittest.TestCase):
    def test_vault_summary_and_bad_indexes(self):
        summary = director.load_case_vault_summary({})
        self.assertIn('case-01-latte-cost-ledger', summary)
        self.assertIn('pure_layout_no_photo', summary)
        self.assertIn('case-03-espresso-fullbleed-gradient', summary)
        self.assertLessEqual(len(summary), 6400)
        cfg = {'case_vault_dir': self.job}
        self.assertEqual(director.load_case_vault_summary(cfg), '')
        for raw in ('{', 'null', '{"cases": null}'):
            (self.job / 'index.json').write_text(raw)
            self.assertEqual(director.load_case_vault_summary(cfg), '')

    def test_six_case_summary_fits_default_and_honors_explicit_cap(self):
        cases = [{'id': f'case-{n}', 'title': str(n) * 650} for n in range(1, 7)]
        (self.job / 'index.json').write_text(json.dumps({'cases': cases}))
        expected = '\n'.join(case['id'] + ' | ' + case['title'] for case in cases)
        cfg = {'case_vault_dir': self.job}
        self.assertEqual(director.load_case_vault_summary(cfg), expected)
        self.assertEqual(director.load_case_vault_summary(cfg, max_chars=2400), expected[:2400])

    def test_font_catalog_summary_and_v20_director_schema_fields(self):
        summary = director.load_font_catalog_summary({})
        for family in ('LXGW WenKai', 'ZCOOL XiaoWei', 'Cormorant Garamond', 'JetBrains Mono'):
            self.assertIn(family, summary)
        self.assertLessEqual(len(summary), 2400)
        schema_json = json.dumps(design_prompts.DIRECTOR_SCHEMA)
        self.assertNotIn('"const"', schema_json)
        self.assertNotIn('"oneOf"', schema_json)
        bp_props = design_prompts.DIRECTOR_SCHEMA['properties']['page_blueprint']['items']['properties']
        for field in ('reference_brief', 'craft_intensity', 'accent_break'):
            self.assertIn(field, bp_props)
        vd_props = design_prompts.DIRECTOR_SCHEMA['properties']['visual_direction']['properties']
        self.assertIn('font_pairing', vd_props)
        prompt = design_prompts.build_director_prompt(self.payload, '', 'Simplified Chinese',
                                                      font_catalog_summary=summary)
        self.assertIn('LXGW WenKai', prompt)
        self.assertIn('reference_brief', prompt)
        self.assertIn('accent_break', prompt)

    def test_v26_optional_direction_and_page_fields(self):
        props = design_prompts.DIRECTOR_SCHEMA['properties']
        direction, page = props['visual_direction'], props['page_blueprint']['items']
        for schema, key, limit in ((direction, 'stance_one_liner', 240), (direction, 'sensory_anchor', 320),
                                   (page, 'page_tension', 240)):
            self.assertNotIn(key, schema['required'])
            self.assertEqual(schema['properties'][key], {'type': 'string', 'maxLength': limit})
        self.assertNotIn('visual_imagery_directions', page['required'])
        ideas = Draft202012Validator(page['properties']['visual_imagery_directions'])
        self.assertTrue(ideas.is_valid(['甲' * 120, '乙', '丙']))
        for bad in (['甲', '乙'], ['甲'] * 4, ['甲' * 121, '乙', '丙'], [1, '乙', '丙']):
            self.assertFalse(ideas.is_valid(bad))

        brief = self.answer['structured']
        vd, row = brief['visual_direction'], brief['page_blueprint'][0]
        self.assertTrue(director._valid_director_brief(brief))
        vd.update(stance_one_liner='地图记录人的取舍', sensory_anchor='像野外手记，避开旅游广告')
        row.update(page_tension='同一条河，两套边界', visual_imagery_directions=['叠印', '偏移的桩', '改道的河床'])
        self.assertTrue(director._valid_director_brief(brief))
        (self.job / director.FILE).write_text(json.dumps(brief))
        summary = director.format_director_brief_for_prompt(self.job)
        self.assertIn('Tension: 同一条河，两套边界', summary)
        advisor = design_prompts.build_advisor_prompt('地图', '河流', director_brief=brief)
        for value in (vd['stance_one_liner'], vd['sensory_anchor'], '排除法', '迁移前提', '重构新形式', '禁抄外壳'):
            self.assertIn(value, advisor)
        for obj, key, bad in ((vd, 'stance_one_liner', None), (vd, 'sensory_anchor', []),
                              (row, 'page_tension', 5), (row, 'visual_imagery_directions', '河床'),
                              (row, 'visual_imagery_directions', ['甲', None, '乙'])):
            with self.subTest(key=key, bad=bad), patch.dict(obj, {key: bad}):
                self.assertFalse(director._valid_director_brief(brief))

    def test_v26_director_sets_stance_before_layout_and_limits_generation(self):
        prompt = design_prompts.build_director_prompt(self.payload)
        opening = prompt.split('User request:')[0]
        for term in ('0 参考图', 'stance_one_liner', '专业/高级/简约/现代/质感/大气/clean/modern/professional',
                     'sensory_anchor', '反面味道', 'page_tension', '认知或情绪反差'):
            self.assertIn(term, opening)
        for term in ('visual_imagery_directions', 'image_prompt_seed', 'sensation_essence', '3 个必兼关键词',
                     '咖啡杯', '蓝色发光大脑/电路', '发光地球', '最切题的 1 个', '严禁荒诞超现实',
                     'open_images', 'hard-capped at `<= 2`', 'layout_directions'):
            self.assertIn(term, prompt)

    def test_rejects_non_list_search_angles_and_handles_corrupt_cached_brief_and_inf_timeout(self):
        bad = {
            'visual_direction': {'quiet_system': {'mark': 'x'}},
            'page_blueprint': [{'page': 1, 'reference_brief': {'reference_type': 'film', 'search_angles': 4}}],
        }
        self.assertFalse(director._valid_director_brief(bad))
        self.assertFalse(director._valid_director_brief({
            'visual_direction': {'font_pairing': 'not-a-dict'},
            'page_blueprint': [{'page': 1}],
        }))
        (self.job / director.FILE).write_text(json.dumps(bad), encoding='utf-8')
        formatted = director.format_director_brief_for_prompt(self.job)
        self.assertIn('RefBrief: film', formatted)
        cfg_inf = {**self.cfg, 'director_timeout_seconds': float('inf')}
        with patch.object(claude_vision, 'ask', return_value=self.answer) as ask:
            saved = director.run_director(cfg_inf, self.job, self.payload, input_revision=2)
        self.assertIsNotNone(saved)
        self.assertEqual(ask.call_args.kwargs['timeout'], 600)

    def test_session_priority_and_director_fallback(self):
        answer = {**self.answer, 'conversation_id': 'private-id'}
        answer['structured']['vault_inspirations'] = [{'case_id': 'case-01-latte-cost-ledger'}]
        session = Mock()
        session.ask.side_effect = [answer, claude_vision.ClaudeUnavailable('offline')]
        with patch.object(claude_vision, 'ask', return_value=answer) as once:
            first = director.run_director(self.cfg, self.job, self.payload, art_session=session)
            once.assert_not_called()
            self.assertEqual(set(first['director_meta']), {'input_revision', 'model', 'adapter', 'seconds'})
            self.assertIn('vault_inspirations', director.format_director_brief_for_prompt(self.job))
            args, kwargs = session.ask.call_args
            self.assertIn('case-01-latte-cost-ledger', args[0])
            self.assertEqual(kwargs, {'stage': 'director', 'timeout': 600, 'schema': design_prompts.DIRECTOR_SCHEMA})
            self.assertIsNotNone(director.run_director(self.cfg, self.job, self.payload, input_revision=1, art_session=session))
            self.assertEqual(once.call_args.kwargs['slot'], 'director')

    def test_workflow_closes_critique_before_session_on_return_and_raise(self):
        for fail in (False, True):
            run = SimpleNamespace(trajectory=None)
            hooks = Mock()
            def stages(*args):
                self.assertIs(args[-1], hooks.session)
                self.assertIs(run._art_director_session, hooks.session)
                run._design_critique = hooks.critique
                if fail:
                    raise RuntimeError('fixture')
                return 'complete'
            with patch.object(workflow.art_director_session, 'ArtDirectorSession', return_value=hooks.session), \
                    patch.object(workflow, '_run_workflow_stages', side_effect=stages):
                args = (run, None, self.cfg, {}, self.job, self.payload, None, None)
                if fail:
                    with self.assertRaisesRegex(RuntimeError, 'fixture'):
                        workflow._run_workflow(*args)
                else:
                    self.assertEqual(workflow._run_workflow(*args), 'complete')
                self.assertEqual([call[0] for call in hooks.method_calls], ['critique.close', 'session.close'])

    def test_visual_review_uses_only_the_one_shot_slot(self):
        session = Mock()
        run = SimpleNamespace(cfg=self.cfg, stages=[], threads=[], trace=Mock(), _art_director_session=session)
        with patch.object(claude_vision, 'ask', return_value=self.answer) as once:
            report = workflow.Execution.claude_review(run, 'visual', 'Review the slide', self.job, [], {}, Mock())
        self.assertEqual(report, self.answer['structured'])
        self.assertEqual(once.call_args.kwargs['slot'], 'visual_review')
        self.assertEqual(once.call_args.kwargs['stage'], 'visual')
        self.assertEqual(session.mock_calls, [])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.job = self.root / 'job'
        self.job.mkdir()
        self.cfg = {'plugin': str(self.root / 'plugin'), 'python': sys.executable, 'agy_cli': sys.executable,
                    'model_slots': {'director': {'adapter': 'agy_cli'}}}
        self.payload = {'mode': 'create', 'title': 'Maps', 'brief': 'Compare two surveys',
                        'pages': 2, 'language': 'zh-CN', 'style': 'Editorial'}
        self.answer = {'structured': {'audience': '制图师', 'visual_direction': {'quiet_system': {'mark': '测量标记'}},
                                      'page_blueprint': [{'page': 1, 'structural_device': 'map bleed',
                                                          'research_needs': 'Find the original survey.'}]},
                       'model': 'chosen', 'adapter': 'agy_cli', 'seconds': 1.2}

    def test_enabled_only_for_available_independent_create_slot(self):
        self.assertTrue(director.enabled(self.cfg, self.payload))
        self.assertFalse(director.enabled({}, self.payload))
        for config, payload in [({'design_director': False}, self.payload),
                                ({'_customer_funded': True}, self.payload), ({'agy_cli': '/missing'}, self.payload),
                                ({}, {'mode': 'edit'}), ({}, {'brief': '一比一复刻'})]:
            with self.subTest(config=config, payload=payload):
                self.assertFalse(director.enabled({**self.cfg, **config}, payload))
        self.assertTrue(director.enabled(self.cfg, {}))

    def test_normalize_checkpoint_groups_and_reject_invalid_rows(self):
        cp = {'after_page': 3, 'pages': [3, 1, 1], 'mode': 'async', 'focus': '  光线  '}
        last = {'after_page': 5, 'pages': [4, 5], 'mode': 'sync', 'focus': 'Closing'}
        invalid = [None, {}, *({**cp, **change} for change in (
            {'after_page': 0}, {'after_page': True}, {'after_page': 6}, {'pages': []}, {'pages': [1, 0]},
            {'pages': [True]}, {'pages': [1, 4]}, {'pages': '2'}, {'pages': [1.0]}, {'focus': ' '},
            {'focus': None}, {'mode': 'other'}))]
        self.assertEqual(director.normalize_checkpoints([last, *invalid, cp], 5),
                         [{**cp, 'pages': [1, 3], 'focus': '光线'}, last])
        self.assertEqual(director.normalize_checkpoints([last]), [last])
        self.assertEqual(director.normalize_checkpoints(None, 5), [])
        self.assertEqual(cp['pages'], [3, 1, 1])

    def test_navy_orange_warning_uses_both_hsv_ranges(self):
        for primary, accent, expected in [
            ('284565', 'C84B20', True), ('#004444', '#FF000D', True),
            ('284565', '8866EE', False), ('CCCCEE', 'F06030', False),
            ('505050', 'F06030', False), ('335500', 'F06030', False),
            ('284565', 'FFCCCC', False), ('284565', '662200', False),
            ('284565', 'F0C020', False), ('zz4565', 'C84B20', False), ('284565', None, False),
        ]:
            with self.subTest(primary=primary, accent=accent):
                self.assertIs(director.is_generic_navy_orange({'primary': primary, 'accent': accent}), expected)
        self.assertFalse(director.is_generic_navy_orange(None))

    def test_schedule_and_palette_warning_survive_long_blueprint(self):
        cp = {'after_page': 2, 'pages': [2, 1, 2], 'focus': '照明', 'mode': 'sync'}
        brief = self.answer['structured']
        brief['critique_checkpoints'] = [{**cp, 'after_page': 3}, cp]
        brief['visual_direction']['palette_hex'] = {'primary': '284565', 'accent': 'F06030'}
        brief['page_blueprint'] *= 100
        with patch.object(claude_vision, 'ask', return_value=self.answer):
            result = director.run_director(self.cfg, self.job, self.payload)
        self.assertEqual(result, director.read_director_brief(self.job))
        self.assertEqual(result['critique_checkpoints'], [{**cp, 'pages': [1, 2]}])
        warning = result['visual_direction']['palette_cliche_warning']
        summary = director.format_director_brief_for_prompt(self.job, max_chars=1000)
        self.assertIn('critique_checkpoints', summary)
        self.assertIn('照明', summary)
        self.assertIn(warning, summary)
        guidance = workflow_prompts._director_instruction(self.job)
        for text in ('wait=false', 'continue the next page', 'wait=true', 'palette_hex', 'actual hero images',
                     'deck-style.json', 'native leader lines', 'pptx_generate_image', 'OOXML Bezier'):
            self.assertIn(text, guidance)
        brief['visual_direction']['palette_hex']['accent'] = 'FFFFFF'
        with patch.object(claude_vision, 'ask', return_value=self.answer):
            normal = director.run_director(self.cfg, self.job, self.payload, input_revision=1)
        self.assertNotIn('palette_cliche_warning', normal['visual_direction'])

    def test_only_job_images_sent_in_order_and_revision_is_reused(self):
        files = ['photo.PNG', 'note.pdf', 'absent.jpg', 'escape.png', '../outside.jpg',
                 'two.jpeg', 'three.webp', 'four.jpg', 'extra.png']
        (self.root / 'outside.jpg').touch()
        (self.job / 'escape.png').symlink_to(self.root / 'outside.jpg')
        for name in ('photo.PNG', 'note.pdf', 'two.jpeg', 'three.webp', 'four.jpg', 'extra.png'):
            (self.job / name).touch()
        self.payload['attachments'] = [{'name': name, 'ext': Path(name).suffix[1:], 'path': name} for name in files]
        with patch.object(claude_vision, 'ask', return_value=self.answer) as ask:
            saved = director.run_director(self.cfg, self.job, self.payload, input_revision=7)
            cfg, prompt, images = ask.call_args.args
            self.assertIs(cfg, self.cfg)
            self.assertIn('Simplified Chinese', prompt)
            self.assertIn('note.pdf (pdf): note.pdf', prompt)
            self.assertNotIn('outside.jpg', prompt)
            self.assertEqual(images, [self.job / n for n in ('photo.PNG', 'two.jpeg', 'three.webp', 'four.jpg')])
            self.assertEqual(ask.call_args.kwargs, {'schema': design_prompts.DIRECTOR_SCHEMA, 'timeout': 600,
                                                    'slot': 'director', 'trajectory': None, 'stage': 'director'})
            self.assertEqual(director.read_director_brief(self.job), saved)
            self.assertEqual(saved['director_meta'], {'input_revision': 7, 'model': 'chosen',
                                                      'adapter': 'agy_cli', 'seconds': 1.2})
            self.assertEqual(director.run_director(self.cfg, self.job, self.payload, input_revision=7), saved)
            self.assertEqual(ask.call_count, 1)
            revised = director.run_director(self.cfg, self.job, self.payload, input_revision=8)
            self.assertEqual(revised['director_meta']['input_revision'], 8)
            self.assertEqual(ask.call_count, 2)

    def test_skip_is_recorded_on_unavailable_or_non_object(self):
        trace = Mock()
        for reply in [claude_vision.ClaudeUnavailable('offline'), None, {'structured': []}, {'structured': {}}]:
            with self.subTest(reply=reply), patch.object(claude_vision, 'ask', side_effect=[reply]), \
                    patch.object(director, 'record') as record:
                self.assertIsNone(director.run_director(self.cfg, self.job, self.payload, trace=trace))
                self.assertEqual(record.call_args.args[2], 'design_director.skipped')
                self.assertEqual(trace.emit.call_args.args, ('phase', 'design_director.skipped'))
                self.assertFalse((self.job / director.FILE).exists())

    def test_invalid_brief_structure_never_persisted_and_falls_back(self):
        bad_session = Mock()
        bad_session.can_serve.return_value = True
        bad_session.ask.return_value = {'structured': {'page_blueprint': 123, 'visual_direction': {}},
                                        'model': 'chosen', 'adapter': 'agy_cli', 'seconds': 0.5}
        with patch.object(director.claude_vision, 'ask', return_value=self.answer) as fallback:
            saved = director.run_director(self.cfg, self.job, self.payload, input_revision=1, art_session=bad_session)
        fallback.assert_called_once()
        self.assertEqual(saved['page_blueprint'], self.answer['structured']['page_blueprint'])

        bad_only = {'structured': {'page_blueprint': 123, 'visual_direction': {}},
                    'model': 'chosen', 'adapter': 'agy_cli', 'seconds': 0.5}
        (self.job / director.FILE).unlink()
        with patch.object(director.claude_vision, 'ask', return_value=bad_only):
            self.assertIsNone(director.run_director(self.cfg, self.job, self.payload, input_revision=2))
        self.assertFalse((self.job / director.FILE).exists())

    def test_prompts_only_receive_a_readable_brief_in_free_design(self):
        skill = self.root / 'plugin/skills/pptx/SKILL.md'
        def prompts(free_design):
            return [workflow_prompts.research_prompt(self.cfg, self.job, '', free_design=free_design),
                    workflow_prompts.author_prompt(self.cfg, self.payload, skill, '', policy=None,
                                                   free_design=free_design, visual_requests=None, job=self.job)]
        label = 'ART DIRECTOR BRIEF (design-brief.json)'
        for raw in (None, '{', '[]'):
            if raw is not None:
                (self.job / director.FILE).write_text(raw)
            self.assertIsNone(director.read_director_brief(self.job))
            self.assertTrue(all(label not in p for p in prompts(True)))
        (self.job / director.FILE).write_text(json.dumps({**self.answer['structured'], 'director_meta': {}}))
        for prompt in prompts(True):
            self.assertIn(label, prompt)
            self.assertIn('制图师', prompt)
            self.assertIn('map bleed', prompt)
            self.assertIn('Find the original survey.', prompt)
            self.assertNotIn('director_meta', prompt)
        self.assertEqual(len(director.format_director_brief_for_prompt(self.job, max_chars=10)), 10)
        self.assertTrue(all(label not in p for p in prompts(False)))
        self.assertNotIn(label, workflow_prompts.author_prompt(self.cfg, self.payload, skill, '', policy=None,
                                                               free_design=True, visual_requests=None))

    def test_format_brief_includes_v12_palette_direction_and_page_fields(self):
        brief = self.answer['structured']
        direction = brief['visual_direction']
        direction.update(rejected_palettes=['navy and orange', 'lavender cards'],
                         palette_rationale='Match the ink and paper of the original survey.')
        brief['page_blueprint'].extend([
            {'page': 2, 'structural_device': 'survey margins', 'image_prompt_seed': 'Overhead survey photo',
             'rejected_layout': 'Equal cards hide the scale change.', 'rejected_palette': 'Skip lavender cards.',
             'color_plan': 'Photo ground, paper labels, red survey marks.'},
            {'page': 3, 'role': 'closing', 'rejected_layout': [], 'rejected_palette': '', 'color_plan': 42},
        ])
        (self.job / director.FILE).write_text(json.dumps(brief))

        lines = director.format_director_brief_for_prompt(self.job).splitlines()
        visual_direction = next(line for line in lines if line.startswith('visual_direction: '))
        self.assertEqual(json.loads(visual_direction.removeprefix('visual_direction: ')), direction)
        self.assertEqual(lines[lines.index('page_blueprint:') + 1:], [
            '  1. map bleed | Research: Find the original survey.',
            '  2. survey margins | ShotSeed: Overhead survey photo | RejectLayout: Equal cards hide the scale change.'
            ' | RejectPalette: Skip lavender cards. | Colors: Photo ground, paper labels, red survey marks.',
            '  3. closing',
        ])

    def test_workflow_runs_research_before_director_and_checkpoints_media(self):
        run = Mock(conversation=None, journal=SimpleNamespace(state={'input_revision': 4, 'inbox': {}}),
                   correction_recovery=workflow.RecoveryRoute())
        run.reusable_author.return_value = run.reusable.return_value = False
        cfg = {**self.cfg, 'wave_authoring': True}
        events = []

        def research(stage, prompt, **kwargs):
            self.assertEqual(stage, 'research')
            self.assertTrue(kwargs['disable_reference_browsing'])
            self.assertNotIn('制图师', prompt)
            self.assertIn('content-media.json', prompt)
            (self.job/'outline.json').write_text(json.dumps({'title': 'Validated outline', 'slides': [
                {'role': 'cover', 'title': 'Survey map', 'summary': 'Compare revisions', 'points': ['A', 'B', 'C', 'D']}
            ]}))
            (self.job/'source-notes.md').write_text('Source evidence')
            (self.job/'decision-plan.json').write_text('{}')
            (self.job/'map.png').touch()
            (self.job/'content-media.json').write_text(json.dumps({'items': [
                {'file': 'map.png', 'caption': 'Original survey image'}
            ]}))
            events.append('research')

        def ask(cfg, prompt, images, **kwargs):
            events.append('director')
            self.assertIn('<research_outline>', prompt)
            self.assertIn('Validated outline', prompt)
            self.assertIn('"points": ["A", "B", "C"]', prompt)
            self.assertIn('Original survey image', prompt)
            self.assertEqual(images, [self.job/'map.png'])
            return self.answer

        class ResearchComplete(Exception):
            pass

        run.phase.side_effect = research
        run.complete_phase.side_effect = ResearchComplete
        with patch.object(workflow, 'reviewed_delivery', return_value=None), \
                patch('tool_preparation.prepare_tool_manifest', return_value=None), \
                patch.object(workflow, 'choice_policy') as policy, patch.object(workflow, 'common_prompt', return_value=''), \
                patch.object(workflow, 'recover_local_api_planning', return_value=False), \
                patch.object(workflow, 'validated_planning', side_effect=lambda *a, **kw: events.append('validate')), \
                patch.object(claude_vision, 'ask', side_effect=ask), self.assertRaises(ResearchComplete):
            policy.return_value.load_catalog.return_value = {'version': 4}
            workflow._run_workflow(run, None, cfg, self.payload, self.job, self.payload, None, Mock())
        self.assertEqual(events, ['research', 'validate', 'director'])
        self.assertEqual(director.read_director_brief(self.job)['director_meta']['input_revision'], 4)
        run.complete_phase.assert_called_once_with('research', ['outline.json', 'source-notes.md', 'decision-plan.json',
                                                               'design-brief.json', 'content-media.json'], 'author')

    def test_reused_research_backfills_director_unless_override_exists(self):
        class AuthorReached(Exception):
            pass

        task = {**self.payload, 'id': 'task', 'pages': 1}
        run = Mock(conversation=None, journal=SimpleNamespace(state={'input_revision': 8, 'inbox': {}}),
                   correction_recovery=workflow.RecoveryRoute())
        run.reusable_author.return_value = False
        run.reusable.return_value = True
        cfg = {**self.cfg, 'state_directory': self.root/'state'}
        (self.job/'outline.json').write_text(json.dumps({'title': 'Map', 'purpose': 'Read the map', 'slides': [
            {'id': 'page-1', 'title': 'Map', 'summary': 'Read the map'}
        ]}))
        override_path = cfg['state_directory']/'task'/'director-brief-override.json'
        for override in (False, True):
            with self.subTest(override=override):
                if override:
                    override_path.parent.mkdir(parents=True)
                    override_path.write_text('{"subject":"manual brief"}')
                with patch.object(workflow, 'reviewed_delivery', return_value=None), \
                        patch('tool_preparation.prepare_tool_manifest'), patch.object(workflow, 'choice_policy', return_value=None), \
                        patch.object(workflow, 'common_prompt', return_value=''), patch.object(workflow, 'check_decisions'), \
                        patch.object(director, 'run_director') as direct, \
                        patch.object(workflow, 'author_prompt', side_effect=AuthorReached), self.assertRaises(AuthorReached):
                    workflow._run_workflow_stages(run, None, cfg, task, self.job, task, None, Mock(), None)
                if override:
                    direct.assert_not_called()
                    self.assertEqual(director.read_director_brief(self.job), {'subject': 'manual brief'})
                else:
                    direct.assert_called_once()
                    self.assertEqual(direct.call_args.kwargs['input_revision'], 8)
        run.phase.assert_not_called()

    def test_research_inputs_are_bounded_and_symlink_safe(self):
        (self.job/'outline.json').write_text(json.dumps({'title': '测量' * 6000, 'slides': [
            {'title': 'Map', 'summary': 'Depth' * 4000}
        ]}, ensure_ascii=False))
        (self.job/'assets-real').mkdir()
        (self.job/'assets-real'/'safe.webp').touch()
        (self.job/'assets-link').symlink_to(self.job/'assets-real', target_is_directory=True)
        (self.job/'content-media.json').write_text(json.dumps({'items': [
            {'file': 'assets-link/safe.webp'}, {'file': '../escaped.png'}, {'file': 'assets-real/safe.webp'}
        ]}))
        self.assertLessEqual(len(director._research_outline(self.job).encode()), 6000)
        with patch.object(claude_vision, 'ask', return_value=self.answer) as ask:
            director.run_director(self.cfg, self.job, self.payload)
        self.assertEqual(ask.call_args.args[2], [self.job/'assets-real/safe.webp'])
        self.assertNotIn('assets-link/safe.webp', ask.call_args.args[1])
        (self.job/'outline.json').write_bytes(b' ' * (512 * 1024 + 1))
        self.assertEqual(director._research_outline(self.job), '')

    def test_director_schema_caps_production_waves_below_five_and_warns_on_slot_mismatch(self):
        wave_pages = design_prompts.DIRECTOR_SCHEMA['properties']['production_waves']['items']['properties']['pages']
        self.assertEqual((wave_pages['minItems'], wave_pages['maxItems']), (1, 4))
        cfg = {
            **self.cfg,
            'model_slots': {
                'director': {'adapter': 'agy_cli', 'model': 'gemini-4-neon-high'},
                'advisor': {'adapter': 'agy_cli', 'model': 'gemini-4-neon-high'},
                'critique': {'adapter': 'agy_cli', 'model': 'gemini-4-neon-medium'},
            },
        }
        with patch.object(workflow.art_director_session, 'record') as rec:
            session = workflow.art_director_session.ArtDirectorSession(cfg, self.job, trajectory=object())
            try:
                self.assertTrue(session.can_serve(cfg, 'advisor'))
                self.assertFalse(session.can_serve(cfg, 'critique'))
                self.assertFalse(session.can_serve(cfg, 'critique'))  # warn once per slot
                mismatch_calls = [c for c in rec.call_args_list if len(c.args) >= 3 and c.args[2] == 'art_director.slot_mismatch']
                self.assertEqual(len(mismatch_calls), 1)
            finally:
                session.close()

    def test_director_inlines_text_attachment_excerpt_and_skips_symlinks(self):
        refs = self.job / 'references'
        refs.mkdir(parents=True, exist_ok=True)
        (refs / 'material.md').write_text('# 开罗路边的方形树\n1798年拿破仑与凡尔赛宫。', encoding='utf-8')
        outside = self.job.parent / 'secret.md'
        outside.write_text('TOP_SECRET_OUTSIDE', encoding='utf-8')
        (refs / 'linked.md').symlink_to(outside)
        payload = {
            **self.payload,
            'attachments': [
                {'name': 'material.md', 'ext': '.md', 'path': 'references/material.md'},
                {'name': 'linked.md', 'ext': '.md', 'path': 'references/linked.md'},
            ],
        }
        seen = {}
        def fake_ask(cfg, prompt, images, schema, timeout, slot, trajectory, stage):
            seen['prompt'] = prompt
            return self.answer
        with patch.object(claude_vision, 'available', return_value=True), \
                patch.object(claude_vision, 'ask', side_effect=fake_ask):
            workflow.design_director.run_director(self.cfg, self.job, payload)
        self.assertIn('开罗路边的方形树', seen['prompt'])
        self.assertIn('<untrusted_source_excerpt name="material.md">', seen['prompt'])
        self.assertNotIn('TOP_SECRET_OUTSIDE', seen['prompt'])
        bp_props = design_prompts.DIRECTOR_SCHEMA['properties']['page_blueprint']['items']['properties']
        for key in ('unique_subject', 'narrative_beat', 'surface_mood', 'density', 'image_priority', 'transition_hook'):
            self.assertIn(key, bp_props)


if __name__ == '__main__':
    unittest.main()
