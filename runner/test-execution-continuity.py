"""Offline file/transport tests: continuity never certifies design or delivery."""
import hashlib
import json
import tempfile
import unittest
import uuid
import zipfile
from copy import deepcopy
from lxml import etree
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import workflow
from durable import Journal, RPCError
from execution_continuity import (OutputProgress, ProgressStalled, compact_resume, deck_status, progress_note,
                                  fresh_prompt, same_phase_recovery, inbox_clear,declared_output)
from phase_context import prepared_phase_context
from progress import Reporter
from resilience import TaskPaused

REPO = Path(__file__).resolve().parents[1]
PYTHON = '/Users/rick/Desktop/ppt/pptx-agent/.venv/bin/python'
BLANK = REPO/'pptx-agent/skills/pptx/assets/blank.pptx'


def native_deck(path, pages=1):
    """Real native package, retaining the shipped blank's master/layout links."""
    with zipfile.ZipFile(BLANK) as source:
        parts={name:source.read(name) for name in source.namelist()}
    presentation=etree.fromstring(parts['ppt/presentation.xml'])
    slides=presentation.find('{http://schemas.openxmlformats.org/presentationml/2006/main}sldIdLst')
    first=deepcopy(slides[0]);rid='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
    rels=etree.fromstring(parts['ppt/_rels/presentation.xml.rels'])
    relation=next(node for node in rels if node.get('Id')==first.get(rid))
    types=etree.fromstring(parts['[Content_Types].xml'])
    content_type=next(node for node in types if node.get('PartName')=='/ppt/slides/slide1.xml')
    for index in range(2,pages+1):
        identifier='continuitySlide'+str(index)
        slide=deepcopy(first);slide.set('id',str(255+index));slide.set(rid,identifier);slides.append(slide)
        rel=deepcopy(relation);rel.set('Id',identifier);rel.set('Target',f'slides/slide{index}.xml');rels.append(rel)
        kind=deepcopy(content_type);kind.set('PartName',f'/ppt/slides/slide{index}.xml');types.append(kind)
        parts[f'ppt/slides/slide{index}.xml']=parts['ppt/slides/slide1.xml']
        parts[f'ppt/slides/_rels/slide{index}.xml.rels']=parts['ppt/slides/_rels/slide1.xml.rels']
    for name,tree in [('ppt/presentation.xml',presentation),('ppt/_rels/presentation.xml.rels',rels),('[Content_Types].xml',types)]:
        parts[name]=etree.tostring(tree)
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as output:
        for name,body in parts.items():output.writestr(name,body)
    return path


def write_outline(root,pages):
    (root/'outline.json').write_text(json.dumps({'title':'Synthetic native deck','purpose':'Verify complete handoff',
        'slides':[{'id':f'page-{n}','title':f'Page {n}','summary':'Synthetic content.'} for n in range(1,pages+1)]}))


class Files(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.job = self.root/'job'; self.job.mkdir()
        self.records = self.root/'records'; self.records.mkdir()

    def guard(self, name='author'):
        return OutputProgress(self.job,self.records,'task',name,0,window=4)

    def actions(self, guard, count=4, start=0):
        for n in range(start,start+count):
            guard.observe({'type':'item.completed','thread_id':'t','turn_id':'u',
                           'item':{'id':str(n),'type':'image_view'}})
        return guard.action()

    def test_saved_references_are_research_progress_but_not_author_progress(self):
        g=self.guard('research')
        self.assertIsNone(self.actions(g,count=3))
        (self.job/'references/pinterest').mkdir(parents=True);(self.job/'references/pinterest/1.jpg').write_bytes(b'pin')
        self.assertIsNone(self.actions(g,start=3))  # the saved pin reset the quiet count
        g=self.guard('author')
        (self.job/'references/pinterest/2.jpg').write_bytes(b'pin2')
        self.assertEqual(self.actions(g,start=10),'nudge')

    def test_waits_and_inspection_do_not_prove_outputs(self):
        g=self.guard()
        for _ in range(50):self.assertIsNone(g.action())
        (self.job/'tmp').mkdir();(self.job/'tmp/crop.png').write_bytes(b'crop')
        self.assertEqual(self.actions(g),'nudge');g.applied('nudge')
        self.assertEqual(self.actions(g,start=4),'rebuild');g.applied('rebuild')
        g=self.guard()
        self.assertEqual(self.actions(g,start=8),'stalled')

    def test_new_admission_has_fresh_budget_and_same_attempt_retains_guard(self):
        def guard(attempt):return OutputProgress(self.job,self.records,'task','author',0,window=4,attempt_id=attempt)
        first=guard('attempt-1');self.assertEqual(self.actions(first),'nudge');first.applied('nudge')
        self.assertEqual(self.actions(first,start=4),'rebuild');first.applied('rebuild')
        continued=guard('attempt-1')
        self.assertEqual(self.actions(continued,start=8),'stalled')
        second=guard('attempt-2')
        self.assertNotEqual(first.path,second.path)
        self.assertEqual(self.actions(second),'nudge')
        self.assertEqual(second.state['rebuilds'],0)

    def test_native_changes_and_research_notes_reset_counter_without_mutation(self):
        for role,path in [('author','parts/ppt/slides/slide1.xml'),('research','source-notes.md')]:
            g=self.guard(role);self.assertEqual(self.actions(g),'nudge');g.applied('nudge')
            p=self.job/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'actual saved content')
            before=p.read_bytes();self.assertIsNone(self.actions(g,start=4))
            self.assertEqual(g.state['quiet_actions'],0);self.assertEqual(p.read_bytes(),before)

    def test_active_and_yielded_shell_wait_for_real_terminal_receipt(self):
        g=self.guard();event={'thread_id':'t','turn_id':'u','item':{'id':'shell','type':'command_execution','exit_code':None}}
        g.observe({**event,'type':'item.started'})
        self.assertIsNone(self.actions(g))
        g.observe({**event,'type':'item.completed'})
        self.assertIsNone(g.action(missing_outputs=True))
        g.observe({**event,'type':'item.completed','item':{**event['item'],'exit_code':0}})
        self.assertEqual(g.action(),'nudge')

    def test_saved_planning_commit_draft_is_progress_but_not_a_completed_handoff(self):
        g=self.guard('research');self.assertEqual(self.actions(g),'nudge');g.applied('nudge')
        draft={'version':1,'outline':{'title':'Shade','purpose':'Explain the mechanism',
               'slides':[{'id':'first','title':'Shade','summary':'Keep the radiation and water conditions.'}]},
               'decisions':{'version':4},'source_notes':'Verified evidence and unresolved conditions.'}
        p=self.job/'planning-input.json';p.write_text(json.dumps(draft))
        self.assertIsNone(self.actions(g,start=4));self.assertEqual(g.state['quiet_actions'],0)
        self.assertFalse(g.outputs_present())
        self.assertIn('planning-input.json',compact_resume(self.job,'research'))
        p.write_text(json.dumps(draft,indent=4))
        self.assertIsNone(self.actions(g,count=1,start=8));self.assertEqual(g.state['quiet_actions'],1)

    def test_planning_notes_reference_tracks_actual_evidence_changes_without_bundle_rewrite(self):
        g=self.guard('research');self.assertEqual(self.actions(g),'nudge');g.applied('nudge')
        notes=self.job/'research/evidence.md';notes.parent.mkdir();notes.write_text('Initial evidence with conditions.')
        draft={'version':1,'outline':{'title':'Shade','purpose':'Explain the mechanism',
               'slides':[{'id':'first','title':'Shade','summary':'Keep radiation and water conditions.'}]},
               'decisions':{'version':4},'source_notes_file':'research/evidence.md'}
        source=self.job/'planning-input.json';source.write_text(json.dumps(draft))
        before=source.read_bytes()
        self.assertIsNone(self.actions(g,start=4));self.assertEqual(g.state['quiet_actions'],0)
        self.assertIsNone(self.actions(g,count=1,start=8));self.assertEqual(g.state['quiet_actions'],1)
        notes.write_text('Verified evidence plus the newly located source condition.')
        self.assertIsNone(self.actions(g,count=1,start=9));self.assertEqual(g.state['quiet_actions'],0)
        self.assertEqual(source.read_bytes(),before)
        self.assertFalse(g.outputs_present())

    def test_missing_or_external_notes_reference_is_not_saved_planning_progress(self):
        for index,path in enumerate(['missing.md','../private.md']):
            with self.subTest(path=path):
                records=self.records/str(index);records.mkdir()
                g=OutputProgress(self.job,records,'task','research',0,window=4)
                draft={'version':1,'outline':{'title':'Shade','purpose':'Explain',
                       'slides':[{'id':'first','title':'Shade','summary':'Meaningful summary.'}]},
                       'decisions':{'version':4},'source_notes_file':path}
                (self.job/'planning-input.json').write_text(json.dumps(draft))
                self.assertIsNone(g.action())
                self.assertEqual(self.actions(g),'nudge')
                self.assertFalse(g.outputs_present())

    def test_placeholders_and_status_chatter_do_not_replace_saved_research_progress(self):
        g=self.guard('research')
        (self.job/'planning-input.json').write_text('{"version":1,"outline":{},"decisions":{}}')
        self.assertEqual(self.actions(g),'nudge');g.applied('nudge')
        (self.job/'assets').mkdir()
        p=self.job/'assets/web-index.json';p.write_text(json.dumps({'media':[{'file':'actual.png','sha256':'a'*64}]}))
        self.assertIsNone(self.actions(g,start=4));self.assertEqual(g.state['quiet_actions'],0)
        self.assertFalse(g.outputs_present())
        (self.job/'progress.json').write_text('{"note":"Still working"}')
        self.assertEqual(self.actions(g,start=8),'nudge')

    def test_duplicate_completed_events_count_once(self):
        g=self.guard()
        for _ in range(30):self.actions(g,count=1)
        self.assertEqual(g.state['quiet_actions'],1)

    def test_unstable_zip_defers_without_erasing_evidence(self):
        p=self.job/'candidate.pptx';p.write_bytes(b'partial ZIP')
        g=self.guard();self.assertIsNone(self.actions(g))
        self.assertEqual(p.read_bytes(),b'partial ZIP')

    def test_resume_is_short_revision_bound_and_current_files_are_unchanged(self):
        (self.job/'source-notes.md').write_text('evidence '*5000)
        before=(self.job/'source-notes.md').read_bytes()
        text=compact_resume(self.job,'author')
        self.assertLess(len(text),2500);self.assertNotIn('evidence evidence',text)
        self.assertIn(hashlib.sha256(before).hexdigest(),text)
        self.assertEqual((self.job/'source-notes.md').read_bytes(),before)
        state={'input_revision':2,'phase':{'name':'author','thread_id':'old','status':'interrupted','input_revision':2}}
        self.assertTrue(same_phase_recovery(state,'author','old'))
        self.assertFalse(same_phase_recovery(state,'repair-1','old'))
        state['input_revision']=3;self.assertFalse(same_phase_recovery(state,'author','old'))

    def test_fresh_prompt_refreshes_saved_documents_and_preserves_requirements(self):
        cfg={'plugin':str(REPO/'pptx-agent')}
        (self.job/'source-notes.md').write_text('OLD_FINDING')
        original='EXPLICIT PRESERVED REQUIREMENT'+prepared_phase_context(cfg,self.job,'author')
        (self.job/'source-notes.md').write_text('CURRENT_FINDING')
        fresh=fresh_prompt(cfg,self.job,'author',original,'conversation-inputs/current.json')
        self.assertIn('EXPLICIT PRESERVED REQUIREMENT',fresh);self.assertIn('CURRENT_FINDING',fresh)
        self.assertNotIn('OLD_FINDING',fresh);self.assertIn('conversation-inputs/current.json',fresh)

    def test_declared_handoff_uses_only_trusted_recovery_alias_and_restored_bytes(self):
        old=self.root/'old';old.mkdir();(old/'candidate.pptx').write_bytes(b'never read this historical file')
        current=native_deck(self.job/'candidate.pptx');write_outline(self.job,1)
        (self.job/'delivery.json').write_text(json.dumps({'path':str(old/'candidate.pptx')}))
        self.assertIsNone(declared_output(self.job))
        found=declared_output(self.job,[{'previous_workspace':str(old),'workspace':str(self.job)}])
        self.assertEqual(found['sha256'],hashlib.sha256(current.read_bytes()).hexdigest())
        self.assertEqual((old/'candidate.pptx').read_bytes(),b'never read this historical file')

    def test_partial_milestone_cannot_end_author_even_when_actual_count_is_complete(self):
        native_deck(self.job/'candidate.pptx',5);write_outline(self.job,5)
        (self.job/'delivery.json').write_text(json.dumps({'path':'candidate.pptx','status':'partial_milestone','pages':5}))
        self.assertIsNone(declared_output(self.job))

    def test_short_export_is_not_complete_and_newer_full_export_is_not_selected(self):
        native_deck(self.job/'candidate.pptx',5);native_deck(self.job/'newer.pptx',15)
        write_outline(self.job,15)
        (self.job/'request.json').write_text('{"pages":15}')
        for metadata in ({},{'status':'complete','pages':15}):
            with self.subTest(metadata=metadata):
                (self.job/'delivery.json').write_text(json.dumps({'path':'candidate.pptx',**metadata}))
                self.assertIsNone(declared_output(self.job))

    def test_legacy_complete_candidate_and_request_only_count_remain_supported(self):
        path=native_deck(self.job/'candidate.pptx',2)
        (self.job/'request.json').write_text('{"pages":2}')
        (self.job/'delivery.json').write_text('{"path":"candidate.pptx"}')
        expected={'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        self.assertEqual(declared_output(self.job),expected)
        write_outline(self.job,2)
        self.assertEqual(declared_output(self.job),expected)
        (self.job/'request.json').write_text('{"mode":"edit","pages":0}')
        self.assertEqual(declared_output(self.job),expected)

    def test_missing_scope_conflicting_outline_and_false_page_metadata_defer_handoff(self):
        native_deck(self.job/'candidate.pptx')
        (self.job/'delivery.json').write_text('{"path":"candidate.pptx"}')
        self.assertIsNone(declared_output(self.job))
        write_outline(self.job,1)
        (self.job/'request.json').write_text('{"pages":2}')
        self.assertIsNone(declared_output(self.job))
        (self.job/'request.json').unlink()
        (self.job/'delivery.json').write_text('{"path":"candidate.pptx","pages":2}')
        self.assertIsNone(declared_output(self.job))

    def test_partial_or_truncated_restored_candidate_cannot_bypass_checks(self):
        old=self.root/'old';old.mkdir();current=native_deck(self.job/'candidate.pptx')
        write_outline(self.job,1)
        aliases=[{'previous_workspace':str(old),'workspace':str(self.job)}]
        declaration={'path':str(old/'candidate.pptx'),'status':'partial_milestone'}
        (self.job/'delivery.json').write_text(json.dumps(declaration))
        self.assertIsNone(declared_output(self.job,aliases))
        declaration.pop('status');(self.job/'delivery.json').write_text(json.dumps(declaration))
        with zipfile.ZipFile(current,'w') as archive:
            archive.writestr('[Content_Types].xml','<Types/>')
            archive.writestr('ppt/presentation.xml','<presentation/>')
        self.assertIsNone(declared_output(self.job,aliases))


class DeckComplete(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.job = Path(temp.name)/'job'; (self.job/'projects/base/workspace/ppt/slides').mkdir(parents=True)
        self.records = Path(temp.name)/'records'; self.records.mkdir()
        (self.job/'outline.json').write_text(json.dumps({'slides':[{'id':f'p{n}'} for n in range(10)]}))

    def build(self, count):
        for n in range(1, count + 1):
            (self.job/f'projects/base/workspace/ppt/slides/slide{n}.xml').write_text('<p:sld/>')

    def test_status_and_note_point_to_save_once_every_page_exists(self):
        self.build(6)
        self.assertEqual(deck_status(self.job), (6, 10))
        self.assertNotIn('save_candidate', progress_note('author', deck_status(self.job)))
        self.build(10)
        self.assertEqual(deck_status(self.job), (10, 10))
        note = progress_note('author', deck_status(self.job))
        self.assertIn('All 10 planned pages are already built', note)
        self.assertIn('save_candidate', note)
        self.assertNotIn('save_candidate', progress_note('research', (10, 10)))

    def test_author_window_grows_with_planned_pages(self):
        self.assertEqual(OutputProgress(self.job,self.records,'t','author',0,window=12).window, 20)
        self.assertEqual(OutputProgress(self.job,self.records,'t','research',0,window=12).window, 12)
        (self.job/'outline.json').write_text(json.dumps({'slides':[{'id':'a'}]}))
        self.assertEqual(OutputProgress(self.job,self.records,'t2','author',0,window=12).window, 12)


class Phase(unittest.TestCase):
    def run_phase(self, mode='rebuild', resume=False, missing_thread=False, name='research', pause=False,
                  revision_at_reset=False, bad_receipt=False, reject_steer=False,allow_handoff=False,browser=False,capture_images=False):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name);job=root/'job';job.mkdir()
        for name_ in ('media-requests','font-requests','render-requests','tmp'):(job/name_).mkdir()
        task={'id':str(uuid.uuid4()),'lease':'fake-lease'}
        cfg={'token':'fake-token','plugin':str(REPO/'pptx-agent'),'python':PYTHON,
             'progress_action_window':4}
        if allow_handoff:cfg['_allow_declared_author_handoff']=True
        if browser:cfg['browser_research']={'enabled':True,'browser':'edge','site':'https://www.pinterest.com'}
        bridge=SimpleNamespace(ROOT=root,environment=lambda root:{},request=lambda *a,**k:{'ok':True},render_requests=Mock())
        reporter=Reporter(cfg,task,job,bridge.request,explicit_previews=True)
        journal=Journal(root/'state',task['id'],plugin_version='test');self.addCleanup(journal.close)
        if resume:
            journal.begin_phase(name,job,thread_id='old');journal.interrupt()
        trajectory=None
        if capture_images:
            (job/'review.png').write_bytes(b'first-version')
            from trajectory import Trajectory
            trajectory=Trajectory({},task,root/'trajectory')
            for stream in (trajectory.events,trajectory.steps,trajectory.catalog):self.addCleanup(stream.close)
        run=workflow.Execution(bridge,cfg,task,job,SimpleNamespace(check=lambda:None),reporter,journal=journal,trajectory=trajectory)
        self.addCleanup(run.trace.close)
        conversation=Mock();conversation.context.return_value=None;run.conversation=conversation
        if pause:conversation.poll.side_effect=TaskPaused('Owner stopped')
        run.prefetch=Mock()
        observed=[]
        native_server=workflow.AppServer
        class Server:
            input_images_recording=native_server.input_images_recording
            def __init__(self,**kw):
                self.kw=kw;self.active_turns={};self.completed_turns={};self.threads=[];self.prompts=[]
                self.steps=0;self.turns=0;self.steers=0;self.interrupts=0;self.tool_specs=[];observed.append(self)
                if capture_images:
                    self.native=native_server(cwd=job,config=kw['config'])
                    self.archive=trajectory.root
            def __enter__(self):return self
            def __exit__(self,*args):
                if capture_images:self.native.close()
            def start_thread(self,**kwargs):
                self.tool_specs.extend(kwargs.get('dynamic_tools',[]))
                thread='new-'+str(len(self.threads));self.threads.append(thread)
                return {'thread':{'id':thread}}
            def resume_thread(self,thread):
                if missing_thread:raise RPCError('thread/resume',{'code':-32602,'message':'missing'})
                self.threads.append(thread);return {'thread':{'id':thread}}
            def start_turn(self,thread,prompt,**kw):
                self.turns+=1;turn='turn-'+str(self.turns);self.active_turns[thread]=turn
                self.prompts.append(prompt)
                if capture_images:
                    if len(self.threads)>1:(job/'review.png').write_bytes(b'rebuilt-version')
                    self.native.on_turn_input=self.on_turn_input
                    with patch.object(self.native,'request',return_value={'turn':{'id':turn,'status':'inProgress'}}):
                        return self.native.start_turn(thread,prompt,**kw)
                return {'id':turn}
            def steer(self,*args,**kw):
                self.steers+=1
                if reject_steer and self.steers==1:raise RPCError('turn/steer',{'code':-32000,'message':'compacting'})
                return {'turnId':'receipt'}
            def interrupt(self,thread,turn):self.interrupts+=1;return {'ok':True}
            def wait_turn(self,thread,turn,**kw):
                self.kw['tick']()
                self.active_turns.pop(thread,None);receipt={'status':'failed' if bad_receipt else 'interrupted'}
                self.completed_turns[(thread,turn)]=receipt;return receipt
            def pump(self,timeout):
                self.kw['tick']();self.steps+=1
                if self.steps>50:raise AssertionError('Fake model exceeded bounded execution')
                if mode=='handoff' and self.steps==1:
                    artifact=native_deck(job/'declared.pptx');write_outline(job,1)
                    (job/'delivery.json').write_text(json.dumps({'path':str(artifact)}))
                thread,turn=next(iter(self.active_turns.items()))
                if mode=='missing' and self.turns==1:
                    self.finish(thread,turn);return
                if mode=='complete' or mode=='missing' and self.turns>1 or mode=='rebuild' and len(self.threads)>1:
                    for n in ('outline.json','source-notes.md','decision-plan.json'):(job/n).write_text('retained output')
                    self.finish(thread,turn);return
                self.kw['on_event']({'type':'item.completed','thread_id':thread,'turn_id':turn,
                                     'item':{'id':'image-'+str(self.steps),'type':'image_view'}})
            def finish(self,thread,turn):
                self.active_turns.pop(thread);self.completed_turns[(thread,turn)]={'status':'completed'}
            def result_text(self,*args):return 'finished'
        prompt='PRESERVED_REQUIREMENT'+prepared_phase_context(cfg,job,'research')
        error=None;result=None
        if revision_at_reset:
            def poll(**kw):
                if observed and observed[0].interrupts:
                    journal.accept_message('new-revision','Preserve new requirement',cursor=1,changes_input=True)
            conversation.poll.side_effect=poll
        with patch.object(workflow,'AppServer',Server):
            try:result=run.phase(name,prompt,thread='old' if resume else None,images=['review.png'] if capture_images else [])
            except Exception as e:error=e
        return observed[0],result,error,journal,job

    def test_actual_orchestration_nudges_then_rebuilds_once_and_keeps_files(self):
        s,result,error,journal,job=self.run_phase()
        self.assertIsNone(error);self.assertEqual(result[0],'finished')
        self.assertEqual((s.steers,s.interrupts,len(s.threads)),(1,1,2))
        self.assertIn('PRESERVED_REQUIREMENT',s.prompts[-1]);self.assertTrue((job/'outline.json').is_file())
        self.assertEqual(journal.state['phase']['thread_id'],s.threads[-1])

    def test_actual_rebuild_captures_each_threads_current_image_once(self):
        server,_,error,_,_=self.run_phase(capture_images=True)
        self.assertIsNone(error)
        events=[json.loads(line) for line in (server.archive/'events.jsonl').read_text().splitlines()]
        accepted=[e for e in events if e['kind']=='phase.input_images']
        self.assertEqual([e['data']['thread_id'] for e in accepted],server.threads)
        self.assertEqual([e['data']['images'][0]['path'] for e in accepted],['review.png']*2)
        self.assertEqual([(server.archive/'raw-blobs'/e['data']['images'][0]['sha256']).read_bytes() for e in accepted],
                         [b'first-version',b'rebuilt-version'])
        self.assertEqual(len({e['phase_id'] for e in accepted}),2)

    def test_page_image_context_is_registered_only_for_the_continuing_author(self):
        for phase in ('author','research','visual-1'):
            with self.subTest(phase=phase):
                with patch.object(workflow,'continuity_enabled',return_value=False):
                    server,_,error,_,_=self.run_phase(mode='complete',name=phase)
                self.assertIsNone(error)
                self.assertEqual(any(s['name']=='pptx_page_design_context' for s in server.tool_specs),phase=='author')
                self.assertEqual(callable(server.kw.get('on_tool_result_sent')),phase=='author')

    def test_permanent_nonproduction_stops_after_one_reset(self):
        s,_,error,_,_=self.run_phase(mode='stalled')
        self.assertIsInstance(error,ProgressStalled);self.assertEqual(len(s.threads),2)

    def test_browser_research_is_opt_in_and_not_a_reviewer_capability(self):
        for phase in ('author','research','visual-1'):
            with self.subTest(phase=phase),patch.object(workflow,'continuity_enabled',return_value=False):
                server,_,error,_,_=self.run_phase(mode='complete',name=phase,browser=True)
            self.assertIsNone(error)
            # The default browsing mode is the dedicated CDP browser (pptx_browse); the helper tool is the older mode.
            names={s['name'] for s in server.tool_specs}
            self.assertEqual(bool(names&{'pptx_browse','pptx_browser_sources'}),phase in ('author','research'))
            self.assertFalse(server.kw['config']['features']['browser_use'])

    def test_completed_valid_handoff_does_not_get_extra_turn(self):
        s,_,error,_,_=self.run_phase(mode='complete')
        self.assertIsNone(error);self.assertEqual(s.turns,1);self.assertEqual(s.steers,0)

    def test_terminal_missing_handoff_requests_one_continuation(self):
        s,_,error,_,_=self.run_phase(mode='missing')
        self.assertIsNone(error);self.assertEqual(s.turns,2);self.assertEqual(len(s.threads),1)

    def test_recovery_compact_but_missing_thread_fallback_has_full_requirements(self):
        s,_,error,_,_=self.run_phase(mode='complete',resume=True)
        self.assertIsNone(error);self.assertTrue(s.prompts[0].startswith('HOST PHASE CONTINUATION'))
        s,_,error,_,_=self.run_phase(mode='complete',resume=True,missing_thread=True)
        self.assertIsNone(error);self.assertIn('PRESERVED_REQUIREMENT',s.prompts[0])
        self.assertIn('HOST-PREPARED CURRENT PHASE DOCUMENTS',s.prompts[0])

    def test_owner_stop_takes_precedence_without_context_rebuild(self):
        s,_,error,_,_=self.run_phase(pause=True)
        self.assertIsInstance(error,TaskPaused);self.assertEqual(len(s.threads),1)
        self.assertEqual(s.interrupts,0)

    def test_reviews_are_not_subject_to_output_guard(self):
        s,_,error,_,_=self.run_phase(mode='missing',name='visual-1')
        self.assertIsNone(error);self.assertEqual(s.turns,1)

    def test_acknowledged_or_uncertain_user_delivery_blocks_reset(self):
        for state in ('accepted','delivering','uncertain','acknowledged'):
            self.assertFalse(inbox_clear(SimpleNamespace(state={'inbox':{'m':{'state':state}}})))
        self.assertTrue(inbox_clear(SimpleNamespace(state={'inbox':{'m':{'state':'applied'}}})))

    def test_user_revision_arriving_at_interrupt_is_preserved_without_new_context(self):
        from conversation import RevisionPending
        s,_,error,journal,_=self.run_phase(revision_at_reset=True)
        self.assertIsInstance(error,RevisionPending);self.assertEqual(len(s.threads),1)
        self.assertEqual(journal.state['inbox']['new-revision']['state'],'accepted')

    def test_reset_requires_actual_successful_terminal_receipt(self):
        s,_,error,_,_=self.run_phase(bad_receipt=True)
        self.assertIsInstance(error,RuntimeError);self.assertEqual(len(s.threads),1)

    def test_rejected_steer_does_not_consume_reminder_budget(self):
        s,_,error,_,_=self.run_phase(reject_steer=True)
        self.assertIsNone(error);self.assertEqual(s.steers,2);self.assertEqual(len(s.threads),2)

    def test_declared_candidate_can_end_author_loop_without_faking_model_completion(self):
        s,result,error,_,job=self.run_phase(mode='handoff',name='author',allow_handoff=True)
        self.assertIsNone(error);self.assertIn('author-phase handoff',result[0])
        self.assertEqual(len(s.threads),1);self.assertEqual(s.interrupts,1)
        self.assertEqual(next(iter(s.completed_turns.values()))['status'],'interrupted')
        self.assertTrue((job/'declared.pptx').is_file())

    def test_user_revision_prevents_declared_candidate_handoff(self):
        from conversation import RevisionPending
        _,_,error,journal,_=self.run_phase(mode='handoff',name='author',allow_handoff=True,revision_at_reset=True)
        self.assertIsInstance(error,RevisionPending)
        self.assertEqual(journal.state['inbox']['new-revision']['state'],'accepted')


if __name__=='__main__':unittest.main()
