import base64, hashlib, io, json, sys, tempfile, unittest
import threading
from pathlib import Path
from unittest import mock
from PIL import Image, ImageDraw
sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_vision
import design_study


CHOICES = {'take': [{'aspect': 'mood_light', 'detail': 'Backlight the steam'}],
           'leave': ['black poster margin'], 'why_it_works': 'steam catches light',
           'adaptation': 'crop to the real bowl in widescreen'}
DECK = {'mood_and_light': 'Backlit', 'color_ratio': '70/25/5', 'typography_voice': 'quiet',
        'rhythm_plan': 'detail then wide', 'tensions_resolved': 'one colour temperature',
        'source_ids': ['#01']}
USED = {'ref_id': '#01', 'aspect': 'mood_light', 'borrow': 'backlight'}
RECIPE = {'page': 1, 'parts_used': [USED], 'leave_behind': 'poster margin',
          'synthesis_idea': 'Crop to the actual bowl', 'adapted_for_16_9': 'use the steam for depth'}


def selected_row(file, number=1, **fields):
    return {**CHOICES, 'file': file, 'id': f'#{number:02d}', 'role': 'hero_photo', 'why': 'Steam is visible',
            'target_pages': [1], 'realism_verdict': 'not_applicable', 'realism_tells': [], **fields}


def synthesis_answer(count=1):
    return {'parts': [{'ref_id': f'#{n:02d}', **CHOICES} for n in range(1, count + 1)],
            'recipes': [{'distance': d, 'page': page, 'leave_behind': 'margin', 'precondition_check': 'light holds',
                         'risk': 'label contrast', 'parts_used': [USED]}
                        for d, page in [('synthesized', 'Place the bowl at left'), ('far', 'Use steam across the title')]]}


class DesignStudyTest(unittest.TestCase):
    def candidates(self, count):
        items = []
        for n in range(count):
            name = f'candidate-{n}.png'
            Image.new('RGB', (18, 9), (90 + n, 40, 60)).save(self.job / name)
            items.append({'file': name, 'label': 'Study ' + str(n)})
        return items

    def test_catalog_and_advisor_share_all_fourteen_aspects(self):
        catalog = Path(__file__).resolve().parents[1] / 'pptx-agent/skills/pptx/assets/workflow-choices.json'
        aspects = list(design_study.design_prompts.BORROW_ASPECTS)
        self.assertEqual(len(set(aspects)), 14)
        self.assertEqual(json.loads(catalog.read_text())['reference']['borrow_aspects'], aspects)
        self.assertEqual(aspects[-1], 'other')

    def test_numbered_contact_sheets_and_real_samples(self):
        manifest, paths = design_study.build_contact_sheets(self.job, self.candidates(24), self.job / 'design-study')
        self.assertEqual([p.name for p in paths], [f'contact-sheet-{n}.jpg' for n in (1, 2, 3)])
        self.assertEqual([m['id'] for m in manifest], [f'#{n:02d}' for n in range(1, 25)])
        for n, item in enumerate(manifest):
            self.assertIn('%02X283C' % (90 + n), item['sampled_hex'])
            with Image.open(paths[n // 9]) as sheet:
                self.assertEqual(sheet.size, (1260, 900))
                x, y = n % 3 * 420, (n % 9) // 3 * 300
                badge = sheet.crop((x + 3, y + 3, x + 56, y + 30)).convert('L')
                self.assertLess(badge.getextrema()[0], 60)
                self.assertGreater(badge.getextrema()[1], 240)

    def test_curation_persists_verified_receipts_and_previews_sheet(self):
        candidates = self.candidates(5)
        def selected(n, **other):
            return {**selected_row(candidates[n-1]['file'], n, role='reference_design'), **other}
        result = {'deck_synthesis': DECK, 'page_recipes': [RECIPE],
                  'selected': [selected(1, file='slight/subdir/candidate-0.png'), selected(2),
                               selected(3, role='hero_photo', take=[], leave=[]), selected(5, file='imagined.png')],
                  'rejected': [{'id': '#04', 'reason': 'duplicate'}],
                  'refined_palette': {'background': 'ffffff', 'text': '111111', 'muted': 'aaaaaa',
                                      'primary': '284565', 'accent': 'F06030', 'rationale': 'sampled shadows'},
                  'blueprint_upgrades': [{'page': 1, 'upgraded_idea': ' Move caption into the margin ',
                                          'inspired_by': ' #01 '}]}
        session = mock.Mock(lock=threading.RLock())
        session.ask.return_value = {'model': 'fake', 'adapter': 'agy_cli', 'structured': result}
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        with mock.patch.object(claude_vision, 'ask') as once:
            reply = tool.handle({'arguments': {'curate': {'candidates': candidates, 'goal': 'detail'}}})
            once.assert_not_called()
        self.assertTrue(reply['success'], reply)
        value = json.loads(reply['contentItems'][0]['text'])
        self.assertEqual(value, json.loads((self.job / 'design-study/curation.json').read_text()))
        self.assertEqual([r['file'] for r in value['selected']], [c['file'] for c in candidates[:3]])
        self.assertEqual(value['recorded_migrations'], [c['file'] for c in candidates[:2]])
        self.assertEqual(value['refined_palette'], result['refined_palette'])
        self.assertEqual(value['rejected'], result['rejected'])
        self.assertEqual(value['blueprint_upgrades'], [{'page': 1, 'upgraded_idea': 'Move caption into the margin',
                                                        'inspired_by': '#01'}])
        self.assertIn('palette_cliche_warning', value)
        self.assertEqual(value['by'], 'agy_cli:fake')
        preview = base64.b64decode(reply['contentItems'][1]['imageUrl'].split(',')[1])
        self.assertEqual(preview, (self.job / value['contact_sheets'][0]).read_bytes())
        receipts = json.loads((self.job / tool.RECEIPTS).read_text())
        self.assertEqual(set(receipts), set(value['recorded_migrations']))
        first = receipts['candidate-0.png']
        self.assertEqual((first['status'], first['source'], first['take']), ('reviewed', 'curation', CHOICES['take']))
        self.assertEqual(receipts['candidate-1.png']['status'], 'reviewed')
        self.assertEqual(json.loads((self.job / 'design-study/synthesis.json').read_text())['page_recipes'], [RECIPE])
        # Second curation batch for another page merges page_recipes by page instead of wiping earlier pages.
        r2 = {**RECIPE, 'page': 7, 'synthesis_idea': 'Page seven cross-domain spread'}
        self.tool._save_study({}, synthesis={'page_recipes': [r2], 'sources': {'#02': 'candidate-1.png'}})
        merged_recipes = json.loads((self.job / 'design-study/synthesis.json').read_text())['page_recipes']
        self.assertEqual([r['page'] for r in merged_recipes], [1, 7])
        # Reset back to single RECIPE for the remainder of the test.
        (self.job / 'design-study/synthesis.json').write_text(json.dumps({
            **json.loads((self.job / 'design-study/synthesis.json').read_text()), 'page_recipes': [RECIPE]}))
        self.assertIs(session.ask.call_args.kwargs['schema'], design_study.design_prompts.CURATION_SCHEMA)
        scripts = Path(__file__).resolve().parents[1] / 'pptx-agent/skills/pptx/scripts'
        with mock.patch.object(sys, 'path', [str(scripts), *sys.path]):
            import candidate_save
            plan = {'references': [{'source': 'candidate-0.png', 'applications': [{'pages': ['intro']}],
                                    'take': CHOICES['take']}]}
            self.assertEqual(candidate_save.unreviewed_references(plan, self.job), ([], []))
            self.assertEqual(candidate_save.paraphrased_principles(plan, self.job), [])

        # An unavailable second batch must not replace the previous result's numbered sheets.
        session.ask.side_effect = claude_vision.ClaudeUnavailable('unavailable')
        with mock.patch.object(claude_vision, 'available', return_value=False):
            self.assertFalse(tool._curate({'candidates': candidates[::-1]})['success'])
        self.assertEqual(preview, (self.job / value['contact_sheets'][0]).read_bytes())
        self.assertEqual(value, json.loads((self.job / 'design-study/curation.json').read_text()))

        # A subsequent partial curation must never downgrade an already reviewed migration receipt,
        # and a failure writing curation.json must leave migrate.json and prior curation intact.
        downgrade = {'deck_synthesis': DECK, 'page_recipes': [], 'selected': [selected(1, take=[])], 'rejected': [],
                     'refined_palette': result['refined_palette']}
        session.ask.side_effect = None
        session.ask.return_value = {'model': 'fake', 'adapter': 'agy_cli', 'structured': downgrade}
        self.assertFalse(tool._curate({'candidates': candidates[:2]})['success'])
        receipts_after = json.loads((self.job / tool.RECEIPTS).read_text())
        self.assertEqual(receipts_after['candidate-0.png']['status'], 'reviewed')
        self.assertEqual(receipts_after['candidate-0.png']['take'], CHOICES['take'])

        session.ask.return_value['structured'] = result
        prior_curation = (self.job / 'design-study/curation.json').read_text()
        prior_migrate = (self.job / tool.RECEIPTS).read_text()
        with mock.patch.object(design_study, 'write_plan_file', side_effect=OSError('disk full')):
            self.assertFalse(tool._curate({'candidates': candidates[:2]})['success'])
        self.assertEqual((self.job / 'design-study/curation.json').read_text(), prior_curation)
        self.assertEqual((self.job / tool.RECEIPTS).read_text(), prior_migrate)

    def test_curation_filters_invalid_blueprint_upgrades_and_omits_empty_results(self):
        selected = selected_row('references/r.png')
        manifest = [{**selected, 'sha256': 'fixture'}]
        structured = {'deck_synthesis': DECK, 'page_recipes': [], 'selected': [selected], 'rejected': [], 'refined_palette': {}}
        invalid = [None, 'plain text', {'page': True, 'inspired_by': '#01', 'upgraded_idea': 'Bool is not a page'},
                   {'page': '2', 'inspired_by': '#01', 'upgraded_idea': 'Invalid page type'},
                   {'page': 0, 'inspired_by': '#01', 'upgraded_idea': 'Invalid page'},
                   {'page': 2, 'inspired_by': '#01', 'upgraded_idea': 9},
                   {'page': 2, 'inspired_by': '#01', 'upgraded_idea': '  '},
                   {'page': 2, 'upgraded_idea': 'Missing inspired_by'},
                   {'page': 2, 'inspired_by': '  ', 'upgraded_idea': 'Blank inspired_by'},
                   {'page': 2, 'inspired_by': 1, 'upgraded_idea': 'Bad reference type'},
                   {'page': 2, 'inspired_by': '#99', 'upgraded_idea': 'Unselected reference id'}]
        valids = [{'page': n, 'inspired_by': ' #01 ', 'upgraded_idea': f' Idea {n} ', 'extra': 'discard'}
                  for n in range(1, 19)]
        value, _ = self.tool._curation_result(manifest, {
            'model': 'fixture', 'structured': {**structured, 'blueprint_upgrades': [*invalid, *valids]}})
        self.assertEqual(len(value['blueprint_upgrades']), 16)
        self.assertEqual(value['blueprint_upgrades'][0],
                         {'page': 1, 'inspired_by': '#01', 'upgraded_idea': 'Idea 1'})

        for upgrades in ({}, {'blueprint_upgrades': []}, {'blueprint_upgrades': invalid},
                         {'blueprint_upgrades': valids[0]}):
            with self.subTest(upgrades=upgrades):
                value, _ = self.tool._curation_result(manifest, {'model': 'fixture', 'structured': {**structured, **upgrades}})
                self.assertNotIn('blueprint_upgrades', value)

    def test_synthesize_multiple_sources_and_other_requires_a_name(self):
        items = self.candidates(2)
        rows = synthesis_answer(2)
        rows['recipes'][0]['parts_used'].append({'ref_id': '#02', 'aspect': 'other', 'borrow': 'halo'})
        session = mock.Mock(lock=threading.RLock())
        session.ask.return_value = {'model': 'fixture', 'structured': rows}
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        args = {'arguments': {'synthesize': {'files': [r['file'] for r in items], 'page_job': 'See the steam',
                                             'content': 'Lunch', 'aspect_focus': ['mood_light']}}}
        rejected = tool.handle(args)
        self.assertFalse(rejected['success'])
        self.assertIn('custom_aspect', rejected['contentItems'][0]['text'])
        rows['recipes'][0]['parts_used'][1]['custom_aspect'] = 'steam halo'
        self.assertTrue(tool.handle(args)['success'])
        data = json.loads((self.job / 'design-study/synthesis.json').read_text())
        self.assertEqual(set(data['references']), {r['file'] for r in items})
        self.assertEqual(data['recipes'], rows['recipes'])
        rows['recipes'][0]['distance'] = 'near'
        self.assertFalse(tool.handle(args)['success'])

    def test_recipe_generates_compatible_blueprint_summary(self):
        row = selected_row('sample.png', role='reference_design')
        result = {'selected': [row], 'rejected': [], 'refined_palette': {},
                  'page_recipes': [RECIPE], 'deck_synthesis': DECK}
        value, _ = self.tool._curation_result([{**row, 'sha256': 'abc'}], {'structured': result, 'model': 'fake'})
        self.assertEqual(value['blueprint_upgrades'], [{'page': 1, 'inspired_by': '#01',
                                                       'upgraded_idea': RECIPE['synthesis_idea']}])
        row['take'] = [{'aspect': 'other', 'detail': 'halo', 'custom_aspect': '  '}]
        with self.assertRaisesRegex(ValueError, 'custom_aspect'):
            self.tool._curation_result([{**row, 'sha256': 'abc'}], {'structured': result, 'model': 'fake'})

    def test_curation_rejects_invalid_images_before_advisor(self):
        items = self.candidates(2)
        (self.job / 'broken.png').write_bytes(b'not an image')
        (self.job / 'escape').symlink_to(self.job.parent)
        for bad in ('../', str(self.job / items[1]['file']), 'escape', 'broken.png', 'missing'):
            with self.subTest(bad=bad), mock.patch.object(claude_vision, 'ask') as ask:
                reply = self.tool.handle({'arguments': {'curate': {'candidates': [items[0], {'file': bad}]}}})
                self.assertFalse(reply['success'])
                ask.assert_not_called()

    def test_thumbnail_realism_always_gets_a_detailed_check(self):
        candidates = self.candidates(2)
        first, second = [c['file'] for c in candidates]
        digests = {name: hashlib.sha256((self.job / name).read_bytes()).hexdigest() for name in (first, second)}
        selected = [{**selected_row(name, i), 'realism_verdict': verdict,
                     'realism_tells': ['waxy skin'], 'why': 'Use available light.'}
                    for i, (name, verdict) in enumerate(zip((first, second), ('convincing', 'some_tells')), 1)]
        def curate(*args, **kwargs):
            # Regenerate the other candidate while the advisor still sees the original contact sheet.
            Image.new('RGB', (10, 10), 'white').save(self.job / second)
            reported = [{**selected[0], 'realism_review_resolution': 'full'}, selected[1]]
            return {'model': 'advisor', 'structured': {'deck_synthesis': DECK, 'page_recipes': [], 'selected': reported, 'rejected': [], 'refined_palette': {}}}
        session = mock.Mock()
        session.lock = threading.RLock()
        session.ask.side_effect = curate
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        reply = tool._curate({'candidates': candidates})
        self.assertTrue(reply['success'])
        saved = json.loads(reply['contentItems'][0]['text'])
        self.assertEqual(saved, json.loads((self.job / 'design-study/curation.json').read_text()))
        self.assertEqual(saved['file_sha256'], digests)
        self.assertEqual(saved['selected'], [{**row, 'sha256': digests[row['file']]} for row in selected])
        session.ask.reset_mock()
        with mock.patch.object(claude_vision, 'ask') as stateless, \
                mock.patch.object(tool, '_realism', return_value={'status': 'self_check'}) as realism:
            for n, name in enumerate((first, second), 1):
                reply = tool._asset_check({'file': name, 'detail': 'skin texture', 'realism': True})
                verdict = json.loads(reply['contentItems'][0]['text'])['realism']
                self.assertEqual(realism.call_count, n)
                self.assertEqual(verdict, {'status': 'self_check'})
            session.ask.assert_not_called()
            stateless.assert_not_called()

    def test_duplicate_path_in_curation_binds_hash_per_selected_row(self):
        name = 'dup.png'
        Image.new('RGB', (16, 16), (10, 20, 30)).save(self.job / name)
        h1 = hashlib.sha256((self.job / name).read_bytes()).hexdigest()
        Image.new('RGB', (16, 16), (200, 210, 220)).save(self.job / name)
        h2 = hashlib.sha256((self.job / name).read_bytes()).hexdigest()
        (self.job / 'design-study').mkdir(exist_ok=True)
        (self.job / 'design-study/curation.json').write_text(json.dumps({
            'by': 'agy_cli:fake',
            'file_sha256': {name: h2},
            'selected': [
                {'id': '#01', 'file': name, 'sha256': h1, 'realism_verdict': 'convincing', 'realism_tells': [], 'why': 'old'},
                {'id': '#02', 'file': name, 'sha256': h2, 'realism_verdict': 'obviously_generated',
                 'realism_review_resolution': 'full', 'realism_tells': ['plastic'], 'why': 'new'},
            ],
        }))
        verdict = self.tool._curated_realism(name, h2)
        self.assertEqual(verdict['verdict'], 'obviously_generated')
        self.assertEqual(verdict['tells'], ['plastic'])
        self.assertIsNone(self.tool._curated_realism(name, h1))
        with mock.patch.object(self.tool, '_realism', return_value={'status': 'self_check'}) as review:
            self.tool._asset_check({'file': name, 'realism': True, 'detail': 'face'})
            review.assert_not_called()
            self.tool._asset_check({'file': name, 'realism': True, 'detail': 'face', 'crop': [0.25, 0, 0, 0]})
            review.assert_called_once()

    def test_realism_prefers_persistent_session_then_falls_back(self):
        session = mock.Mock()
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        answer = {'model': 'reviewer', 'structured': {'verdict': 'convincing', 'tells': [], 'fix': ''}}
        session.ask.side_effect = [answer, claude_vision.ClaudeUnavailable('disconnected')]
        with mock.patch.object(claude_vision, 'available', return_value=True), \
                mock.patch.object(claude_vision, 'ask', return_value=answer) as once:
            picture = Image.new('RGB', (8, 8))
            self.assertEqual(tool._realism(picture, 'face')['verdict'], 'convincing')
            once.assert_not_called()
            self.assertEqual(tool._realism(picture, 'face')['verdict'], 'convincing')
            session.can_serve.assert_called_with(tool.cfg, 'critique')
            self.assertEqual(session.ask.call_args.kwargs['stage'], 'realism')
            self.assertEqual(session.ask.call_args.kwargs['timeout'], 180)
            self.assertEqual(once.call_args.args[1:3], session.ask.call_args.args)
            self.assertEqual(once.call_args.args[3], session.ask.call_args.kwargs['schema'])
            self.assertEqual(once.call_args.kwargs, {'slot': 'critique', 'timeout': 180})

    def test_curation_session_failure_rebuilds_stateless_context(self):
        items = self.candidates(2)
        (self.job / 'design-brief.json').write_text('{"feeling":"delight"}')
        session = mock.Mock()
        session.lock = threading.RLock()
        session.has_director_brief = True
        session.ask.side_effect = claude_vision.ClaudeUnavailable('offline')
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        answer = {'model': 'advisor', 'structured': {'deck_synthesis': DECK, 'page_recipes': [], 'selected': [selected_row(items[0]['file'])],
                  'rejected': [{'id': '#02', 'reason': 'duplicate'}], 'refined_palette': {'primary': '112233'}}}
        with mock.patch.object(claude_vision, 'available', return_value=True), \
                mock.patch.object(claude_vision, 'ask', return_value=answer) as once:
            self.assertTrue(tool._curate({'candidates': items})['success'])
        self.assertNotIn('delight', session.ask.call_args.args[0])
        self.assertIn('delight', once.call_args.args[1])
        self.assertEqual(once.call_args.kwargs['slot'], 'advisor')

    def test_curation_sends_cached_brief_and_style_before_any_director_turn(self):
        items = self.candidates(2)
        (self.job / 'design-brief.json').write_text('{"feeling":"delight"}')
        (self.job / 'deck-style.json').write_text('{"register":"quiet"}')
        session = mock.Mock(lock=threading.RLock(), has_director_brief=False)
        session.ask.return_value = {'model': 'fixture', 'structured': {'deck_synthesis': DECK, 'page_recipes': [], 'selected': [selected_row(items[0]['file'])],
                                    'rejected': [], 'refined_palette': {}}}
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        self.assertTrue(tool._curate({'candidates': items})['success'])
        prompt = session.ask.call_args.args[0]
        self.assertIn('delight', prompt)
        self.assertIn('quiet', prompt)

    def test_single_migration_reuses_session_and_can_fall_back(self):
        session = mock.Mock(lock=threading.RLock())
        tool = design_study.DesignStudy({}, self.job, art_session=session)
        answer = {'model': 'fake', 'structured': synthesis_answer()}
        session.ask.side_effect = [answer, claude_vision.ClaudeUnavailable('failed')]
        with mock.patch.object(claude_vision, 'available', return_value=True), \
                mock.patch.object(claude_vision, 'ask', return_value=answer) as once:
            args = {'file': 'references/r.png', 'page_job': 'Read the margin'}
            self.assertTrue(tool._migrate(args)['success'])
            once.assert_not_called()
            self.assertTrue(tool._migrate(args)['success'])
            self.assertEqual(once.call_args.kwargs['slot'], 'advisor')
        self.assertEqual(session.ask.call_count, 2)

    def setUp(self):
        self.job = Path(tempfile.mkdtemp())
        im = Image.new('RGB', (1200, 675), (240, 236, 228))
        d = ImageDraw.Draw(im)
        for k in range(0, 360, 12):  # a busy subject on the right
            d.line([(760 + k, 120), (1180, 120 + k)], fill=(30, 40, 50), width=4)
        d.rectangle([80, 520, 200, 560], fill=(200, 40, 30))  # small red accent
        (self.job / 'references').mkdir()
        im.save(self.job / 'references' / 'r.png')
        self.tool = design_study.DesignStudy({}, self.job)

    def test_measures_focal_quiet_space_and_accent(self):
        reply = self.tool.handle({'arguments': {'file': 'references/r.png'}})
        self.assertTrue(reply['success'])
        value = json.loads(reply['contentItems'][0]['text'])
        self.assertGreater(value['focal_point']['centre'][0], .6)
        self.assertEqual(value['quiet_space']['mostly'], 'left')
        self.assertEqual(value['palette'][0]['role'], 'dominant'); self.assertEqual(len(value['suggested']['light_ground']), 2)
        self.assertTrue(any(c.get('role') == 'accent' and c['hex'].startswith(('C', 'D', 'B')) for c in value['palette']))
        self.assertEqual(reply['contentItems'][1]['type'], 'inputImage')

    def test_compare_sets_reference_beside_page(self):
        Image.new('RGB', (1333, 750), 'white').save(self.job / 'page.png')
        reply = self.tool.handle({'arguments': {'file': 'references/r.png', 'compare': 'page.png'}})
        self.assertTrue(reply['success'])
        self.assertEqual(json.loads(reply['contentItems'][0]['text'])['page'], 'page.png')
        self.assertEqual(reply['contentItems'][1]['type'], 'inputImage')

    def study(self, im, name='x.png'):
        im.save(self.job / name)
        reply = self.tool.handle({'arguments': {'file': name}})
        self.assertTrue(reply['success'])
        return json.loads(reply['contentItems'][0]['text']), reply

    def test_transparent_png_reads_as_white_page(self):
        im = Image.new('RGBA', (800, 600), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([500, 150, 750, 400], fill=(20, 60, 160, 255))
        value, _ = self.study(im)
        self.assertEqual(value['palette'][0]['hex'], 'FFFFFF')
        self.assertGreater(value['value_masses']['light'], .8)

    def test_flat_picture_has_no_busy_border_or_false_focus(self):
        # PIL edge filters copy the raw outer pixels; that used to make every border cell 'busy'.
        value, _ = self.study(Image.new('RGB', (1000, 600), (30, 90, 160)))
        self.assertEqual(value['quiet_space']['share'], 1.0)
        self.assertEqual(value['focal_point']['box'], [0.0, 0.0, 1.0, 1.0])

    def test_frame_or_mount_does_not_become_the_focus(self):
        im = Image.new('RGB', (600, 900), (225, 210, 180))  # light mount
        d = ImageDraw.Draw(im)
        d.rectangle([60, 0, 540, 899], fill=(120, 95, 60))  # painting
        d.rectangle([0, 0, 8, 899], fill=(10, 10, 10)); d.rectangle([591, 0, 599, 899], fill=(10, 10, 10))
        for k in range(0, 160, 10):  # a dark tree cluster low in the picture
            d.line([(250 + k, 520), (330 - k, 760)], fill=(20, 18, 15), width=5)
        value, _ = self.study(im)
        x, y, w, h = value['focal_point']['box']
        self.assertTrue(.2 < x + w / 2 < .8 and y + h / 2 > .5, value['focal_point'])
        cx, cy = value['focal_point']['centre']
        self.assertTrue(x <= cx <= x + w and y <= cy <= y + h)

    def test_mass_study_separates_low_key_values_and_slide_text(self):
        # A low-key picture: fixed 85/170 cuts would show two values only.
        im = Image.new('L', (420, 300), 40)
        ImageDraw.Draw(im).rectangle([0, 0, 420, 120], fill=110)
        ImageDraw.Draw(im).ellipse([180, 60, 260, 140], fill=160)
        self.assertEqual(len(design_study.notan(im, im.size).getcolors()), 3)
        # A white slide: a paragraph of thin text should read as a grey block, not vanish into the page.
        page = Image.new('L', (420, 236), 255)
        d = ImageDraw.Draw(page)
        for y in range(60, 120, 8):
            for x in range(30, 220, 6):
                d.line([(x, y), (x + 3, y)], fill=60)
        d.rectangle([260, 160, 380, 175], fill=40)
        masses = design_study.notan(page, page.size).convert('L')
        self.assertLess(masses.getpixel((120, 90)), 200)
        self.assertEqual(masses.getpixel((380, 30)), 235)

    def test_dark_red_accent_on_dark_olive_and_ink_on_dark_slide(self):
        im = Image.new('RGB', (900, 600), (67, 70, 60))
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 900, 200], fill=(120, 120, 106))
        d.rectangle([600, 420, 760, 520], fill=(111, 41, 35))  # dark red tablecloth, 58 RGB from the olive
        palette, _ = self.study(im)
        self.assertTrue(any(c['hex'] == '6F2923' and c['role'] == 'accent' for c in palette['palette']), palette)
        slide = Image.new('RGB', (1280, 720), 'black')
        d = ImageDraw.Draw(slide)
        for y in range(200, 420, 40):
            d.rectangle([100, y, 700, y + 4], fill="white")  # thin lines of white type
        value, _ = self.study(slide, 'dark.png')
        self.assertTrue(any(c.get('role') == 'ink' and c['lightness'] > .8 for c in value['palette']), value)

    def test_odd_formats_and_extreme_sizes(self):
        Image.open(self.job / 'references' / 'r.png').convert('CMYK').save(self.job / 'c.jpg')
        Image.open(self.job / 'references' / 'r.png').convert('P').save(self.job / 'p.gif')
        Image.new('LA', (40, 30), (90, 255)).save(self.job / 'tiny.png')
        for name in ('c.jpg', 'p.gif', 'tiny.png'):
            self.assertTrue(self.tool.handle({'arguments': {'file': name}})['success'], name)
        _, reply = self.study(Image.new('RGB', (300, 3000), 'white'), 'tall.png')
        sheet = Image.open(io.BytesIO(base64.b64decode(reply['contentItems'][1]['imageUrl'].split(',', 1)[1])))
        self.assertLessEqual(sheet.height, 700)  # a scroll or long poster stays a readable sheet

    def test_rejects_paths_outside_the_task(self):
        reply = self.tool.handle({'arguments': {'file': '../../etc/hosts'}})
        self.assertFalse(reply['success'])

    def test_migrate_uses_advisor_context_and_preserves_receipt(self):
        from unittest.mock import patch
        import design_prompts
        style = {'register': 'expressive', 'colors': {'background': '112233'}}
        brief = {'feeling': 'curiosity', 'visual_direction': {'register': 'expressive'}}
        answer = {'model': 'fake', 'adapter': 'agy_cli', 'structured': synthesis_answer()}
        args = {'file': 'references/r.png', 'page_job': 'Locate the sample', 'content': 'Two samples'}
        for valid in (True, False):
            with self.subTest(valid=valid):
                for file, value in [('deck-style.json', style), ('design-brief.json', brief)]:
                    (self.job / file).write_text(json.dumps(value) if valid else '{invalid')
                with patch('claude_vision.available', return_value=True), \
                        patch('claude_vision.ask', return_value=answer) as ask, \
                        patch('design_prompts.build_advisor_prompt', wraps=design_prompts.build_advisor_prompt) as build:
                    reply = self.tool.handle({'arguments': {'migrate': args}})
                build.assert_called_once_with(args['page_job'], args['content'], deck_style=style if valid else None,
                                              director_brief=brief if valid else None)
                self.assertEqual('curiosity' in ask.call_args.args[1], valid)
                self.assertEqual('112233' in ask.call_args.args[1], valid)
                self.assertIs(ask.call_args.args[3], self.tool.SYNTHESIS_SCHEMA)
                result = json.loads(reply['contentItems'][0]['text'])
                self.assertEqual(result['recipes'], answer['structured']['recipes'])
                self.assertEqual(json.loads((self.job / self.tool.RECEIPTS).read_text())[args['file']], result)

    def test_asset_check_displays_the_actual_crop_at_the_intended_width(self):
        tool = self.tool
        request = {'file': 'references/r.png', 'detail': 'the thin dark lines', 'crop': [.5, 0, 0, 0], 'width': 320}
        reply = tool.handle({'arguments': {'asset_check': request}})
        self.assertTrue(reply['success'])
        value = json.loads(reply['contentItems'][0]['text'])
        self.assertEqual(value['source_pixels'], [600, 675])
        self.assertEqual(value['preview_pixels'], [320, 360])
        preview = reply['contentItems'][1]['imageUrl'].split(',', 1)[1]
        with Image.open(io.BytesIO(base64.b64decode(preview))) as image:
            self.assertEqual(image.size, (320, 360))
        for invalid in ({'file': '../../etc/hosts'}, {'crop': [.5, 0, .5, 0]}):
            self.assertFalse(tool.handle({'arguments': {'asset_check': {**request, **invalid}}})['success'])


if __name__ == '__main__':
    unittest.main()
