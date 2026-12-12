"""Offline Codex vision routing, accounting and persistent thread lifecycle."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

import art_director_session as art
import claude_vision as vision
import codex_evidence as evidence
import design_director
from design_prompts import DIRECTOR_SCHEMA
import director_spec_gate as gate
from durable import transport_module
from explore_pool import _VET_SCHEMA
from gemini_art_scout import _SPEC_ONLY_SCHEMA, _TURN
from image_qa_broker import QA_SCHEMA
import model_slots
from usage_ledger import UsageLedger
from workflow import Execution


MODEL = 'gpt-6.3-astra'
RAW = dict(input_tokens=12, cached_input_tokens=4, output_tokens=5, reasoning_output_tokens=2)


class CodexVisionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ledger = UsageLedger({'state_directory': self.root}, {'id': 'test', 'lease': 'offline'},
                                  lambda *args: {'ok': True})
        self.addCleanup(self.ledger.close)
        self.cfg = {'_usage_ledger': self.ledger, '_task_service_tier': 'fast', 'vision_stage_max_edge': 100,
                    'model_slots': {name: dict(adapter='codex_cli', model=MODEL, one_shot=True)
                                    for name in model_slots.TEXT_SLOTS}}
        self.which = self.enterContext(patch('shutil.which', side_effect=lambda name: '/mock/codex' if name == 'codex' else None))
        self.factory = self.enterContext(patch.object(evidence, 'AppServer', autospec=True))
        self.enterContext(patch.object(art, 'AppServer', self.factory))
        self.server = self.factory.return_value
        self.server.__enter__.return_value = self.server
        self.server.start_thread.return_value = {'thread': {'id': 'thread'}, 'model': MODEL, 'modelProvider': 'openai'}
        self.server.usage = {}
        self.server.start_turn.side_effect = self.start_turn
        self.server.wait_turn.side_effect = self.wait_turn
        self.server.result_text.return_value = 'Result:\n```json\n{"ok":true}\n```'
        self.sizes = []

    def start_turn(self, thread, prompt, *, images, output_schema):
        self.assertEqual(thread, 'thread')
        for path in images:
            with Image.open(path) as image:
                self.sizes.append(image.size)
        return {'id': f'turn-{self.server.start_turn.call_count}'}

    def wait_turn(self, thread, turn, *, timeout):
        self.assertGreater(timeout, 0)
        self.server.usage[thread, turn] = RAW.copy()
        event = dict(thread_id=thread, turn_id=turn, usage=RAW)
        sink = self.factory.call_args.kwargs.get('on_usage')
        if sink:
            sink(event)
            sink(dict(event, status='completed'))
        return {'status': 'completed'}

    def session(self, **kwargs):
        return self.enterContext(art.ArtDirectorSession(self.cfg, self.root, **kwargs))

    def test_public_evidence_call_keeps_original_image_and_text(self):
        source = self.root / 'source.png'
        Image.new('RGB', (1600, 160)).save(source)
        text = evidence.ask(MODEL, 'xhigh', 'inspect', [source], schema=_TURN)
        self.assertEqual(text, self.server.result_text.return_value)
        self.assertEqual(self.sizes, [(1600, 160)])
        self.assertIsNone(self.server.start_turn.call_args.kwargs['output_schema'])
        self.assertNotIn('on_usage', self.factory.call_args.kwargs)

    def test_recursive_schema_routing(self):
        for schema in (QA_SCHEMA, _VET_SCHEMA):
            self.assertTrue(evidence.is_strict_codex_schema(schema))
            vision.ask(self.cfg, 'inspect', schema=schema, slot='image_qa')
            self.assertIs(self.server.start_turn.call_args.kwargs['output_schema'], schema)
            self.assertEqual(self.server.start_turn.call_args.args[1], 'inspect')
        for schema in (DIRECTOR_SCHEMA, gate.GATE_SCHEMA, _TURN, _SPEC_ONLY_SCHEMA,
                       {'items': {'type': 'object'}}, {**QA_SCHEMA, 'required': [None]},
                       {**QA_SCHEMA, 'additionalProperties': True}, {**QA_SCHEMA, 'properties': None}):
            self.assertFalse(evidence.is_strict_codex_schema(schema))
        for key in ('if', 'then', 'oneOf'):
            self.assertFalse(evidence.is_strict_codex_schema({'anyOf': [{key: {}}]}))

    def test_workflow_review_stage_effort_resize_and_usage(self):
        self.cfg['default_reasoning_effort'] = 'xhigh'
        for name in ('page.png', 'visual-pages-1.png'):
            Image.new('RGB', (3200, 320)).save(self.root / name)
        run = Mock(cfg=self.cfg, trajectory=None, stages=[], threads=[])
        report = Execution.claude_review(run, 'visual-2', 'inspect', self.root,
                                         ['page.png', 'visual-pages-1.png'], _TURN, Mock())
        self.assertEqual(report, {'ok': True})
        self.assertEqual(run.stages[0]['usage'], RAW)
        config = self.factory.call_args.kwargs['config']
        self.assertEqual((config['model_reasoning_effort'], config['service_tier']), ('xhigh', 'fast'))
        call = self.server.start_turn.call_args
        self.assertIsNone(call.kwargs['output_schema'])
        self.assertIn(json.dumps(_TURN, ensure_ascii=False), call.args[1])
        self.assertEqual(self.sizes, [(100, 10), (2880, 288)])
        for path in call.kwargs['images']:
            self.assertEqual(path.parent, self.factory.call_args.kwargs['cwd'])
            self.assertFalse(path.exists())
        row, = self.ledger.records.values()
        self.assertEqual((row['stage'], row['source'], row['model'], row['serviceTier'], row['totalTokens']),
                         ('visual-2', 'codex', MODEL, 'fast', 17))

    def test_one_shot_default_effort_missing_usage_and_bad_json(self):
        self.server.wait_turn.side_effect = None
        self.server.wait_turn.return_value = {'status': 'completed'}
        self.server.usage = MagicMock()
        answer = vision.ask(self.cfg, 'inspect', slot='critique_verify')
        self.assertIsNone(answer['usage'])
        self.assertIsNone(answer['structured'])
        self.assertEqual(self.factory.call_args.kwargs['config']['model_reasoning_effort'], 'high')
        self.server.result_text.return_value = 'malformed'
        trajectory = MagicMock()
        trajectory.events.closed = False
        with self.assertRaises(vision.ClaudeUnavailable):
            vision.ask(self.cfg, 'inspect', schema=_TURN, slot='advisor', trajectory=trajectory)
        trajectory.external_result.assert_called_once()
        self.assertEqual(trajectory.external_result.call_args.args[2], 'format_error')

    def test_one_shot_slots_use_slot_stage_and_only_task_tier(self):
        self.cfg.pop('_task_service_tier')
        self.cfg['default_service_tier'] = 'fast'
        slots = ('content_review', 'critique', 'critique_verify', 'scout_spec', 'image_qa')
        for slot in slots:
            self.assertTrue(vision.available(self.cfg, slot))
            self.cfg['model_slots'][slot]['effort'] = 'xhigh'
            answer = vision.ask(self.cfg, 'review', slot=slot)
            self.assertEqual(answer['usage'], RAW)
            config = self.factory.call_args.kwargs['config']
            self.assertEqual(config['model_reasoning_effort'], 'xhigh')
            self.assertNotIn('service_tier', config)
        self.assertEqual(tuple(row['stage'] for row in self.ledger.records.values()), slots)

    def test_explicit_slot_and_exact_session_binding(self):
        self.assertFalse(art.enabled({}))
        self.assertFalse(vision.available({}, 'advisor'))
        self.cfg['default_reasoning_effort'] = 'xhigh'
        session = self.session()
        self.assertTrue(art.enabled(self.cfg))
        self.assertFalse(model_slots.second_model(self.cfg, 'director'))
        for value in ({}, {'model': MODEL}, {'one_shot': True}, {'model': ' ', 'one_shot': True}):
            cfg = {'model_slots': {'advisor': {'adapter': 'codex_cli', **value}}}
            self.assertFalse(vision.available(cfg, 'advisor'))
            self.assertIsNone(art._codex_slot(cfg, 'advisor'))
        advisor = self.cfg['model_slots']['advisor']
        advisor.update(one_shot=False, persistent=True, effort='xhigh')
        self.assertFalse(vision.available(self.cfg, 'advisor'))
        self.assertTrue(session.can_serve(self.cfg, 'advisor'))
        for change in ({'effort': 'high'}, {'model': 'other'}):
            self.assertFalse(session.can_serve({'model_slots': {'advisor': {**advisor, **change}}}, 'advisor'))
        agy = dict(adapter='agy_cli', model=MODEL, effort='xhigh', executable=sys.executable)
        self.assertFalse(session.can_serve({'model_slots': {'advisor': agy}}, 'advisor'))
        self.which.side_effect = None
        self.which.return_value = None
        self.assertFalse(art.enabled(self.cfg))
        self.assertFalse(vision.available(self.cfg, 'director'))

    def test_persistent_turns_correction_and_ledger(self):
        self.cfg['model_slots']['director']['effort'] = 'xhigh'
        trajectory = MagicMock()
        trajectory.events.closed = False
        session = self.session(trajectory=trajectory)
        self.factory.assert_not_called()
        image = self.root / 'frame.png'
        Image.new('RGB', (320, 160)).save(image)
        self.server.result_text.side_effect = ['invalid', 'Answer: {"fixed":true}', '{"passed":true}']
        first = session.ask('direct', [image], schema=DIRECTOR_SCHEMA, stage='director')
        second = session.ask('inspect', [image], schema=QA_SCHEMA, stage='image_qa')
        self.assertTrue(session.has_director_brief)
        self.assertEqual(first['structured'], {'fixed': True})
        self.assertEqual(first['usage'], {key: 2 * value for key, value in RAW.items()})
        self.assertEqual(second['usage'], RAW)
        self.assertEqual(first['conversation_id'], second['conversation_id'])
        self.assertEqual((first['persistent'], first['adapter'], first['conversation_id']), (True, 'codex_cli', 'thread'))
        self.factory.assert_called_once()
        self.server.start.assert_called_once()
        self.server.start_thread.assert_called_once()
        options = self.factory.call_args.kwargs
        self.assertTrue((session.staging_root / 'tmp').is_dir())
        self.assertEqual(options['cwd'], session.staging_root)
        config = options['config']
        self.assertEqual((config['model'], config['model_reasoning_effort'], config['model_provider'],
                          config['forced_login_method'], config['web_search'], config['features']['image_generation']),
                         (MODEL, 'xhigh', 'openai', 'chatgpt', 'disabled', False))
        self.assertTrue(self.server.start_thread.call_args.kwargs['ephemeral'])
        initial, correction, last = self.server.start_turn.call_args_list
        self.assertIsNone(initial.kwargs['output_schema'])
        self.assertIn(json.dumps(DIRECTOR_SCHEMA, ensure_ascii=False), initial.args[1])
        self.assertNotIn('read_file', initial.args[1])
        self.assertNotIn(str(session.staging_root), initial.args[1])
        self.assertEqual(initial.kwargs['images'][0].parent, session.staging_root / 'turn-001')
        self.assertEqual(correction.kwargs['images'], [])
        self.assertIn('Correct', correction.args[1])
        self.assertIs(last.kwargs['output_schema'], QA_SCHEMA)
        self.assertEqual(last.kwargs['images'][0].parent, session.staging_root / 'turn-002')
        self.assertFalse(last.kwargs['images'][0].exists())
        self.assertEqual(self.sizes, [(100, 50), (100, 50)])
        self.assertEqual([c.args[2] for c in trajectory.external_result.call_args_list], ['format_error', 'ok', 'ok'])
        prepared = [c.args[0] for c in trajectory.external_prepared.call_args_list]
        self.assertTrue(all(p['adapter'] == 'codex_cli' and p['persistent'] for p in prepared))
        self.assertEqual(prepared[1]['retry_of'], prepared[0]['request_id'])
        self.assertEqual([(r['stage'], r['serviceTier']) for r in self.ledger.records.values()],
                         [('director', 'fast'), ('director', 'fast'), ('image_qa', 'fast')])
        self.assertEqual(self.ledger.summary()['gpt']['total_tokens'], 51)
        session.close()
        session.close()
        self.server.close.assert_called_once()
        self.assertFalse(session.staging_root.exists())
        self.assertEqual([c.args[0] for c in trajectory.emit.call_args_list].count('art_director.closed'), 1)

    def test_invalid_correction_stops_after_two_attempts(self):
        session = self.session()
        self.server.result_text.return_value = 'unparseable'
        with self.assertRaises(vision.ClaudeUnavailable):
            session.ask('inspect', schema=QA_SCHEMA)
        self.assertEqual(self.server.start_turn.call_count, 2)
        self.assertEqual(self.ledger.summary()['gpt']['calls'], 2)
        self.server.close.assert_called_once()
        self.assertIsNone(session.conversation_id)

    def test_cancel_during_wait_interrupts_and_closes(self):
        session = self.session()

        def cancel(*args, **kwargs):
            session.cancel()
            self.factory.call_args.kwargs['tick']()

        self.server.wait_turn.side_effect = cancel
        with self.assertRaises(art.SessionCancelled):
            session.ask('cancel')
        self.server.interrupt.assert_called_once_with('thread', 'turn-1')
        self.server.close.assert_called_once()
        self.assertFalse((session.staging_root / 'turn-001').exists())

    def test_rpc_timeout_interrupts_and_clears_session(self):
        session = self.session()
        session.ask('warmup', stage='director')
        self.server.wait_turn.side_effect = transport_module.RPCTimeout('timeout')
        self.server.interrupt.side_effect = RuntimeError('already ended')
        with self.assertRaises(vision.ClaudeUnavailable):
            session.ask('timeout', timeout=5)
        self.server.interrupt.assert_called_once_with('thread', 'turn-2')
        self.server.close.assert_called_once()
        self.assertIsNone(session._codex_thread_id)
        self.assertFalse(session.has_director_brief)
        self.assertFalse((session.staging_root / 'turn-002').exists())

    def test_director_one_shot_and_session_both_publish_a_brief(self):
        payload = dict(mode='create', title='Maps', brief='Compare two surveys', pages=1,
                       language='zh-CN', style='Editorial')
        self.assertTrue(design_director.enabled(self.cfg, payload))
        self.assertFalse(design_director.enabled({}, payload))
        persistent = {'model_slots': {'director': dict(adapter='codex_cli', model=MODEL, persistent=True)}}
        self.assertTrue(design_director.enabled(persistent, payload))
        self.assertFalse(design_director.enabled({**persistent, 'persistent_art_director': False}, payload))
        self.server.result_text.return_value = 'Result: {"visual_direction":{"mark":"map"},"page_blueprint":[{"page":1}]}'
        session = self.session()
        for revision, active in enumerate((None, session)):
            result = design_director.run_director(self.cfg, self.root, payload, input_revision=revision,
                                                  art_session=active)
            self.assertEqual(result['director_meta']['adapter'], 'codex_cli')
            self.assertEqual(design_director.read_director_brief(self.root), result)
        self.assertTrue(session.has_director_brief)
        self.assertEqual([r['stage'] for r in self.ledger.records.values()], ['director', 'director'])

    def test_director_gate_uses_explicit_codex_slot(self):
        self.server.result_text.return_value = 'Answer: {"approved_pages":[1],"revisions":[],"deck_consistency_rules":[]}'
        self.assertEqual(gate._gate_slot(self.cfg), 'director_gate')
        result = gate.run_director_spec_gate(self.cfg, self.root, specs=[{'page': 1}])
        self.assertFalse(result['skipped'], result['reason'])
        self.assertEqual(result['approved_pages'], [1])
        self.assertIsNone(self.server.start_turn.call_args.kwargs['output_schema'])
        row, = self.ledger.records.values()
        self.assertEqual(row['stage'], 'director_gate')

    def test_custom_codex_provider_is_rejected_and_scout_spec_blocks_unmetered_api(self):
        import gemini_art_scout as scout
        provider = {'id': 'private', 'base_url': 'https://private.example/v1'}
        cfg = {'model_slots': {
            'director': {'adapter': 'codex_cli', 'model': MODEL, 'one_shot': True, 'provider': provider},
            'advisor': {'adapter': 'codex_cli', 'model': MODEL, 'persistent': True, 'provider': provider},
            'scout_spec': {'adapter': 'openai_api', 'preset': 'openai', 'model': MODEL, 'api_key': 'sk-test'},
        }}
        self.assertFalse(vision.available(cfg, 'director'))
        self.assertIsNone(art._codex_slot(cfg, 'director'))
        self.assertIsNone(art._codex_slot(cfg, 'advisor'))
        self.assertFalse(art.enabled(cfg))
        self.assertFalse(design_director.enabled(cfg, {'mode': 'create'}))
        with self.assertRaisesRegex(vision.ClaudeUnavailable, 'custom providers'):
            vision.ask(cfg, 'inspect', slot='director')
        session = self.session()
        self.assertFalse(session.can_serve(cfg, 'advisor'))
        self.assertIsNone(scout._spec_slot(cfg))
        self.assertEqual(scout._spec_slot(self.cfg), 'scout_spec')
        self.assertIsNone(scout._spec_slot({'model_slots': {
            'scout_spec': {'adapter': 'codex_cli', 'model': MODEL, 'one_shot': True, 'provider': provider},
        }}))

    def test_timeout_drains_queued_usage_and_records_terminal_receipt(self):
        # 1. One-shot timeout drains second usage batch before closing.
        self.server.completed_turns = {}
        self.server.active_turns = {'thread': 'turn-1'}
        def one_shot_timeout(thread, turn, *, timeout):
            sink = self.factory.call_args.kwargs['on_usage']
            self.server.usage[thread, turn] = dict(input_tokens=100, cached_input_tokens=0, output_tokens=7, reasoning_output_tokens=0)
            sink(dict(thread_id=thread, turn_id=turn, usage=self.server.usage[thread, turn]))
            raise transport_module.RPCTimeout('timeout')
        def drain_pump(_timeout):
            sink = self.factory.call_args.kwargs['on_usage']
            self.server.usage['thread', 'turn-1'] = dict(input_tokens=200, cached_input_tokens=0, output_tokens=14, reasoning_output_tokens=0)
            self.server.completed_turns['thread', 'turn-1'] = {'status': 'interrupted'}
            sink(dict(thread_id='thread', turn_id='turn-1', status='interrupted', usage=self.server.usage['thread', 'turn-1']))
            return [{'type': 'turn.interrupted'}]
        self.server.wait_turn.side_effect = one_shot_timeout
        self.server.pump.side_effect = drain_pump
        with self.assertRaises(vision.ClaudeUnavailable):
            vision.ask(self.cfg, 'inspect', slot='image_qa', stage='image_qa')
        self.server.interrupt.assert_called_once_with('thread', 'turn-1')
        row, = self.ledger.records.values()
        self.assertEqual((row['stage'], row['outcome'], row['totalTokens']), ('image_qa', 'interrupted', 214))

        # 2. Persistent session timeout before any usage still records an interrupted receipt.
        self.server.usage = {}
        self.server.completed_turns = {}
        self.server.active_turns = {'thread': 'turn-2'}
        self.server.wait_turn.side_effect = transport_module.RPCTimeout('early timeout')
        self.server.pump.side_effect = lambda _t: []
        session = self.session()
        def capture_on_usage(*args, **kwargs):
            self.server.on_usage = kwargs.get('on_usage')
            return self.server
        self.factory.side_effect = capture_on_usage
        with self.assertRaises(vision.ClaudeUnavailable):
            session.ask('inspect', stage='scout', timeout=5)
        scout_rows = [r for r in self.ledger.records.values() if r['stage'] == 'scout']
        self.assertEqual(len(scout_rows), 1)
        self.assertEqual((scout_rows[0]['outcome'], scout_rows[0]['usageStatus']), ('interrupted', 'unavailable'))


if __name__ == '__main__':
    unittest.main()
