"""Offline tests for Gemini vision staging, retry budgets and usage receipts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import claude_vision as vision
from usage_ledger import UsageLedger


RAW = {'input_tokens': 4, 'cache_read_tokens': 30, 'cache_creation_tokens': 6,
       'output_tokens': 9, 'thinking_tokens': 3, 'total_tokens': 13}


def response(status='SUCCESS', *, code=0, text='{"ok": true}', error='', usage=None, stderr=b''):
    result = {'status': status, 'response': text, 'error': error, 'usage': usage}
    wire = json.dumps({'event': 'result', 'result': result}).encode()
    return subprocess.CompletedProcess([], code, wire, stderr)


class GeminiVisionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = UsageLedger({'state_directory': self.root}, {'id': 'test', 'lease': 'test'},
                                  lambda *args: {'ok': True})
        self.addCleanup(self.ledger.close)
        self.cfg = {'_usage_ledger': self.ledger, 'model_slots': {'visual_review': {
            'adapter': 'agy_cli', 'executable': sys.executable, 'model': 'fixture'}}}

    def test_resize_copy_and_inclusive_usage(self):
        source = self.root / 'large.png'
        Image.new('RGBA', (2000, 1000), (0, 0, 0, 0)).save(source)
        original = source.read_bytes()

        def run(command, **kwargs):
            staged = kwargs['cwd'] / '00-large.jpg'
            self.assertIn(str(staged), json.loads(kwargs['input'])['message']['content'])
            with Image.open(staged) as image:
                self.assertEqual((image.format, image.mode, image.size), ('JPEG', 'RGB', (1280, 640)))
                self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
            return response(usage=RAW)

        with patch.object(vision.subprocess, 'run', side_effect=run):
            answer = vision.ask(self.cfg, 'inspect', [source], slot='visual_review', stage='critique')
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(answer['usage'], dict(input_tokens=40, cached_input_tokens=30, output_tokens=9,
                                               reasoning_output_tokens=3))
        saved, = self.ledger.records.values()
        self.assertEqual((saved['stage'], saved['outcome'], saved['inputTokens']), ('critique', 'completed', 40))
        self.assertEqual(saved['rawUsage'], RAW)

    def test_multi_tile_collages_preserve_detail_above_single_image_cap(self):
        target = self.root / 'collage-staging'
        target.mkdir()
        for name, size in [
            ('visual-pages-1.jpg', (1920, 1136)),
            ('critique-pages-1.jpg', (2880, 1136)),
            ('director-gate-1.jpg', (1664, 792)),
            ('gap-page-5.jpg', (2418, 712)),
            ('native-state-contact-1.jpg', (1920, 1080)),
        ]:
            source = self.root / name
            Image.new('RGB', size, 'white').save(source, 'JPEG', quality=92)
            staged = vision._stage_image_for_vision(source, target, 1, 1280)
            with Image.open(staged) as image:
                self.assertEqual(image.size, size, f'{name} should not be crushed down to 1280px')
        oversized = self.root / 'visual-pages-2.jpg'
        Image.new('RGB', (4000, 2000), 'white').save(oversized, 'JPEG', quality=92)
        staged_big = vision._stage_image_for_vision(oversized, target, 2, 1280)
        with Image.open(staged_big) as image:
            self.assertEqual(image.size, (2880, 1440))

    def test_disabled_and_failed_resize_copy_original_bytes(self):
        source = self.root / 'large.png'
        Image.new('RGB', (50, 25), 'red').save(source)
        target = self.root / 'staging'
        target.mkdir()
        for edge in (0, 100):
            staged = vision._stage_image_for_vision(source, target, edge, edge)
            self.assertEqual(staged.suffix, '.png')
            self.assertEqual(staged.read_bytes(), source.read_bytes())
        with patch.object(Image.Image, 'save', side_effect=OSError('cannot encode')):
            staged = vision._stage_image_for_vision(source, target, 1, 10)
        self.assertEqual(staged.read_bytes(), source.read_bytes())
        self.assertFalse((target / '01-large.jpg').exists())
        for raw, expected in [(True, 1280), ('bad', 1280), (float('inf'), 1280), ('0', 0), ('500', 500)]:
            self.assertEqual(vision._vision_max_edge({'vision_stage_max_edge': raw}), expected)

    def test_retry_reduces_budget_and_counts_failed_attempts(self):
        disconnects = [response('ERROR', code=1, stderr=b'EOF'),
                       response('ERROR', code=1, error='connection reset', usage=RAW)]
        with patch.object(vision.subprocess, 'run', side_effect=[*disconnects, response(usage=RAW)]) as run, \
                patch.object(vision.time, 'sleep') as backoff:
            vision.ask(self.cfg, 'inspect', slot='visual_review', timeout=40)
        self.assertEqual([call.args[0] for call in backoff.call_args_list], [2, 4])
        self.assertEqual(run.call_count, 3)
        self.assertTrue(all(0 < call.kwargs['timeout'] <= 40 for call in run.call_args_list[1:]))
        self.assertEqual([(row['outcome'], row['usageStatus']) for row in self.ledger.records.values()],
                         [('failed', 'unavailable'), ('failed', 'reported'), ('completed', 'reported')])
        self.assertEqual(self.ledger.summary()['gemini']['input_tokens'], 80)

    def test_no_retry_for_format_permission_hard_timeout_or_short_budget(self):
        cases = [(response(text='EOF', usage=RAW), 40, RAW),
                 (response('FORMAT_ERROR', code=1, stderr=b'EOF', usage=RAW), 40, RAW),
                 (response('ERROR', code=1, stderr=b'permission denied'), 40, None),
                 (subprocess.TimeoutExpired('agy', 40), 40, None),
                 (subprocess.TimeoutExpired('agy', 40, output=response(usage=RAW).stdout), 40, RAW),
                 (response('ERROR', code=1, stderr=b'broken pipe'), 19, None)]
        for event, timeout, raw in cases:
            with self.subTest(event=event), patch.object(vision.subprocess, 'run', side_effect=[event]) as run, \
                    patch.object(vision.time, 'sleep') as backoff:
                with self.assertRaises(vision.ClaudeUnavailable):
                    vision.ask(self.cfg, 'inspect', schema={}, slot='visual_review', timeout=timeout)
                run.assert_called_once()
                backoff.assert_not_called()
                receipt = list(self.ledger.records.values())[-1]
                self.assertEqual(receipt['outcome'], 'failed')
                self.assertEqual(receipt['rawUsage'], raw)
                self.assertEqual(receipt['usageStatus'], 'reported' if raw else 'unavailable')


if __name__ == '__main__':
    unittest.main()
