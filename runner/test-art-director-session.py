"""Offline wire-level tests for the persistent agy subprocess."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from PIL import Image

import art_director_session as art
from claude_vision import ClaudeUnavailable


FAKE = r'''
import json, os, signal, subprocess, sys, time
from pathlib import Path
argv = sys.argv[1:]
root = Path(argv[argv.index('--add-dir') + 1])
resumed = argv[argv.index('--conversation') + 1] if '--conversation' in argv else None
def emit(event, **kw):
    print(json.dumps(dict(event=event, **kw)), flush=True)
turn = 0
for line in sys.stdin:
    row = json.loads(line)
    assert row['event'] == 'user'
    prompt = row['message']['content']
    turn += 1
    with (root / 'wire.log').open('a') as f:
        f.write(json.dumps({'pid': os.getpid(), 'argv': argv, 'prompt': prompt}) + '\n')
    if 'exit before init' in prompt:
        os._exit(7)
    emit('init', conversation_id='fixture-id')
    if 'result error' in prompt:
        emit('result', result={'status': 'ERROR', 'conversation_id': 'dead-id'})
        continue
    if 'always crash' in prompt or ('disconnect' in prompt and not resumed):
        os._exit(9)
    if 'hang' in prompt:
        time.sleep(60)
    paths = [Path(line.split(' -> ', 1)[1]) for line in prompt.splitlines() if ' -> ' in line]
    value = {'pid': os.getpid(), 'turn': turn, 'resumed': resumed,
             'images': [p.read_text() for p in paths],
             'env': [k for k in os.environ if k.startswith(('CODEX_', 'PPTX_')) or k == 'GEMINI_API_KEY']}
    text = 'Answer: ' + json.dumps(value)
    if 'stubborn helper' in prompt:
        # Inherit the ignored handler, so the test also covers group SIGKILL.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        text = json.dumps({'helper': worker.pid})
    if 'bad first answer' in prompt or 'never-json' in prompt:
        text = 'malformed'
    emit('result', result={'status': 'SUCCESS', 'response': text, 'conversation_id': 'fixture-id',
                          'usage': {'input_tokens': 6, 'cache_read_tokens': 2, 'output_tokens': 3, 'thinking_tokens': 1}})
'''


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job = Path(temp.name).resolve()
        cli = self.job / 'fake-agy'
        cli.write_text(f'#!{sys.executable}\n' + FAKE)
        cli.chmod(0o700)
        self.slot = {'adapter': 'agy_cli', 'model': 'offline', 'executable': str(cli), 'effort': 'high',
                     'settings_override': {'label': '本地'}}
        self.cfg = {'model_slots': dict.fromkeys(('director', 'critique', 'advisor'), self.slot)}
        self.session = art.ArtDirectorSession(self.cfg, self.job)
        self.addCleanup(self.session.close)

    def wire(self):
        return [json.loads(line) for line in (self.session.staging_root / 'wire.log').read_text().splitlines()]

    def test_lazy_reuse_staging_schema_and_usage(self):
        self.assertIsNone(self.session.process)
        image = self.job / 'image copy.png'
        image.write_text('first')
        schema = {'title': 'one turn only', 'type': 'object'}
        with patch.dict(os.environ, {'CODEX_FIXTURE': 'x', 'PPTX_FIXTURE': 'x', 'GEMINI_API_KEY': 'x'}):
            first = self.session.ask('inspect', [image], schema=schema)
            image.write_text('second')
            second = self.session.ask('another', [image])
        value = first['structured']
        self.assertEqual(value['env'], [])
        self.assertEqual(value['images'], ['first'])
        self.assertEqual(first['usage'], {'input_tokens': 8, 'cached_input_tokens': 2, 'output_tokens': 3,
                                         'reasoning_output_tokens': 1})
        self.assertTrue(first['persistent'])
        self.assertEqual(first['conversation_id'], 'fixture-id')
        self.assertIsNone(second['structured'])
        self.assertIn('"second"', second['text'])
        first_line, second_line = self.wire()
        self.assertEqual(first_line['pid'], second_line['pid'])
        self.assertEqual(first_line['argv'], ['--input-format', 'stream-json', '--output-format', 'stream-json',
                         '--model', 'offline', '--disable-slash-commands', '--sandbox',
                         '--settings', '{"label": "本地"}', '--print-timeout', '0s', '--add-dir',
                         str(self.session.staging_root), '--effort', 'high'])
        self.assertIn('one turn only', first_line['prompt'])
        self.assertNotIn('one turn only', second_line['prompt'])
        for n in (1, 2):
            path = self.session.staging_root / f'turn-{n:03d}/00-image copy.png'
            self.assertFalse(path.exists())
            self.assertIn(str(path), self.wire()[n-1]['prompt'])

    def test_per_turn_schema_retries_only_once(self):
        meter = self.cfg['_usage_ledger'] = Mock()
        fixed = self.session.ask('bad first answer', schema={'type': 'object'})
        self.assertEqual(fixed['structured']['turn'], 2)
        self.assertEqual(fixed['usage']['input_tokens'], 16)
        with self.assertRaises(ClaudeUnavailable):
            self.session.ask('invalid', schema={'title': 'never-json'})
        self.assertEqual(len(self.wire()), 4)
        self.assertEqual(len({entry['pid'] for entry in self.wire()}), 1)
        receipts = meter.record_agy.call_args_list
        self.assertEqual([call.kwargs['outcome'] for call in receipts], ['failed', 'completed', 'failed', 'failed'])
        self.assertEqual([call.kwargs['raw_usage']['input_tokens'] for call in receipts], [6, 6, 6, 6])

    def test_reconnect_uses_captured_id_with_two_retry_limit(self):
        meter = self.cfg['_usage_ledger'] = Mock()
        with patch.object(art, 'record') as events, patch.object(self.session._cancel, 'wait', return_value=False):
            value = self.session.ask('disconnect', schema={})
            self.assertEqual(value['structured']['resumed'], 'fixture-id')
            first, second = self.wire()
            self.assertNotEqual(first['pid'], second['pid'])
            self.assertEqual(second['argv'][-2:], ['--conversation', 'fixture-id'])
            self.assertIn('art_director.reconnected', [c.args[2] for c in events.call_args_list])
            self.assertIn('art_director.turn', [c.args[2] for c in events.call_args_list])
            with self.assertRaises(ClaudeUnavailable):
                self.session.ask('always crash')
        self.assertEqual(len(self.wire()), 5)
        receipts = meter.record_agy.call_args_list
        self.assertEqual([call.kwargs['outcome'] for call in receipts], ['failed', 'completed', 'failed', 'failed', 'failed'])
        self.assertEqual(len({call.kwargs['identity'] for call in receipts}), 5)
        self.assertIsNone(receipts[0].args[2])
        self.assertEqual(receipts[1].kwargs['raw_usage']['input_tokens'], 6)
        self.assertIsNone(self.session.process)
        self.assertIsNone(self.session.conversation_id)

    def test_error_result_reaps_process_and_next_turn_starts_fresh(self):
        self.session.ask('curation before the director', stage='curate')
        self.assertFalse(self.session.has_director_brief)
        self.session.ask('first director turn', stage='director')
        self.assertTrue(self.session.has_director_brief)
        previous = self.session.process
        with self.assertRaisesRegex(ClaudeUnavailable, 'agy result: ERROR'):
            self.session.ask('result error')
        self.assertIsNone(self.session.process)
        self.assertIsNone(self.session.conversation_id)
        self.assertFalse(self.session.has_director_brief)
        self.assertIsNotNone(previous.poll())
        self.assertIsNone(self.session.ask('next turn', schema={})['structured']['resumed'])
        self.assertFalse(self.session.has_director_brief)
        _, first, failed, fresh = self.wire()
        self.assertEqual(first['pid'], failed['pid'])
        self.assertNotEqual(failed['pid'], fresh['pid'])
        self.assertNotIn('--conversation', fresh['argv'])

    def test_deadline_enforces_single_budget_and_reaps_unresponsive_process(self):
        self.session.ask('warm the fixture process')
        meter = self.cfg['_usage_ledger'] = Mock()
        started = time.monotonic()
        with self.assertRaises(ClaudeUnavailable):
            self.session.ask('hang', timeout=0.3)
        self.assertLess(time.monotonic() - started, 2.5)
        first, timed_out = self.wire()
        self.assertEqual(first['pid'], timed_out['pid'])
        self.assertIsNone(self.session.conversation_id)
        self.assertIsNone(self.session.process)
        meter.record_agy.assert_called_once()
        self.assertEqual(meter.record_agy.call_args.kwargs['outcome'], 'failed')
        self.assertIsNone(meter.record_agy.call_args.args[2])
        with self.assertRaises(ProcessLookupError):
            os.kill(timed_out['pid'], 0)

    def test_no_resume_without_init_id(self):
        with patch.object(self.session._cancel, 'wait', return_value=False) as backoff:
            with self.assertRaises(ClaudeUnavailable):
                self.session.ask('exit before init')
        self.assertEqual([call.args[0] for call in backoff.call_args_list], [2, 4])
        self.assertEqual(len(self.wire()), 3)
        self.assertTrue(all('--conversation' not in call['argv'] for call in self.wire()))
        self.assertIsNone(self.session.conversation_id)
        self.assertIsNone(self.session.process)

    def test_network_retry_requires_twenty_seconds_remaining(self):
        with patch.object(self.session._cancel, 'wait') as backoff:
            with self.assertRaises(ClaudeUnavailable):
                self.session.ask('disconnect', timeout=19)
        self.assertEqual(len(self.wire()), 1)
        backoff.assert_not_called()

    def test_jpeg_staging_and_raw_receipt(self):
        image = self.job / 'large.png'
        Image.new('RGBA', (300, 150), (0, 0, 0, 0)).save(image)
        original = image.read_bytes()
        self.cfg['vision_stage_max_edge'] = '100'
        meter = self.cfg['_usage_ledger'] = Mock()
        raw = {'input_tokens': 5, 'cache_read_tokens': 20, 'cache_creation_tokens': 3,
               'output_tokens': 4, 'thinking_tokens': 1}

        def exchange(prompt, deadline):
            filename = prompt.split('large.png -> ', 1)[1].splitlines()[0]
            with Image.open(filename) as staged:
                self.assertEqual((staged.format, staged.size, staged.getpixel((1, 1))), ('JPEG', (100, 50), (255, 255, 255)))
            return {'response': 'ok', 'usage': raw}

        with patch.object(self.session, '_start'), patch.object(self.session, '_exchange', side_effect=exchange):
            answer = self.session.ask('inspect', [image], stage=None)
        self.assertEqual(answer['usage']['input_tokens'], 28)
        self.assertEqual(image.read_bytes(), original)
        self.assertEqual(meter.record_agy.call_args.args, ('director', 'offline', raw))
        self.assertEqual(meter.record_agy.call_args.kwargs['raw_usage'], raw)

    def test_close_reaps_group_even_when_leader_exits_on_eof(self):
        helper = self.session.ask('stubborn helper', schema={})['structured']['helper']
        self.session.close()
        until = time.monotonic() + 3
        while time.monotonic() < until:
            try:
                os.kill(helper, 0)
            except ProcessLookupError:
                return
            time.sleep(0.02)
        self.fail('CLI helper survived close')

    def test_enablement_and_exact_slot_binding(self):
        self.assertTrue(art.enabled(self.cfg, {}))
        for payload in ({'mode': 'edit'}, {'brief': '一比一复刻'}):
            self.assertFalse(art.enabled(self.cfg, payload))
        for option in ({'_customer_funded': True}, {'claude_review': False}, {'persistent_art_director': False}):
            self.assertFalse(art.enabled({**self.cfg, **option}))
            self.assertFalse(self.session.can_serve({**self.cfg, **option}, 'director'))
        self.assertTrue(self.session.can_serve(self.cfg, 'advisor'))
        for change in ({'model': 'different'}, {'effort': 'low'}, {'settings_override': {}}, {'executable': sys.executable}):
            slots = {**self.cfg['model_slots'], 'advisor': {**self.slot, **change}}
            self.assertFalse(self.session.can_serve({'model_slots': slots}, 'advisor'))
        fallback = {'model_slots': {'director': {'adapter': 'codex_cli'}, 'advisor': self.slot}}
        with art.ArtDirectorSession(fallback, self.job) as shared:
            self.assertTrue(shared.can_serve(fallback, 'advisor'))
            self.assertFalse(shared.can_serve(fallback, 'director'))
            self.assertFalse(shared.can_serve(self.cfg, 'visual_review'))

    def test_concurrent_calls_and_idempotent_close(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            answers = list(pool.map(lambda n: self.session.ask(str(n), schema={})['structured'], range(6)))
        self.assertEqual(sorted(r['turn'] for r in answers), list(range(1, 7)))
        self.assertEqual(len({r['pid'] for r in answers}), 1)
        proc = self.session.process
        with patch.object(art, 'record') as events:
            self.session.close()
            self.session.close()
            self.assertEqual([c.args[2] for c in events.call_args_list], ['art_director.closed'])
        self.assertIsNotNone(proc.returncode)
        self.assertFalse(self.session.staging_root.exists())
        self.assertFalse(self.session.can_serve(self.cfg, 'director'))
        with self.assertRaises(ClaudeUnavailable):
            self.session.ask('closed')


if __name__ == '__main__':
    unittest.main()
