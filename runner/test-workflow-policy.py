import hashlib,io,json,tempfile,threading,time,unittest,uuid,zipfile
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from workflow import Execution,fidelity_task,_repair_candidate,phase_time_limit
from progress import Reporter
from resilience import LeaseKeeper,TaskPaused
from office_policy import validate_delivery
from conversation import Conversation


def deck(files):
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        for k,v in files.items():z.writestr(k,v)
    return data.getvalue()

def report():return {'summary':'Independent check','pages_reviewed':[1],'findings':[],'limitations':['No real PowerPoint player']}

class PolicyTests(unittest.TestCase):
    def test_visual_fingerprint_ignores_only_notes_dependencies(self):
        from pptx import Presentation
        from design_feedback import unchanged_pages, visual_unchanged_pages
        from user_pages import fingerprint, visual_fingerprint
        pres = Presentation()
        slide = pres.slides.add_slide(pres.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, 100000, 100000).text = 'Visible claim'
        slide.notes_slide.notes_text_frame.text = 'Spoken claim'
        stream = io.BytesIO()
        pres.save(stream)
        baseline = stream.getvalue()
        with zipfile.ZipFile(io.BytesIO(baseline)) as z:
            parts = {name: z.read(name) for name in z.namelist()}
        for name, old, same in [('ppt/notesSlides/notesSlide1.xml', b'Spoken', True),
                                ('ppt/slides/slide1.xml', b'Visible', False)]:
            with self.subTest(part=name):
                self.assertIn(old, parts[name])
                changed = deck({**parts, name: parts[name].replace(old, b'Updated')})
                self.assertNotEqual(fingerprint(baseline, 1), fingerprint(changed, 1))
                self.assertEqual(visual_fingerprint(baseline, 1) == visual_fingerprint(changed, 1), same)
                self.assertEqual(unchanged_pages(baseline, changed), set())
                self.assertEqual(visual_unchanged_pages(baseline, changed), {1} if same else set())
        self.assertEqual(visual_unchanged_pages(baseline, b'corrupt'), set())

    def test_training_grade_uses_final_craft_scores_and_same_revision_first_round(self):
        from workflow import _training_grade_summary
        self.assertIsNone(_training_grade_summary(None, []))
        self.assertEqual(_training_grade_summary({}, [])['grade'], 'needs_work')
        stages = [{'name':'visual-1', 'first_round_required':3, 'input_revision':1}]
        assessment = {'readiness':'ready', 'visual_craft':{'composition':{'score':8},
                      'sequence':{'score':9}, 'typography':{'score':None}}}
        visual = {'design_assessment':assessment, 'findings':[],
                  'reference_verdicts':[{'verdict':'transferred'}, {'verdict':'partial'}]}
        review = {'round':1, 'input_revision':1, 'content':{'findings':[]}, 'visual':visual}
        self.assertEqual(_training_grade_summary(review, stages),
                         {'grade':'gold','round':1,'content_required':0,'visual_required':0,'visual_readiness':'ready',
                          'visual_scores':{'composition':8,'sequence':9},'reference_transferred':1,'reference_total':2})
        visual['reference_verdicts'] = [{'verdict': 'synthesized'}, {'verdict': 'over_copied'}]
        summary = _training_grade_summary(review, stages)
        self.assertEqual((summary['grade'], summary['reference_transferred']), ('needs_work', 1))
        self.assertEqual(_training_grade_summary({**review, 'round': 2}, stages)['grade'], 'repair_pair')
        assessment['visual_craft']['composition']['score'] = 7
        self.assertEqual(_training_grade_summary(review, stages)['grade'], 'needs_work')
        review['round'] = 2
        self.assertEqual(_training_grade_summary(review, [])['grade'], 'repair_pair')
        assessment['readiness'] = 'needs_revision'
        review['content']['findings'] = [{'severity':'required'}]
        review['visual']['findings'] = [{'severity':'required'}]
        summary = _training_grade_summary(review, stages)
        self.assertEqual((summary['grade'], summary['content_required'], summary['visual_required']), ('repair_pair', 1, 1))
        review['input_revision'] = 2
        self.assertEqual(_training_grade_summary(review, stages)['grade'], 'needs_work')
        # Malformed visual_craft (e.g. list), empty scores, or pending presentation_findings must never crash or award gold.
        malformed = {'round':1, 'content':{'findings':[]}, 'visual':{'findings':[],
                     'design_assessment':{'readiness':'ready', 'visual_craft':['bad']}}}
        self.assertEqual(_training_grade_summary(malformed, stages)['grade'], 'needs_work')
        with_pres = {'round':1, 'content':{'findings':[], 'presentation_findings':['C1']}, 'visual':{'findings':[],
                     'design_assessment':{'readiness':'ready', 'visual_craft':{'composition':{'score':9}}}}}
        self.assertEqual(_training_grade_summary(with_pres, stages)['grade'], 'needs_work')

    def test_training_grade_is_persisted_at_returned_audit_path(self):
        from workflow import run_workflow
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = Mock(records=root, stages=[], threads=[], deadline=time.monotonic()+30)
            run.trace.path = root / 'trace.jsonl'
            run.prefetch.status.return_value = []
            receipt = {'round':2, 'content':{'findings':[]}, 'visual':{'findings':[],
                       'design_assessment':{'readiness':'ready','visual_craft':{'composition':{'score':9}}}}}
            with patch('workflow.Execution', return_value=run), patch('workflow._run_workflow', return_value=({}, receipt)):
                self.assertNotIn('usage_totals', json.loads(Path(run_workflow(
                    None, {}, {'id':'legacy'}, root, {}, None, None)['workflow_audit']).read_text()))
                ledger = Mock()
                ledger.summary.return_value = {'gpt': {'calls': 1}, 'gemini': {'calls': 2}}
                result = run_workflow(None, {'_usage_ledger': ledger}, {'id':'offline'}, root, {}, None, None)
                ledger.summary.assert_called_once_with()
            audit = Path(result['workflow_audit'])
            self.assertEqual(audit.parent, root)
            self.assertTrue(audit.name.startswith('offline-workflow-'))
            value = json.loads(audit.read_text())
            self.assertEqual(value['training_grade']['grade'], 'gold')
            self.assertEqual(value['final_review'], receipt)
            self.assertEqual(value['usage_totals'], ledger.summary.return_value)

    def test_author_tool_checkpoint_gate_and_study_feedback(self):
        from design_critique import DesignCritique, TOOL as CRITIQUE
        from design_inputs import TOOL as PAGE
        from design_study import TOOL as STUDY
        class ToolsRegistered(Exception):
            pass
        with tempfile.TemporaryDirectory() as temp, ExitStack() as resources:
            root = Path(temp).resolve()
            job = root / 'job'
            job.mkdir()
            slide_ids = ['cover', 'map', 'survey', 'end']
            (job / 'outline.json').write_text(json.dumps({'slides': [{'id': i} for i in slide_ids]}))
            (job / 'design-brief.json').write_text(json.dumps({'critique_checkpoints': [
                {'after_page': 2, 'pages': [1, 2], 'mode': 'async', 'focus': 'Light'},
                {'after_page': 3, 'pages': [3], 'mode': 'sync', 'focus': 'Text'}]}))
            for name in ('cover.png', 'map.png'):
                (job / name).touch()
            cfg = {'plugin': str(Path(__file__).resolve().parents[1] / 'pptx-agent'), 'python': sys.executable,
                   'token': 'offline', '_author_context_mode': 'continuous', 'browser_research': {'enabled': False}}
            bridge = SimpleNamespace(ROOT=root, environment=lambda _: {}, render_requests=Mock())
            run = Execution(bridge, cfg, {'id': 'fixture'}, job, Mock(), Mock(), trace=Mock())
            resources.callback(run.prefetch.close)
            critique = DesignCritique(cfg, job)
            with patch('design_critique.DesignCritique', return_value=critique), \
                    patch('workflow.AppServer', side_effect=ToolsRegistered) as server, self.assertRaises(ToolsRegistered):
                run.phase('author', 'Build from the outline.')
            tool_call = server.call_args.kwargs['on_tool_call']
            def page(**args):
                return tool_call({'tool': PAGE, 'arguments': args})
            def ok(params):
                return critique.reply(True, 'tool result')
            release, entered = threading.Event(), threading.Event()
            def background(*args, **kwargs):
                entered.set()
                release.wait(3)
                return critique.reply(True, 'Adjust the seam.')
            with patch('design_inputs.PageDesignInputs.handle', side_effect=ok) as handle, \
                    patch('design_study.DesignStudy.handle', side_effect=ok), \
                    patch.object(critique, '_run', side_effect=background):
                critique.ready.append('Earlier feedback.')
                for action in ({}, {'action': 'context'}, {'action': 'page_plan'}):
                    response = page(page_id='survey', **action)
                    self.assertFalse(response['success'])
                    message = response['contentItems'][0]['text']
                    for word in ('pptx_design_critique', '"pages": [1, 2]', '"images"', '"wait": false',
                                 'non-blocking', 'retry page 3'):
                        self.assertIn(word, message)
                    if not action:
                        self.assertIn('Earlier feedback.', response['contentItems'][1]['text'])
                handle.assert_not_called()
                for kwargs in ({'page_id': 'map'}, {'action': 'deck_plan', 'page_id': 'survey'},
                               {'page_id': 'unknown'}, {'action': 'page_plan'}):
                    self.assertTrue(page(**kwargs)['success'])
                with patch.dict(cfg, enforce_critique_checkpoints=False):
                    self.assertTrue(page(page_id='survey')['success'])
                try:
                    started = tool_call({'tool': CRITIQUE, 'arguments': {
                        'images': ['cover.png', 'map.png'], 'pages': [1, 2], 'wait': False}})
                    self.assertTrue(started['success'])
                    self.assertTrue(entered.wait(1))
                    self.assertTrue(page(page_id='survey', action='page_plan')['success'])
                    with patch('workflow.AppServer', side_effect=ToolsRegistered) as resumed, self.assertRaises(ToolsRegistered):
                        run.phase('repair-1', 'Continue the same job.')
                    tool_call = resumed.call_args.kwargs['on_tool_call']
                    self.assertTrue(page(page_id='survey')['success'])
                    self.assertIn('"wait": true', page(page_id='end')['contentItems'][0]['text'])
                    with critique.lock:
                        pending = tuple(critique.threads)
                finally:
                    release.set()
                for thread in pending:
                    thread.join(2)
                result = tool_call({'tool': STUDY, 'arguments': {}})
                self.assertEqual(result['contentItems'][0]['text'], 'tool result')
                self.assertIn('Adjust the seam.', result['contentItems'][1]['text'])
                self.assertEqual(len(tool_call({'tool': STUDY, 'arguments': {}})['contentItems']), 1)

    def test_execution_source_proofs_are_bound_to_its_trajectory_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();job=root/'author';job.mkdir()
            task_runs=root/'trajectory'/'this-task';run_root=task_runs/'new-run';run_root.mkdir(parents=True)
            own=task_runs/'previous-run'/'artifacts/render-input/input.pptx'
            other=root/'trajectory'/'other-task'/'run'/'artifacts/render-input/input.pptx'
            for path,text in ((own,'same-task'),(other,'different-task')):
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(deck({'[Content_Types].xml':'<Types/>','ppt/presentation.xml':text}))
            task={'id':'this-task'};cfg={};reporter=Reporter(cfg,task,job,lambda *a:None)
            execution=Execution(SimpleNamespace(ROOT=root),cfg,task,job,SimpleNamespace(check=lambda:None),
                                reporter,trajectory=SimpleNamespace(root=run_root))
            try:
                self.assertIsNotNone(execution.render_source_identity(hashlib.sha256(own.read_bytes()).hexdigest()))
                self.assertIsNone(execution.render_source_identity(hashlib.sha256(other.read_bytes()).hexdigest()))
            finally:execution.trace.close()
    def test_parallel_review_keeps_configured_budget_and_shared_deadline(self):
        from admin_trace import AdminTrace
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run=object.__new__(Execution)
            run.cfg={'phase_timeout_seconds':{'content-first-1':2700,'visual-1':2700}}
            run.task={'id':str(uuid.uuid4())};run.records=root;run.job=root
            run.lease=SimpleNamespace(check=lambda:None);run.trajectory=None
            run.deadline=12345;run.stages=[];run.logs=[];run.threads=[]
            run.review_tick=lambda:None
            run.trace=AdminTrace({},run.task,lambda *a,**k:{'ok':True},root)
            def work(child):
                self.assertEqual(child.deadline,run.deadline)
                name='content-first-1' if child.review_role=='content' else 'visual-1'
                return (phase_time_limit(child.cfg,name,900,5000),
                        phase_time_limit(child.cfg,name,900,450),
                        phase_time_limit(child.cfg,'unconfigured-review',900,5000))
            try:
                result=run._parallel_review({'content':work,'visual':work},1)
                self.assertEqual(result,{'content':(2700,450,900),'visual':(2700,450,900)})
            finally:run.trace.close()

    def test_review_time_budget_remains_bounded_and_validated(self):
        self.assertEqual(phase_time_limit({},'visual-1',900,-1),-1)
        for value in (True,0,29,10801,'unbounded'):
            with self.assertRaises(ValueError):
                phase_time_limit({'phase_timeout_seconds':{'visual-1':value}},'visual-1',900,10000)
    def test_pause_heartbeat_stops_without_becoming_failure(self):
        keeper=LeaseKeeper(lambda:{'ok':True,'stop':True})
        self.assertFalse(keeper.pulse())
        with self.assertRaises(TaskPaused):keeper.check()

    def test_pause_inbox_stops_before_processing_or_steering(self):
        c=object.__new__(Conversation);c.clock=lambda:1;c.next_poll=0
        c.journal=SimpleNamespace(state={'inbox':{}});c.api=lambda *a:{'messages':[],'stop':True}
        c._network=lambda f:f()
        with self.assertRaises(TaskPaused):c.poll()

    def test_one_pptx_rejects_addins_and_external_media_but_keeps_native_navigation(self):
        for files in [{'ppt/webextensions/webextension1.xml':'<x/>'},
                      {'ppt/slides/_rels/slide1.xml.rels':'<Relationships><Relationship Type="x/video" TargetMode="External" Target="https://example.test/a.mp4"/></Relationships>'},
                      {'ppt/slides/_rels/slide1.xml.rels':'<Relationships><Relationship Type="x/hyperlink" TargetMode="External" Target="http://example.test/lesson"/></Relationships>'}]:
            with self.assertRaises(ValueError):validate_delivery(deck(files),single_file=True)
        validate_delivery(deck({'ppt/slides/_rels/slide1.xml.rels':'<Relationships><Relationship Type="x/slide" Target="slide2.xml"/></Relationships>','ppt/media/clip.mp4':b'embedded'}),single_file=True)
        # Existing policy permits ordinary credential-free HTTPS hyperlinks;
        # this does not introduce a browser runtime or external media.
        validate_delivery(deck({'ppt/slides/_rels/slide1.xml.rels':'<Relationships><Relationship Type="x/hyperlink" TargetMode="External" Target="https://example.test/lesson"/></Relationships>'}),single_file=True)

    def test_fidelity_routing_excludes_substantive_rewrites(self):
        self.assertTrue(fidelity_task({'title':'将图片内容转化为可编辑ppt'}))
        self.assertTrue(fidelity_task({'mode':'edit','brief':'放大字体'}))
        self.assertFalse(fidelity_task({'mode':'edit','brief':'重写整个内容'}))
        self.assertFalse(fidelity_task({'brief':'Explain neural networks from scratch'}))

    def test_pause_cancels_both_independent_review_workers(self):
        from admin_trace import AdminTrace
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run=object.__new__(Execution)
            run.cfg={};run.task={'id':str(uuid.uuid4())};run.records=root;run.job=root
            run.lease=SimpleNamespace(check=lambda:None);run.trajectory=None
            run.stages=[];run.logs=[];run.threads=[]
            run.trace=AdminTrace({},run.task,lambda *a,**k:{'ok':True},root)
            started=threading.Event();lock=threading.Lock();active=[];stopped=[]
            def check():
                if started.is_set():raise TaskPaused('Synthetic owner pause')
            run.review_tick=check
            def work(child):
                with lock:
                    active.append(child.review_role)
                    if len(active)==2:started.set()
                try:
                    while True:child.lease.check();time.sleep(.01)
                finally:
                    with lock:stopped.append(child.review_role)
            try:
                with self.assertRaises(TaskPaused):run._parallel_review({'content':work,'visual':work},1)
                self.assertEqual(set(stopped),{'content','visual'})
            finally:run.trace.close()

    def test_source_and_visual_review_overlap_and_keep_separate_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);job=base/'author';job.mkdir();(job/'references').mkdir();(job/'references/source.txt').write_text('SOURCE')
            (job/'source-notes.md').write_text('AUTHOR SECRET');(job/'outline.json').write_text('AUTHOR OUTLINE')
            plugin=base/'plugin'
            for name in ['pptx.py','native_builds.py','review_packet.py']:
                p=plugin/'skills/pptx/scripts'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('# fixture')
            for name in ['content-review.md','visual-review.md']:
                p=plugin/'skills/pptx/references'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('review rules')
            (plugin/'.codex-plugin').mkdir();(plugin/'.codex-plugin/plugin.json').write_text('{"version":"native-test"}')
            image=base/'page.png';image.write_bytes(b'PNG');packet=base/'packet';packet.mkdir();(packet/'inventory.json').write_text('{}')
            def prepare(cfg):return Path(tempfile.mkdtemp(dir=base))
            task={'id':str(uuid.uuid4()),'lease':'test'};cfg={'plugin':str(plugin),'python':'python3','single_file_pptx':True,'parallel_reviews':True}
            reporter=Reporter({},task,job,lambda *a:{'ok':True},explicit_previews=True)
            exe=Execution(SimpleNamespace(ROOT=base,prepare=prepare),cfg,task,job,SimpleNamespace(check=lambda:None),reporter)
            barrier=threading.Barrier(2,timeout=2);calls=[];lock=threading.Lock()
            def phase(name,prompt,**kw):
                root=kw['root']
                with lock:calls.append((name,root,prompt))
                self.assertFalse((root/'source-notes.md').exists());self.assertFalse((root/'outline.json').exists())
                if name.startswith(('content-evidence','visual')):
                    self.assertEqual((root/'references/source.txt').read_text(),'SOURCE')
                else:self.assertFalse((root/'references/source.txt').exists())
                barrier.wait()  # Would time out if the passes were still serial.
                attempt=kw['review_attempt'];attempt.bind(name,'turn')
                attempt.observe({'type':'turn.completed','thread_id':name,'turn_id':'turn','status':'completed'})
                return report(),name
            exe.phase=phase
            try:
                receipt=exe.review(b'FROZEN',{'pages':[str(image)]},packet,{'title':'将图片内容转化为可编辑ppt','attachments':[{'path':'references/source.txt'}]},1)
                self.assertEqual(len(calls),2);self.assertEqual(len(set(c[1] for c in calls)),2)
                self.assertIsNone(receipt['content_first_view']);self.assertEqual(receipt['review_mode'],'source-fidelity')
                self.assertEqual(reporter.reviews,{'content':'passed','visual':'passed'})
            finally:exe.trace.close()

if __name__=='__main__':unittest.main()
