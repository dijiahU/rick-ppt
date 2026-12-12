"""Model slots: one place decides which model answers each call. No network, no real CLI."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import claude_vision  # noqa: E402
import model_api  # noqa: E402
import model_slots  # noqa: E402


class ValidateTest(unittest.TestCase):
    def test_codex_effort_and_one_shot_validation(self):
        slot = {'adapter': 'codex_cli'}
        for effort in ('low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'):
            value = {**slot, 'effort': effort, 'one_shot': False}
            self.assertEqual(model_slots.validate('director', value), value)
        for field, value in [('effort', 'minimal'), ('effort', None), ('one_shot', None),
                             ('one_shot', 'true'), ('one_shot', 1)]:
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                model_slots.validate('director', {**slot, field: value})

    def test_local_benchmark_accepts_persistent_effort(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'profile.json'
            path.write_text(json.dumps(dict(backend='codex', login_method='chatgpt', model='fixture',
                                            reasoning_effort='persistent')))
            cfg = model_slots.local_benchmark_settings(
                {'deployment_environment': 'local', 'presentbench_profile': path},
                {'title': '[PresentBench] fixture', 'execution_backend': 'codex'})
            self.assertEqual(cfg['default_reasoning_effort'], 'persistent')
            for slot in model_slots.TEXT_SLOTS:
                self.assertEqual(model_slots.slot_config(cfg, slot)['effort'], 'persistent')

    def test_default_slots_keep_the_author_backend(self):
        for slot in model_slots.TEXT_SLOTS:
            self.assertEqual(model_slots.slot_config({}, slot)['adapter'], 'codex_cli')
            self.assertFalse(model_slots.second_model({}, slot))

    def test_unknown_slot_and_adapter_are_rejected(self):
        with self.assertRaises(ValueError):
            model_slots.slot_config({}, 'nope')
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'telepathy'})

    def test_api_slot_needs_a_model_an_https_url_and_a_known_preset(self):
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'openai_api', 'preset': 'deepseek'})
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'openai_api', 'model': 'x', 'base_url': 'http://example.com/v1'})
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'openai_api', 'model': 'x', 'preset': 'nope'})
        value = model_slots.validate('critique', {'adapter': 'openai_api', 'preset': 'deepseek', 'model': 'deepseek-flash'})
        self.assertEqual(value['base_url'], 'https://api.deepseek.com/v1')
        self.assertEqual(value['preset'], 'deepseek')

    def test_loopback_http_is_allowed_for_a_local_endpoint(self):
        value = model_slots.validate('critique', {'adapter': 'openai_api', 'model': 'local',
                                                  'base_url': 'http://127.0.0.1:8080/v1'})
        self.assertEqual(value['base_url'], 'http://127.0.0.1:8080/v1')

    def test_cli_slot_needs_a_command_and_a_valid_prompt_mode(self):
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'cli', 'command': []})
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'cli', 'command': ['x'], 'prompt_mode': 'file'})
        self.assertEqual(model_slots.validate('critique', {'adapter': 'cli', 'command': ['x']})['command'], ['x'])

    def test_only_image_generation_takes_the_host_adapter(self):
        self.assertEqual(model_slots.slot_config({}, 'image_generation')['adapter'], 'host')
        with self.assertRaises(ValueError):
            model_slots.validate('critique', {'adapter': 'host'})

    def test_legacy_settings_still_select_the_claude_cli(self):
        cfg = {'visual_backend': 'claude', 'critique_backend': 'claude', 'claude_model': 'sonnet',
               'claude_cli': '/usr/local/bin/claude'}
        self.assertEqual(model_slots.slot_config(cfg, 'visual_review')['model'], 'sonnet')
        self.assertEqual(model_slots.slot_config(cfg, 'advisor')['adapter'], 'claude_cli')
        self.assertEqual(model_slots.slot_config(cfg, 'advisor')['executable'], '/usr/local/bin/claude')
        self.assertEqual(model_slots.slot_config(cfg, 'content_review')['adapter'], 'codex_cli')
        self.assertTrue(model_slots.second_model(cfg, 'visual_review'))

    def test_an_explicit_slot_wins_over_the_legacy_key(self):
        cfg = {'visual_backend': 'claude', 'model_slots': {'visual_review': {'adapter': 'openai_api', 'preset': 'gemini',
                                                                            'model': 'gemini-4-pro'}}}
        value = model_slots.slot_config(cfg, 'visual_review')
        self.assertEqual(value['adapter'], 'openai_api')
        self.assertEqual(value['model'], 'gemini-4-pro')


class ResolveTest(unittest.TestCase):
    def test_api_key_from_the_named_environment_variable(self):
        cfg = {'model_slots': {'critique': {'adapter': 'openai_api', 'preset': 'qwen', 'model': 'qwen3-max'}}}
        with mock.patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'sk-test'}, clear=False):
            value = model_slots.resolve(cfg, 'critique')
        self.assertEqual(value['api_key'], 'sk-test')
        self.assertEqual(value['base_url'], 'https://dashscope.aliyuncs.com/compatible-mode/v1')

    def test_missing_key_is_reported_not_raised_as_a_key_error(self):
        cfg = {'model_slots': {'critique': {'adapter': 'openai_api', 'model': 'x',
                                            'base_url': 'https://example.com/v1', 'key_env': 'NO_SUCH_KEY_HERE'}}}
        with self.assertRaises(model_slots.SlotUnavailable):
            model_slots.resolve(cfg, 'critique')
        self.assertFalse(model_slots.available(cfg, 'critique'))

    def test_key_file_must_be_private(self):
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / 'k.key'
            key.write_text('sk-live\n')
            key.chmod(0o644)
            cfg = {'model_slots': {'critique': {'adapter': 'openai_api', 'model': 'x',
                                                'base_url': 'https://example.com/v1', 'key_file': str(key)}}}
            with self.assertRaises(model_slots.SlotUnavailable):
                model_slots.resolve(cfg, 'critique')
            key.chmod(0o600)
            self.assertEqual(model_slots.resolve(cfg, 'critique')['api_key'], 'sk-live')

    def test_a_cli_slot_needs_an_installed_command(self):
        cfg = {'model_slots': {'critique': {'adapter': 'cli', 'command': ['definitely-not-installed-xyz']}}}
        with self.assertRaises(model_slots.SlotUnavailable):
            model_slots.resolve(cfg, 'critique')
        ok = {'model_slots': {'critique': {'adapter': 'cli', 'command': [sys.executable, '-c', 'print(1)']}}}
        self.assertTrue(model_slots.available(ok, 'critique'))

    def test_describe_never_shows_a_key(self):
        cfg = {'model_slots': {'critique': {'adapter': 'openai_api', 'preset': 'deepseek', 'model': 'm',
                                            'api_key': 'sk-secret-value'}}}
        text = json.dumps(model_slots.describe(cfg))
        self.assertNotIn('sk-secret-value', text)
        self.assertIn('deepseek', text)


class AuthorSlotTest(unittest.TestCase):
    def test_no_author_slot_keeps_the_operator_decision(self):
        self.assertIsNone(model_slots.author_profile({}))

    def test_an_api_author_slot_builds_a_model_profile(self):
        cfg = {'model_slots': {'author': {'adapter': 'openai_api', 'preset': 'deepseek', 'model': 'deepseek-flash',
                                          'api_key': 'sk-live', 'effort': 'high'}}}
        profile = model_slots.author_profile(cfg)
        self.assertEqual(profile['base_url'], 'https://api.deepseek.com/v1')
        self.assertEqual(profile['wire_api'], 'chat_completions')
        self.assertEqual(profile['model'], 'deepseek-flash')
        self.assertEqual(profile['reasoning_effort'], 'high')

    def test_a_codex_author_slot_with_a_provider_becomes_config_overrides(self):
        cfg = {'model_slots': {'author': {'adapter': 'codex_cli', 'model': 'deepseek-flash',
                                          'provider': {'id': 'deepseek', 'base_url': 'https://api.deepseek.com/v1',
                                                       'wire': 'chat_completions', 'key_env': 'DEEPSEEK_API_KEY'}}}}
        rows = model_slots.codex_overrides(cfg, 'author')
        self.assertEqual(len(rows), 1)
        args = rows[0]['args']
        self.assertIn('model="deepseek-flash"', args)
        self.assertIn('model_provider="deepseek"', args)
        self.assertIn('model_providers.deepseek.env_key="DEEPSEEK_API_KEY"', args)
        self.assertEqual(rows[0]['env_keys'], ['DEEPSEEK_API_KEY'])

    def test_overrides_are_empty_without_a_provider(self):
        self.assertEqual(model_slots.codex_overrides({}, 'author'), [])


class ApiPayloadTest(unittest.TestCase):
    def test_chat_payload_carries_images_and_an_embedded_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / 'p.png'
            image.write_bytes(b'\x89PNG\r\n\x1a\n' + b'0' * 16)
            value = {'adapter': 'openai_api', 'model': 'm', 'base_url': 'https://x.test/v1'}
            body = model_api._payload(value, 'Review this page.', [image], {'type': 'object'})
        self.assertEqual(body['model'], 'm')
        parts = body['messages'][0]['content']
        self.assertIn('JSON Schema', parts[0]['text'])
        self.assertTrue(parts[1]['image_url']['url'].startswith('data:image/png;base64,'))

    def test_responses_payload_uses_input_items(self):
        value = {'adapter': 'openai_api', 'model': 'm', 'base_url': 'https://x.test/v1', 'wire': 'responses'}
        body = model_api._payload(value, 'Hi', [], None)
        self.assertEqual(body['input'][0]['content'][0], {'type': 'input_text', 'text': 'Hi'})
        self.assertNotIn('messages', body)

    def test_json_extraction_survives_fences_and_prose(self):
        self.assertEqual(model_api._extract_json('ok\n```json\n{"a": {"b": 1}}\n```\ndone'), {'a': {'b': 1}})
        self.assertEqual(model_api._extract_json('{"s": "a { brace"}'), {'s': 'a { brace'})
        self.assertIsNone(model_api._extract_json('no json here'))

    def test_chat_reply_text_and_usage_are_read(self):
        data = {'choices': [{'message': {'content': 'hello'}}], 'usage': {'prompt_tokens': 3, 'completion_tokens': 4}}
        text, usage = model_api._text_and_usage({'wire': 'chat_completions'}, data)
        self.assertEqual((text, usage['input_tokens'], usage['output_tokens']), ('hello', 3, 4))

    def test_an_http_error_is_reported_with_its_status(self):
        value = {'adapter': 'openai_api', 'model': 'm', 'base_url': 'http://127.0.0.1:9/v1', 'api_key': 'k'}
        with self.assertRaises(model_api.ApiUnavailable):
            model_api.ask(value, 'hi', timeout=3)


class DispatchTest(unittest.TestCase):
    def test_openai_slot_calls_the_api_client(self):
        cfg = {'model_slots': {'critique': {'adapter': 'openai_api', 'preset': 'deepseek', 'model': 'm',
                                            'api_key': 'k'}}}
        with mock.patch.object(model_api, 'ask', return_value={'text': 'ok', 'structured': {'v': 1}, 'model': 'm',
                                                               'adapter': 'openai_api', 'seconds': 0.1}) as call:
            answer = claude_vision.ask(cfg, 'prompt', schema={'type': 'object'}, slot='critique')
        self.assertEqual(answer['structured'], {'v': 1})
        self.assertEqual(call.call_args[0][0]['model'], 'm')

    def test_a_failing_api_slot_raises_the_reviewers_fallback_error(self):
        cfg = {'model_slots': {'critique': {'adapter': 'openai_api', 'preset': 'deepseek', 'model': 'm',
                                            'api_key': 'k'}}}
        with mock.patch.object(model_api, 'ask', side_effect=model_api.ApiUnavailable('HTTP 401')):
            with self.assertRaises(claude_vision.ClaudeUnavailable):
                claude_vision.ask(cfg, 'prompt', slot='critique')

    def test_a_cli_slot_runs_the_command_and_parses_its_json(self):
        script = ('import json,sys;'
                  'print(json.dumps({"text": sys.argv[1], "ok": True}))')
        cfg = {'model_slots': {'advisor': {'adapter': 'cli',
                                           'command': [sys.executable, '-c', script, '{prompt}'],
                                           'model': 'local-test'}}}
        answer = claude_vision.ask(cfg, 'hello', schema={'type': 'object'}, slot='advisor')
        self.assertEqual(answer['structured']['ok'], True)
        self.assertTrue(answer['structured']['text'].startswith('hello'))
        self.assertEqual(answer['adapter'], 'cli')

    def test_a_cli_slot_can_read_the_prompt_on_stdin(self):
        script = 'import json,sys;print(json.dumps({"len": len(sys.stdin.read())}))'
        cfg = {'model_slots': {'advisor': {'adapter': 'cli', 'command': [sys.executable, '-c', script],
                                           'prompt_mode': 'stdin'}}}
        answer = claude_vision.ask(cfg, 'abcd', slot='advisor')
        self.assertEqual(answer['structured'], {'len': 4})

    def test_a_claude_slot_keeps_the_cli_route(self):
        cfg = {'model_slots': {'visual_review': {'adapter': 'claude_cli', 'model': 'opus', 'executable': sys.executable}},
               'claude_review': True}
        self.assertTrue(claude_vision.available(cfg, 'visual_review'))

    def test_available_is_false_for_the_author_backend_and_customer_funded_tasks(self):
        self.assertFalse(claude_vision.available({}, 'visual_review'))
        self.assertFalse(claude_vision.available({'_customer_funded': True,
                                                  'model_slots': {'visual_review': {'adapter': 'claude_cli',
                                                                                    'executable': sys.executable}}},
                                                 'visual_review'))

    def test_legacy_call_without_a_slot_is_unchanged(self):
        with mock.patch.object(claude_vision, 'cli', return_value=None):
            with self.assertRaises(claude_vision.ClaudeUnavailable):
                claude_vision.ask({}, 'prompt')


class AgyTest(unittest.TestCase):
    def test_slot_validation_and_legacy_override(self):
        self.assertIn('director', model_slots.TEXT_SLOTS)
        self.assertFalse(model_slots.second_model({}, 'director'))
        for key, value in [('model', ' '), ('model', None), ('effort', 'ultra'), ('effort', None),
                           ('executable', 1), ('executable', ''), ('settings_override', []), ('command', ['agy'])]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                model_slots.validate('director', {'adapter': 'agy_cli', key: value})
        for effort in ('low', 'medium', 'high', 'xhigh', 'max'):
            self.assertEqual(model_slots.validate('director', {'adapter': 'agy_cli', 'effort': effort})['effort'], effort)
        cfg = {'visual_backend': 'claude', 'claude_cli': '/old/claude', 'agy_cli': sys.executable,
               'model_slots': {'visual_review': {'adapter': 'agy_cli', 'effort': 'high'}}}
        value = model_slots.resolve(cfg, 'visual_review')
        self.assertEqual(value['model'], 'gemini-4-neon-high')
        self.assertEqual(value['executable'], sys.executable)
        self.assertEqual(value['settings_override'], {'modelProvider': ''})
        self.assertEqual(model_slots.describe(cfg)['visual_review']['effort'], 'high')

    def test_resolve_precedence_and_missing_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            default = home / '.local/bin/agy'
            default.parent.mkdir(parents=True)
            cfg = {'model_slots': {'director': {'adapter': 'agy_cli'}}}
            with mock.patch.object(Path, 'home', return_value=home), mock.patch('model_slots.shutil.which') as which:
                which.return_value = None
                with self.assertRaisesRegex(model_slots.SlotUnavailable, r'model_slots.director: the agy CLI is not installed'):
                    model_slots.resolve(cfg, 'director')
                default.touch()
                self.assertEqual(model_slots.resolve(cfg, 'director')['executable'], str(default))
                which.return_value = sys.executable
                self.assertEqual(model_slots.resolve(cfg, 'director')['executable'], sys.executable)
                cfg['agy_cli'] = str(default)
                self.assertEqual(model_slots.resolve(cfg, 'director')['executable'], str(default))
                cfg['model_slots']['director']['executable'] = temp
                self.assertFalse(model_slots.available(cfg, 'director'))

    def test_optional_slots_are_text_slots_with_normal_resolution(self):
        for slot in ('director_gate', 'critique_verify', 'scout_spec_fast'):
            with self.subTest(slot=slot):
                self.assertIn(slot, model_slots.SLOTS)
                self.assertIn(slot, model_slots.TEXT_SLOTS)
                self.assertEqual(model_slots.slot_config({}, slot), {'adapter': 'codex_cli'})
                cfg = {'model_slots': {slot: {'adapter': 'agy_cli', 'model': 'fixture', 'executable': sys.executable}}}
                self.assertEqual(model_slots.resolve(cfg, slot)['model'], 'fixture')

    def test_configure_agy_writes_only_requested_slot(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = Path(temp) / 'settings.json'
            settings.write_text('{"keep":1,"model_slots":{"author":{"adapter":"codex_cli"}}}')
            subprocess.run([sys.executable, str(HERE / 'configure-models.py'), '--settings', str(settings),
                            '--agy', 'director', 'chosen'], capture_output=True, check=True)
            self.assertEqual(json.loads(settings.read_text()), {'keep': 1, 'model_slots': {
                'author': {'adapter': 'codex_cli'}, 'director': {'adapter': 'agy_cli', 'model': 'chosen'}}})

    def test_stream_json_images_schema_usage_and_isolation(self):
        schema = {'type': 'object'}
        cfg = {'model_slots': {'visual_review': {'adapter': 'agy_cli', 'executable': sys.executable,
                                                  'model': 'chosen', 'effort': 'max', 'settings_override': {'x': '色'}}}}
        workdirs = []
        def run(command, *, input, capture_output, cwd, env, timeout):
            workdirs.append(cwd)
            self.assertEqual(cwd.name, 'work')
            self.assertTrue(cwd.parent.name.startswith('pptx-agy-'))
            self.assertEqual(command, [sys.executable, '--input-format', 'stream-json', '--output-format', 'stream-json',
                                       '--model', 'chosen', '--disable-slash-commands', '--sandbox',
                                       '--settings', '{"x": "色"}', '--print-timeout', '9s', '--add-dir', str(cwd),
                                       '--effort', 'max', '--json-schema', str(cwd / 'schema.json')])
            self.assertTrue(capture_output)
            self.assertEqual(timeout, 39)
            self.assertTrue(all(k not in env for k in ('CODEX_TEST', 'PPTX_TEST', 'GEMINI_API_KEY')))
            self.assertEqual(env['AGY_TEST'], 'keep')
            self.assertEqual(json.loads((cwd / 'schema.json').read_bytes()), schema)
            self.assertEqual(len(input.splitlines()), 1)
            message = json.loads(input)
            self.assertEqual(message['event'], 'user')
            prompt = message['message']['content']
            self.assertIn('read_file', prompt)
            self.assertTrue(prompt.endswith('审图'))
            for i, expected in enumerate((b'first', b'second')):
                target = cwd / f'{i:02d}-same.png'
                self.assertEqual(target.read_bytes(), expected)
                self.assertIn('same.png -> ' + str(target), prompt)
            self.assertLess(prompt.index('00-same.png'), prompt.index('01-same.png'))
            result = {'status': 'SUCCESS', 'structured_output': {'picked': 2}, 'response': 'reply',
                      'usage': {'input_tokens': 11, 'cache_read_tokens': 7, 'output_tokens': 5, 'thinking_tokens': 3}}
            stdout = b'noise\n{"event":"result","result":null}\n' + json.dumps({'event': 'result', 'result': result}).encode()
            return subprocess.CompletedProcess(command, 0, stdout, b'')
        with tempfile.TemporaryDirectory() as temp, mock.patch('claude_vision.subprocess.run', side_effect=run), \
                mock.patch.dict(os.environ, {'CODEX_TEST': 'x', 'PPTX_TEST': 'x', 'GEMINI_API_KEY': 'x', 'AGY_TEST': 'keep'}):
            paths = [Path(temp) / folder / 'same.png' for folder in ('a', 'b')]
            for path, content in zip(paths, (b'first', b'second')):
                path.parent.mkdir()
                path.write_bytes(content)
            answer = claude_vision.ask(cfg, '审图', paths, schema, timeout=9, slot='visual_review')
        self.assertFalse(workdirs[0].exists())
        self.assertEqual((answer['text'], answer['structured'], answer['adapter'], answer['model'], answer['cost_usd']),
                         ('reply', {'picked': 2}, 'agy_cli', 'chosen', None))
        self.assertEqual(answer['usage'], {'input_tokens': 18, 'cached_input_tokens': 7, 'output_tokens': 5,
                                           'reasoning_output_tokens': 3})

    def test_text_only_fallback_and_errors(self):
        cfg = {'agy_cli': sys.executable, 'model_slots': {'director': {'adapter': 'agy_cli'}}}
        def answer(result, *, code=0, schema=None):
            stdout = json.dumps({'event': 'result', 'result': result}).encode()
            done = subprocess.CompletedProcess([], code, stdout, b'error' * 200)
            with mock.patch('claude_vision.subprocess.run', return_value=done) as call:
                value = claude_vision.ask(cfg, 'text only', schema=schema, slot='director')
            self.assertEqual(json.loads(call.call_args.kwargs['input'])['message']['content'], 'text only')
            self.assertEqual('--json-schema' in call.call_args.args[0], schema is not None)
            self.assertNotIn('--effort', call.call_args.args[0])
            return value
        success = {'status': 'SUCCESS', 'response': 'ok {"value": 1}'}
        self.assertEqual(answer(success, schema={})['structured'], {'value': 1})
        reply = answer(success)
        self.assertIsNone(reply['structured'])
        self.assertEqual(set(reply['usage'].values()), {0})
        for result, code in [(success, 1), (None, 0), ({'status': 'ERROR'}, 0), ({'status': 'SUCCESS'}, 0)]:
            with self.subTest(result=result, code=code), self.assertRaises(claude_vision.ClaudeUnavailable) as exc:
                answer(result, code=code, schema={})
            self.assertLessEqual(len(str(exc.exception)), 300)
        with mock.patch('claude_vision.subprocess.run', side_effect=subprocess.TimeoutExpired('agy', 31)):
            with self.assertRaises(claude_vision.ClaudeUnavailable):
                claude_vision.ask(cfg, '', slot='director', timeout=1)


if __name__ == '__main__':
    unittest.main()
