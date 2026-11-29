"""Offline proxy boundary tests: no sockets, credentials or external requests."""
import io
import json
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from chat_proxy import ChatProxy, MAX_REQUEST_BODY, UpstreamError, provider_session, safe_api_calls
from model_backend import KEY_ENV

PROFILE = {'model': 'test-flash', 'base_url': 'https://provider.invalid/v1',
           'api_key': 'unit-test-placeholder', 'wire_api': 'chat_completions'}


def completed():
    return {'model': 'test-flash', 'choices': [{'message': {'content': 'done'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 2, 'completion_tokens': 1, 'total_tokens': 3}}


class ProxyTests(unittest.TestCase):
    def test_official_deepseek_disables_thinking_for_default_profiles(self):
        model='deepseek-flash'
        profile={**PROFILE,'model':model,'base_url':'https://api.deepseek.com/v1'}
        reply=SimpleNamespace(returncode=0,stdout=json.dumps({**completed(),'model':model})+'\n200',stderr='')
        with patch('chat_proxy.ChatProxy._upstream',return_value=reply) as upstream:
            ChatProxy(profile).complete({'model':model,'input':'hello'})
        sent=json.loads(upstream.call_args.kwargs['body'])
        self.assertEqual(sent['thinking'],{'type':'disabled'})
        self.assertNotIn('enable_thinking',sent)

    def test_current_claude_uses_adaptive_native_effort_without_legacy_flags(self):
        for model in ('claude-opus-5-5','claude-sonnet-5-5'):
            with self.subTest(model=model):
                response=SimpleNamespace(returncode=0,stdout=json.dumps({**completed(),'model':model})+'\n200',stderr='')
                with patch('chat_proxy.ChatProxy._upstream',return_value=response) as run:
                    ChatProxy({**PROFILE,'model':model,'reasoning_effort':'high'}).complete({'model':model,'input':'hello'})
                sent=json.loads(run.call_args.kwargs['body'])
                self.assertEqual(sent['thinking'],{'type':'adaptive'});self.assertEqual(sent['output_config'],{'effort':'high'})
                self.assertNotIn('enable_thinking',sent);self.assertNotIn('reasoning_effort',sent)
    def test_requested_fast_is_forwarded_and_default_fallback_is_recorded(self):
        reply={**completed(),'service_tier':'default'}
        response=SimpleNamespace(returncode=0,stdout=json.dumps(reply)+'\n200',stderr='')
        proxy=ChatProxy({**PROFILE,'service_tier':'fast','reasoning_effort':'high'})
        with patch('chat_proxy.ChatProxy._upstream',return_value=response) as run:
            proxy.complete({'model':'test-flash','input':'hello','service_tier':'default'})
        sent=json.loads(run.call_args.kwargs['body'])
        self.assertEqual(sent['service_tier'],'priority');self.assertEqual(sent['reasoning_effort'],'high')
        safe=safe_api_calls(proxy.calls)[0]
        self.assertEqual(safe['requested_service_tier'],'priority');self.assertEqual(safe['actual_service_tier'],'default')
    def test_empty_transient_tls_failure_gets_one_retry(self):
        bad=SimpleNamespace(returncode=35,stdout='\n000',stderr='private TLS context')
        good=SimpleNamespace(returncode=0,stdout=json.dumps(completed())+'\n200',stderr='')
        proxy=ChatProxy(PROFILE)
        with patch('chat_proxy.ChatProxy._upstream',side_effect=[bad,good]) as run:
            self.assertEqual(proxy.complete({'model':'test-flash','input':'hello'})['status'],'completed')
        self.assertEqual(run.call_count,2);self.assertEqual(proxy.calls[0]['transport_code'],35)
        self.assertNotIn('private TLS',json.dumps(proxy.calls))
    def test_partial_response_and_certificate_failure_are_not_replayed(self):
        for code,body in [(56,'partial response\n000'),(60,'\n000')]:
            with self.subTest(code=code),patch('chat_proxy.ChatProxy._upstream',return_value=SimpleNamespace(returncode=code,stdout=body,stderr='private')) as run:
                with self.assertRaises(UpstreamError):ChatProxy(PROFILE).complete({'model':'test-flash','input':'hello'})
                self.assertEqual(run.call_count,1)
    def test_closing_proxy_terminates_an_active_upstream_process(self):
        proxy=ChatProxy(PROFILE);proxy.server=Mock();proxy.thread=Mock();result=[]
        thread=threading.Thread(target=lambda:result.append(proxy._upstream([sys.executable,'-c','import time; time.sleep(30)'],input='',text=True,capture_output=True,timeout=35)))
        thread.start();deadline=time.monotonic()+2
        while not proxy.active and time.monotonic()<deadline:time.sleep(.01)
        self.assertTrue(proxy.active);proxy.__exit__();thread.join(timeout=2)
        self.assertFalse(thread.is_alive());self.assertLess(result[0].returncode,0);self.assertTrue(proxy.stopping.is_set())
    def test_upstream_key_stays_off_argv_and_observations(self):
        proxy = ChatProxy(PROFILE)
        reply = SimpleNamespace(returncode=0, stdout=json.dumps(completed()) + '\n200', stderr='')
        with patch('chat_proxy.ChatProxy._upstream', return_value=reply) as run:
            result = proxy.complete({'model': 'test-flash', 'input': 'private test prompt', 'stream': True,
                                     'max_output_tokens': 100000})
        args, kwargs = run.call_args
        self.assertNotIn(PROFILE['api_key'], repr(args))
        self.assertNotIn('private test prompt', repr(args))
        self.assertIn(PROFILE['api_key'], kwargs['input'])
        self.assertNotIn(PROFILE['api_key'], kwargs['body'])
        self.assertNotIn('private test prompt', kwargs['input'])
        sent = json.loads(kwargs['body'])
        self.assertFalse(sent['enable_thinking'])
        self.assertFalse(sent['stream'])
        self.assertEqual(sent['max_tokens'], 100000)
        self.assertEqual(result['output'][0]['content'][0]['text'], 'done')
        self.assertNotIn(PROFILE['api_key'], json.dumps(proxy.calls))
        self.assertNotIn('private test prompt', json.dumps(proxy.calls))

    def test_reasoning_is_opt_in_and_profile_owned(self):
        for effort in (None, 'low', 'high'):
            with self.subTest(effort=effort):
                profile = {**PROFILE, **({'reasoning_effort': effort} if effort else {})}
                response = SimpleNamespace(returncode=0, stdout=json.dumps(completed()) + '\n200', stderr='')
                with patch('chat_proxy.ChatProxy._upstream', return_value=response) as run:
                    ChatProxy(profile).complete({'model': 'test-flash', 'input': 'hello',
                                                 'reasoning': {'effort': 'xhigh'}})
                sent = json.loads(run.call_args.kwargs['body'])
                self.assertEqual(sent['enable_thinking'], bool(effort))
                if effort:
                    self.assertEqual(sent['reasoning_effort'], effort)
                else:
                    self.assertNotIn('reasoning_effort', sent)

    def test_profile_model_cannot_be_overridden_by_request(self):
        with patch('chat_proxy.ChatProxy._upstream') as run, self.assertRaises(ValueError):
            ChatProxy(PROFILE).complete({'model': 'other', 'input': 'hi'})
        run.assert_not_called()

    def test_provider_errors_do_not_echo_raw_response(self):
        proxy = ChatProxy(PROFILE)
        response = SimpleNamespace(returncode=0, stdout='private upstream details\n429', stderr='')
        with patch('chat_proxy.ChatProxy._upstream', return_value=response), patch.object(proxy.stopping,'wait',return_value=False), self.assertRaises(UpstreamError) as caught:
            proxy.complete({'model': 'test-flash', 'input': 'hello'})
        self.assertEqual(caught.exception.status, 429)
        self.assertNotIn('private', str(caught.exception))
        self.assertNotIn('private', json.dumps(proxy.calls))

    def test_429_retries_twice_then_succeeds(self):
        proxy = ChatProxy(PROFILE)
        limited = SimpleNamespace(returncode=0, stdout='private provider details\n429', stderr='')
        success = SimpleNamespace(returncode=0, stdout=json.dumps(completed()) + '\n200', stderr='')
        with patch('chat_proxy.ChatProxy._upstream', side_effect=[limited, limited, success]) as run, patch.object(proxy.stopping,'wait',return_value=False) as sleep:
            result = proxy.complete({'model': 'test-flash', 'input': 'hello'})
        self.assertEqual(run.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [30, 60])
        self.assertEqual([call['upstream_status'] for call in proxy.calls], [429, 429, 200])
        self.assertEqual(proxy.calls[-1]['attempts'], 3)
        self.assertEqual(result['status'], 'completed')
        self.assertNotIn('private provider details', json.dumps(proxy.calls))
        self.assertEqual(run.call_args_list[0], run.call_args_list[2])

    def test_persistent_429_stops_after_three_attempts(self):
        proxy = ChatProxy(PROFILE)
        limited = SimpleNamespace(returncode=0, stdout='hidden\n429', stderr='')
        with patch('chat_proxy.ChatProxy._upstream', return_value=limited) as run, patch.object(proxy.stopping,'wait',return_value=False) as sleep:
            with self.assertRaises(UpstreamError) as caught:
                proxy.complete({'model': 'test-flash', 'input': 'hello'})
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(proxy.calls[-1]['attempt'], 3)
        self.assertEqual(proxy.calls[-1]['retry_delay_seconds'], 0)

    def test_non_429_failures_and_success_never_retry(self):
        for status in (200, 400, 401, 403, 500, 503):
            with self.subTest(status=status):
                body = json.dumps(completed()) if status == 200 else 'private failure'
                reply = SimpleNamespace(returncode=0, stdout=body + '\n' + str(status), stderr='')
                with patch('chat_proxy.ChatProxy._upstream', return_value=reply) as run, patch('chat_proxy.time.sleep') as sleep:
                    if status == 200:
                        ChatProxy(PROFILE).complete({'model': 'test-flash', 'input': 'hello'})
                    else:
                        with self.assertRaises(UpstreamError):
                            ChatProxy(PROFILE).complete({'model': 'test-flash', 'input': 'hello'})
                self.assertEqual(run.call_count, 1)
                sleep.assert_not_called()

    def test_phase_metadata_drops_untrusted_strings_and_snapshots_values(self):
        source = [{'ok': True, 'attempts': 2, 'upstream_status': 200, 'seconds': 1.2,
                   'detail': 'secret', 'error': 'secret', 'api_key': 'secret',
                   'output_types': ['message', 'secret'],
                   'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'secret': 'secret',
                             'total_tokens': 'secret', 'prompt_tokens_details': {'cached_tokens': 1, 'other': 'secret'}}},
                  {'ok': False, 'attempt': 1, 'upstream_status': 429, 'retry_delay_seconds': 30,
                   'seconds': float('nan')}]
        clean = safe_api_calls(source)
        self.assertNotIn('secret', json.dumps(clean))
        self.assertEqual(clean[0]['usage'], {'prompt_tokens': 10, 'completion_tokens': 2,
                                            'prompt_tokens_details': {'cached_tokens': 1}})
        self.assertNotIn('seconds', clean[1])
        self.assertEqual(clean[1]['upstream_status'], 429)
        source[0]['usage']['prompt_tokens'] = 999
        self.assertEqual(clean[0]['usage']['prompt_tokens'], 10)

    def test_transport_errors_do_not_echo_stderr(self):
        response = SimpleNamespace(returncode=28, stdout='', stderr='sensitive proxy settings')
        with patch('chat_proxy.ChatProxy._upstream', return_value=response), self.assertRaises(UpstreamError) as caught:
            ChatProxy(PROFILE).complete({'model': 'test-flash', 'input': 'hello'})
        self.assertEqual(caught.exception.status, 502)
        self.assertNotIn('sensitive', str(caught.exception))

    def test_provider_session_exposes_only_ephemeral_key(self):
        fake = SimpleNamespace(url='http://127.0.0.1:32123/v1', token='temporary-local-token', calls=[])
        cm = Mock()
        cm.__enter__ = Mock(return_value=fake)
        cm.__exit__ = Mock(return_value=False)
        with patch('chat_proxy.ChatProxy', return_value=cm):
            with provider_session(PROFILE) as (config, env, calls):
                self.assertEqual(env, {KEY_ENV: fake.token})
                self.assertEqual(config['model_providers']['pptx_external']['base_url'], fake.url)
                self.assertEqual(config['model_providers']['pptx_external']['wire_api'], 'responses')
                self.assertNotIn(PROFILE['api_key'], json.dumps([config, env, calls]))
        cm.__exit__.assert_called_once()

    def test_default_keeps_existing_path_and_responses_uses_host_proxy(self):
        with patch('chat_proxy.ChatProxy') as factory:
            with provider_session(None) as result:
                self.assertEqual(result, ({}, None, []))
            factory.assert_not_called()
        direct={**PROFILE,'wire_api':'responses'}
        fake=SimpleNamespace(url='http://127.0.0.1:32123/v1',token='local-token',calls=[])
        cm=Mock();cm.__enter__=Mock(return_value=fake);cm.__exit__=Mock(return_value=False)
        with patch('responses_proxy.ResponsesProxy',return_value=cm):
            with provider_session(direct) as (_,env,calls):
                self.assertEqual(env[KEY_ENV],fake.token);self.assertEqual(calls,[])
                self.assertNotIn(PROFILE['api_key'],json.dumps(env))

    def handler(self, body=None, *, auth=True, path='/v1/responses', headers=None):
        captured = {}
        def server_factory(address, handler_class):
            self.assertEqual(address, ('127.0.0.1', 0))
            captured['class'] = handler_class
            return SimpleNamespace(server_port=12345, serve_forever=lambda: None)
        proxy = ChatProxy(PROFILE)
        with patch('chat_proxy.ThreadingHTTPServer', side_effect=server_factory), patch('chat_proxy.threading.Thread'):
            proxy.__enter__()
        handler = object.__new__(captured['class'])
        raw = json.dumps(body or {'model': 'test-flash', 'input': 'hello'}).encode()
        handler.path = path
        handler.headers = {'Content-Length': str(len(raw)), 'Authorization': 'Bearer ' + (proxy.token if auth else 'bad')}
        handler.headers.update(headers or {})
        handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
        handler.send_response = lambda status: captured.update(status=status)
        handler.send_header = lambda name, value: captured.setdefault('headers', {}).update({name: value})
        handler.end_headers = lambda: None
        return proxy, handler, captured

    def test_auth_failure_before_body_or_upstream(self):
        proxy, handler, result = self.handler(auth=False)
        with patch.object(proxy, 'complete') as complete:
            handler.do_POST()
        self.assertEqual(result['status'], 401)
        self.assertEqual(handler.rfile.tell(), 0)
        complete.assert_not_called()

    def test_route_and_limits_before_upstream(self):
        for options, status in [({'path': '/v1/chat/completions'}, 404),
                                ({'headers': {'Content-Length': str(MAX_REQUEST_BODY + 1)}}, 400),
                                ({'headers': {'Content-Encoding': 'gzip'}}, 400)]:
            with self.subTest(options=options):
                proxy, handler, result = self.handler(**options)
                with patch.object(proxy, 'complete') as complete:
                    handler.do_POST()
                self.assertEqual(result['status'], status)
                complete.assert_not_called()

    def test_stream_framing_and_completion(self):
        from chat_protocol import chat_to_response
        response = chat_to_response(completed())
        proxy, handler, result = self.handler(body={'model': 'test-flash', 'input': 'hello', 'stream': True})
        with patch.object(proxy, 'complete', return_value=response):
            handler.do_POST()
        raw = handler.wfile.getvalue()
        self.assertEqual(result['status'], 200)
        self.assertEqual(result['headers']['Content-Type'], 'text/event-stream')
        self.assertEqual(int(result['headers']['Content-Length']), len(raw))
        frames = [frame for frame in raw.decode().split('\n\n') if frame]
        parsed = [json.loads(frame.split('\ndata: ', 1)[1]) for frame in frames]
        self.assertEqual(parsed[0]['type'], 'response.created')
        self.assertEqual(parsed[-1]['type'], 'response.completed')
        self.assertEqual(parsed[-1]['response'], response)

    def test_unexpected_failure_returns_generic_error(self):
        proxy, handler, result = self.handler()
        with patch.object(proxy, 'complete', side_effect=RuntimeError('private runtime detail')):
            handler.do_POST()
        self.assertEqual(result['status'], 400)
        self.assertNotIn(b'private runtime detail', handler.wfile.getvalue())
        self.assertNotIn('private runtime detail', json.dumps(proxy.calls))

    def test_terminal_failure_does_not_trigger_client_5xx_retry(self):
        proxy,handler,result=self.handler()
        with patch.object(proxy,'complete',side_effect=UpstreamError(503,'Configured API failed')):handler.do_POST()
        self.assertEqual(result['status'],400)
        self.assertEqual(json.loads(handler.wfile.getvalue())['error']['code'],'pptx_upstream_failure')

    def test_incomplete_tool_completion_is_not_replayed_as_completed(self):
        reply={**completed(),'choices':[{'message':{'content':'partial'},'finish_reason':'length'}]}
        proxy=ChatProxy(PROFILE)
        with patch.object(proxy,'_upstream',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(reply)+'\n200',stderr='')):
            with self.assertRaises(UpstreamError):proxy.complete({'model':'test-flash','input':'hello'})
        self.assertFalse(proxy.calls[-1]['ok']);self.assertEqual(proxy.calls[-1]['response_status'],'incomplete')

    def test_retry_backoff_is_cancellable(self):
        proxy=ChatProxy(PROFILE);proxy.stopping.set()
        limited=SimpleNamespace(returncode=0,stdout='{}\n429',stderr='')
        with patch.object(proxy,'_upstream',return_value=limited) as call:
            with self.assertRaises(UpstreamError) as caught:proxy.complete({'model':'test-flash','input':'hello'})
        self.assertEqual(caught.exception.status,499);call.assert_not_called()


if __name__ == '__main__':
    unittest.main()
