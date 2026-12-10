"""Offline V8-B transport, training projection, page provenance and retention regressions."""
import base64
from contextlib import ExitStack
import copy
import fcntl
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import art_director_session
import claude_vision
from durable import AppServer, TransportError
from training_export import build_episode_v2, write_episode_v2, write_layout_rounds
from training_episode_v2 import typed_command
from trajectory import REPO_ROOT, Trajectory
from trajectory_compact import RunPlan


def rows(file):
    return [json.loads(line) for line in file.read_bytes().splitlines()]


def picture(color, fmt='PNG'):
    stream = io.BytesIO()
    Image.new('RGB', (40, 30), color).save(stream, fmt)
    return stream.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(root, name):
    return json.loads((root / name).read_bytes())


def fixture(name):
    spec = importlib.util.spec_from_file_location('v8_fixture', Path(__file__).with_name(name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.job = self.base / 'job'
        self.job.mkdir()
        self.image = picture('teal')
        self.other = picture('gold')
        self.run = self.new_run()

    def new_run(self, **cfg):
        run = Trajectory({'plugin_version':'v8-fixture', **cfg},
                         {'id':'task', 'title':'A local presentation', 'brief':'Inspect the layout',
                          'attachments':[{'name':'draft.docx','size':4}]}, self.base / 'archive')
        self.addCleanup(lambda: None if run.events.closed else run.finish('interrupted'))
        return run

    def finish(self, run=None):
        run = run or self.run
        run.finish('complete')
        self.assertNotIn('export_errors', read(run.root, 'manifest.json'))
        return read(run.root, 'episode-v2.json')

    def item(self, kind, ident, run=None, **fields):
        (run or self.run).consume({'type':'item.completed', 'thread_id':'th', 'turn_id':'turn',
                                   'item':{'type':kind, 'id':ident, **fields}})

    def test_tool_transport_abi_order_gaps_and_cas(self):
        self.run.begin('author', self.job, 'design', [])
        sent = Mock()
        server = AppServer(cwd=self.job, config={}, on_tool_result_sent=sent, on_tool_response=self.run.record_tool_result)
        names = ['pptx_browse','pptx_reference_library','pptx_study_reference','pptx_page_design_context','pptx_design_critique']
        def image(data):
            return {'type':'inputImage', 'imageUrl':'data:image/png;base64,' + base64.b64encode(data).decode()}

        long = str(REPO_ROOT) + ' TEXT' * 16000
        for i, name in enumerate(names):
            params = {'tool':name, ('callId','id','itemId')[i%3]:str(i), 'threadId':'th','turnId':'turn','arguments':{}}
            result = {'success': i != 1, 'contentItems':[{'type':'inputText','text':long},
                      image(self.image), image(self.other), image(self.image), {'type':'inputText','text':'Delayed critique'}]}
            if i == 4:
                result['contentItems'].extend([{'type':'inputImage','imageUrl':'data:image/png;base64,%%%'},
                                               image(b'not a PNG'), image(self.image[:-12])])
            server.on_tool_call = Mock(return_value=result) if i != 2 else None
            server._write = Mock(side_effect=TransportError('unknown') if i == 3 else None)
            rpc = {'id':i,'method':'item/tool/call','params':params}
            expected = (copy.deepcopy(result) if i != 2 else
                        {'success':False,'contentItems':[{'type':'inputText','text':'This host tool is unavailable'}]})
            if i == 3:
                with self.assertRaises(TransportError):
                    server._handle_request(rpc)
            else:
                server._handle_request(rpc)
            server._write.assert_called_once_with({'id':i,'result':expected})
            self.item('dynamic_tool_call',str(i),tool=name,arguments={})
        self.item('dynamic_tool_call','legacy',tool='pptx_browse',arguments={'old':True})
        self.assertEqual(sent.call_count, 3)
        doc = self.finish()
        events = rows(self.run.root/'events.jsonl')
        replies = [e['data'] for e in events if e['kind'] == 'host.tool_result']
        self.assertEqual([r['delivery'] for r in replies], ['sent','sent','unavailable','write_failed','sent'])
        self.assertEqual([r['rpc_id'] for r in replies], list(range(5)))
        self.assertEqual([r['call_id'] for r in replies], list(map(str,range(5))))
        self.assertEqual(replies[0]['parts'][1]['raw_sha256'], sha(self.image))
        self.assertTrue(all(v['gap'] == 'invalid_tool_result_image' for v in replies[-1]['parts'][-3:]))
        self.assertNotIn(' TEXT' * 100, (self.run.root/'events.jsonl').read_text())
        for n,t in enumerate(doc['turns']):
            if 'tool_call' in t:
                following = doc['turns'][n+1]
                self.assertEqual((following['role'],following['call_id']), ('tool',t['call_id']))
        tools = [t for t in doc['turns'] if t['role']=='tool']
        self.assertEqual(tools[-1]['gap'], 'tool_result_not_captured')
        self.assertEqual([p['type'] for p in tools[0]['content']], ['text','image','image','image','text'])
        self.assertEqual(tools[0]['content'][-1]['text'], 'Delayed critique')
        self.assertEqual([p['ref'] for p in tools[0]['content'] if p['type']=='image'], [0,1,2])
        self.assertEqual([im['sha256'] for im in doc['images'][:3]], [sha(self.image),sha(self.other),sha(self.image)])
        self.assertTrue((self.run.root/doc['images'][0]['path']).samefile(self.run.root/doc['images'][2]['path']))
        self.assertEqual((self.run.root/'raw-blobs'/sha(long.encode())).read_text(), long)
        self.assertNotIn(str(REPO_ROOT), json.dumps(doc))
        RunPlan(self.run.root).verify()

    def test_four_phases_and_all_shell_outputs(self):
        for stage in ('research','author','repair-1','repair-2'):
            prompt = stage + ' read ' + str(REPO_ROOT)
            self.run.begin(stage,self.job,prompt,[],input_images_recording='host-frozen-input/v1')
            info = {'request_id':stage,'thread_id':'th','client_message_id':stage,
                    'observation':'host_frozen_local_image','transport':'codex-app-server'}
            if stage != 'research':
                self.run.turn_input('prepared',{**info,'text':prompt,'images':[
                    {'scope':'task','path':'page.png','detail':'high','index':0,'stream':io.BytesIO(self.image)}]})
                self.run.turn_input('accepted',{**info,'turn_id':stage})
            for n,cmd in enumerate(['cat design-brief.json','cat curation.json','cat review-findings-1.json',
                                    'ls -a\npython edit.py','sed -i s/a/b/ slide.xml']):
                self.item('command_execution',str(n),command=cmd,aggregated_output=str(REPO_ROOT)+'\n'+cmd,exit_code=n)
            self.run.end()
        doc = self.finish()
        self.assertEqual([t['phase'] for t in doc['turns'] if t['role']=='user'], ['research','author','repair-1','repair-2'])
        self.assertEqual(doc['turns'][0]['role'],'system')
        self.assertIn('draft.docx',json.dumps(doc['turns'][1]))
        # First phase must NOT duplicate supplied_prompt into both system (turns[0]) and user (turns[1])
        self.assertIn('research read $REPO', doc['turns'][0]['content'])
        self.assertNotIn('research read $REPO', json.dumps(doc['turns'][1]))
        # Subsequent phases still deliver their phase prompt in user
        self.assertIn('author read $REPO', json.dumps([t for t in doc['turns'] if t['role']=='user' and t['phase']=='author'][0]))
        self.assertEqual(len(doc['images']),3)
        self.assertTrue(all(t['phase_id'] and t['phase'] and t['event_seq'] for t in doc['turns']))
        self.assertNotIn(str(REPO_ROOT), json.dumps(doc))
        for stage in ('research','author','repair-1','repair-2'):
            turns = [t for t in doc['turns'] if t['phase']==stage]
            self.assertEqual([t['tool_call']['name'] for t in turns if 'tool_call' in t],
                             ['read','read','read','shell','shell'])
            outputs = [t for t in turns if t['role']=='tool']
            self.assertEqual([t['exit_code'] for t in outputs],list(range(5)))
            self.assertEqual(outputs[1]['aggregated_output'],'$REPO\ncat curation.json')
        for name in ('episode.json','episode-v2.json'):
            self.assertEqual(read(self.run.root,name)['meta']['source']['plugin'],'v8-fixture')

    def test_wave_child_events_recorded_in_manifest_child_runs(self):
        self.run.begin('research', self.job, 'plan', [])
        self.run.emit('wave.child', {'run_id': 'child-slide-01', 'phase': 'slide-p01'})
        self.run.emit('review.child', {'run_id': 'child-rev-01', 'role': 'visual'})
        self.run.end()
        self.finish()
        manifest = read(self.run.root, 'manifest.json')
        self.assertEqual(manifest['child_runs'], [
            {'kind': 'wave', 'run_id': 'child-slide-01', 'phase': 'slide-p01'},
            {'run_id': 'child-rev-01', 'role': 'visual'},
        ])

    def test_command_grammar_and_output_limit(self):
        for cmd in ('ls; touch x','ls && rm y','ls || true','cat f > g','echo a >> g','mkdir a',
                    'find . -delete','rg --pre=formatter foo','file -C','printf -v value data',
                    'sed -n "1w x" file','ls "$(touch x)"','ls | head -1','cat pptx.py'):
            with self.subTest(cmd=cmd):
                self.assertEqual(typed_command(cmd)['name'],'shell')
        self.assertEqual(typed_command("/bin/zsh -lc 'cat design-brief.json'")['name'],'read')
        self.run.begin('author',self.job,'input',[])
        self.item('command_execution','script',command="python - <<'PYTHON'\nfrom pptx import Presentation\nPYTHON",
                  aggregated_output='甲'*50000,exit_code=3)
        doc = self.finish()
        self.assertEqual(doc['turns'][-2]['tool_call']['name'],'run_script')
        t = doc['turns'][-1]
        self.assertLessEqual(len(t['aggregated_output'].encode()),65536)
        self.assertTrue(t['truncated'])
        self.assertEqual(t['exit_code'],3)

    def test_mcp_generation_and_search_visible_results(self):
        self.run.begin('research',self.job,'inspect',[])
        server = AppServer(cwd=self.job,config={},on_event=self.run.consume)
        b64 = base64.b64encode(self.image).decode()
        for item in ({'type':'mcpToolCall','id':'m','tool':'local','result':{'content':[
                        {'type':'text','text':'one'},{'type':'image','mimeType':'image/png','data':b64}]}},
                     {'type':'imageGeneration','id':'g','revisedPrompt':'refined','result':b64},
                     {'type':'imageGenerationCall','id':'g2','revised_prompt':'another','result':'visible.png'},
                     {'type':'webSearch','id':'w','query':'offline','response':'answer','references':['ref']}):
            server._notification('item/completed', {'threadId':'th','turnId':'turn','item':item})
        doc = self.finish()
        self.assertEqual([i['sha256'] for i in doc['images']], [sha(self.image)]*2)
        encoded = json.dumps(doc)
        for visible in ('refined','another','visible.png','answer','references'):
            self.assertIn(visible, encoded)
        self.assertNotIn(b64, encoded)
        self.assertEqual([p['type'] for p in doc['turns'][3]['content']], ['text','image'])

    def test_external_inline_and_malformed_visible_answer(self):
        file = self.job/'page.png'
        file.write_bytes(self.image)
        self.run.emit('review.parent',{'role':'visual','run_id':'parent'})
        for text, expected in [('{"ok":true}','ok'),('malformed','format_error')]:
            final = {'type':'result','result':text,'usage':{'input_tokens':2}}
            with patch('claude_vision.subprocess.run') as invoke:
                invoke.return_value = Mock(returncode=0,stdout=json.dumps(final).encode())
                with ExitStack() as stack:
                    if expected != 'ok':
                        stack.enter_context(self.assertRaises(claude_vision.ClaudeUnavailable))
                    claude_vision.ask({'claude_cli':sys.executable}, 'read ' + str(REPO_ROOT), [file], {},
                                      trajectory=self.run,stage='visual-1')
                message = json.loads(invoke.call_args.kwargs['input'])['message']['content']
                self.assertEqual(base64.b64decode(message[1]['source']['data']),self.image)
        doc = self.finish()
        self.assertEqual([i['delivery_mode'] for i in doc['images']], ['inline','inline'])
        replies = [t for t in doc['turns'] if t['role']=='assistant']
        self.assertEqual([t['validation_status'] for t in replies],['ok','format_error'])
        self.assertEqual(replies[-1]['content'],'malformed')
        self.assertTrue(replies[-1]['trainable'])
        self.assertNotIn(str(REPO_ROOT),json.dumps(doc))

    def test_other_configured_external_review_transports(self):
        image = self.job/'page.png'
        image.write_bytes(self.image)
        common = {'model':'fixture', 'effort':'high'}
        cases = [{'adapter':'openai_api', 'base_url':'https://example.invalid', 'api_key':'test-only'},
                 {'adapter':'codex_cli', 'one_shot':True},
                 {'adapter':'cli', 'command':['fixture','{prompt}','{images}']}]
        for case in cases:
            with ExitStack() as stack:
                stack.enter_context(patch('model_slots.resolve',return_value={**common,**case}))
                if case['adapter'] == 'openai_api':
                    opener = stack.enter_context(patch('model_api.urllib.request.build_opener'))
                    opener.return_value.open.return_value = io.BytesIO(json.dumps(
                        {'choices':[{'message':{'content':'{"ok":true}'}}]}).encode())
                elif case['adapter'] == 'codex_cli':
                    stack.enter_context(patch('codex_evidence.task_configuration',return_value={'features':{}}))
                    server = stack.enter_context(patch('codex_evidence.AppServer')).return_value.__enter__.return_value
                    server.start_thread.return_value = {'model':'fixture','modelProvider':'openai','thread':{'id':'th'}}
                    server.start_turn.return_value = {'id':'turn'}
                    server.wait_turn.return_value = {'status':'completed'}
                    server.result_text.return_value = '{"ok":true}'
                else:
                    invoke = stack.enter_context(patch('claude_vision.subprocess.run'))
                    invoke.return_value = Mock(returncode=0,stdout=b'{"ok":true}')
                claude_vision.ask({}, 'inspect', [image], {}, slot='visual_review',stage='visual-1',trajectory=self.run)
        doc = self.finish()
        self.assertEqual([t['adapter'] for t in doc['turns'] if t['role']=='assistant'],[c['adapter'] for c in cases])
        self.assertEqual([im['sha256'] for im in doc['images']],[sha(self.image)]*3)
        self.assertEqual([im['delivery_mode'] for im in doc['images']],['inline','host_staged_for_read','host_staged_for_read'])

    def test_persistent_session_reconnect_and_correction(self):
        cli = self.base/'agy'
        cli.write_text(f'#!{sys.executable}\n' + """
import json, os, sys
for line in sys.stdin:
    prompt = json.loads(line)['message']['content']
    print(json.dumps({'event':'init','conversation_id':'persistent'}),flush=True)
    if 'disconnect now' in prompt and '--conversation' not in sys.argv:
        os._exit(3)
    text = 'bad first draft' if 'invalid JSON please' in prompt else '{"valid":true}'
    print(json.dumps({'event':'result','result':{'status':'SUCCESS','response':text,'usage':{'output_tokens':5}}}),flush=True)
""")
        cli.chmod(0o700)
        slot = {'adapter':'agy_cli','model':'offline','executable':str(cli),'settings_override':{}}
        img = self.job/'sample.png'
        img.write_bytes(self.image)
        session = art_director_session.ArtDirectorSession({'model_slots':{'director':slot}},self.job,trajectory=self.run)
        with session:
            for stage in ('director','curate','migrate','critique','realism'):
                prompt = {'director':'disconnect now','critique':'invalid JSON please'}.get(stage,stage)
                session.ask(prompt, [img] if stage in ('director','critique') else [],schema={},stage=stage)
        author = self.finish()
        self.assertFalse(author['turns'])
        doc, = read(self.run.root,'art-director-episodes.json')['sessions']
        prepared = [t for t in doc['turns'] if t['role']=='user']
        self.assertEqual([t['phase'] for t in prepared],['director','director','curate','migrate','critique','critique','realism'])
        self.assertEqual(prepared[1]['retry_of'],prepared[0]['request_id'])
        self.assertEqual(prepared[5]['retry_of'],prepared[4]['request_id'])
        self.assertFalse(any(p['type']=='image' for p in prepared[5]['content']))
        self.assertEqual(len(doc['images']),3)
        self.assertEqual({i['sha256'] for i in doc['images']},{sha(self.image)})
        self.assertTrue(all(i['delivery_mode']=='host_staged_for_read' for i in doc['images']))
        events = rows(self.run.root/'events.jsonl')
        results = [e['data'] for e in events if e['kind']=='external_turn.result']
        self.assertEqual([r['validation_status'] for r in results],['failed','ok','ok','ok','format_error','ok','ok'])
        self.assertEqual(sum(e['kind']=='art_director.turn' for e in events),5)
        self.check_blobs(events)
        self.assertEqual((self.run.root/'raw-blobs'/sha(self.image)).read_bytes(),self.image)
        RunPlan(self.run.root).verify()

    def check_blobs(self, events):
        for e in events:
            for field in ('prompt_ref','schema_ref','response_ref','structured_ref'):
                ref = e['data'].get(field)
                if ref:
                    for key,folder in [('sha256','blobs'),('raw_sha256','raw-blobs')]:
                        if ref[key]:
                            self.assertEqual(sha((self.run.root/folder/ref[key]).read_bytes()),ref[key])

    def review_fixture(self):
        module = fixture('test-review-sessions.py')
        case = module.ReviewRecoveryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.task['id'] = self.run.task['id']
        case.run.trajectory = self.run
        return case, module

    def test_parallel_visual_child_collage_and_format_retry(self):
        case, module = self.review_fixture()
        cli = self.base/'review'
        good = {**module.report(),'pages_reviewed':[1,2,3]}
        cli.write_text(f'#!{sys.executable}\n' + """
import json, sys
prompt = json.loads(sys.stdin.readline())['message']['content']
reply = GOOD if 'FORMAT-ONLY CORRECTION' in prompt else {}
print(json.dumps({'event':'result','result':{'status':'SUCCESS','response':json.dumps(reply),'usage':{'input_tokens':5}}}))
""".replace('GOOD',repr(good)))
        cli.chmod(0o700)
        case.cfg.update(parallel_reviews=True, model_slots={'visual_review':{
            'model':'offline','adapter':'agy_cli','executable':str(cli),'settings_override':{}}})
        third = case.root/'page-3.png'
        case.pages.append(str(third))
        for i,path in enumerate(case.pages):
            Path(path).write_bytes(picture(('red','green','blue')[i]))
        def phase(*args, **kwargs):
            _, thread = case.phase(*args, **kwargs)
            return good, thread
        case.run.phase = phase
        with patch.object(claude_vision,'available',side_effect=lambda cfg,slot:slot=='visual_review'):
            case.review()
        parent = self.finish()
        self.assertFalse(parent['images'])
        ev = rows(self.run.root/'events.jsonl')
        child = next(e['data']['run_id'] for e in ev if e['kind']=='review.child' and e['data']['role']=='visual')
        root = self.run.root.parent/child
        doc = read(root,'episode-v2.json')
        self.assertEqual([t['role'] for t in doc['turns']],['user','assistant','user','assistant'])
        first, invalid, retry, valid = doc['turns']
        self.assertEqual(retry['retry_of'],first['request_id'])
        self.assertEqual((invalid['validation_status'],valid['validation_status']),('format_error','ok'))
        self.assertTrue(valid['trainable'])
        self.assertIn('FORMAT-ONLY CORRECTION',retry['content'][0]['text'])
        self.assertFalse(any(p['type']=='image' for p in retry['content']))
        image, = doc['images']
        self.assertIn('visual-pages',image['source_path'])
        with Image.open(root/image['path']) as collage:
            self.assertGreater(collage.width,1000)
        self.assertTrue(all(t['phase']=='visual-1' for t in doc['turns']))
        self.assertNotIn('export_errors',read(root,'manifest.json'))

    def test_serial_review_sidecar_cached_receipts_and_no_new_turns(self):
        case, module = self.review_fixture()
        answer = {'type':'result','result':json.dumps(module.report())}
        cfg = {'model':'fake','adapter':'claude_cli','executable':sys.executable}
        case.cfg['model_slots'] = {'visual_review':cfg}
        real_run = claude_vision.subprocess.run
        def fake(cmd,*args,**kwargs):
            if '--input-format' in cmd:
                return Mock(returncode=0,stdout=json.dumps(answer).encode())
            return real_run(cmd,*args,**kwargs)
        with patch.object(claude_vision,'available',side_effect=lambda cfg,slot:slot=='visual_review'), \
                patch('claude_vision.subprocess.run',side_effect=fake):
            case.review()
            case.cfg['parallel_reviews'] = True
            case.review()
        parent = self.finish()
        self.assertFalse(any(t.get('source','').startswith('external_turn') for t in parent['turns']))
        critic, = read(self.run.root,'external-review-episodes.json')['sessions']
        self.assertEqual(critic['meta']['stats']['trainable_turns'],1)
        ev = rows(self.run.root/'events.jsonl')
        self.assertEqual([e['data']['parallel'] for e in ev if e['kind']=='review.result'],[False,True])
        children = [e['data']['run_id'] for e in ev if e['kind']=='review.child']
        self.assertEqual(len(children),2)
        for child in children:
            doc = read(self.run.root.parent/child,'episode-v2.json')
            self.assertFalse(doc['turns'])
            self.assertTrue(doc['meta']['reuse'])
            self.assertTrue(all(r['reason']=='reused_validated_report' and r['source_round']==1 for r in doc['meta']['reuse']))

    def test_no_text_or_pixel_change_reuse(self):
        case, module = self.review_fixture()
        case.cfg['parallel_reviews'] = True
        packed = module.pack(module.content_fixture())
        case.run.review(packed,{'pages':case.pages},case.packet,case.payload,1)
        # Prior role receipt supplies the required readiness fact for the visual reuse branch.
        case.run._last_round_review['receipt']['visual']['design_assessment'] = {'readiness':'ready'}
        case.run.review(packed,{'pages':case.pages},case.packet,case.payload,2)
        self.finish()
        children = [e['data'] for e in rows(self.run.root/'events.jsonl') if e['kind']=='review.child'][-2:]
        for child in children:
            doc = read(self.run.root.parent/child['run_id'],'episode-v2.json')
            r, = doc['meta']['reuse']
            self.assertEqual(r['source_round'],1)
            self.assertEqual(r['reason'], {'content':'reused_content_no_text_change','visual':'reused_visual_no_pixel_change'}[child['role']])
            self.assertEqual(doc['meta']['stats']['trainable_turns'],0)

    def test_layout_page_order_versions_views_gaps_and_compaction(self):
        home = self.job/'work'
        workspace = home/'workspace'
        part = 'ppt/slides/slide17.xml'
        slide = workspace/part
        slide.parent.mkdir(parents=True)
        rels = workspace/'ppt/_rels/presentation.xml.rels'
        rels.parent.mkdir()
        (workspace/'[Content_Types].xml').write_text('<Types/>')
        self.run.begin('author',self.job,'build',[])
        def edit(value, ident):
            item = {'type':'command_execution','id':ident,'command':'python edit.py '+part}
            self.run.consume({'type':'item.started','item':item})
            slide.write_text(value)
            (workspace/'ppt/presentation.xml').write_text('<p:presentation xmlns:p="p" xmlns:r="r"><p:sldIdLst>'
                '<p:sldId id="256" r:id="rId4"/></p:sldIdLst></p:presentation>')
            rels.write_text('<Relationships><Relationship Id="rId4" Type="rel/slide" Target="slides/slide17.xml"/></Relationships>')
            self.item('command_execution',ident,command=item['command'],aggregated_output='saved',exit_code=0)
        def render(request, data):
            import zipfile
            buf = io.BytesIO()
            with zipfile.ZipFile(buf,'w') as archive:
                for p in sorted(workspace.rglob('*')):
                    if p.is_file():
                        archive.writestr(p.relative_to(workspace).as_posix(),p.read_bytes())
            body = buf.getvalue()
            from render_inputs import source_parts_sha256
            self.run.artifact(body,'preview.pptx','render-input',{'request_id':request,
                              'source_parts_sha256':source_parts_sha256(body)})
            self.run.emit('render.result',{'returncode':0,'request_id':request})
            path = home/'renders'/request/'slide-1.png'
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            files = {p.relative_to(workspace).as_posix():sha(p.read_bytes()) for p in workspace.rglob('*') if p.is_file()}
            fp = sha(json.dumps(files,sort_keys=True,separators=(',',':')).encode())
            (home/'state.json').write_text(json.dumps({'page_previews':{'1':{'part':part,
                'image':path.relative_to(home).as_posix(),'image_sha256':sha(data),'source_hash':sha(body),
                'workspace_fingerprint':fp}}}))
            self.item('command_execution','render-'+request,command='pptx.py render 1',exit_code=0,aggregated_output='ok')
            view = {'type':'image_view','id':'view-'+request,'path':'$TASK/'+path.relative_to(self.job).as_posix()}
            self.run.consume({'type':'item.started','item':view})
            self.run.consume({'type':'item.completed','item':view})
            self.run.snapshot(self.job,'after.view')
            return path.relative_to(self.job).as_posix()

        edit('<s>first</s>','create')
        first = render('first',self.image)
        self.run.end()
        self.run.begin('repair-1',self.job,'fix page one',[])
        self.run.emit('design_critique.request',{'id':'critic','images':[first]})
        crit_text = 'Tighten left headline margin by 8pt'
        critique = self.run.emit('design_critique.result',{'id':'critic','pages':[1],'chars':len(crit_text),
            'mode':'sync','text_ref':self.run.text_ref(crit_text),
            'images':[{'page':1,'source_path':first,'sha256':sha(self.image)}]})
        self.run.emit('design_critique.delivered',{'ids':['critic'],'delivery':'sync'})
        self.run.record_tool_result('critic-rpc',{'callId':'critic','threadId':'th','tool':'pptx_design_critique'},
                                    {'success':True,'contentItems':[{'type':'inputText','text':crit_text}]},'sent')
        from design_study import DesignStudy
        params = {'callId':'crop','threadId':'th','tool':'pptx_study_reference',
                  'arguments':{'asset_check':{'file':first,'detail':'left edge','crop':[0,0,.5,0]}}}
        reply = DesignStudy({},self.job,trajectory=self.run).handle(params)
        self.run.record_tool_result('crop-rpc',params,reply,'sent')
        edit('<s>second</s>','repair')
        render('second',self.other)
        edit('<s>third</s>','unseen')
        self.run.end()
        self.finish()
        path = self.run.root/'layout-rounds.jsonl'
        create, repair, unseen = rows(path)
        self.assertEqual([r['kind'] for r in (create,repair,unseen)],['create','repair','repair'])
        self.assertTrue(all(r['page']==1 and r['slide_part']==part and r['phase_id'] for r in (create,repair,unseen)))
        self.assertEqual(create['after']['sha256'],sha(self.image))
        self.assertEqual(repair['before']['sha256'],sha(self.image))
        self.assertEqual(repair['after']['sha256'],sha(self.other))
        self.assertEqual(repair['after']['render_request_id'],'second')
        self.assertEqual(repair['critique'],[{'event_seq':critique,'source':'design_critique.result',
                                              'text_ref':self.run.text_ref(crit_text)}])
        crop = repair['before']['crop']
        self.assertEqual(crop['representation'],'page_crop')
        self.assertTrue((self.run.root/'raw-blobs'/crop['sha256']).is_file())
        self.assertEqual(repair['before']['slide_xml'],create['after']['slide_xml'])
        self.assertEqual(repair['patch']['slide_xml_after']['sha256'],sha(b'<s>second</s>'))
        self.assertFalse(repair['gaps'])
        self.assertFalse(create['gaps'])
        self.assertIn('after_artifact_id_unbound',unseen['gaps'])
        self.assertIn('critique_unbound',unseen['gaps'])
        self.assertNotIn('artifact_id',unseen['after'])
        for r in (create,repair,unseen):
            for ref in (r['after'],r['before'],r['patch']['slide_xml_after']):
                if ref.get('sha256'):
                    self.assertEqual(sha((self.run.root/'raw-blobs'/ref['sha256']).read_bytes()),ref['sha256'])
        original = path.read_bytes()
        write_layout_rounds(self.run.root)
        self.assertEqual(path.read_bytes(),original)
        RunPlan(self.run.root).verify()

    def test_before_preview_across_workspaces_requires_the_exact_page_dependency_graph(self):
        import shutil
        import zipfile
        from pptx import Presentation
        from pptx.chart.data import ChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.util import Inches
        from layout_rounds import LayoutEvidence, fingerprints
        from render_inputs import source_parts_sha256

        first = self.job/'projects/blank/workspace'
        first.mkdir(parents=True)
        deck = Presentation()
        for _ in range(2):
            deck.slides.add_slide(deck.slide_layouts[6])
        data = ChartData()
        data.categories = ['Before', 'After']
        data.add_series('Values', [1, 2])
        deck.slides[1].shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(3), Inches(3), data)
        deck_bytes = io.BytesIO()
        deck.save(deck_bytes)
        with zipfile.ZipFile(deck_bytes) as archive:
            archive.extractall(first)
        part = 'ppt/slides/slide2.xml'
        slide_rels = first/'ppt/slides/_rels/slide2.xml.rels'
        rel_xml = slide_rels.read_text().replace('</Relationships>',
            '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"'
            ' Target="../media/example.png"/></Relationships>')
        slide_rels.write_text(rel_xml)
        media = first/'ppt/media/example.png'
        media.parent.mkdir()
        media.write_bytes(self.image)
        types = first/'[Content_Types].xml'
        types.write_text(types.read_text().replace('</Types>',
            '<Default Extension="png" ContentType="image/png"/></Types>'))
        self.run.begin('author', self.job, 'render', [])

        def render(request, image, *, returncode=0):
            body = io.BytesIO()
            parts = {p.relative_to(first).as_posix(): p.read_bytes() for p in first.rglob('*') if p.is_file()}
            with zipfile.ZipFile(body, 'w') as archive:
                for name, data in parts.items():
                    archive.writestr(name, data)
            self.run.artifact(body.getvalue(), 'preview.pptx', 'render-input',
                              {'request_id': request, 'source_parts_sha256': source_parts_sha256(body.getvalue())})
            self.run.emit('render.result', {'request_id': request, 'returncode': returncode})
            png = first.parent/f'renders/{request}/slide-2.png'
            png.parent.mkdir(parents=True)
            png.write_bytes(image)
            fp = sha(json.dumps({name: sha(data) for name, data in parts.items()},
                                sort_keys=True, separators=(',', ':')).encode())
            (first.parent/'state.json').write_text(json.dumps({'page_previews': {'2': {
                'part': part, 'image': str(png.relative_to(first.parent)), 'image_sha256': sha(image),
                'source_hash': sha(body.getvalue()), 'workspace_fingerprint': fp}}}))
            return self.run.snapshot(self.job, 'after.render')

        baseline_snapshot = render('previous', self.image)
        slide_a = first/'ppt/slides/slide1.xml'
        slide_a.write_bytes(slide_a.read_bytes() + b'\n')
        render('latest-valid', self.other)
        slide_a.write_bytes(slide_a.read_bytes() + b'\n')
        render('failed', picture('green'), returncode=1)
        self.run.end()
        second = self.job/'repair-workspaces/round-1/native/candidate/workspace'
        shutil.copytree(first, second)
        self.run.begin('repair-1', self.job, 'repair', [])

        def edit(part_path, suffix, ident):
            item = {'type': 'command_execution', 'id': ident, 'command': 'python edit.py ' + part_path}
            self.run.consume({'type': 'item.started', 'item': item})
            target = second/part_path
            target.write_bytes(target.read_bytes() + suffix)
            self.item('command_execution', ident, command=item['command'], aggregated_output='saved', exit_code=0)

        edit('ppt/slides/slide1.xml', b'\n', 'other-page')
        edit(part, b'\n', 'target-page')
        # The valid render still has the preceding page version. A later one
        # cannot fill the before gap, even with exactly the edited XML.
        edit(part, b'\n', 'edit-without-preview')
        (first/part).write_bytes((second/part).read_bytes()[:-1])
        render('too-late', picture('blue'))
        self.run.end()
        self.finish()

        layouts = [r for r in rows(self.run.root/'layout-rounds.jsonl')
                   if r['workspace'].startswith('$TASK/repair-workspaces/') and r['slide_part'] == part]
        self.assertEqual(len(layouts), 2)
        linked, missing = layouts
        self.assertEqual(linked['before']['sha256'], sha(self.other))
        self.assertEqual(linked['before']['render_request_id'], 'latest-valid')
        self.assertEqual(linked['before']['matched_by'], 'page_render_fingerprint')
        self.assertIn('before_image_unbound', missing['gaps'])
        RunPlan(self.run.root).verify()

        ev = LayoutEvidence(self.run.root)
        snap = ev.views.snapshot(baseline_snapshot)
        prefix = 'projects/blank/workspace/'
        expected = ev.page_fingerprint(snap, prefix, part)
        self.assertIsNotNone(expected)
        workbook = next(name[len(prefix):] for name in snap['files'] if name.startswith(prefix + 'ppt/embeddings/'))
        for dependency in ('ppt/slides/_rels/slide2.xml.rels', 'ppt/slideLayouts/slideLayout7.xml',
                           'ppt/slideLayouts/_rels/slideLayout7.xml.rels', 'ppt/slideMasters/slideMaster1.xml',
                           'ppt/slideMasters/_rels/slideMaster1.xml.rels', 'ppt/theme/theme1.xml',
                           'ppt/media/example.png', 'ppt/presentation.xml', 'ppt/charts/chart1.xml',
                           'ppt/charts/_rels/chart1.xml.rels', workbook, '[Content_Types].xml'):
            with self.subTest(dependency=dependency):
                incomplete = {**snap, 'files': {name: ref for name, ref in snap['files'].items()
                                               if name != prefix + dependency}}
                self.assertIsNone(ev.page_fingerprint(incomplete, prefix, part))
        changed = copy.deepcopy(snap)
        changed['files'][prefix + 'ppt/theme/theme1.xml']['raw_sha256'] = sha(b'changed theme')
        self.assertNotEqual(ev.page_fingerprint(changed, prefix, part), expected)
        self.assertEqual(fingerprints(snap['files'], prefix)[0],
                         fingerprints(changed['files'], prefix)[0])
        with_font = copy.deepcopy(snap)
        with_font['files']['fonts/custom-regular.ttf'] = {'raw_sha256': sha(b'font-v1')}
        fp_v1 = ev.page_fingerprint(with_font, prefix, part)
        self.assertNotEqual(fp_v1, expected)
        with_font['files']['fonts/custom-regular.ttf'] = {'raw_sha256': sha(b'font-v2')}
        self.assertNotEqual(ev.page_fingerprint(with_font, prefix, part), fp_v1)
        unavail_font = {**snap, 'unavailable': [*snap.get('unavailable', []), {'path': 'fonts/custom-regular.ttf'}]}
        self.assertIsNone(ev.page_fingerprint(unavail_font, prefix, part))
        # Path-dependent fonts.conf differences must NOT break fingerprint matching when .ttf/.otf binaries match.
        diff_conf = copy.deepcopy(snap)
        diff_conf['files']['fonts.conf'] = {'raw_sha256': sha(b'<dir>/other/tmp/fonts</dir>')}
        self.assertEqual(ev.page_fingerprint(diff_conf, prefix, part), expected)
        # Per-request font verification must block page 1's pre-font render even if page 2 later rendered with the font.
        ev.request_fonts['req-p1-old'] = frozenset()
        ev.request_fonts['req-p2-new'] = frozenset({sha(b'font-v1')})
        ev.render_env_seen.add(('src-x', 'pkg-x'))
        ev.render_completed['req-p1-old'] = 10
        ev.render_completed['req-p2-new'] = 20
        ev.renders['src-x'] = {
            'req-p1-old': {'source_parts_sha256': 'pkg-x', 'exported_pages': [1]},
            'req-p2-new': {'source_parts_sha256': 'pkg-x', 'exported_pages': [2]},
        }
        self.assertEqual(
            ev.render_requests({'render_source': 'src-x'}, 'pkg-x', 1, 30, snap_fonts=frozenset({sha(b'font-v1')})),
            set(),
        )
        self.assertEqual(
            ev.render_requests({'render_source': 'src-x'}, 'pkg-x', 2, 30, snap_fonts=frozenset({sha(b'font-v1')})),
            {'req-p2-new'},
        )

    def test_prepublication_direct_rebuild_and_failed_export(self):
        for name in ('episode-v2.json','art-director-episodes.json','layout-rounds.jsonl'):
            (self.run.root/name).write_text('{}\n')
        self.run.begin('research',self.job,'safe',[])
        self.run.end()
        self.assertEqual(self.finish(),{})
        for name in ('episode-v2.json','art-director-episodes.json','layout-rounds.jsonl'):
            self.assertEqual((self.run.root/name).read_text(),'{}\n')
        path = write_episode_v2(self.run.root)
        self.assertEqual(read(self.run.root,path.name), build_episode_v2(self.run.root))
        self.assertEqual(read(self.run.root,path.name)['schema'],'pptx-sft-episode/v2')
        self.assertEqual(write_layout_rounds(self.run.root).read_bytes(),b'')
        other = self.new_run()
        with patch('training_export.write_episode_v2',side_effect=OSError('fixture full')), self.assertLogs('trajectory'):
            other.finish('complete')
        manifest = read(other.root,'manifest.json')
        self.assertEqual(manifest['status'],'complete')
        self.assertEqual(manifest['export_errors'][0]['detail'],'fixture full')
        self.assertNotIn('compacted',manifest)
        self.assertTrue((other.root/'layout-rounds.jsonl').exists())

    def test_identical_call_ids_in_different_turns_and_rpc_only_results(self):
        self.run.begin('author',self.job,'work',[])
        for turn in ('first','second'):
            params = {'tool':'pptx_browse','turnId':turn,'threadId':'thread','callId':'ident','arguments':{}}
            self.run.record_tool_result(turn,params,{'success':True,'contentItems':[{'type':'inputText','text':turn}]},'sent')
            self.run.consume({'type':'item.completed','thread_id':'thread','turn_id':turn,
                              'item':{'type':'dynamic_tool_call','id':'ident','tool':'pptx_browse','arguments':{}}})
        self.run.record_tool_result('third',{'callId':'only-rpc','tool':'pptx_design_critique','arguments':{'wait':False}},
                                    {'success':False,'contentItems':[]},'sent')
        self.item('agent_message','end',text='finished')
        doc = self.finish()
        observed = [t for t in doc['turns'] if t['role']=='tool']
        self.assertEqual([t['content'][0]['text'] for t in observed[:2]], ['first','second'])
        self.assertEqual(doc['turns'][-3]['tool_call']['args'], {'wait':False})
        self.assertEqual(doc['turns'][-2]['call_id'], 'only-rpc')
        self.assertFalse(any(t.get('gap') for t in observed))

    def test_sidecar_only_references_and_sanitized_json(self):
        xml = self.run.artifact(b'<xml>' + b'x'*(8*1024**2) + b'</xml>', 'slide.xml', 'files')
        image = self.run.artifact(self.image, 'alone.png','images')
        text = self.run.json_ref({'token':'private123', 'summary':str(REPO_ROOT)})
        raw_value = json.loads((self.run.root/'raw-blobs'/text['raw_sha256']).read_bytes())
        self.assertEqual(raw_value['token'],'private123')
        self.assertEqual(read(self.run.root/'blobs',text['sha256']), {'token':'[redacted]', 'summary':'$REPO'})
        self.assertEqual(raw_value['summary'],str(REPO_ROOT))
        sidecar = {'schema':'pptx-art-director-episodes/v1','sessions':[{'schema':'pptx-sft-episode/v2',
                   'images':[{'artifact_id':image['id'],'sha256':sha(self.image),'path':image['path']}],
                   'turns':[{'structured_ref':text}]}]}
        (self.run.root/'art-director-episodes.json').write_text(json.dumps(sidecar))
        (self.run.root/'layout-rounds.jsonl').write_text(json.dumps({'schema':'pptx-layout-round/v1',
            'before':{'slide_xml':{'artifact_id':xml['id']}}}) + '\n')
        self.finish()
        for row in (xml,image):
            self.assertTrue((self.run.root/row['path']).is_file())
            self.assertEqual(sha((self.run.root/row['path']).read_bytes()),row['original']['raw_sha256'])
        self.assertTrue((self.run.root/'raw-blobs'/text['raw_sha256']).is_file())
        self.assertTrue((self.run.root/'blobs'/text['sha256']).is_file())
        self.assertIn('compacted',read(self.run.root,'manifest.json'))

    def test_init_failure_releases_recording_lock(self):
        task_root = self.base/'archive'/'broken'
        with patch.object(Trajectory,'checkpoint',side_effect=OSError('fixture')), self.assertRaises(OSError):
            Trajectory({}, {'id':'broken'},task_root.parent)
        fd = os.open(task_root,os.O_RDONLY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        finally:
            os.close(fd)

    def test_symlink_archive_root_rejected_by_recorder_and_pruner(self):
        import prune_trajectories
        real_root = self.base/'real-archive'
        real_root.mkdir()
        link_root = self.base/'link-archive'
        link_root.symlink_to(real_root, target_is_directory=True)
        with self.assertRaises(ValueError):
            Trajectory({}, {'id':'t1'}, link_root)
        with self.assertRaises(ValueError):
            prune_trajectories.process(link_root, apply=False)
        nested = link_root/'sub'
        with self.assertRaises(ValueError):
            Trajectory({}, {'id':'t2'}, nested)
        traversal = link_root/'..'/'real-archive'
        with self.assertRaises(ValueError):
            prune_trajectories.process(traversal, apply=False)
        with self.assertRaises(ValueError):
            Trajectory({}, {'id':'t3'}, traversal)

    def test_gnu_sed_permuted_inplace_flag_not_classified_as_read(self):
        from training_episode_v2 import typed_command
        self.assertEqual(typed_command("sed -n '1,10p' notes.txt")['name'], 'read')
        self.assertEqual(typed_command("sed -n '1,10p' notes.txt -i.bak")['name'], 'shell')
        self.assertEqual(typed_command("sed -n '1,10p' notes.txt --in-place")['name'], 'shell')
        self.assertEqual(typed_command("sed -n '1,10p' -- -dashfile.txt")['name'], 'read')
        self.assertEqual(typed_command("sed -n '1,10p' ok.txt -- -dashfile.txt")['name'], 'read')

    def test_tool_images_retained_and_export_errors_block_compaction(self):
        import base64
        from trajectory_compact import RunPlan
        b64 = base64.b64encode(self.image).decode()
        self.run.begin('author', self.job, 'go', [])
        self.run.consume({'type':'item.completed','item':{
            'type':'mcp_tool_call','id':'mcp1','server':'s','tool':'t','arguments':{},'status':'completed',
            'result':{'content':[{'type':'image','data':b64,'mimeType':'image/png'}]}}})
        # Also test string filename returned by image_generation_call pointing to a snapshotted images-role file.
        (self.job/'visible.png').write_bytes(self.other)
        self.run.snapshot(self.job, 'after.gen')
        self.run.consume({'type':'item.completed','item':{
            'type':'image_generation_call','id':'ig1','status':'completed','prompt':'p','result':'visible.png'}})
        self.run.end()
        self.run.cfg = {**self.run.cfg, 'trajectory_compact_on_finish': False}
        self.run.finish('complete')
        # Simulate failed V2 export recorded in manifest -> compaction MUST refuse.
        mpath = self.run.root/'manifest.json'
        m = json.loads(mpath.read_text())
        (self.run.root/'episode-v2.json').unlink(missing_ok=True)
        m['export_errors'] = [{'artifact': 'episode-v2.json', 'error': 'boom'}]
        mpath.write_text(json.dumps(m))
        with self.assertRaises(ValueError):
            RunPlan(self.run.root)
        # Even without episode-v2.json (after clearing export_errors), tool-images MUST stay in keep set!
        m.pop('export_errors')
        mpath.write_text(json.dumps(m))
        plan = RunPlan(self.run.root)
        self.assertIn(sha(self.image), plan.keep)
        self.assertIn(sha(self.other), plan.keep)

    def test_multi_slide_edit_reorder_page_binding_and_undelivered_critique(self):
        ws = self.job/'projects/blank/workspace'
        (ws/'ppt/_rels').mkdir(parents=True, exist_ok=True)
        (ws/'ppt/slides').mkdir(parents=True, exist_ok=True)
        rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>'
                '</Relationships>')
        def write_pres(order):
            items = ''.join(f'<p:sldId id="{255+i}" r:id="{rid}"/>' for i, rid in enumerate(order, 1))
            (ws/'ppt/presentation.xml').write_text(
                '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<p:sldIdLst>{items}</p:sldIdLst></p:presentation>')
        (ws/'ppt/_rels/presentation.xml.rels').write_text(rels)
        write_pres(('rId1', 'rId2'))
        (ws/'ppt/slides/slide1.xml').write_text('<s>one</s>')
        (ws/'ppt/slides/slide2.xml').write_text('<s>two</s>')
        self.run.begin('author', self.job, 'start', [])
        # Multi-slide edit in one command MUST emit both slides with multi_slide_patch gap.
        (ws/'ppt/slides/slide1.xml').write_text('<s>one-v2</s>')
        (ws/'ppt/slides/slide2.xml').write_text('<s>two-v2</s>')
        self.run.consume({'type':'item.completed','item':{'type':'command_execution','id':'c-multi',
            'command':'python edit_both.py','aggregated_output':'ok','exit_code':0,'status':'completed'}})
        self.run.snapshot(self.job, 'after.command_execution')
        # Save a preview for slide2 (currently page 2!) and emit an UNDELIVERED background critique.
        pdir = self.job/'projects/blank/renders/r1'
        pdir.mkdir(parents=True, exist_ok=True)
        pimg = pdir/'slide-2.png'
        pimg.write_bytes(self.image)
        from layout_rounds import fingerprints
        snap_before = self.run.snapshot(self.job, 'before.reorder')
        sdata = json.loads((self.run.root/'snapshots'/(snap_before+'.json')).read_text())
        fp, _ = fingerprints(sdata['files'], 'projects/blank/workspace/')
        (self.job/'projects/blank/state.json').write_text(json.dumps({'page_previews':{
            '2':{'part':'ppt/slides/slide2.xml','workspace_fingerprint':fp,'image':'renders/r1/slide-2.png',
                 'image_sha256':sha(self.image),'source_hash':'h'}} }))
        self.run.snapshot(self.job, 'after.state')
        self.run.emit('design_critique.result', {'id':'queued-only','mode':'background','pages':[2],'chars':5,
            'images':[{'page':2,'source_path':'projects/blank/renders/r1/slide-2.png','sha256':sha(self.image)}]})
        # Also emit a delivered marker with NO matching critique host.tool_result (only an unrelated browse result).
        self.run.emit('design_critique.result', {'id':'no-receipt','mode':'background','pages':[2],'chars':5,
            'images':[{'page':2,'source_path':'projects/blank/renders/r1/slide-2.png','sha256':sha(self.image)}]})
        self.run.emit('design_critique.delivered', {'ids':['no-receipt'],'delivery':'background_piggyback'})
        self.run.record_tool_result('browse-rpc', {'callId':'b1','tool':'pptx_browse'},
                                    {'success':True,'contentItems':[{'type':'inputText','text':'unrelated'}]}, 'sent')
        # Edit old page 2 (slide2.xml), reorder it to page 1, AND delete slide1.xml in the same step!
        write_pres(('rId2',))
        (ws/'ppt/slides/slide2.xml').write_text('<s>two-v3-moved-to-p1</s>')
        (ws/'ppt/slides/slide1.xml').unlink()
        self.run.consume({'type':'item.completed','item':{'type':'command_execution','id':'c-move',
            'command':'python move_and_edit.py','aggregated_output':'ok','exit_code':0,'status':'completed'}})
        self.run.snapshot(self.job, 'after.command_execution')
        self.run.end()
        self.finish()
        lrows = rows(self.run.root/'layout-rounds.jsonl')
        multi = [r for r in lrows if r.get('multi_slide_edit') and r['kind'] == 'repair' and r['before_page'] in (1, 2)]
        self.assertTrue({'ppt/slides/slide1.xml', 'ppt/slides/slide2.xml'} <= {r['slide_part'] for r in multi})
        self.assertTrue(all('multi_slide_patch' in r['gaps'] for r in multi))
        deleted_rows = [r for r in lrows if r['kind'] == 'delete']
        self.assertEqual(len(deleted_rows), 1)
        self.assertEqual((deleted_rows[0]['slide_part'], deleted_rows[0]['before_page'], deleted_rows[0]['page']),
                         ('ppt/slides/slide1.xml', 1, None))
        moved = [r for r in lrows if r['slide_part'] == 'ppt/slides/slide2.xml'][-1]
        self.assertEqual((moved['before_page'], moved['page']), (2, 1))
        # Neither undelivered nor unconfirmed-receipt background critique may be attached!
        self.assertEqual(moved['critique'], [])
        self.assertIn('critique_unbound', moved['gaps'])


if __name__ == '__main__':
    unittest.main()
