import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from review_materials import prepare_review_materials
from review_sessions import ReviewSessionError


class ReviewMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        def image(name, **fields):
            body = name.encode()
            (self.root / name).write_bytes(body)
            return {'path': name, 'sha256': hashlib.sha256(body).hexdigest(), 'bytes': len(body), **fields}
        self.index = {'schema': 'native-review-index/v1',
                      'reading_pages': [image(f'reading-page-{n}.png', page=n) for n in (1, 2)],
                      'state_contacts': [image('native-state-contact-1.jpg')],
                      'page_contacts': [image('contact-1.jpg')],
                      'slides': [{'page': n, 'text': f'ACTUAL PAGE {n}', 'native_reveal': {'support': 'simple_appear'}}
                                 for n in (1, 2)]}
        self.save()
        (self.root / 'source-notes.md').write_text('PRIVATE AUTHOR REASONING')
        (self.root / 'design-references.json').write_text('{"private":"AUTHOR DESIGN"}')

    def test_visual_pass_receives_the_reference_image_itself(self):
        (self.root / 'design-reference-images').mkdir()
        (self.root / 'design-reference-images/R1.jpg').write_bytes(b'ref')
        (self.root / 'design-references.json').write_text(json.dumps({'references': [
            {'id': 'R1', 'review_image': 'design-reference-images/R1.jpg',
             'principle': 'the band is the same colour as the sky', 'borrowed': 'AUTHOR SUMMARY',
             'take': [{'aspect': 'color_ratio', 'detail': 'sky blue'}], 'leave': ['poster margins'],
             'adaptation': 'wider crop', 'decision': 'ADVISOR VERDICT'}]}))
        prompt, images = prepare_review_materials(self.root, 'visual')
        self.assertIn('design-reference-images/R1.jpg', images)
        self.assertIn('reference_verdicts', prompt)
        self.assertNotIn('the band is the same colour as the sky', prompt)
        self.assertIn('the band is the same colour as the sky', (self.root/'design-references.json').read_text())
        self.assertLess(prompt.index('with the reference images hidden'), prompt.index('give reference_verdicts'))
        for word in ('sky blue', 'poster margins', 'wider crop', 'over_copied', 'clashed'):
            self.assertIn(word, prompt)
        self.assertNotIn('ADVISOR VERDICT', prompt)
        self.assertNotIn('AUTHOR SUMMARY', prompt, 'the author summary must not reach the reviewer')
        _, blind = prepare_review_materials(self.root, 'content-first')
        self.assertNotIn('design-reference-images/R1.jpg', blind)

    def test_visual_prompt_keeps_counts_and_bounds_dense_evidence(self):
        text = 'Exact visible fact. ' * 350 + 'LAST VISIBLE CLAIM'
        clue = {'kind': 'text_near_collision', 'object': 'Heading / body', 'detail': 'Actual collision',
                'coordinates': list(range(250))}
        slides, reading = [], []
        for page in range(1, 13):
            name = f'reading-page-{page}.png'
            body = name.encode()
            (self.root/name).write_bytes(body)
            reading.append({'page': page, 'path': name, 'sha256': hashlib.sha256(body).hexdigest(), 'bytes': len(body)})
            slides.append({'page': page, 'text': text, 'object_counts': {'sp': 4},
                           'layout_clues': [{'kind': 'zero-risk', 'risk': 0}] + [clue] * 12,
                           'native_reveal': {'click_count': 2, 'click_objects': [{'text': 'TIMING RAW' * 100}]},
                           'formula_inventory': {'nativeOfficeMathCount': 2, 'candidateText': ['FORMULA RAW' * 100]}})
        self.index.update(slides=slides, reading_pages=reading)
        self.save()
        refs = [{'id': f'R{i}', 'take': 'Take ' + 'x' * 2000, 'leave': 'Leave ' + 'y' * 2000,
                 'why_it_works': 'REFERENCE RAW' * 100, 'adaptation': 'Adapt ' + 'z' * 2000}
                for i in range(12)]
        (self.root/'design-references.json').write_text(json.dumps({'references': refs}))
        prompt, _ = prepare_review_materials(self.root, 'visual')
        self.assertLessEqual(len(prompt.encode()), 40_000)
        self.assertEqual(prompt.count('Actual collision'), 96)
        self.assertIn('"object_counts": {"sp": 4}', prompt)
        self.assertIn('"click_count": 2', prompt)
        self.assertIn('"nativeOfficeMathCount": 2', prompt)
        for omitted in ('LAST VISIBLE CLAIM', 'coordinates', 'zero-risk', 'REFERENCE RAW', 'TIMING RAW', 'FORMULA RAW'):
            self.assertNotIn(omitted, prompt)
        for role in ('content-first', 'content-evidence'):
            uncut, _ = prepare_review_materials(self.root, role)
            self.assertEqual(uncut.count('LAST VISIBLE CLAIM'), 12)
            self.assertIn('coordinates', uncut)

    def save(self):
        (self.root / 'review-index.json').write_text(json.dumps(self.index))

    def test_review_slot_instructions_contact_order_and_generated_tell_routing(self):
        import design_completion
        import workflow
        skill = self.root / 'plugin/skills/pptx'
        (skill / 'assets').mkdir(parents=True)
        (skill / 'references').mkdir()
        (skill / 'assets/workflow-choices.json').write_text('{"version":4}')
        for guide in ('visual-review.md', 'design-completion.md'):
            (skill / 'references' / guide).write_text('review fixture')
        (self.root / 'design-brief.json').write_text('{}')
        self.index['page_contacts'] *= 2
        (self.root / 'unselected.jpg').touch()
        self.index['page_contacts'].append({'path': 'unselected.jpg'})
        run = object.__new__(workflow.Execution)
        run.job, run.stages, run.threads, run.trace = self.root, [], [], Mock()
        run.trajectory = None
        cases = [('visual', 7, 'agy_cli'), ('visual', 6, 'agy_cli'), ('visual', 7, 'claude_cli'),
                 ('content-first', 7, 'agy_cli'), ('content-first', 7, 'claude_cli')]
        for role, count, adapter in cases:
            with self.subTest(role=role, count=count, adapter=adapter):
                numbers = list(range(1, count + 1))
                self.index['slides'] = [{'page': n} for n in numbers]
                self.index['reading_pages'] = []
                for n in numbers:
                    name = f'reading-page-{n}.png'
                    (self.root / name).write_bytes(name.encode())
                    (self.root / f'page-{n}.png').touch()
                    self.index['reading_pages'].append({'page': n, 'path': name, 'bytes': len(name),
                                                        'sha256': hashlib.sha256(name.encode()).hexdigest()})
                self.save()
                files = {p.name for p in self.root.iterdir() if p.is_file() and p.name != 'unselected.jpg'}
                slot = 'visual_review' if role == 'visual' else 'content_review'
                run.cfg = {'plugin': str(self.root / 'plugin'), 'model_slots': {slot: {'adapter': adapter}}}
                sessions = Mock(identity={'artifact': {'sha256': 'a' * 64}}, source_identity=None)
                sessions.role.return_value.cached.return_value = None
                result = {'findings': [], 'pages_reviewed': numbers, 'summary': 'review', 'limitations': []}
                if role == 'visual':
                    result['design_assessment'] = {'audience_fit': 'clear audience', 'sequence': 'clear sequence',
                                                   'reference_transfer': 'clear reference', 'readiness': 'ready',
                                                   'primary_findings': []}
                with patch('claude_vision.available', return_value=True), \
                        patch('claude_vision.ask', return_value={'model': 'fake', 'seconds': 0, 'structured': result}) as ask, \
                        patch('design_completion.normalize_derived', wraps=design_completion.normalize_derived) as normalize:
                    run.review_pass(role, 'review', 'Review.', self.root, files, sessions, lambda: None, count)
                _, prompt, images, _ = ask.call_args.args
                expected = [f'page-{n}.png' if role == 'visual' else f'reading-page-{n}.png' for n in numbers]
                expected.append('native-state-contact-1.jpg')
                long_agy_visual = role == 'visual' and adapter == 'agy_cli' and count >= 7
                if long_agy_visual:
                    expected.insert(0, 'contact-1.jpg')
                self.assertEqual([p.name for p in images], expected)
                self.assertEqual('MULTI-PAGE INSPECTION' in prompt, long_agy_visual)
                self.assertEqual('INDEPENDENT VISUAL REVIEW LENS' in prompt, role == 'visual')
                self.assertEqual("deck's stated occasion" in prompt, role == 'visual')
                self.assertEqual('SINGLE-PASS REVIEW: use read_file' in prompt, adapter == 'agy_cli')
                self.assertEqual('Use read_file only on the isolated' in prompt, adapter == 'agy_cli')
                self.assertEqual('files named above cannot be opened' in prompt, adapter != 'agy_cli')
                self.assertEqual('do not run shell commands or open files' in prompt, adapter != 'agy_cli')
                if role == 'visual':
                    self.assertEqual(normalize.call_args.kwargs['route_generated_tells'], adapter == 'agy_cli')
                else:
                    normalize.assert_not_called()

    def test_blind_and_visual_receive_all_reading_pages_and_state_overview(self):
        for role in ('content-first', 'visual'):
            prompt, images = prepare_review_materials(self.root, role)
            self.assertEqual(images, ['reading-page-1.png', 'reading-page-2.png', 'native-state-contact-1.jpg'])
            self.assertIn('ACTUAL PAGE 2', prompt)
            self.assertNotIn('PRIVATE AUTHOR REASONING', prompt)
            self.assertNotIn('AUTHOR DESIGN', prompt)

    def test_original_comparison_images_cross_only_source_and_visual_inputs(self):
        folder=self.root/'edit-comparison';folder.mkdir()
        body=b'EXACT ORIGINAL PREVIEW';(folder/'before.png').write_bytes(body)
        entry={'schema':'native-edit-comparison/v1','status':'prepared','pages':[{'page':1,
            'before':{'path':'edit-comparison/before.png','bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()}}]}
        (folder/'index.json').write_text(json.dumps(entry))
        for role in ('content-first','content-evidence','visual'):
            prompt,images=prepare_review_materials(self.root,role,scoped=True,include_role_documents=True)
            if role=='content-first':
                self.assertNotIn('edit-comparison/before.png',images)
                self.assertNotIn('EXACT ORIGINAL PREVIEW',prompt)
            else:self.assertEqual(images[-1],'edit-comparison/before.png')
        (folder/'before.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ReviewSessionError,'checksum changed'):
            prepare_review_materials(self.root,'visual',scoped=True)

    def test_source_pass_uses_sealed_blind_reading_and_all_page_claims(self):
        prompt, images = prepare_review_materials(self.root, 'content-evidence')
        self.assertEqual(images, ['contact-1.jpg'])
        self.assertIn('ACTUAL PAGE 1', prompt)
        self.assertIn('ACTUAL PAGE 2', prompt)
        self.assertIn('first-view.json', prompt)
        self.assertIn('Open actual page/state images', prompt)
        _, images = prepare_review_materials(self.root, 'content-evidence', scoped=True)
        self.assertIn('reading-page-2.png', images)

    def test_refinement_before_images_and_feedback_are_visual_only(self):
        folder = self.root / 'refinement-comparison'; folder.mkdir()
        body = b'PRIOR ACTUAL PREVIEW'; (folder / 'before.png').write_bytes(body)
        entry = {'schema': 'native-edit-comparison/v1', 'kind': 'reviewed_refinement_baseline',
                 'status': 'prepared', 'findings': [{'observation': 'PRIOR VISUAL GAP'}],
                 'pages': [{'page': 2, 'before': {'path': 'refinement-comparison/before.png',
                    'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}}]}
        (folder / 'index.json').write_text(json.dumps(entry))
        for role in ('content-first', 'content-evidence', 'visual'):
            prompt, images = prepare_review_materials(self.root, role, include_role_documents=True)
            if role == 'visual':
                self.assertEqual(images[-1], 'refinement-comparison/before.png')
                self.assertIn('PRIOR VISUAL GAP', prompt)
                self.assertIn('REFINEMENT RECHECK', prompt)
            else:
                self.assertNotIn('refinement-comparison/before.png', images)
                self.assertNotIn('PRIOR VISUAL GAP', prompt)
        (folder / 'before.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ReviewSessionError, 'checksum changed'):
            prepare_review_materials(self.root, 'visual')
        entry['status'] = 'page_count_differs; correspondence_unverified'
        (folder / 'index.json').write_text(json.dumps(entry))
        prompt, images = prepare_review_materials(self.root, 'visual')
        self.assertNotIn('refinement-comparison/before.png', images)
        self.assertIn('No before images were attached from that comparison', prompt)

    def test_missing_coverage_changed_bytes_and_escape_are_rejected(self):
        self.index['reading_pages'].reverse()
        self.save()
        with self.assertRaisesRegex(ReviewSessionError, 'cover every page'):
            prepare_review_materials(self.root, 'visual')
        self.index['reading_pages'].reverse()
        self.save()
        (self.root / 'reading-page-1.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ReviewSessionError, 'checksum changed'):
            prepare_review_materials(self.root, 'visual')

    def test_old_immutable_packet_keeps_existing_review_path(self):
        (self.root / 'review-index.json').unlink()
        # Historical packets must neither read new evidence nor change prompts,
        # including when supplemental data is malformed or inaccessible.
        (self.root / 'request.json').write_text('{bad JSON')
        (self.root / 'audience-notes.json').symlink_to('/unavailable/private-notes')
        self.assertEqual(prepare_review_materials(self.root, 'visual'), ('', []))

    def test_role_documents_preserve_blind_isolation_and_source_role_boundaries(self):
        documents = {
            'request.json': {'title': 'VISIBLE REQUIREMENT', 'brief': 'SOURCE BRIEF',
                             'api_key': 'PRIVATE HOST VALUE',
                             'input_revision': 2,
                             'user_revisions': [{'id':'r1','sequence':10,'text':'AUTHORIZED REDESIGN',
                                                 'private_transport':'PRIVATE REVISION TRANSPORT'}],
                             'attachments': [{'path': 'references/source.md', 'name': 'ACTUAL SOURCE',
                                              'private_transport': 'PRIVATE TRANSPORT VALUE'}]},
            'first-view.json': {'summary': 'SEALED BLIND JUDGMENT', 'pages_reviewed': [1, 2]},
            'audience-notes.json': {'slides': [{'text': 'EXPORTED NOTES'}]},
            'references/index.json': [{'path': 'references/source.md', 'title': 'SOURCE REGISTER'}],
        }
        (self.root / 'references').mkdir()
        for name, value in documents.items():
            (self.root / name).write_text(json.dumps(value))
        (self.root / 'references/source.md').write_text('ACTUAL SOURCE BODY NOT AUTOMATICALLY INLINED')
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        blind, _ = prepare_review_materials(self.root, 'content-first')
        evidence, _ = prepare_review_materials(self.root, 'content-evidence',include_role_documents=True)
        visual, _ = prepare_review_materials(self.root, 'visual',include_role_documents=True)
        for marker in ('VISIBLE REQUIREMENT', 'SOURCE BRIEF', 'SEALED BLIND JUDGMENT',
                       'EXPORTED NOTES', 'SOURCE REGISTER', 'AUTHOR DESIGN', 'ACTUAL SOURCE'):
            self.assertNotIn(marker, blind)
        for marker in ('VISIBLE REQUIREMENT', 'SOURCE BRIEF', 'SEALED BLIND JUDGMENT',
                       'EXPORTED NOTES', 'SOURCE REGISTER'):
            self.assertIn(marker, evidence)
        self.assertNotIn('AUTHOR DESIGN', evidence)
        self.assertNotIn('AUTHOR DESIGN', visual)
        self.assertNotIn('EXPORTED NOTES', visual)
        self.assertIn('Inspect the actual audience canvas/sequence first', visual)
        self.assertIn('After that assessment, read the existing', visual)
        self.assertNotIn('SEALED BLIND JUDGMENT', visual)
        for prompt in (blind, evidence, visual):
            self.assertNotIn('PRIVATE AUTHOR REASONING', prompt)
            self.assertNotIn('PRIVATE HOST VALUE', prompt)
            self.assertNotIn('PRIVATE TRANSPORT VALUE', prompt)
            self.assertNotIn('ACTUAL SOURCE BODY NOT AUTOMATICALLY INLINED', prompt)
            self.assertNotIn('PRIVATE REVISION TRANSPORT', prompt)
        self.assertNotIn('AUTHORIZED REDESIGN',blind)
        for prompt in (evidence,visual):self.assertIn('AUTHORIZED REDESIGN',prompt)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_oversize_evidence_has_exact_receipt_and_explicit_read_fallback(self):
        body = json.dumps({'slides': [{'text': 'NONTRUNCATED' * 4000}]}).encode()
        (self.root / 'audience-notes.json').write_bytes(body)
        prompt, _ = prepare_review_materials(self.root, 'content-evidence',include_role_documents=True)
        self.assertIn(hashlib.sha256(body).hexdigest(), prompt)
        self.assertIn('read this exact file before judging its contents', prompt)
        self.assertNotIn('NONTRUNCATED', prompt)

    def test_expanded_task_enters_visual_input_before_page_text_and_not_content(self):
        task={'purpose':'Choose between actual supported options',
              'pages':[{'page_id':'first','handoff':{'question':'DERIVED VISIBLE TASK',
                  'visual_opportunity':'Proposed expression, not an added user constraint'}}]}
        (self.root/'design-task.json').write_text(json.dumps(task))
        (self.root/'request.json').write_text(json.dumps({'brief':'ORIGINAL SHORT REQUEST'}))
        before=(self.root/'request.json').read_bytes()
        for role in ('content-first','content-evidence','visual'):
            prompt,images=prepare_review_materials(self.root,role,include_role_documents=True)
            if role=='visual':
                self.assertIn('DERIVED VISIBLE TASK',prompt)
                self.assertLess(prompt.index('ORIGINAL SHORT REQUEST'),prompt.index('DERIVED VISIBLE TASK'))
                self.assertLess(prompt.index('DERIVED VISIBLE TASK'),prompt.index('Actual page text and native facts'))
                self.assertEqual(images,['reading-page-1.png','reading-page-2.png','native-state-contact-1.jpg'])
            else:self.assertNotIn('DERIVED VISIBLE TASK',prompt)
            self.assertNotIn('PRIVATE AUTHOR REASONING',prompt)
        self.assertEqual((self.root/'request.json').read_bytes(),before)

    def test_malformed_supplement_falls_back_to_original_without_inventing_content(self):
        (self.root / 'first-view.json').write_text('{unfinished')
        prompt, _ = prepare_review_materials(self.root, 'content-evidence',include_role_documents=True)
        self.assertIn('JSON could not be prepared; inspect the original file directly', prompt)
        self.assertNotIn('{unfinished', prompt)

    def test_blind_never_opens_disallowed_symlinks_but_visible_symlinks_are_rejected(self):
        (self.root / 'request.json').symlink_to('/unavailable/private-request')
        prepare_review_materials(self.root, 'content-first')
        with self.assertRaises(OSError):
            prepare_review_materials(self.root, 'visual',include_role_documents=True)

    def test_historical_index_does_not_opt_into_new_role_prompt(self):
        (self.root/'request.json').write_text('{"brief":"MUST NOT CHANGE HISTORICAL PROMPT"}')
        (self.root/'first-view.json').write_text('{"summary":"HISTORICAL SEALED PASS"}')
        for role in ('content-first','content-evidence','visual'):
            prompt,_=prepare_review_materials(self.root,role)
            self.assertNotIn('ROLE-SCOPED SUPPLEMENTAL EVIDENCE',prompt)
            self.assertNotIn('MUST NOT CHANGE HISTORICAL PROMPT',prompt)
            self.assertNotIn('HISTORICAL SEALED PASS',prompt)

    def test_unknown_prepared_role_fails_closed(self):
        with self.assertRaisesRegex(ReviewSessionError, 'Unknown prepared reviewer role'):
            prepare_review_materials(self.root, 'author')

    def test_explicit_style_is_exact_visible_review_evidence_but_not_blind_input(self):
        from language import presentation_request
        style = '不要用低饱和度有色纯色作为整套主背景；保留附件中指定的标志。'
        request = presentation_request({'title':'办公分享','brief':'制作五页实用分享。',
            'pages':5,'style':style,'mode':'create','language':'zh-CN'})
        path = self.root/'request.json'
        path.write_text(json.dumps(request,ensure_ascii=False))
        before = path.read_bytes()
        for role in ('content-first','content-evidence','visual'):
            prompt,images = prepare_review_materials(self.root,role,include_role_documents=True)
            if role=='content-first':
                self.assertNotIn(style,prompt)
            else:
                documents,_ = json.JSONDecoder().raw_decode(prompt[prompt.index('[{"path"'):])
                supplied = next(d for d in documents if d['path']=='request.json')
                self.assertEqual(supplied['content'],request)
                self.assertEqual(supplied['sha256'],hashlib.sha256(before).hexdigest())
                self.assertEqual(supplied['content']['style'],style)
            self.assertNotIn('PRIVATE AUTHOR REASONING',prompt)
        self.assertEqual(path.read_bytes(),before)


if __name__ == '__main__':
    unittest.main()
