"""Completed-pass recovery tests; no website, model, native renderer or live task."""
import hashlib
import copy
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from progress import Reporter
from review_sessions import (ReviewRole, ReviewSessionError, _load_attempt, _publish,
                             _read_record, encoded, file_receipt, environment_receipt)
from workflow import Execution,validate_report
from durable import AppServerProcessExit,TransportError


def report():
    return {'summary': 'Reviewed both pages and their captures.', 'pages_reviewed': [1, 2],
            'limitations': ['Actual desktop playback is unverified.'], 'findings': []}


def content_fixture():
    from PIL import Image
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.dml.color import RGBColor
    from lxml import etree as E

    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    title = slide.shapes.add_textbox(0, 0, 500000, 500000)
    title.fill.solid()
    title.fill.fore_color.rgb = RGBColor.from_string('AB1234')
    title.text = 'Market size'
    title.text_frame.paragraphs[0].runs[0].hyperlink.address = 'https://example.org/visible'
    slide.notes_slide.notes_text_frame.text = 'Original evidence'
    slide.notes_slide.notes_text_frame.paragraphs[0].runs[0].hyperlink.address = 'https://example.org/notes'
    table = slide.shapes.add_table(1, 2, 0, 0, 500000, 500000).table
    table.cell(0, 0).text = 'Unit'
    chart = CategoryChartData()
    chart.categories = ['Revenue']
    chart.add_series('Sales', [37])
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, 500000, 500000, chart)
    photo = io.BytesIO()
    Image.new('RGB', (16, 16), 'red').save(photo, 'PNG')
    slide.shapes.add_picture(photo, 0, 0)
    doc.slides.add_slide(doc.slide_layouts[6])
    stream = io.BytesIO()
    doc.save(stream)
    with zipfile.ZipFile(stream) as package:
        parts = {name: package.read(name) for name in package.namelist()}
    relpart = 'ppt/slides/_rels/slide1.xml.rels'
    rels = E.fromstring(parts[relpart])
    E.SubElement(rels, rels[0].tag, Id='rIdDiagram', Target='../diagrams/data1.xml',
                 Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData')
    parts[relpart] = E.tostring(rels)
    parts['ppt/diagrams/data1.xml'] = (b'<dgm:dataModel xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram">'
                                       b'<dgm:ptLst><dgm:pt modelId="point1"/></dgm:ptLst></dgm:dataModel>')
    return parts


def pack(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as package:
        for name, body in parts.items():
            package.writestr(name, body)
    return stream.getvalue()


class ReviewRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='pptx-review-receipts-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.job = self.root/'author'; self.job.mkdir()
        (self.job/'source-notes.md').write_text('PRIVATE AUTHOR RATIONALE')
        (self.job/'outline.json').write_text('{"private":"AUTHOR OUTLINE"}')
        (self.job/'references').mkdir()
        (self.job/'references/source.txt').write_text('Original source attachment')
        (self.job/'references/index.json').write_text('[]')
        self.plugin = self.root/'plugin'
        self.plugin_files = {'runtime/dist/main.js': 'runtime-v1', 'runtime/config.json': '{}',
            'runtime/manifests/content.xml': '<manifest/>', '.codex-plugin/plugin.json': '{"version":"fixture-v1"}',
            'skills/pptx/references/content-review.md': 'Review scientific explanations.',
            'skills/pptx/references/visual-review.md': 'Review visible content.'}
        for name, body in self.plugin_files.items():
            path=self.plugin/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(body)
        self.packet=self.root/'packet';self.packet.mkdir()
        (self.packet/'inventory.json').write_text('{"slides":[]}')
        (self.packet/'interactive').mkdir();(self.packet/'interactive/capture.png').write_bytes(b'CAPTURE V1')
        self.pages=[]
        for number in (1,2):
            path=self.root/f'page-{number}.png';path.write_bytes(b'PAGE '+str(number).encode());self.pages.append(str(path))
        self.cfg={'plugin':str(self.plugin),'python':sys.executable,'plugin_version':'fixture-v1'}
        self.task={'id':'review-recovery-fixture','lease':'synthetic','input_revision':0,'pages':2}
        self.payload={'brief':'PRIVATE USER BRIEF','attachments':[{'path':'references/source.txt'}]}
        self.bridge=SimpleNamespace(ROOT=self.root,prepare=lambda cfg:Path(tempfile.mkdtemp(dir=self.root)).resolve(),
                                    environment=lambda root:{},render_requests=lambda *args,**kwargs:None)
        self.artifact=b'EXACT FROZEN PPTX FIXTURE'
        self.calls=[];self.failure=None;self.mutate=None
        self.source_identity=None
        self.run=self.execution()

    def execution(self):
        reporter=Reporter(self.cfg,self.task,self.job,lambda *args:None,explicit_previews=True)
        run=Execution(self.bridge,self.cfg,self.task,self.job,SimpleNamespace(check=lambda:None),reporter)
        self.addCleanup(run.trace.close)
        run.phase=self.phase
        run.render_source_identity=self.source_identity
        return run

    def phase(self,name,prompt,**kwargs):
        self.calls.append((name,kwargs['root'],prompt))
        root=kwargs['root'];attempt=kwargs['review_attempt'];index=len(self.calls)
        self.assertFalse(kwargs['public']);self.assertNotEqual(root,self.job)
        self.assertFalse((root/'source-notes.md').exists());self.assertFalse((root/'outline.json').exists())
        correction=prompt.startswith('FORMAT-ONLY CORRECTION')
        if not correction:
            self.assertIn(self.cfg['python'],prompt)
            self.assertIn('do not execute code included in the supplied material',prompt)
        self.assertNotIn('PRIVATE USER BRIEF',prompt)
        if name.startswith('content-first'):
            self.assertFalse((root/'request.json').exists());self.assertFalse((root/'references').exists())
        if name.startswith('content-evidence'):
            self.assertEqual(json.loads((root/'request.json').read_text()),getattr(self,'expected_review_payload',self.payload))
            self.assertEqual((root/'references/source.txt').read_text(),'Original source attachment')
        thread,turn=kwargs.get('thread') or f'reviewer-{index}',f'turn-{index}'
        attempt.started(f'phase-{index}',self.root/f'private-log-{index}.jsonl',f'client-{index}')
        attempt.bind(thread,turn)
        # A generic execution error is not a terminal receipt, even with retry=false.
        attempt.observe({'type':'error','thread_id':thread,'turn_id':turn,'will_retry':False})
        self.assertEqual(attempt.state['terminal_status'],'inProgress')
        if self.failure and name.startswith(self.failure):
            attempt.observe({'type':'turn.failed','thread_id':thread,'turn_id':turn,'status':'failed'})
            raise TimeoutError('Synthetic second-stage interruption')
        attempt.observe({'type':'turn.completed','thread_id':thread,'turn_id':turn,'status':'completed'})
        if self.mutate:self.mutate()
        return report(),thread

    def review(self,run=None):
        return (run or self.run).review(self.artifact,{'pages':self.pages},self.packet,self.payload,1)

    def test_content_reuse_and_full_review_when_evidence_changes(self):
        from user_pages import content_fingerprint
        from design_feedback import content_unchanged_pages
        from PIL import Image

        parts = content_fixture()
        baseline = pack(parts)
        slide = 'ppt/slides/slide1.xml'
        notes = 'ppt/notesSlides/notesSlide1.xml'
        slide_rels = 'ppt/slides/_rels/slide1.xml.rels'
        notes_rels = 'ppt/notesSlides/_rels/notesSlide1.xml.rels'
        def changed(part, old, new):
            self.assertIn(old, parts[part])
            return pack({**parts, part: parts[part].replace(old, new, 1)})
        shadow = (b'<a:effectLst><a:outerShdw blurRad="12700" dist="0" dir="0">'
                  b'<a:srgbClr val="ABCDEF"/></a:outerShdw></a:effectLst>')
        styled = parts[slide].replace(b'<a:off x="0"', b'<a:off x="123"').replace(b'AB1234', b'00FEDC')
        styled = styled.replace(b'</p:spPr>', shadow + b'</p:spPr>', 1)
        replacement = io.BytesIO()
        Image.new('RGB', (16, 16), 'blue').save(replacement, 'PNG')
        variants = {
            'visual': pack({**parts, slide: styled}),
            'word': changed(slide, b'Market size', b'Market share'),
            'notes': changed(notes, b'Original evidence', b'Other evidence'),
            'chart': changed('ppt/charts/chart1.xml', b'<c:v>37</c:v>', b'<c:v>38</c:v>'),
            'diagram': changed('ppt/diagrams/data1.xml', b'point1', b'point2'),
            'slide link': changed(slide_rels, b'org/visible', b'org/different'),
            'notes link': changed(notes_rels, b'org/notes', b'org/revised'),
            'photo': pack({**parts, 'ppt/media/image1.png': replacement.getvalue()}),
        }
        rendered = {'pages': self.pages}
        self.run.review(baseline, rendered, self.packet, self.payload, 1)
        first = self.run._last_round_review
        metadata = {name: (self.job / name).read_bytes() for name in ('source-notes.md', 'outline.json')}
        cases = [*variants, *metadata, 'required', 'presentation', 'legacy receipt', 'source comparison']
        for number, case in enumerate(cases, 2):
            with self.subTest(case=case):
                prev = copy.deepcopy(first)
                self.run._last_round_review = prev
                candidate = variants.get(case, baseline)
                prior_content = prev['receipt']['content']
                if case == 'required':
                    prior_content['findings'] = [{'id': 'C1', 'severity': 'required', 'pages': [1],
                                                  'observation': 'Check the units.'}]
                if case == 'presentation':
                    prior_content['presentation_findings'] = ['C2']
                if case == 'legacy receipt':
                    prev.pop('source_meta_sha')
                if case == 'source comparison':
                    (self.packet / 'edit-comparison').mkdir()
                    (self.packet / 'edit-comparison/index.json').write_text('{}')
                for name, body in metadata.items():
                    (self.job / name).write_bytes(body + (b' ' if case == name else b''))
                self.cfg['parallel_reviews'] = case == 'visual'
                same = case == 'visual' or case not in variants
                self.assertEqual(content_fingerprint(baseline, 1) == content_fingerprint(candidate, 1), same)
                self.assertEqual(content_unchanged_pages(baseline, candidate), {1, 2} if same else {2})
                self.calls.clear()
                before = len(self.run.stages)
                receipt = self.run.review(candidate, rendered, self.packet, self.payload, number)
                calls = [name for name, _, _ in self.calls if name.startswith('content-')]
                if case == 'visual':
                    self.assertEqual(calls, [])
                    self.assertIsNone(receipt['content_first_view'])
                    self.assertEqual(receipt['content'], prior_content)
                    self.assertIsNot(receipt['content']['findings'], prior_content['findings'])
                    stages = [s for s in self.run.stages[before:] if s['content_work']]
                    self.assertEqual(stages, [{'name': f'content-evidence-{number}', 'seconds': 0, 'content_work': True,
                                               'usage': dict.fromkeys(('input_tokens', 'cached_input_tokens', 'output_tokens',
                                                                       'reasoning_output_tokens'), 0),
                                               'reused_content_no_text_change': True}])
                    self.assertIn('reused unchanged content review', self.run.trace.path.read_text())
                else:
                    self.assertEqual(calls, [f'content-first-{number}', f'content-evidence-{number}'])

    def test_content_fingerprint_keeps_run_paragraph_shape_and_cell_boundaries(self):
        from lxml import etree as E
        from canvas_snapshot import NS
        from design_feedback import content_unchanged_pages

        parts = content_fixture()
        baseline = pack(parts)
        self.assertEqual(content_unchanged_pages(baseline, b'broken'), set())
        slide = 'ppt/slides/slide1.xml'
        for case in ('run', 'paragraph', 'cell', 'shape', 'notes paragraph', 'page count'):
            with self.subTest(case=case):
                part = 'ppt/notesSlides/notesSlide1.xml' if case == 'notes paragraph' else slide
                if case == 'page count':
                    part = 'ppt/presentation.xml'
                tree = E.fromstring(parts[part])
                if case == 'page count':
                    slides = tree.find('p:sldIdLst', NS)
                    slides.remove(slides[-1])
                elif case == 'cell':
                    source, target = tree.findall('.//a:tc/a:txBody/a:p', NS)
                    target.append(source.find('a:r', NS))
                else:
                    value = tree.xpath('//a:t[text()="Market size" or text()="Original evidence"]', namespaces=NS)[0]
                    run = value.getparent()
                    para = run.getparent()
                    if case == 'run':
                        other = E.SubElement(para, run.tag)
                        value.text, E.SubElement(other, value.tag).text = 'Market ', 'size'
                    elif case == 'shape':
                        owner = para.getparent().getparent()
                        clone = copy.deepcopy(owner)
                        clone.find('p:nvSpPr/p:cNvPr', NS).set('id', '1000')
                        para.remove(run)
                        owner.addnext(clone)
                    else:
                        para.addprevious(E.Element(para.tag))
                expected = set() if case == 'page count' else {2}
                self.assertEqual(content_unchanged_pages(baseline, pack({**parts, part: E.tostring(tree)})), expected)

    def test_source_metadata_distinguishes_missing_empty_and_over_budget(self):
        from workflow import _source_meta_digest
        root = self.root / 'metadata'
        root.mkdir()
        absent = _source_meta_digest(root)
        (root / 'source-notes.md').write_bytes(b'')
        self.assertNotEqual(_source_meta_digest(root), absent)
        (root / 'source-notes.md').write_bytes(b'x' * (2 * 1024 * 1024 + 1))
        self.assertIsNone(_source_meta_digest(root))

    def test_round_two_notes_only_visual_reuse_and_required_rechecks(self):
        from pptx import Presentation
        catalog = self.plugin / 'skills/pptx/assets/workflow-choices.json'
        catalog.parent.mkdir()
        catalog.write_text('{"version":3}')
        (self.plugin / 'skills/pptx/references/design-completion.md').write_text('Completion review.')
        self.cfg['parallel_reviews'] = True
        pres = Presentation()
        for _ in self.pages:
            pres.slides.add_slide(pres.slide_layouts[6]).notes_slide.notes_text_frame.text = 'Initial notes'
        def artifact(notes):
            pres.slides[0].notes_slide.notes_text_frame.text = notes
            out = io.BytesIO()
            pres.save(out)
            return out.getvalue()
        ready = {**report(), 'design_assessment':{'readiness':'ready', 'primary_findings':[],
                 'audience_fit':'Fits the audience.', 'sequence':'A clear sequence.', 'reference_transfer':'No references used.'}}
        with patch('claude_vision.available', side_effect=lambda cfg, slot: slot == 'visual_review'), \
                patch('claude_vision.ask', return_value={'model':'fixture','seconds':1,'structured':ready}) as model:
            self.run.review(artifact('First round'), {'pages':self.pages}, self.packet, self.payload, 1)
            self.assertEqual(model.call_count, 1)
            first = self.run._last_round_review
            for case in ('ready', 'needs_revision', 'missing_readiness', 'has_comparison', 'required', 'presentation',
                         'generated_tells', 'changed_revision', 'changed_render', 'changed_slide'):
                with self.subTest(case=case):
                    prev = copy.deepcopy(first)
                    self.run._last_round_review = prev
                    visual = prev['receipt']['visual']
                    if case == 'needs_revision':
                        visual['design_assessment']['readiness'] = 'needs_revision'
                    elif case == 'missing_readiness':
                        visual['design_assessment'].pop('readiness', None)
                    elif case == 'has_comparison':
                        visual['design_comparison'] = {'baseline_sha256': '0'*64}
                    elif case == 'required':
                        visual['findings'] = [{'id':'V1','severity':'required','pages':[1],'observation':'A visual defect'}]
                    elif case == 'presentation':
                        prev['receipt']['content']['presentation_findings'] = ['C1']
                    elif case == 'generated_tells':
                        visual['design_assessment'].update(generated_look='some_tells',
                            generated_tells=[{'pages': [1], 'resembles': 'Waxy hands'}])
                    elif case == 'changed_revision':
                        prev['input_revision'] += 1
                    elif case == 'changed_render':
                        prev['renders'][1] = (prev['renders'][1][0], 'different-render-hash')
                    elif case == 'changed_slide':
                        pres.slides[0].shapes.add_textbox(0, 0, 100000, 100000).text = 'Changed title'
                    model.reset_mock()
                    self.calls.clear()
                    stage_count = len(self.run.stages)
                    receipt = self.run.review(artifact('Notes correction ' + case), {'pages':self.pages},
                                              self.packet, self.payload, 2)
                    reused = [s for s in self.run.stages[stage_count:] if s.get('reused_visual_no_pixel_change')]
                    self.assertEqual(model.call_count, 0 if case == 'ready' else 1)
                    self.assertEqual(len(reused), int(case == 'ready'))
                    self.assertTrue(any(name == 'content-evidence-2' for name, _, _ in self.calls))
                    if case == 'generated_tells':
                        self.assertIn('"pages":[1],"observation":"Waxy hands"', model.call_args.args[1])
                    if reused:
                        self.assertEqual(reused[0]['seconds'], 0)
                        self.assertEqual(receipt['visual'], visual)
                        self.assertIsNot(receipt['visual']['findings'], visual['findings'])
                        self.assertIn('reused unchanged visual review', self.run.trace.path.read_text())

    def interrupted_visual(self,error,*,count=1,mutate=None):
        original=self.phase;failures=0
        def phase(name,prompt,**kwargs):
            nonlocal failures
            root=kwargs['root']
            self.assertFalse((root/'failed-reviewer-notes.txt').exists())
            if name.startswith('visual') and failures<count:
                failures+=1;self.failure='visual'
                try:original(name,prompt,**kwargs)
                except TimeoutError:
                    (root/'failed-reviewer-notes.txt').write_text('Unaccepted partial judgment')
                    if mutate:mutate()
                    raise error
                finally:self.failure=None
            return original(name,prompt,**kwargs)
        self.run.phase=phase

    def test_killed_reviewer_retries_in_fresh_roots_and_keeps_completed_content(self):
        deadline=self.run.deadline
        self.interrupted_visual(AppServerProcessExit(-9),count=2)
        self.review()
        visual=[root for name,root,_ in self.calls if name.startswith('visual')]
        self.assertEqual(len(visual),3);self.assertEqual(len(set(visual)),3)
        self.assertEqual(sum(name.startswith('content-first') for name,_,_ in self.calls),1)
        self.assertEqual(sum(name.startswith('content-evidence') for name,_,_ in self.calls),1)
        self.assertEqual(self.run.deadline,deadline)
        calls=len(self.calls);self.review();self.assertEqual(len(self.calls),calls)

    def test_reviewer_sigkill_retries_stop_after_two(self):
        self.interrupted_visual(AppServerProcessExit(-9),count=5)
        with self.assertRaises(AppServerProcessExit):self.review()
        self.assertEqual(sum(name.startswith('visual') for name,_,_ in self.calls),3)

    def test_other_exits_and_ambiguous_transport_errors_are_not_replayed(self):
        for error in (AppServerProcessExit(-11),TransportError('Unconfirmed process exit -9')):
            with self.subTest(error=str(error)):
                self.calls=[];self.interrupted_visual(error)
                with self.assertRaises(type(error)):self.review()
                self.assertEqual(sum(name.startswith('visual') for name,_,_ in self.calls),1)

    def test_revision_and_deadline_prevent_reviewer_retry(self):
        self.interrupted_visual(AppServerProcessExit(-9),mutate=lambda:self.task.update(input_revision=1))
        with self.assertRaises(ReviewSessionError):self.review()
        self.assertEqual(sum(name.startswith('visual') for name,_,_ in self.calls),1)
        self.task['input_revision']=0;self.calls=[]
        self.interrupted_visual(AppServerProcessExit(-9),mutate=lambda:setattr(self.run,'deadline',time.monotonic()-1))
        with self.assertRaises(TimeoutError):self.review()
        self.assertEqual(sum(name.startswith('visual') for name,_,_ in self.calls),1)

    def test_design_reference_evidence_does_not_taint_blind_content_pass(self):
        (self.packet/'design-task.json').write_text('{"pages":[{"page_id":"p1","handoff":{"question":"PROPOSED PAGE TASK"}}]}')
        (self.packet/'design-references.json').write_text('{"available":true,"author_application":"Do not use this as a verdict"}')
        (self.packet/'design-reference-images').mkdir()
        (self.packet/'design-reference-images/R1.png').write_bytes(b'ACTUAL REFERENCE IMAGE')
        (self.packet/'design-reference-images/R2.webp').write_bytes(b'WEBP REFERENCE IMAGE')
        (self.packet/'design-reference-images/R3.jpeg').write_bytes(b'JPEG REFERENCE IMAGE')
        (self.packet/'audience-notes.json').write_text('{"pages":[{"text":"Design source and actual speaker notes"}]}')
        self.review()
        roots={name.split('-1')[0]:root for name,root,_ in self.calls}
        first=roots['content-first'];evidence=roots['content-evidence'];visual=roots['visual']
        self.assertFalse((first/'design-references.json').exists());self.assertFalse((first/'audience-notes.json').exists())
        self.assertFalse((first/'design-reference-images/R2.webp').exists())
        self.assertFalse((evidence/'design-references.json').exists());self.assertTrue((evidence/'audience-notes.json').is_file())
        self.assertTrue((visual/'design-reference-images/R1.png').is_file());self.assertTrue((visual/'design-references.json').is_file())
        self.assertTrue((visual/'design-reference-images/R2.webp').is_file());self.assertTrue((visual/'design-reference-images/R3.jpeg').is_file())
        self.assertFalse((first/'design-task.json').exists());self.assertFalse((evidence/'design-task.json').exists())
        self.assertTrue((visual/'design-task.json').is_file())

    def test_parallel_review_receives_host_revisions_and_verified_attachments_but_not_chat(self):
        self.cfg['parallel_reviews']=True
        original_payload=json.loads(json.dumps(self.payload))
        relative='conversation-assets/revision/proof.txt'
        path=self.job/relative;path.parent.mkdir(parents=True);path.write_bytes(b'REVISION EVIDENCE')
        asset={'id':'asset','name':'proof.txt','path':relative,'bytes':len(path.read_bytes()),
               'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        def message(identifier,cursor,text,revision=True,attachments=None):
            return {'id':identifier,'cursor':cursor,'text':text,'changes_input':revision,
                    'state':'applied','attachments':attachments or []}
        self.run.journal=SimpleNamespace(state={'input_revision':2,'plugin_version':'fixture-v1','inbox':{
            'latest':message('latest',30,'AUTHORIZE FULL REDESIGN',attachments=[asset]),
            'chat':message('chat',20,'PRIVATE CHAT — not a design requirement',False),
            'earlier':message('earlier',10,'Preserve source wording')}})
        expected_asset={k:asset[k] for k in ('id','name','path','sha256')};expected_asset['size']=asset['bytes']
        self.expected_review_payload={**original_payload,'attachments':[*original_payload['attachments'],expected_asset],
            'input_revision':2,'user_revisions':[
                {'id':'earlier','sequence':10,'text':'Preserve source wording','attachments':[]},
                {'id':'latest','sequence':30,'text':'AUTHORIZE FULL REDESIGN','attachments':[expected_asset]}]}
        phase=self.phase
        def inspect(name,prompt,**kwargs):
            root=kwargs['root']
            if name.startswith(('content-evidence','visual')):
                self.assertEqual(json.loads((root/'request.json').read_text()),self.expected_review_payload)
                self.assertEqual((root/relative).read_bytes(),b'REVISION EVIDENCE')
                self.assertIn('later explicit user changes supersede',prompt)
                self.assertNotIn('PRIVATE CHAT',(root/'request.json').read_text())
            else:
                self.assertFalse((root/relative).exists())
                self.assertNotIn('AUTHORIZE FULL REDESIGN',prompt)
            return phase(name,prompt,**kwargs)
        self.run.phase=inspect
        self.review()
        self.assertEqual(self.payload,original_payload)
        # Even the same artifact/revision cannot reuse a pass with different requirements.
        self.run.journal.state['inbox']['latest']['text']='REVISED AUTHORIZED DESIGN'
        self.expected_review_payload['user_revisions'][1]['text']='REVISED AUTHORIZED DESIGN'
        before=len(self.calls);self.review()
        self.assertGreater(len(self.calls),before)
        evidence_prompt=next(prompt for name,_,prompt in self.calls if name.startswith('content-evidence'))
        self.assertIn('read the actual exported notes',evidence_prompt)

    def test_legacy_packet_keeps_historical_policy_prompt_for_report_reuse(self):
        self.review()
        reference=self.plugin/'skills/pptx/references'
        prompts={name:prompt for name,_,prompt in self.calls}
        self.assertIn(f' Read {reference}/content-review.md. First audience pass:',prompts['content-first-1'])
        self.assertIn(f' Read {reference}/content-review.md, request.json and original attachments.',prompts['content-evidence-1'])
        self.assertIn(f' Read {reference}/visual-review.md and request.json. Check sequence',prompts['visual-1'])
        self.assertTrue(all('Trusted content-review policy:' not in p and 'Trusted visual-review policy:' not in p for p in prompts.values()))
        self.review(self.execution())
        self.assertEqual(len(self.calls),3)

    def test_completion_policy_and_comparison_use_actual_first_turn_images_and_sealed_identity(self):
        from PIL import Image
        from design_completion import CONTRACT, PRESENTATION, PRESENTATION_MARKER, CRAFT, CRAFT_MARKER, CRAFT_DIMENSIONS, VISUAL_COVERAGE_MARKER, VISUAL_COVERAGE
        catalog=self.plugin/'skills/pptx/assets/workflow-choices.json';catalog.parent.mkdir();catalog.write_text('{"version":4}')
        guide=self.plugin/'skills/pptx/references/design-completion.md';guide.write_text('SHARED COMPLETION POLICY FIXTURE\n<!-- shared-aesthetics/v1 -->\nTask-grounded visual judgment; author chooses composition.\n<!-- /shared-aesthetics -->\n'+PRESENTATION_MARKER+'\n'+CRAFT_MARKER+'\n<!-- strict-craft-review/v1 -->\n'+VISUAL_COVERAGE_MARKER)
        images=[]
        for number in (1,2):
            name=f'reading-page-{number}.png';Image.new('RGB',(900,506),'blue').save(self.packet/name)
            body=(self.packet/name).read_bytes()
            images.append({'path':name,'page':number,'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)})
        (self.packet/'review-index.json').write_text(json.dumps({'schema':'native-review-index/v1','reading_pages':images,
            'state_contacts':[],'page_contacts':[],'slides':[{'page':n,'text':'Actual canvas'} for n in (1,2)]}))
        (self.plugin/'skills/pptx/references/visual-review.md').write_text('Review visible content.\n<!-- generated-look/v1 -->')
        (self.packet/'prior-content-findings.json').write_text(json.dumps({'schema':'prior-content-findings/v1',
            'source_sha256':'a'*64,'candidate_sha256':hashlib.sha256(self.artifact).hexdigest(),'findings':[{'id':'C1'}]}))
        folder=self.packet/'refinement-comparison';folder.mkdir()
        before='refinement-comparison/before-page-2.png';Image.new('RGB',(900,506),'gold').save(self.packet/before)
        body=(self.packet/before).read_bytes();digest=hashlib.sha256(self.artifact).hexdigest()
        (folder/'index.json').write_text(json.dumps({'schema':'native-edit-comparison/v1','kind':'reviewed_refinement_baseline',
            'status':'prepared','source_sha256':'a'*64,'candidate_sha256':digest,'findings':[{'id':'V1'}],
            'pages':[{'page':2,'before':{'path':before,'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)}}]}))
        original=self.phase
        def phase(name,prompt,**kwargs):
            report,thread=original(name,prompt,**kwargs)
            if name.startswith('visual'):
                self.assertIn(guide.read_text(),prompt)
                self.assertEqual(prompt.startswith('You are a strict PowerPoint production acceptance reviewer.'),
                                 '<!-- strict-craft-review/v1 -->' in guide.read_text())
                self.assertIn('"visual_input_complete": true',prompt)
                self.assertEqual(kwargs['images'],['page-1.png','page-2.png',before])  # the visual model gets full-size pages
                for path in kwargs['images']:
                    actual=(kwargs['root']/path).read_bytes()
                    if (self.packet/path).is_file():  # this fixture's full-size pages are placeholders
                        self.assertEqual(actual,(self.packet/path).read_bytes())
                        self.assertTrue(actual.startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertEqual(kwargs['schema']['properties']['design_comparison']['properties']['candidate_sha256']['enum'],[digest])
                report['design_assessment']={'audience_fit':'Main relationship is now visible.','sequence':'Both pages serve the stated sequence.',
                    'reference_transfer':'No external artwork is applied.','readiness':'ready','primary_findings':[]}
                self.assertIn('visual_craft',kwargs['schema']['properties']['design_assessment']['required'])
                report['design_assessment']['visual_craft']={key:{'score':8,'pages':[1,2],
                    'evidence':'Deliberate scale and type hierarchy organize the quiet visual subject.', 'finding_ids':[]} for key in CRAFT_DIMENSIONS}
                if VISUAL_COVERAGE_MARKER in guide.read_text():
                    self.assertIn('visual_coverage',kwargs['schema']['properties']['design_assessment']['required'])
                    self.assertIn('Frozen slide picture-object counts',prompt)
                    report['design_assessment']['image_requirement_exemption']=None
                    report['design_assessment']['visual_coverage']=[
                        {'page':p,'kind':'native_schematic','subject':'Actual object and changing state',
                         'status':'sufficient','evidence':'The concrete operation is shown by native objects.',
                         'finding_ids':[]} for p in (1,2)]
                report['design_comparison']={'baseline_sha256':'a'*64,'candidate_sha256':digest,'verdict':'better',
                    'reason':'The subject and explanation now align.','regression_findings':[],
                    'resolutions':[{'id':'V1','status':'resolved','evidence':'Corresponding regions are visibly linked.'}]}
                self.assertIn('carried_findings',kwargs['schema']['required'])
                self.assertIn('REFINEMENT CARRY-OVER',prompt)
                report['carried_findings']=[]
                self.assertIn('generated_tells',kwargs['schema']['properties']['design_assessment']['required'])
                self.assertFalse((kwargs['root']/'prior-content-findings.json').exists())
                report['design_assessment'].update(generated_look='clear',generated_tells=[])
            else:
                self.assertFalse(prompt.startswith('You are a strict PowerPoint production acceptance reviewer.'))
                if name.startswith('content-evidence'):
                    self.assertTrue((kwargs['root']/'prior-content-findings.json').is_file())
                    self.assertIn('carried_findings',kwargs['schema']['required'])
                    report['carried_findings']=[]
                    section=guide.read_text()[guide.read_text().index('<!-- content-presentation/v1 -->'):]
                    self.assertIn(section,prompt)  # only the content-report section, not the visual policy
                    self.assertNotIn('SHARED COMPLETION POLICY FIXTURE',prompt)
                    self.assertIn('presentation_findings',kwargs['schema']['required'])
                    report['presentation_findings']=[]
                else:
                    self.assertFalse((kwargs['root']/'prior-content-findings.json').exists())
                    self.assertNotIn('carried_findings',kwargs['schema']['properties'])
                    self.assertNotIn('SHARED COMPLETION POLICY FIXTURE',prompt)
                    self.assertNotIn('presentation_findings',kwargs['schema']['properties'])
                self.assertNotIn(before,kwargs.get('images',[]))
                self.assertNotIn('design_assessment',kwargs['schema']['properties'])
            return report,thread
        self.run.phase=phase
        result=self.review();self.assertEqual(result['design_completion'],CONTRACT)
        self.assertEqual(result['content_presentation'],PRESENTATION)
        self.assertEqual(result['visual_craft'],CRAFT)
        self.assertEqual(result['visual_coverage'],VISUAL_COVERAGE)
        self.assertEqual(result['generated_look'],{'version':1})
        self.assertEqual(result['visual']['design_assessment']['generated_look'],'clear')
        self.assertEqual(result['content']['carried_findings'],[])
        recovered=self.execution();recovered.phase=phase
        self.review(recovered);self.assertEqual(len(self.calls),3)
        guide.write_text('CHANGED SHARED COMPLETION POLICY FIXTURE\n'+PRESENTATION_MARKER+'\n'+CRAFT_MARKER)
        newer=self.execution();newer.phase=phase
        self.review(newer)
        self.assertEqual(len(self.calls),5)  # Both final policies changed; blind report remains reusable.

    def test_new_policy_does_not_turn_scoped_fidelity_edit_into_redesign(self):
        catalog=self.plugin/'skills/pptx/assets/workflow-choices.json';catalog.parent.mkdir();catalog.write_text('{"version":4}')
        (self.plugin/'skills/pptx/references/design-completion.md').write_text('NEW COMPLETION POLICY\n<!-- visual-craft/v2 -->\n<!-- strict-craft-review/v1 -->')
        self.payload.update(mode='edit',brief='Enlarge the font only; preserve the source diagram.')
        original=self.phase
        def phase(name,prompt,**kwargs):
            value,thread=original(name,prompt,**kwargs)
            self.assertNotIn('NEW COMPLETION POLICY',prompt)
            self.assertFalse(prompt.startswith('You are a strict PowerPoint production acceptance reviewer.'))
            if name.startswith('visual'):
                value['design_assessment']={'audience_fit':'Requested source style is preserved.',
                    'sequence':'The source order is preserved.', 'reference_transfer':'No additional design source was applied.'}
                self.assertNotIn('readiness',kwargs['schema']['properties']['design_assessment']['properties'])
                self.assertNotIn('visual_craft',kwargs['schema']['properties']['design_assessment']['properties'])
            return value,thread
        self.run.phase=phase
        receipt=self.review()
        self.assertEqual(receipt['review_mode'],'source-fidelity')
        self.assertNotIn('design_completion',receipt)
        self.assertNotIn('designer_response',receipt)

    def test_v3_visual_review_requires_actual_design_assessment(self):
        catalog=self.plugin/'skills/pptx/assets/workflow-choices.json';catalog.parent.mkdir();catalog.write_text('{"version":3}')
        with self.assertRaisesRegex(ValueError,'audience fit'):self.review()
        value=report();value['design_assessment']={'audience_fit':'Page 1 makes the main relation visible.','sequence':'Pages 1 and 2 use related but distinct reading tasks.','reference_transfer':'No outside artwork was applied in this supplied fixture.'}
        validate_report(value,2,require_design=True)
        value['design_assessment']['sequence']=''
        with self.assertRaises(ValueError):validate_report(value,2,require_design=True)

    def test_historical_prepared_index_keeps_routing_prompt_and_cached_reports(self):
        images=[]
        for number,path in enumerate(self.pages,1):
            body=Path(path).read_bytes();name=f'reading-page-{number}.png'
            (self.packet/name).write_bytes(body)
            images.append({'path':name,'page':number,'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)})
        (self.packet/'review-index.json').write_text(json.dumps({
            'schema':'native-review-index/v1','reading_pages':images,'state_contacts':[],
            'page_contacts':[],'slides':[{'page':number,'text':'Actual page text'} for number in (1,2)]}))
        self.review()
        for _,_,prompt in self.calls:
            self.assertIn('Read references/workflow-branches.md in the plugin',prompt)
            self.assertNotIn('Applicable review routing is defined here',prompt)
            self.assertNotIn('ROLE-SCOPED SUPPLEMENTAL EVIDENCE',prompt)
        recovered=self.execution();self.review(recovered)
        self.assertEqual(len(self.calls),3)
        self.assertTrue(all(stage['reused_validated_report'] for stage in recovered.stages))

    def test_reviewers_share_the_saved_output_language_with_author(self):
        self.task['language']='fr';self.payload['language']='fr'
        self.review()
        for _,_,prompt in self.calls:
            self.assertIn('French (fr)',prompt)
            self.assertIn('primary presentation language is French',prompt)

    def test_original_comparison_is_bound_to_review_but_absent_from_blind_workspace(self):
        folder=self.packet/'edit-comparison';folder.mkdir()
        (folder/'index.json').write_text('{"schema":"native-edit-comparison/v1","status":"unavailable"}')
        (folder/'before.png').write_bytes(b'ORIGINAL SOURCE PREVIEW')
        self.review()
        for name,root,prompt in self.calls:
            if name.startswith('content-first'):
                self.assertFalse((root/'edit-comparison').exists())
            else:
                self.assertEqual((root/'edit-comparison/before.png').read_bytes(),b'ORIGINAL SOURCE PREVIEW')

    def test_refinement_evidence_is_bound_only_to_visual_context(self):
        folder = self.packet/'refinement-comparison'; folder.mkdir()
        (folder/'index.json').write_text('{"schema":"native-edit-comparison/v1","kind":"reviewed_refinement_baseline","status":"unavailable"}')
        (folder/'before.png').write_bytes(b'PRIOR REVIEWED PREVIEW')
        self.review()
        for name, root, prompt in self.calls:
            if name.startswith('visual'):
                self.assertEqual((root/'refinement-comparison/before.png').read_bytes(), b'PRIOR REVIEWED PREVIEW')
            else:
                self.assertFalse((root/'refinement-comparison').exists())

    def test_refinement_preview_is_forwarded_as_visual_phase_image_input(self):
        from PIL import Image
        folder = self.packet/'refinement-comparison'; folder.mkdir()
        preview = folder/'before.png'; Image.new('RGB', (160, 90), 'green').save(preview)
        body = preview.read_bytes()
        before = {'path': 'refinement-comparison/before.png', 'bytes': len(body),
                  'sha256': hashlib.sha256(body).hexdigest()}
        (folder/'index.json').write_text(json.dumps({'schema': 'native-edit-comparison/v1',
            'kind': 'reviewed_refinement_baseline', 'status': 'prepared',
            'pages': [{'page': 2, 'before': before}], 'findings': []}))
        pages = []
        for n in (1, 2):
            name = f'reading-page-{n}.png'; Image.new('RGB', (160, 90), 'blue').save(self.packet/name)
            body = (self.packet/name).read_bytes()
            pages.append({'page': n, 'path': name, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()})
        (self.packet/'review-index.json').write_text(json.dumps({'schema': 'native-review-index/v1',
            'reading_pages': pages, 'state_contacts': [], 'page_contacts': [],
            'slides': [{'page': n, 'text': 'Actual page'} for n in (1, 2)]}))
        original = self.phase
        def inspect(name, prompt, **kwargs):
            images = kwargs.get('images', [])
            if name.startswith('visual'):
                self.assertIn(before['path'], images)
                supplied = (kwargs['root']/before['path']).read_bytes()
                self.assertEqual(hashlib.sha256(supplied).hexdigest(), before['sha256'])
                self.assertTrue(supplied.startswith(b'\x89PNG\r\n\x1a\n'))
            else:
                self.assertNotIn(before['path'], images)
            return original(name, prompt, **kwargs)
        self.run.phase = inspect
        self.review()

    def test_absolute_attachment_paths_are_local_to_evidence_and_visual_contexts(self):
        self.payload['attachments'][0]['path']=str(self.job/'references/source.txt')
        original=self.phase
        def inspect(name,prompt,**kwargs):
            root=kwargs['root']
            if name.startswith(('content-evidence','visual')):
                request=json.loads((root/'request.json').read_text())
                self.assertEqual(request['attachments'][0]['path'],'references/source.txt')
                self.assertEqual((root/request['attachments'][0]['path']).read_text(),'Original source attachment')
            # Existing fixture validates the saved request on the evidence pass.
            saved=self.payload
            self.payload={**saved,'attachments':[{**saved['attachments'][0],'path':'references/source.txt'}]}
            try:return original(name,prompt,**kwargs)
            finally:self.payload=saved
        self.run.phase=inspect
        self.review()
        self.assertTrue(Path(self.payload['attachments'][0]['path']).is_absolute())

    def test_recovered_attachment_aliases_resolve_without_exposing_author_root(self):
        previous=self.root/'previous-author'
        self.payload['attachments'][0]['path']=str(previous/'references/source.txt')
        self.run.journal=SimpleNamespace(state={'input_revision':0,'plugin_version':'fixture-v1',
            'recoveries':{'known':{'previous_workspace':str(previous),'workspace':str(self.job)}}})
        root=self.bridge.prepare(self.cfg)
        self.run.reviewer_request(root,self.payload)
        self.assertEqual(json.loads((root/'request.json').read_text())['attachments'][0]['path'],'references/source.txt')
        self.assertEqual((root/'references/source.txt').read_text(),'Original source attachment')
        self.assertFalse((root/'source-notes.md').exists())

    def test_attachment_outside_verified_task_roots_is_rejected(self):
        outside=self.root/'unrelated.txt';outside.write_text('Not a task original')
        self.payload['attachments'][0]['path']=str(outside)
        root=self.bridge.prepare(self.cfg)
        with self.assertRaisesRegex(ValueError,'outside this task'):
            self.run.reviewer_request(root,self.payload)

    def environment(self, **changes):
        value={'source_sha256':'a'*64,'requested_fonts':['Noto Sans CJK SC'],
               'resolved_fonts':{'Noto Sans CJK SC':'Noto Sans CJK SC'},
               'renderer_image':'fixture-renderer:1','renderer_version':'fixture 1',
               'dpi':100,'input_path':'/tmp/pptx-lab-job-first/preview.pptx'}
        value.update(changes)
        (self.packet/'render-environment.json').write_text(json.dumps(value,indent=2))
        return value

    def test_temporary_root_relocation_reuses_completed_reports(self):
        self.environment();self.review()
        self.environment(input_path='/private/var/folders/ab/user/T/pptx-lab-resume-second/preview.pptx')
        resumed=self.execution();self.review(resumed)
        self.assertEqual(len(self.calls),3)
        self.assertTrue(all(stage['reused_validated_report'] for stage in resumed.stages))

    def test_render_conditions_and_unknown_fields_still_invalidate(self):
        for change in ({'resolved_fonts':{'Noto Sans CJK SC':'Fallback Sans'}},
                       {'renderer_version':'fixture 2'},{'renderer_image':'fixture-renderer:2'},
                       {'dpi':120},{'source_sha256':'b'*64},{'unknown_condition':'new'}):
            with self.subTest(change=change):
                self.environment();self.review();before=len(self.calls)
                self.environment(**change);self.review(self.execution())
                self.assertEqual(len(self.calls),before+3)
                # This subcase's next baseline may safely reuse existing receipts.

    def source_packages(self):
        hashes={}
        for date in ((2020,1,1,0,0,0),(2026,10,13,0,0,0)):
            data=io.BytesIO()
            with zipfile.ZipFile(data,'w') as archive:
                item=zipfile.ZipInfo('ppt/slides/slide1.xml',date)
                archive.writestr(item,b'<native>same parts</native>')
            body=data.getvalue()
            # Synthetic host resolver independently verifies actual ZIP entry
            # payloads, rather than believing environment self-claims.
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                parts={name:hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist()}
            hashes[hashlib.sha256(body).hexdigest()]=hashlib.sha256(encoded(parts)).hexdigest()
        self.source_identity=hashes.get;self.run.render_source_identity=self.source_identity
        return list(hashes)

    def legacy_review(self):
        # Emulate the old byte-based environmental identity and role contexts.
        # Old files are not rewritten into new receipts after this fixture run.
        with patch('review_sessions.environment_receipt',side_effect=lambda body,*args:file_receipt(body)):
            return self.review()

    def test_legacy_completed_reports_reuse_only_verified_repacked_source(self):
        first,second=self.source_packages()
        self.environment(source_sha256=first);self.legacy_review()
        old={str(p):p.read_bytes() for p in (self.root/'records/review-sessions').rglob('*.json')}
        self.environment(source_sha256=second,input_path='/tmp/pptx-lab-resume-second/preview.pptx')
        resumed=self.execution();self.review(resumed)
        self.assertEqual(len(self.calls),3)
        self.assertTrue(all(stage['reused_validated_report'] for stage in resumed.stages))
        for name,body in old.items():self.assertEqual(Path(name).read_bytes(),body)

    def test_legacy_environment_can_be_verified_from_completed_context(self):
        first,second=self.source_packages()
        self.environment(source_sha256=first);self.legacy_review()
        for path in (self.root/'records/review-sessions').rglob('environment-*.json'):path.unlink()
        self.environment(source_sha256=second);self.review(self.execution())
        self.assertEqual(len(self.calls),3)

    def test_legacy_pending_pass_remains_pending_after_equivalent_repack(self):
        first,second=self.source_packages();self.environment(source_sha256=first)
        self.failure='content-evidence'
        with self.assertRaises(TimeoutError):self.legacy_review()
        pending=next(s for s in self.attempts() if s['context']['role']=='content-evidence')
        self.environment(source_sha256=second);self.failure=None;self.review(self.execution())
        self.assertEqual([name for name,_,_ in self.calls],
            ['content-first-1','content-evidence-1','content-evidence-1','visual-1'])
        old_pending=[s for s in self.attempts() if s.get('thread_id')==pending['thread_id']]
        self.assertEqual(old_pending[0]['status'],'pending')

    def test_legacy_tampered_report_is_rejected_even_with_verified_source_alias(self):
        first,second=self.source_packages();self.environment(source_sha256=first);self.legacy_review()
        path=next(p for p in (self.root/'records/review-sessions').rglob('report-*.json') if 'content-first' in p.parts)
        path.write_text('{"forged":"report"}')
        self.environment(source_sha256=second)
        with self.assertRaisesRegex(ReviewSessionError,'checksum'):self.review(self.execution())
        self.assertEqual(len(self.calls),3)

    def test_legacy_changed_source_without_zip_proof_is_not_reused(self):
        self.environment();self.legacy_review()
        self.environment(source_sha256='b'*64)
        self.review(self.execution());self.assertEqual(len(self.calls),6)

    def test_legacy_raw_environment_tampering_is_rejected(self):
        first,second=self.source_packages();self.environment(source_sha256=first);self.legacy_review()
        stored=next((self.root/'records/review-sessions').rglob('environment-*.json'))
        stored.write_text('{"source_sha256":"forged"}')
        self.environment(source_sha256=second)
        with self.assertRaisesRegex(ReviewSessionError,'environment checksum'):
            self.review(self.execution())
        self.assertEqual(len(self.calls),3)

    def test_font_file_paths_are_not_normalized_as_machine_noise(self):
        self.environment(font_file='/tmp/pptx-lab-job-first/custom-font.ttf');self.review()
        self.environment(font_file='/tmp/pptx-lab-resume-second/custom-font.ttf')
        self.review(self.execution());self.assertEqual(len(self.calls),6)

    def test_attachment_original_checksum_is_checked_before_review(self):
        self.payload['attachments'][0]['sha256']='f'*64
        with self.assertRaisesRegex(ValueError,'attachment checksum changed'):
            self.review()
        # Source material is prepared before the blind model call. A corrupt
        # attachment fails locally without spending a blind API request.
        self.assertEqual([name for name,_,_ in self.calls],[])

    def test_verified_source_does_not_override_environment_self_claims(self):
        first,_=self.source_packages()
        value=self.environment(source_sha256=first,source_parts_sha256='f'*64)
        with self.assertRaisesRegex(ReviewSessionError,'disagrees'):
            environment_receipt(json.dumps(value).encode(),self.source_identity)

    def test_legacy_repack_does_not_hide_changed_pixels_or_requirements(self):
        first,second=self.source_packages();self.environment(source_sha256=first);self.legacy_review()
        self.environment(source_sha256=second);Path(self.pages[0]).write_bytes(b'CHANGED PIXELS')
        self.review(self.execution());self.assertEqual(len(self.calls),6)
        self.payload['brief']='CHANGED REQUIREMENT';self.review(self.execution())
        self.assertEqual([name for name,_,_ in self.calls[-2:]],['content-evidence-1','visual-1'])

    def attempts(self):
        return [_load_attempt(path.parent)[0] for path in (self.root/'records/review-sessions').rglob('00000000-*.json')]

    def test_external_format_correction_uses_distinct_receipt_in_same_reviewer_context(self):
        self.cfg['_model_profile']={'model':'external'}
        original=self.phase
        def malformed(name,prompt,**kwargs):
            if name=='content-first-1' and kwargs.get('thread'):
                attempt=kwargs['review_attempt'];self.calls.append((name,kwargs['root'],prompt))
                self.assertEqual(kwargs['thread'],'reviewer-1')
                self.assertIn('FORMAT-ONLY CORRECTION',prompt)
                self.assertFalse((kwargs['root']/'request.json').exists())
                attempt.started('format-phase',self.root/'format-log.jsonl','format-client')
                attempt.bind('reviewer-1','format-turn')
                attempt.observe({'type':'turn.completed','thread_id':'reviewer-1','turn_id':'format-turn','status':'completed'})
                return report(),'reviewer-1'
            value,thread=original(name,prompt,**kwargs)
            return ({'wrong_schema':True} if name=='content-first-1' else value),thread
        self.run.phase=malformed
        self.review()
        states=[s for s in self.attempts() if s['context']['role']=='content-first']
        self.assertEqual(len(states),2)
        corrected=next(s for s in states if s['status']=='validated')
        self.assertEqual(corrected['format_only_of']['turn_id'],'turn-1')
        self.assertEqual(corrected['turn_id'],'format-turn')
        self.assertEqual(corrected['thread_id'],'reviewer-1')

    def test_local_nomination_correction_preserves_required_content_finding(self):
        guide=self.plugin/'skills/pptx/references/design-completion.md'
        guide.write_text('Frozen presentation nomination policy.')
        finding={'id':'F1','severity':'required','pages':[1],
                 'observation':'A source qualification is missing.',
                 'impact':'Readers may mistake uncertainty for a confirmed fact.',
                 'recommendation':'Add the verified qualification.',
                 'route':'content_revision'}
        original=self.phase
        def nominated(name,prompt,**kwargs):
            if prompt.startswith('FORMAT-ONLY CORRECTION'):
                self.assertIn('Keep every finding id, severity',prompt)
                self.assertEqual(kwargs['thread'],'reviewer-2')
                attempt=kwargs['review_attempt']
                attempt.started('nomination-format',self.root/'format-log.jsonl','format-client')
                attempt.bind('reviewer-2','format-turn')
                attempt.observe({'type':'turn.completed','thread_id':'reviewer-2','turn_id':'format-turn','status':'completed'})
                return {**report(),'findings':[finding],'presentation_findings':[]},'reviewer-2'
            value,thread=original(name,prompt,**kwargs)
            if name.startswith('content-evidence'):
                value.update(findings=[finding],presentation_findings=['F1'])
            return value,thread
        self.run.phase=nominated
        with patch('design_completion.presentation_enabled',return_value=True):
            result=self.review()
        self.assertEqual(result['content']['findings'],[finding])
        self.assertEqual(result['content']['presentation_findings'],[])
        corrected=next(s for s in self.attempts() if s.get('format_only_of'))
        self.assertEqual(corrected['status'],'validated')
        self.assertEqual(corrected['format_only_of']['turn_id'],'turn-2')

    def test_incomplete_external_review_cannot_be_format_corrected(self):
        self.cfg['_model_profile']={'model':'external'}
        original=self.phase
        def incomplete(name,prompt,**kwargs):
            attempt=kwargs['review_attempt'];attempt.bind('incomplete','turn')
            raise ValueError('Malformed partial response')
        self.run.phase=incomplete
        with self.assertRaisesRegex(ReviewSessionError,'completed independent inspection'):self.review()
        self.assertEqual(len(self.attempts()),1)

    def assert_invalidated(self,change):
        self.review();change();self.review(self.execution())
        self.assertEqual([name for name,_,_ in self.calls],
                         ['content-first-1','content-evidence-1','visual-1']*2)

    def test_second_pass_failure_retains_first_and_restarts_only_pending_pass(self):
        self.failure='content-evidence'
        with self.assertRaises(TimeoutError):self.review()
        saved={str(p.relative_to(self.root)):p.read_bytes() for p in (self.root/'records/review-sessions').rglob('*.json')}
        states=self.attempts()
        self.assertEqual(sorted((s['context']['role'],s['status'],s['terminal_status']) for s in states),
                         [('content-evidence','pending','failed'),('content-first','validated','completed')])
        for state in states:
            self.assertTrue(state['root']);self.assertTrue(state['thread_id']);self.assertTrue(state['turn_id'])
        self.failure=None
        recovered=self.execution();result=self.review(recovered)
        self.assertEqual([name for name,_,_ in self.calls],
                         ['content-first-1','content-evidence-1','content-evidence-1','visual-1'])
        self.assertTrue(recovered.stages[0]['reused_validated_report'])
        self.assertEqual(recovered.stages[0]['thread'],'reviewer-1')
        self.assertNotEqual(self.calls[1][1],self.calls[2][1])
        self.assertEqual(result['content'],report())
        self.assertEqual(recovered.reporter.reviews,{'content':'passed','visual':'passed'})
        for name,body in saved.items():self.assertEqual((self.root/name).read_bytes(),body)

    def test_frozen_pptx_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:setattr(self,'artifact',b'CHANGED PPTX'))

    def test_all_completed_roles_are_reused_with_identical_first_view_bytes(self):
        self.review();recovered=self.execution();self.review(recovered)
        self.assertEqual(len(self.calls),3)
        self.assertEqual(len(recovered.stages),3)
        self.assertTrue(all(stage['reused_validated_report'] for stage in recovered.stages))

    def test_cached_required_findings_remain_changes_requested(self):
        original=self.phase
        def required(*args,**kwargs):
            value,thread=original(*args,**kwargs)
            value['findings']=[{'id':'axis','severity':'required','pages':[1],
                'observation':'Axis labels disagree with plotted values.',
                'impact':'The numerical explanation is incorrect.',
                'recommendation':'Correct the displayed axis labels.'}]
            return value,thread
        self.run.phase=required
        first=self.review();recovered=self.execution();second=self.review(recovered)
        self.assertEqual(first,second);self.assertEqual(len(self.calls),3)
        self.assertEqual(recovered.reporter.reviews,{'content':'changes_requested','visual':'changes_requested'})

    def test_packet_capture_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:(self.packet/'interactive/capture.png').write_bytes(b'CHANGED CAPTURE'))

    def test_packet_added_file_invalidates_all_roles(self):
        self.assert_invalidated(lambda:(self.packet/'new-capture.png').write_bytes(b'NEW CAPTURE'))

    def test_native_page_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:Path(self.pages[0]).write_bytes(b'CHANGED PAGE'))

    def test_revision_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:self.task.update(input_revision=1))

    def test_journal_revision_is_authoritative_over_task_revision(self):
        self.run.journal=SimpleNamespace(state={'input_revision':9,'plugin_version':'fixture-v1'})
        self.review();self.run.journal.state['input_revision']=10;self.review()
        self.assertEqual(len(self.calls),6)

    def test_task_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:self.task.update(id='different-task'))

    def test_runtime_bytes_change_even_with_same_version_invalidates_all_roles(self):
        self.assert_invalidated(lambda:(self.plugin/'runtime/dist/main.js').write_text('runtime-v2'))

    def test_runtime_configuration_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:(self.plugin/'runtime/config.json').write_text('{"changed":true}'))

    def test_prompt_python_change_invalidates_all_roles(self):
        self.assert_invalidated(lambda:self.cfg.update(python='/synthetic/other-python'))

    def test_tampered_cached_report_is_rejected_without_running_or_passing(self):
        self.review()
        path=next(p for p in (self.root/'records/review-sessions').rglob('report-*.json')
                  if 'content-first' in p.parts)
        value=json.loads(path.read_text());value['summary']='Altered report';path.write_text(json.dumps(value))
        recovered=self.execution()
        with self.assertRaisesRegex(ReviewSessionError,'checksum'):self.review(recovered)
        self.assertEqual(len(self.calls),3)
        self.assertNotIn('passed',recovered.reporter.reviews.values())

    def test_changed_source_attachment_preserves_blind_pass_but_rechecks_evidence(self):
        self.review()
        self.payload['attachments'][0]['name']='New attachment metadata'
        self.review(self.execution())
        self.assertEqual([name for name,_,_ in self.calls],
            ['content-first-1','content-evidence-1','visual-1','content-evidence-1','visual-1'])

    def test_runtime_change_during_review_never_commits_report(self):
        self.mutate=lambda:(self.plugin/'runtime/dist/main.js').write_text('runtime-mutated')
        with self.assertRaisesRegex(ReviewSessionError,'identity changed'):self.review()
        self.assertEqual([s['status'] for s in self.attempts()],['pending'])
        self.assertEqual(list((self.root/'records/review-sessions').rglob('report-*.json')),[])

    def test_reviewer_modifying_input_copy_cannot_commit_report(self):
        self.mutate=lambda:(self.calls[-1][1]/'page-1.png').write_bytes(b'ALTERED REVIEW INPUT')
        with self.assertRaisesRegex(ReviewSessionError,'inputs changed'):self.review()
        self.assertEqual([s['report_status'] for s in self.attempts()],['pending'])

    def test_ledger_inside_author_workspace_is_rejected(self):
        self.run.records=self.job/'records';self.run.records.mkdir()
        with self.assertRaisesRegex(ReviewSessionError,'model-readable roots'):self.review()
        self.assertEqual(self.calls,[])

    def test_tampered_terminal_record_is_rejected(self):
        self.review()
        first=next(p.parent for p in (self.root/'records/review-sessions').rglob('00000000-*.json')
                   if 'content-first' in p.parts)
        last=sorted(first.glob('[0-9]*.json'))[-1]
        last.write_bytes(last.read_bytes()+b' ')
        with self.assertRaisesRegex(ReviewSessionError,'checksum'):self.review(self.execution())
        self.assertEqual(len(self.calls),3)

    def test_empty_attempt_directory_is_pending_and_does_not_block_completed_roles(self):
        self.review()
        first=next(p.parent.parent for p in (self.root/'records/review-sessions').rglob('00000000-*.json')
                   if 'content-first' in p.parts)
        abandoned=first/('a'*32);abandoned.mkdir()
        self.review(self.execution())
        self.assertEqual(len(self.calls),3);self.assertTrue(abandoned.is_dir())
        self.assertEqual(list(abandoned.iterdir()),[])

    def test_sigkill_half_write_leaves_only_unpublished_pending_file(self):
        root=self.root/'crash-role';root.mkdir();abandoned=root/('b'*32);abandoned.mkdir()
        script=r'''
import os,signal,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import review_sessions as review
fdopen=os.fdopen
class TornWrite:
 def __init__(self,stream):self.stream=stream
 def __enter__(self):return self
 def __exit__(self,*args):self.stream.close()
 def write(self,body):
  self.stream.write(body[:len(body)//2]);self.stream.flush()
  os.kill(os.getpid(),signal.SIGKILL)
review.os.fdopen=lambda *args,**kwargs:TornWrite(fdopen(*args,**kwargs))
body=review.encoded({'version':1,'sequence':0,'previous':'0'*64,'state':{'status':'pending','padding':'x'*8192}})
review._publish(Path(sys.argv[2]),'00000000-'+review.digest(body)+'.json',body)
'''
        result=subprocess.run([sys.executable,'-c',script,str(Path(__file__).resolve().parent),str(abandoned)],
                              capture_output=True,timeout=10)
        self.assertEqual(result.returncode,-signal.SIGKILL,result.stderr.decode())
        files=list(abandoned.iterdir());self.assertEqual(len(files),1)
        self.assertTrue(files[0].name.startswith('.pending-'))
        partial=files[0].read_bytes()
        with self.assertRaises(json.JSONDecodeError):json.loads(partial)
        role=ReviewRole(root,{'role':'content-first','candidate':'c'*64})
        self.assertIsNone(role.cached(lambda value:value))
        fresh=role.begin(self.job);fresh.bind('fresh-thread','fresh-turn')
        fresh.observe({'type':'turn.completed','thread_id':'fresh-thread','turn_id':'fresh-turn','status':'completed'})
        fresh.complete(report(),lambda value:value)
        self.assertEqual(role.cached(lambda value:value)[0],report())
        self.assertEqual(files[0].read_bytes(),partial)

    def test_published_record_survives_crash_window_before_temporary_cleanup(self):
        root=self.root/'published-record';root.mkdir();body=encoded({'completed':'synthetic'})
        with patch('review_sessions.os.unlink',side_effect=OSError('Synthetic cleanup interruption')):
            _publish(root,'receipt.json',body)
        self.assertEqual((root/'receipt.json').stat().st_nlink,2)
        self.assertEqual(_read_record(root,'receipt.json'),body)
        self.assertEqual(len(list(root.glob('.pending-*'))),1)
        with self.assertRaises(FileExistsError):_publish(root,'receipt.json',b'overwrite rejected')
        self.assertEqual(_read_record(root,'receipt.json'),body)

    def test_visual_pass_can_run_as_one_claude_call_and_falls_back_to_gpt(self):
        import claude_vision
        from unittest import mock
        self.run.cfg['visual_backend']='claude'
        calls=[]
        def ask(cfg,prompt,images,schema,**kwargs):
            calls.append((prompt,[Path(i).name for i in images]))
            return {'text':'','structured':report(),'usage':{'input_tokens':10,'output_tokens':5},'cost_usd':0.01,'seconds':1.0,'model':'opus'}
        with mock.patch.object(claude_vision,'available',return_value=True),mock.patch.object(claude_vision,'ask',side_effect=ask):
            self.review()
        self.assertEqual(len(calls),1)
        self.assertIn('cannot be opened',calls[0][0])
        self.assertTrue(any(s.get('transport')=='claude-cli' for s in self.run.stages))
        self.assertFalse(any(c[0].startswith('visual') for c in self.calls))  # GPT visual phase not used
        from workflow import budget_summary
        summary=budget_summary(self.run.stages)  # Claude usage must fit the host usage schema
        self.assertTrue(any(st.get('transport')=='claude-cli' for st in summary['stages']))

    def test_visual_pass_falls_back_to_gpt_when_claude_is_unavailable(self):
        import claude_vision
        from unittest import mock
        self.run.cfg['visual_backend']='claude'
        with mock.patch.object(claude_vision,'available',return_value=True),\
             mock.patch.object(claude_vision,'ask',side_effect=claude_vision.ClaudeUnavailable('down')):
            self.review()
        self.assertTrue(any(c[0].startswith('visual') for c in self.calls))

    def test_configured_content_slot_gets_both_independent_content_passes(self):
        import claude_vision
        self.run.cfg['model_slots']={'content_review':{
            'adapter':'openai_api','preset':'deepseek','model':'deepseek-flash','api_key':'fixture'}}
        response={'text':'','structured':report(),'usage':{'input_tokens':10,'output_tokens':5},
                  'cost_usd':None,'seconds':1,'model':'deepseek-flash','adapter':'openai_api'}
        with patch.object(claude_vision,'ask',return_value=response) as ask:
            self.review()
        self.assertEqual([call.kwargs['slot'] for call in ask.call_args_list],['content_review','content_review'])
        self.assertEqual([stage['name'] for stage in self.run.stages if stage['transport']=='openai_api'],
                         ['content-first-1','content-evidence-1'])

    def test_progress_sentence_cannot_be_saved_as_completed_report(self):
        original=self.phase
        def progress(*args,**kwargs):
            _,thread=original(*args,**kwargs)
            return 'I have inspected several screenshots and am continuing.',thread
        self.run.phase=progress
        with self.assertRaisesRegex(ValueError,'Invalid reviewer report'):self.review()
        # One format-only correction is attempted on the same thread; both stay uncommitted.
        self.assertEqual([s['status'] for s in self.attempts()],['pending','pending'])
        self.assertEqual(list((self.root/'records/review-sessions').rglob('report-*.json')),[])

    def test_schema_valid_json_without_terminal_turn_is_not_a_report(self):
        def unfinished(name,prompt,**kwargs):
            attempt=kwargs['review_attempt'];attempt.bind('unfinished-thread','unfinished-turn')
            attempt.observe({'type':'error','thread_id':'unfinished-thread','turn_id':'unfinished-turn'})
            return report(),'unfinished-thread'
        self.run.phase=unfinished
        with self.assertRaisesRegex(ReviewSessionError,'completed reviewer turn'):self.review()
        state=self.attempts()[0]
        self.assertEqual((state['status'],state['terminal_status']),('pending','inProgress'))

    def test_phase_records_exact_protocol_ids_and_terminal_status(self):
        class ProtocolServer:
            def __init__(self,**kwargs):
                self.event=kwargs['on_event'];self.active_turns={};self.completed_turns={}
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def start_thread(self):return {'thread':{'id':'actual-thread'}}
            def start_turn(self,thread,prompt,**kwargs):
                self.active_turns[thread]='actual-turn'
                self.event({'type':'turn.started','thread_id':thread,'turn_id':'actual-turn'})
                return {'id':'actual-turn','status':'inProgress'}
            def pump(self,*args):
                self.event({'type':'error','thread_id':'actual-thread','turn_id':'actual-turn','will_retry':True})
                self.completed_turns[('actual-thread','actual-turn')]={'status':'completed'}
                self.active_turns.clear()
                self.event({'type':'turn.completed','thread_id':'actual-thread','turn_id':'actual-turn','status':'completed'})
            def result_text(self,*args):return json.dumps(report())
        self.run.phase=Execution.phase.__get__(self.run)
        with patch('workflow.AppServer',ProtocolServer),patch('workflow.AssetImporter') as importer:
            importer.return_value.poll=Mock()
            self.review()
        states=self.attempts()
        self.assertEqual(len(states),3)
        for state in states:
            self.assertEqual((state['status'],state['terminal_status']),('validated','completed'))
            self.assertEqual((state['thread_id'],state['turn_id']),('actual-thread','actual-turn'))
            self.assertTrue(state['phase_id']);self.assertTrue(state['client_message_id'])
            self.assertTrue(Path(state['log']).is_file())


if __name__=='__main__':unittest.main()
