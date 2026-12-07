import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import wave_author as wa
import user_pages
from conversation import RevisionPending, TaskPaused

fixtures = importlib.import_module('test-slide-assembler')
from candidate_save import reference_digests


def save_json(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data))


def png(color):
    stream = io.BytesIO()
    Image.new('RGB', (120, 80), color).save(stream, 'PNG')
    return stream.getvalue()


class WaveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job = Path(temp.name)
        self.blank = fixtures.SKILL/'assets/blank.pptx'
        self.inputs = []
        self.calls = []
        self.call_lock = threading.Lock()
        self.green = png('green')
        self.rich = fixtures.rich_page()

    def run_job(self, count, **kw):
        opts = dict(outline={'slides': [{'id': f's{i}'} for i in range(1, count+1)]},
                    base_prompt='', author_builder=None, reporter=None, slide_runner=self.worker)
        opts.update(kw)
        cfg = {'blank': self.blank, **opts.pop('cfg', {})}
        return wa.run_wave_authoring(opts.pop('run', None), cfg, {'pages': count},
                                     self.job, {}, **opts)

    def worker(self, **kw):
        p, folder = kw['page'], kw['slide_dir']
        with self.call_lock:
            self.inputs.append(kw)
            self.calls.append(p)
        self.assertTrue(kw['seed_pptx'].is_relative_to(folder))
        self.assertEqual(len(fixtures.native_pages(kw['seed_pptx'].read_bytes())), 1)
        out = folder/'exports'
        out.mkdir(exist_ok=True)
        dest = out/'worker.pptx'
        dest.write_bytes(self.rich)
        preview = out/'render.png'
        preview.write_bytes(self.green)
        return dict(pptx=dest, png=preview, thread_id=f'thread-{p}')

    def state(self):
        return json.loads((self.job/'waves/state.json').read_bytes())

    def test_plan_director_cap_and_gaps(self):
        for n, expected in [(5, [3, 2]), (6, [3, 3]), (7, [4, 3]), (8, [4, 4])]:
            pages = list(range(n, 0, -1))
            brief = dict(production_waves=[None, dict(name='创作', pages=pages+[1, 1, 0, True, '9'],
                                                       goal='主题', cohesion_note='留白')])
            waves = wa.plan_waves(n+2, brief, max_stage_pages=9)
            self.assertEqual([len(w['pages']) for w in waves], expected+[2])
            self.assertEqual([p for w in waves for p in w['pages']], pages+[n+1, n+2])
            self.assertEqual(waves[0], dict(stage=1, name='创作 (1/2)', pages=pages[:expected[0]],
                                            goal='主题', cohesion_note='留白'))
        result = wa.plan_waves(7, {'production_waves': [{'pages': [2, 5]}, {'pages': [5, 4, 4]}]})
        self.assertEqual([w['pages'] for w in result], [[2, 5], [4], [1], [3], [6, 7]])

    def test_fallback_and_cap_bounds(self):
        for count in range(1, 51):
            for cap in (-2, 1, 2, 3, 4, 12):
                waves = wa.plan_waves(count, max_stage_pages=cap)
                self.assertEqual([p for w in waves for p in w['pages']], list(range(1, count+1)))
                self.assertTrue(all(1 <= len(w['pages']) <= min(4, max(1, cap)) for w in waves))
        self.assertEqual(wa.plan_waves(2)[0]['name'], '开局与核心')
        self.assertEqual([w['pages'] for w in wa.plan_waves(12)], [[1, 2], [3, 4, 5], [6, 7, 8], [9, 10], [11, 12]])
        roles = [{'page': 5, 'role': 'opener'}, {'page': 7, 'role': 'closing'}]
        self.assertEqual([w['pages'] for w in wa.plan_waves(7, {'page_blueprint': roles})],
                         [[1, 2], [3, 4], [5, 6], [7]])
        for count, cap in [(True, 4), (0, 4), (51, 4), (2, True), (2, '3')]:
            with self.assertRaises(ValueError):
                wa.plan_waves(count, max_stage_pages=cap)

    def test_revision_text_and_structured_priority(self):
        done = {1, 2, 3, 4}
        for text, pages in [('第 2、1 页；Slide 3，Page 4，P02', [1, 2, 3, 4]),
                            ('visual-edits\npage 2\nP1', [1, 2]),
                            ('2026 项目 ABP2 和 P3ABC', []), ('第2页 换字体', []),
                            ('P2 and P5', []), ('whole deck Page 1', []), ('修改标题', [])]:
            self.assertEqual(wa.route_user_revision(text, 6, done),
                             {'scope': 'pages' if pages else 'deck', 'pages': pages})
        body = '[RICKPPT_VISUAL_EDITS_V1]\n'+json.dumps({'changes': [{'page': 3, 'pageTitle': 'outline'}]})+'\npage 2'
        self.assertEqual(wa.route_user_revision(body, 5, done), {'scope': 'pages', 'pages': [3]})

    def test_context_and_scoped_paths(self):
        data = wa.graft_single_slide(wa.init_master_skeleton(fixtures.BLANK, 6), self.rich, 2)
        for n in (2, 1, 4, 3, 5):
            (self.job/f'{n}.png').write_bytes(self.green)
        finished = {p: self.job/f'{p}.png' for p in (2, 1, 5, 3, 4)}
        wave = dict(stage=3, name='尾声', pages=[6], goal='收束', cohesion_note='延用色调')
        folder = self.job/'waves'
        context = wa.build_wave_context(self.job, data, finished, wave, folder)
        self.assertEqual(context['finished_pages'], [1, 2, 3, 4, 5])
        self.assertEqual([r['page'] for r in context['used_media']], [2])
        self.assertEqual(json.loads((folder/'wave-03-context.json').read_bytes()), context)
        with Image.open(self.job/context['contact_sheet']) as image:
            self.assertEqual((image.format, image.size), ('JPEG', (1600, 512)))
        self.assertIsNone(wa.build_wave_context(self.job, data, {}, wave, folder)['contact_sheet'])
        (self.job/'link').symlink_to(self.job/'1.png')
        (self.job/'linkdir').symlink_to(folder, target_is_directory=True)
        for images, dest in [({1: self.job/'link'}, folder), ({}, self.job/'linkdir'),
                             ({1: self.job.parent/'outside.png'}, folder), ({}, self.job/'../outside')]:
            with self.assertRaises(ValueError):
                wa.build_wave_context(self.job, data, images, wave, dest)

    def test_merge_rewrites_evidence_and_real_guard_detects_every_file(self):
        folders = {p: self.job/'waves'/f'p{p:02d}' for p in (1, 2)}
        save_json(self.job/'outline.json', {'slides': [{'id': 'intro'}, {'id': 'body'}]})
        save_json(self.job/'decision-plan.json', {'task': {'style': 'test'}, 'references': [{'id': 'ORIGINAL'}]})
        paths = {}
        for page, folder in folders.items():
            refs, receipts, sources = [], {}, {}
            for idx, cat in enumerate(('pinterest', 'design-web', 'browse'), 1):
                rid = f'R{idx}'
                name = f'references/{cat}/deep/same.png'
                source = folder/name
                source.parent.mkdir(parents=True)
                source.write_bytes(png((page, idx, 0)))
                refs.append(dict(id=rid, evidence=name, source=name, applications=[{'pages': ['local'], 'ref_id': rid}]))
                receipts[name] = dict(reference=name, status='reviewed')
                sources[rid] = name
                paths[(page, cat)] = source
            save_json(folder/'decision-plan.json', dict(references=refs,
                      page_recipes=[dict(page_id='local', reference_ids=['R1'])]))
            save_json(folder/'design-study/migrate.json', receipts)
            save_json(folder/'design-study/synthesis.json', dict(references=receipts, sources=sources,
                      page_recipes=[dict(page=1, parts_used=[{'ref_id': 'R1'}])]))
        existing = self.job/'references/pinterest/wave-p02/deep/same.png'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b'previous')
        result = wa.merge_slide_study_artifacts(self.job, folders)
        self.assertEqual(result, dict(copied_references=6, merged_receipts=6, merged_recipes=4))
        self.assertEqual(existing.read_bytes(), b'previous')
        guard = reference_digests(self.job)
        for (page, cat), src in paths.items():
            found, = guard[hashlib.sha256(src.read_bytes()).hexdigest()]
            self.assertTrue(found.startswith(f'references/{cat}/wave-p{page:02d}/deep/same'))
        def read(name):
            return json.loads((self.job/name).read_bytes())
        plan, syn, mig = map(read, ('decision-plan.json', 'design-study/synthesis.json', 'design-study/migrate.json'))
        self.assertEqual(plan['task'], {'style': 'test'})
        self.assertEqual(plan['page_recipes'], [dict(page_id='intro', reference_ids=['P01_R1']),
                                                dict(page_id='body', reference_ids=['P02_R1'])])
        self.assertEqual(len(plan['references']), 7)
        for ref in plan['references'][1:]:
            self.assertTrue((self.job/ref['evidence']).is_file())
            self.assertEqual(ref['evidence'], syn['sources'][ref['id']])
            self.assertIn(ref['evidence'], mig)
            self.assertEqual(ref['applications'][0]['ref_id'], ref['id'])
            self.assertEqual(ref['applications'][0]['pages'], ['intro' if ref['id'].startswith('P01') else 'body'])
        self.assertEqual([(r['page'], r['parts_used'][0]['ref_id']) for r in syn['page_recipes']],
                         [(1, 'P01_R1'), (2, 'P02_R1')])
        self.assertEqual(wa.merge_slide_study_artifacts(self.job, folders)['copied_references'], 0)
        self.assertEqual(read('decision-plan.json'), plan)
        (folders[1]/'references/browse/sub').symlink_to(self.job.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            wa.merge_slide_study_artifacts(self.job, folders)

    def test_parallel_barrier_and_immediate_publication(self):
        entered = threading.Barrier(4)
        first_published = threading.Event()
        published, checkpoints = [], []
        self.addCleanup(first_published.set)
        save_json(self.job/'request.json', {'pages': 5})
        (self.job/'assets').mkdir()
        (self.job/'assets/p.png').write_bytes(self.green)

        def work(**kw):
            page = kw['page']
            if page <= 4:
                entered.wait(4)
                if page != 3:
                    self.assertTrue(first_published.wait(4))
            else:
                self.assertEqual(set(published), {1, 2, 3, 4})
                self.assertTrue((kw['slide_dir']/kw['wave_context']['contact_sheet']).is_file())
                self.assertEqual(kw['wave_context']['finished_pages'], [1, 2, 3, 4])
            self.assertEqual((kw['slide_dir']/'assets/p.png').read_bytes(), self.green)
            return self.worker(**kw)

        def publish(page, master_bytes, png_bytes):
            self.assertEqual(png_bytes, self.green)
            self.assertEqual(master_bytes, (self.job/'waves/master.pptx').read_bytes())
            published.append(page)
            if page == 3:
                first_published.set()
        brief = {'production_waves': [{'pages': [1, 2, 3, 4]}, {'pages': [5]}]}
        out = self.run_job(5, director_brief=brief, slide_runner=work, publish_page=publish,
                           on_checkpoint=lambda: checkpoints.append(self.state()))
        self.assertEqual(published[0], 3)
        self.assertEqual(out['completed_pages'], [1, 2, 3, 4, 5])
        self.assertEqual(len(checkpoints), 5)
        data = (self.job/out['delivery_path']).read_bytes()
        fixtures.validated(self, data)
        self.assertEqual(json.loads((self.job/'delivery.json').read_bytes()),
                         dict(path=out['delivery_path'], sha256=hashlib.sha256(data).hexdigest(), source='wave_author'))

    def test_peer_failure_resume_and_corruption(self):
        barrier = threading.Barrier(2)
        def work(**kw):
            barrier.wait(4)
            if kw['page'] == 2:
                raise ValueError('bad chart')
            return self.worker(**kw)
        with self.assertRaisesRegex(RuntimeError, 'P02: bad chart'):
            self.run_job(3, slide_runner=work)
        rows = self.state()['pages']
        self.assertEqual([row['status'] for row in rows.values()], ['done', 'failed', 'pending'])
        self.assertEqual(rows['2']['error'], 'bad chart')
        sentinel = self.job/'waves/p01/exports/untouched'
        sentinel.write_text('previous')
        result = self.run_job(3)
        self.assertEqual(result['reused_pages'], [1])
        self.assertEqual(self.calls, [1, 2, 3])
        self.assertEqual(sentinel.read_text(), 'previous')
        (self.job/self.state()['pages']['2']['pptx']).write_bytes(b'corrupt')
        result = self.run_job(3)
        self.assertEqual(result['reused_pages'], [1, 3])
        self.assertEqual(self.calls[-1], 2)
        self.assertEqual(self.inputs[-1]['prior_thread_id'], 'thread-2')

    def test_pause_waits_for_cooperative_peer_and_preserves_checkpoint(self):
        started, exited, late_write = threading.Event(), threading.Event(), threading.Event()
        cancel = []
        def work(**kw):
            if kw['page'] == 2:
                cancel.append(kw['cancel_event'])
                started.set()
                try:
                    kw['cancel_event'].wait(5)
                    time.sleep(0.05)
                finally:
                    exited.set()
                return None
            self.assertTrue(started.wait(3))
            return self.worker(**kw)
        def pause():
            raise TaskPaused('pause now')
        with self.assertRaisesRegex(TaskPaused, 'pause now'):
            self.run_job(3, slide_runner=work, on_checkpoint=pause)
        self.assertTrue(cancel[0].is_set())
        self.assertTrue(exited.is_set())
        self.assertFalse(late_write.is_set())
        self.assertEqual(self.state()['pages']['1']['status'], 'done')
        self.assertEqual(self.run_job(3)['reused_pages'], [1])

    def test_poll_can_pause_while_no_worker_finishes(self):
        started, stopped = threading.Event(), threading.Event()
        def work(**kw):
            started.set()
            kw['cancel_event'].wait(4)
            stopped.set()
        def poll():
            if started.is_set():
                raise TaskPaused('poll pause')
        with self.assertRaisesRegex(TaskPaused, 'poll pause'):
            self.run_job(1, run=SimpleNamespace(conversation=SimpleNamespace(poll=poll)), slide_runner=work)
        self.assertTrue(stopped.wait(1))
        self.assertEqual(self.state()['pages']['1']['status'], 'pending')

    def test_revision_preserves_body_and_prior_thread(self):
        body = '第 2 页缩小标题\n\n保留第二段'
        visual = '[RICKPPT_VISUAL_EDITS_V1]\n'+json.dumps({'changes': [{'page': 1, 'pageTitle': 'outline'}]})+'\nPage 3'
        host = 'A user modification request for the presentation follows. Incorporate it into the current work, update relevant source/outline/scene/export evidence, and keep prior versions. '
        messages = [dict(id='chat', changes_input=False, text='all slides'),
                    dict(id='first', changes_input=True, text=host+'\n\n'+body),
                    dict(id='second', changes_input=True, body=visual)]
        journal = SimpleNamespace(pending_messages=lambda: messages)
        run = SimpleNamespace(conversation=SimpleNamespace(journal=journal))
        self.run_job(3, run=run)
        revisions = [kv for kv in self.inputs if 'revision_notes' in kv]
        self.assertEqual([(r['page'], r['prior_thread_id'], r['revision_notes']) for r in revisions],
                         [(2, 'thread-2', body), (1, 'thread-1', visual)])
        self.assertEqual(self.run_job(3, run=run)['reused_pages'], [1, 2, 3])
        self.assertEqual(len(self.inputs), 5)

    def test_global_and_truncated_host_revisions_stop(self):
        message = dict(id='x', changes_input=True, text='A user modification request for the presentation follows. Page 1')
        run = SimpleNamespace(conversation=SimpleNamespace(journal=SimpleNamespace(pending_messages=lambda: [message])))
        for body in (None, 'P3 修改标题', '全套换配色'):
            if body:
                message['body'] = body
            with self.assertRaises(RevisionPending):
                self.run_job(3, run=run)
            self.assertEqual(self.state()['pages']['3']['status'], 'pending')
            self.assertEqual(len(self.calls), 2)

    def test_lock_before_graft_after_unify_and_resume(self):
        original = wa.init_master_skeleton(fixtures.BLANK, 2)
        locked = wa.graft_single_slide(original, fixtures.rich_page('User version', 'red'), 1)
        lock_png = png('red')
        def locks():
            return [dict(artifact=locked, pages=[1])], [dict(page=1, png=lock_png)]
        def unify(master_path, overview_image, locked_pages, waves):
            with Image.open(overview_image) as image:
                self.assertEqual(image.size, (800, 256))
            self.assertEqual(locked_pages, {1})
            self.assertEqual(user_pages.fingerprint(master_path.read_bytes(), 1), user_pages.fingerprint(locked, 1))
            master_path.write_bytes(original)
            return master_path
        messages = [dict(id='skip', changes_input=True, body='P1 修改标题')]
        run = SimpleNamespace(conversation=SimpleNamespace(journal=SimpleNamespace(pending_messages=lambda: messages)))
        callback, publish = Mock(side_effect=unify), Mock()
        result = self.run_job(2, load_locks=locks, unify_runner=callback, publish_page=publish, run=run)
        self.assertEqual(result['locked_pages_preserved'], [1])
        self.assertCountEqual(self.calls, [1, 2])
        data = (self.job/result['delivery_path']).read_bytes()
        fixtures.validated(self, data)
        self.assertEqual(user_pages.fingerprint(data, 1), user_pages.fingerprint(locked, 1))
        self.assertEqual(user_pages.fingerprint(data, 2), user_pages.fingerprint(original, 2))
        for call in publish.call_args_list:
            if call.kwargs['page'] == 1:
                self.assertEqual(call.kwargs['png_bytes'], lock_png)
        result = self.run_job(2, load_locks=locks, unify_runner=callback, run=run)
        self.assertEqual(result['reused_pages'], [1, 2])
        self.assertTrue(self.state()['unify_done'])
        callback.assert_called_once()

    def test_default_canvas_publication_and_lock_transport(self):
        canvas = SimpleNamespace(root=self.job/'canvas-host', offer=Mock())
        reporter = SimpleNamespace(canvas=canvas, pending={}, event=Mock(), flush=Mock(), send=Mock(return_value={'locks': []}))
        wa.run_wave_authoring(None, dict(blank=self.blank), dict(id='job', pages=1, lease='fixture'),
                              self.job, {}, outline={}, base_prompt='', author_builder=None,
                              reporter=reporter, slide_runner=self.worker)
        reporter.flush.assert_called_once()
        canvas.offer.assert_called_once()
        page, sha, raw = canvas.offer.call_args.args
        self.assertEqual((page, raw), (1, self.green))
        self.assertEqual((canvas.root/'raw-blobs'/sha).read_bytes(), (self.job/'waves/master.pptx').read_bytes())
        root, path = reporter.pending[1]
        self.assertEqual((root/path).read_bytes(), self.green)
        self.assertTrue(any('action=locks' in c.args[1] for c in reporter.send.call_args_list))

    def test_resume_replays_interrupted_publication(self):
        with self.assertRaises(TaskPaused):
            self.run_job(1, publish_page=Mock(side_effect=TaskPaused('pause during offer')))
        self.assertEqual(self.state()['pages']['1']['status'], 'done')
        publish = Mock()
        out = self.run_job(1, publish_page=publish)
        self.assertEqual(self.calls, [1])
        self.assertEqual(out['reused_pages'], [1])
        publish.assert_called_once()
        self.assertEqual(publish.call_args.kwargs['png_bytes'], self.green)
        self.assertFalse(self.state()['pages']['1']['publish_pending'])

    def test_new_lock_during_unification_with_optional_preview(self):
        lock = []
        locked = wa.graft_single_slide(fixtures.BLANK, fixtures.rich_page('New edit', 'red'), 1)
        def work(**kw):
            result = self.worker(**kw)
            return {**result, 'png': None}
        def unify(**kw):
            self.assertTrue(kw['overview_image'].is_file())
            self.assertEqual(kw['locked_pages'], set())
            lock.append(dict(artifact=locked, pages=[1]))
            return fixtures.BLANK
        out = self.run_job(1, slide_runner=work, unify_runner=unify, load_locks=lambda: (lock[:], []))
        result = (self.job/out['delivery_path']).read_bytes()
        self.assertEqual(user_pages.fingerprint(result, 1), user_pages.fingerprint(locked, 1))

    def test_failed_unification_leaves_committed_master_and_retries(self):
        seen = []
        def bad(master_path, **unused):
            seen.append(master_path.read_bytes())
            master_path.write_bytes(b'partial')
            raise RuntimeError('unify failed')
        with self.assertRaisesRegex(RuntimeError, 'unify failed'):
            self.run_job(1, unify_runner=bad)
        self.assertFalse(self.state()['unify_done'])
        self.assertEqual((self.job/'waves/master.pptx').read_bytes(), seen[0])
        out = self.run_job(1, unify_runner=lambda **kw: kw['master_path'].read_bytes())
        self.assertEqual(out['reused_pages'], [1])
        self.assertEqual(self.calls, [1])
        self.assertTrue(self.state()['unify_done'])

    def test_user_edit_changes_only_chart_workbook_at_same_path(self):
        overlays = []
        expected = {}
        def unify(master_path, **unused):
            deck = master_path.read_bytes()
            files = fixtures.parts(deck)
            name, = [n for n in files if n.startswith('ppt/embeddings/p02-')]
            book = fixtures.parts(files[name])
            sheet = 'xl/worksheets/sheet1.xml'
            self.assertIn(b'>7<', book[sheet])
            book[sheet] = book[sheet].replace(b'>7<', b'>9<')
            files[name] = fixtures.packed(book)
            edited = fixtures.packed(files)
            overlays.append(dict(artifact=edited, pages=[2]))
            expected.update({1: user_pages.fingerprint(deck, 1), 2: user_pages.fingerprint(edited, 2)})
            return deck
        out = self.run_job(2, load_locks=lambda: (list(overlays), []), unify_runner=unify)
        result = (self.job/out['delivery_path']).read_bytes()
        fixtures.validated(self, result)
        self.assertEqual({p: user_pages.fingerprint(result, p) for p in (1, 2)}, expected)

    def test_no_worker_and_unsafe_worker_output(self):
        with self.assertRaisesRegex(NotImplementedError, '^Provide slide_runner callback$'):
            self.run_job(1, slide_runner=None)
        def work(**kw):
            dest = kw['slide_dir']/'link.pptx'
            dest.symlink_to(self.blank)
            return dict(pptx=dest)
        with self.assertRaisesRegex(RuntimeError, 'symlink'):
            self.run_job(1, slide_runner=work)
        self.assertEqual(self.state()['pages']['1']['status'], 'failed')

    def test_sol_r1_blockers_regression(self):
        import io, zipfile
        from progressive_canvas import ProgressiveCanvas
        import wave_workflow as ww

        # Blocker #1: merge_slide_study_artifacts merges worker ready assets into main decision-plan.json
        save_json(self.job/'outline.json', {'slides': [{'id': 's1', 'title': 'A'}, {'id': 's2', 'title': 'B'}]})
        save_json(self.job/'decision-plan.json', {
            'pages': [
                {'id': 's1', 'assets': [{'route': 'web_import', 'kind': 'documentary', 'status': 'planned', 'file': None, 'origin': 'planned'}]},
                {'id': 's2', 'assets': [{'route': 'none'}]},
            ],
            'references': [],
        })
        p1 = self.job/'waves/p01'
        (p1/'assets').mkdir(parents=True)
        (p1/'assets/hero.png').write_bytes(self.green)
        save_json(p1/'decision-plan.json', {
            'pages': [{'id': 's1', 'assets': [{'route': 'web_import', 'kind': 'documentary', 'status': 'ready', 'file': 'assets/hero.png', 'origin': 'https://example.org/h.png'}]}],
        })
        wa.merge_slide_study_artifacts(self.job, {1: p1})
        merged_plan = json.loads((self.job/'decision-plan.json').read_bytes())
        a1 = merged_plan['pages'][0]['assets'][0]
        self.assertEqual(a1['status'], 'ready')
        self.assertEqual(a1['file'], 'assets/wave-p01/hero.png')
        self.assertEqual((self.job/a1['file']).read_bytes(), self.green)

        # Blocker #2: page-scoped revision marks journal message applied & global replan invalidates restore
        class FakeJournal:
            def __init__(self):
                self.state = {'input_revision': 1, 'inbox': {
                    'm1': {'id': 'm1', 'changes_input': True, 'state': 'accepted', 'body': '第 1 页放大标题'},
                }}
            def pending_messages(self):
                return [m for m in self.state['inbox'].values() if m['state'] == 'accepted']
            def begin_delivery(self, ident, req_id, thread_id):
                self.state['inbox'][ident].update(state='delivering', delivery={'request_id': req_id, 'thread_id': thread_id})
            def acknowledge_message(self, ident, *, request_id=None):
                self.state['inbox'][ident]['state'] = 'acknowledged'
            def mark_applied(self, ids, workspace, *, artifacts):
                for ident in ids:
                    assert (Path(workspace)/artifacts[0]).is_file()
                    self.state['inbox'][ident]['state'] = 'applied'

        fj = FakeJournal()
        flushed = []
        conv = SimpleNamespace(journal=fj, flush=lambda force=False: flushed.append(force))
        run_obj = SimpleNamespace(journal=fj, conversation=conv)
        out1 = self.run_job(2, run=run_obj, outline={'slides': [{'id': 's1', 'title': 'A'}, {'id': 's2', 'title': 'B'}]})
        self.assertEqual(fj.state['inbox']['m1']['state'], 'applied')
        self.assertTrue(flushed)
        self.assertEqual(out1['completed_pages'], [1, 2])
        # Same page count, changed outline -> must NOT reuse old completed pages
        out2 = self.run_job(2, run=run_obj, outline={'slides': [{'id': 's1', 'title': 'NEW'}, {'id': 's2', 'title': 'NEW2'}]})
        self.assertEqual(out2['reused_pages'], [])
        # Same outline, incremented input_revision with no pending page revision -> must NOT reuse
        fj.state['input_revision'] = 2
        out3 = self.run_job(2, run=run_obj, outline={'slides': [{'id': 's1', 'title': 'NEW'}, {'id': 's2', 'title': 'NEW2'}]})
        self.assertEqual(out3['reused_pages'], [])

        # Blocker #5b: locked page restoration succeeds even when unify modifies shared ppt/tableStyles.xml
        locked_overlay = []
        expected_fp = {}
        def unify_touch_table(master_path, **unused):
            deck = master_path.read_bytes()
            locked_overlay.append(dict(artifact=deck, pages=[1]))
            expected_fp[1] = user_pages.fingerprint(deck, 1)
            files = fixtures.parts(deck)
            files['ppt/tableStyles.xml'] = files['ppt/tableStyles.xml'].replace(b'def="{', b'def="{0000') if b'def="{' in files.get('ppt/tableStyles.xml', b'') else b'<a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" def="{11111111-1111-1111-1111-111111111111}"/>'
            return fixtures.packed(files)
        fj.state['input_revision'] = 3
        out4 = self.run_job(2, run=run_obj, load_locks=lambda: (list(locked_overlay), []), unify_runner=unify_touch_table)
        self.assertEqual(user_pages.fingerprint((self.job/out4['delivery_path']).read_bytes(), 1), expected_fp[1])

        # Blocker #3: ProgressiveCanvas never regresses from newer master M3 to older master M2
        blob_root = self.job/'canvas-blobs'
        (blob_root/'raw-blobs').mkdir(parents=True)
        m2 = wa.init_master_skeleton(fixtures.BLANK, 2)
        m3 = wa.graft_single_slide(m2, fixtures.rich_page('v2', 'green'), 1)
        s2, s3 = hashlib.sha256(m2).hexdigest(), hashlib.sha256(m3).hexdigest()
        (blob_root/'raw-blobs'/s2).write_bytes(m2)
        (blob_root/'raw-blobs'/s3).write_bytes(m3)
        manifests = []
        def fake_send(cfg, path, body=None, lease=None):
            if 'action=manifest' in path:
                manifests.append(json.loads(body.decode()))
                return {'ok': True}
            if 'action=locks' in path or 'locks' in path:
                return {'ok': True, 'locks': [], 'headSha': ''}
            return {'ok': True}
        pc = ProgressiveCanvas({}, {'id': 't1', 'lease': 'l1'}, blob_root, fake_send)
        pc.pending = {1: (s3, self.green), 2: (s2, self.green)}
        pc.latest_sha = s3
        pc.synchronize()
        self.assertEqual(len(manifests), 1)
        self.assertEqual(manifests[0]['sha256'], s3)
        self.assertEqual(manifests[0]['readyPages'], [1, 2])
        self.assertEqual(pc.pending, {})

        # Blocker #4: single-slide copyright guard catches reference embedded under ppt/images/
        ref_file = self.job/'references/pinterest/secret.png'
        ref_file.parent.mkdir(parents=True, exist_ok=True)
        secret_bytes = png((99, 12, 34))
        ref_file.write_bytes(secret_bytes)
        bad_parts = fixtures.parts(fixtures.BLANK)
        bad_parts['ppt/images/secret.png'] = secret_bytes
        ct_root = fixtures.E.fromstring(bad_parts['[Content_Types].xml'])
        fixtures.child(ct_root, fixtures.CT, 'Default', Extension='png', ContentType='image/png')
        bad_parts['[Content_Types].xml'] = ct_root
        s1_rels = fixtures.E.fromstring(bad_parts['ppt/slides/_rels/slide1.xml.rels'])
        fixtures.child(s1_rels, fixtures.PR, 'Relationship', Id='rIdSecret', Type=fixtures.R + '/image', Target='../images/secret.png')
        bad_parts['ppt/slides/_rels/slide1.xml.rels'] = s1_rels
        bad_pptx = p1/'exports/bad.pptx'
        bad_pptx.parent.mkdir(parents=True, exist_ok=True)
        bad_pptx.write_bytes(fixtures.packed(bad_parts))
        plugin_root = Path(__file__).resolve().parents[1]/'pptx-agent'
        with self.assertRaisesRegex(ValueError, 'Copyrighted reference image embedded'):
            ww._check_worker_slide_guards({'plugin': str(plugin_root)}, p1, bad_pptx, self.job)

        # Blocker #8: _safe_copy_file rejects symlinked parent directory escaping slide_dir
        outside = self.job.parent/'escaped-dir'
        outside.mkdir(exist_ok=True)
        (self.job/'src.txt').write_text('hello')
        sym_parent = p1/'linked-parent'
        sym_parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            ww._safe_copy_file(self.job/'src.txt', sym_parent/'out.txt', src_root=self.job, dst_root=p1)
        self.assertFalse((outside/'out.txt').exists())

        # Blocker #6: unify_runner ignores stale exports/wave-unified.pptx using a fresh path
        stale = self.job/'exports/wave-unified.pptx'
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_bytes(b'stale-garbage')
        prompts_seen = []
        class DummyRun:
            def phase(self, name, prompt, **kw):
                prompts_seen.append(prompt)
                return ('ok', 'thr-unify')
        # Verify prompt never targets plain exports/wave-unified.pptx when unique out_rel is passed
        up = ww._unify_prompt(master_rel='waves/pre-unify.pptx', overview_rel='waves/all.jpg',
                              locked_pages=set(), waves=[{'stage': 1, 'pages': [1]}],
                              page_count=1, skill=plugin_root/'skills/pptx/SKILL.md',
                              out_rel='exports/wave-unified-abcd1234.pptx')
        self.assertIn('exports/wave-unified-abcd1234.pptx', up)
        self.assertNotIn('`exports/wave-unified.pptx`', up)

    def test_sol_r2_blockers_regression(self):
        import copy
        from image_qa_broker import ImageQABroker, SharedImageQuota
        from progressive_canvas import ProgressiveCanvas
        import slide_assembler as sa
        import wave_workflow as ww

        # R2 #1: Real Journal.state returns deepcopy on every access; must still reach 'applied'
        class DeepCopyJournal:
            def __init__(self):
                self._state = {'input_revision': 1, 'inbox': {
                    'rev-1': {'id': 'rev-1', 'changes_input': True, 'state': 'accepted', 'body': '第 1 页换标题'},
                }}
            @property
            def state(self):
                return copy.deepcopy(self._state)
            def pending_messages(self):
                return [copy.deepcopy(m) for m in self._state['inbox'].values() if m['state'] == 'accepted']
            def begin_delivery(self, ident, req_id, thread_id):
                self._state['inbox'][ident].update(state='delivering', delivery={'request_id': req_id, 'thread_id': thread_id})
                return copy.deepcopy(self._state['inbox'][ident])
            def acknowledge_message(self, ident, *, request_id=None):
                self._state['inbox'][ident]['state'] = 'acknowledged'
                return copy.deepcopy(self._state['inbox'][ident])
            def mark_applied(self, ids, workspace, *, artifacts):
                for ident in ids:
                    assert self._state['inbox'][ident]['state'] == 'acknowledged'
                    self._state['inbox'][ident]['state'] = 'applied'

        dcj = DeepCopyJournal()
        run_obj = SimpleNamespace(journal=dcj, conversation=SimpleNamespace(journal=dcj, flush=lambda force=False: None))
        self.run_job(2, run=run_obj, outline={'slides': [{'id': 's1', 'title': 'A'}, {'id': 's2', 'title': 'B'}]})
        self.assertEqual(dcj._state['inbox']['rev-1']['state'], 'applied')

        # R2 #3: Stale prior slide PPTX rejected when revision produces no fresh file
        sd = self.job/'waves/p01'
        (sd/'exports').mkdir(parents=True, exist_ok=True)
        old_p = sd/'exports/slide-p01.pptx'
        old_p.write_bytes(fixtures.BLANK)
        snap = ww._snapshot_exports(sd)
        with self.assertRaisesRegex(ValueError, 'no fresh valid 1-slide PPTX'):
            ww._find_single_slide_pptx(sd, 1, expected_rel='exports/slide-p01-new12345.pptx', before_snapshot=snap)
        fresh_p = sd/'exports/slide-p01-new12345.pptx'
        fresh_p.write_bytes(fixtures.BLANK)
        found, raw = ww._find_single_slide_pptx(sd, 1, expected_rel='exports/slide-p01-new12345.pptx', before_snapshot=snap)
        self.assertEqual(found, fresh_p)
        self.assertEqual(raw, fixtures.BLANK)

        # R2 #4: Out-of-order seq offer (seq=3 published first, seq=2 arrives later) never regresses master
        blob_root = self.job/'canvas-r2'
        (blob_root/'raw-blobs').mkdir(parents=True, exist_ok=True)
        m2 = sa.init_master_skeleton(fixtures.BLANK, 2)
        m3 = sa.graft_single_slide(m2, fixtures.rich_page('newer', 'green'), 1)
        s2, s3 = hashlib.sha256(m2).hexdigest(), hashlib.sha256(m3).hexdigest()
        (blob_root/'raw-blobs'/s2).write_bytes(m2)
        (blob_root/'raw-blobs'/s3).write_bytes(m3)
        pushed = []
        def send(cfg, path, body=None, lease=None):
            if 'action=manifest' in path:
                pushed.append(json.loads(body.decode()))
            if 'locks' in path:
                return {'ok': True, 'locks': [], 'headSha': ''}
            return {'ok': True}
        pc = ProgressiveCanvas({}, {'id': 't2', 'lease': 'l2'}, blob_root, send)
        pc.poll = lambda: None
        pc.offer(1, s3, self.green, seq=3)
        pc.synchronize()
        pc.offer(2, s2, self.green, seq=2)
        pc.synchronize()
        self.assertEqual([m['sha256'] for m in pushed], [s3, s3])
        self.assertEqual(pushed[-1]['readyPages'], [1, 2])

        # R2 #5: Master p:clrMap change is preserved (not silently dropped by layout reuse)
        cm_parts = fixtures.parts(fixtures.BLANK)
        sm = fixtures.E.fromstring(cm_parts['ppt/slideMasters/slideMaster1.xml'])
        sm.find('p:clrMap', fixtures.NS).set('bg1', 'accent1')
        cm_parts['ppt/slideMasters/slideMaster1.xml'] = sm
        grafted = sa.graft_single_slide(sa.init_master_skeleton(fixtures.BLANK, 2), fixtures.packed(cm_parts), 1)
        gp = fixtures.parts(grafted)
        s1_r = fixtures.E.fromstring(gp['ppt/slides/_rels/slide1.xml.rels'])
        lt = next(r.get('Target') for r in s1_r if (r.get('Type') or '').endswith('/slideLayout'))
        lay_part = 'ppt/' + lt.lstrip('../')
        lay_r = fixtures.E.fromstring(gp[user_pages.relpart(lay_part)])
        mt = next(r.get('Target') for r in lay_r if (r.get('Type') or '').endswith('/slideMaster'))
        m_part = 'ppt/' + mt.lstrip('../')
        self.assertEqual(fixtures.E.fromstring(gp[m_part]).find('p:clrMap', fixtures.NS).get('bg1'), 'accent1')

        # R2 #6: Pinned pptx_bytes prevent post-scan disk tampering before accept()
        verified_slide = fixtures.rich_page('verified', 'green')
        tampered_slide = fixtures.rich_page('tampered', 'red')
        def pinned_worker(**kw):
            out = kw['slide_dir']/'exports/p.pptx'
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(tampered_slide)
            return {'pptx': out, 'pptx_bytes': verified_slide,
                    'pptx_sha256': hashlib.sha256(verified_slide).hexdigest()}
        dcj._state['input_revision'] = 9
        res = self.run_job(1, run=run_obj, slide_runner=pinned_worker, outline={'slides': [{'id': 's1', 'title': 'X'}]})
        final_bytes = (self.job/res['delivery_path']).read_bytes()
        self.assertIn(b'verified', fixtures.parts(final_bytes)['ppt/slides/slide1.xml'])
        self.assertNotIn(b'tampered', fixtures.parts(final_bytes)['ppt/slides/slide1.xml'])

        # R2 #7: Cancelled worker never writes back to parent trace/stages
        ev = threading.Event(); ev.set()
        parent = SimpleNamespace(stages=[], logs=[], threads=[], _state_lock=threading.Lock(),
                                 trace=SimpleNamespace(emit=lambda *a, **k: (_ for _ in ()).throw(AssertionError('wrote trace')),
                                                       flush=lambda **k: None))
        closed = []
        child = SimpleNamespace(stages=[{'name': 'late'}], logs=['x'], threads=['t'], trajectory=None,
                                trace=SimpleNamespace(close=lambda: closed.append(True)))
        ww._merge_worker_exec(parent, child, succeeded=False, cancel_event=ev)
        self.assertEqual(parent.stages, [])
        self.assertEqual(closed, [True])

        # R2 #8: SharedImageQuota caps total image generation across independent per-slide brokers
        quota = SharedImageQuota(4)
        d1, d2 = self.job/'qa1', self.job/'qa2'
        d1.mkdir(); d2.mkdir()
        b1 = ImageQABroker({'image_qa_max_images': 3}, d1, shared_quota=quota,
                           generator=lambda *a: None, reviewer=lambda *a: {})
        b2 = ImageQABroker({'image_qa_max_images': 3}, d2, shared_quota=quota,
                           generator=lambda *a: None, reviewer=lambda *a: {})
        try:
            for i in range(3):
                b1._submit({'action': 'submit', 'request': f'img a{i}', 'subject_requirement': 'test'})
            b2._submit({'action': 'submit', 'request': 'img b0', 'subject_requirement': 'test'})
            with self.assertRaisesRegex(ValueError, 'Shared deck Image QA task limit reached'):
                b2._submit({'action': 'submit', 'request': 'img b1', 'subject_requirement': 'test'})
        finally:
            b1.close(); b2.close()

    def test_sliding_pool_anchor_barrier_and_immediate_refill(self):
        anchor_checkpoint = threading.Event()
        p3_started, p3_finished, p5_started = (threading.Event() for _ in range(3))
        coordinator = threading.get_ident()
        active = peak = 0
        published, checkpoints, revision_boundaries = [], [], []
        brief = {'production_waves': [dict(pages=[1, 2], name='Anchor'),
                                      dict(pages=[3, 4, 5, 6], name='Body', goal='Narrative',
                                           cohesion_note='Anchor palette')]}
        body_wave = wa.plan_waves(6, brief)[1]

        def work(**kw):
            nonlocal active, peak
            page = kw['page']
            with self.call_lock:
                active += 1
                peak = max(peak, active)
            try:
                context = kw['wave_context']
                if page == 2:
                    self.assertTrue(anchor_checkpoint.wait(4))
                if page in (3, 4):
                    self.assertEqual(context['finished_pages'], [1, 2])
                    self.assertEqual(context['used_references'], ['shared', 'first', 'second'])
                if page >= 3:
                    self.assertEqual(kw['wave'], body_wave)
                    self.assertEqual(context['contact_sheet'], f'waves/pool-p{page:02d}-prior.jpg')
                    context_file = kw['slide_dir']/f'waves/pool-p{page:02d}-context.json'
                    sheet = kw['slide_dir']/context['contact_sheet']
                    self.assertEqual(json.loads(context_file.read_bytes()), context)
                    self.assertEqual(context_file.stat().st_mode & 0o777, 0o400)
                    self.assertEqual(sheet.stat().st_mode & 0o777, 0o400)
                if page == 3:
                    before = sheet.read_bytes()
                    p3_started.set()
                    self.assertTrue(p5_started.wait(4))
                    self.assertEqual(sheet.read_bytes(), before)
                    self.assertEqual((self.job/context['contact_sheet']).read_bytes(), before)
                if page == 4:
                    self.assertTrue(p3_started.wait(4))
                if page == 5:
                    self.assertFalse(p3_finished.is_set())
                    self.assertEqual(context['finished_pages'], [1, 2, 4])
                    self.assertEqual(context['used_references'], ['shared', 'first', 'second', 'fourth'])
                    self.assertEqual(published, [1, 2, 4])
                    self.assertEqual(checkpoints[-1], [1, 2, 4])
                    self.assertNotEqual(sheet.read_bytes(), (self.job/'waves/pool-p03-prior.jpg').read_bytes())
                    p5_started.set()

                result = self.worker(**kw)
                if page == 1:
                    result.update(selected_reference_hashes=['shared', 'first'], scout_summary={'note': 'anchor'})
                if page == 2:
                    result.update(selected_reference_hashes=['shared', 'second'])
                if page == 4:
                    result.update(selected_reference_hashes=['fourth', 'shared', 'fourth', 42],
                                  scout_summary={'note': '素材' * 1100})
                if page == 5:
                    result.update(scout_summary='案例' * 1100)
                return result
            finally:
                with self.call_lock:
                    active -= 1
                if page == 3:
                    p3_finished.set()

        def done_pages():
            return [int(p) for p, row in self.state()['pages'].items() if row['status'] == 'done']

        def publish(page, master_bytes, png_bytes):
            self.assertEqual(threading.get_ident(), coordinator)
            self.assertEqual(master_bytes, (self.job/'waves/master.pptx').read_bytes())
            published.append(page)

        def checkpoint():
            self.assertEqual(threading.get_ident(), coordinator)
            checkpoints.append(done_pages())
            if checkpoints[-1] == [1]:
                anchor_checkpoint.set()

        def pending_messages():
            revision_boundaries.append(done_pages())
            return []

        run = SimpleNamespace(conversation=SimpleNamespace(journal=SimpleNamespace(pending_messages=pending_messages)))
        out = self.run_job(6, cfg={'wave_pool_concurrency': 2}, director_brief=brief, slide_runner=work,
                           publish_page=publish, on_checkpoint=checkpoint, run=run)
        self.assertEqual(peak, 2)
        self.assertEqual(revision_boundaries, [[1, 2], [1, 2, 3, 4, 5, 6]])
        self.assertEqual(out['completed_pages'], [1, 2, 3, 4, 5, 6])
        rows = self.state()['pages']
        self.assertEqual(rows['1']['scout_summary'], {'note': 'anchor'})
        self.assertEqual(rows['4']['selected_reference_hashes'], ['fourth', 'shared'])
        self.assertEqual(len(rows['4']['scout_summary']), 2000)
        self.assertEqual(rows['5']['scout_summary'], '案例' * 1000)

    def test_sliding_pool_pause_lock_and_stop_refill_on_failure(self):
        brief = {'production_waves': [{'pages': [1, 2]}, {'pages': [3]}, {'pages': [4, 5, 6]}]}
        cfg = {'wave_pool_concurrency': 2, 'wave_cancel_grace_seconds': 2}
        for invalid in (True, -1, '2', 2.0):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(
                ValueError, 'Pool concurrency must be a non-negative integer'
            ):
                self.run_job(6, cfg={'wave_pool_concurrency': invalid}, director_brief=brief)

        p4_started, failure_saved = threading.Event(), threading.Event()
        lock_png = png('red')
        locked = wa.graft_single_slide(wa.init_master_skeleton(fixtures.BLANK, 6),
                                       fixtures.rich_page('User lock during pool', 'red'), 4)
        locked_fp = user_pages.fingerprint(locked, 4)
        started = []

        def locks():
            if p4_started.is_set():
                return [dict(artifact=locked, pages=[4])], [dict(page=4, png=lock_png)]
            return [], []

        def poll_failure():
            if self.state()['pages']['3']['status'] == 'failed':
                failure_saved.set()

        def fail_one(**kw):
            page = kw['page']
            with self.call_lock:
                started.append(page)
            if page == 3:
                self.assertEqual((kw['wave']['stage'], kw['wave']['pages']), (2, [3]))
                self.assertTrue(p4_started.wait(4))
                raise ValueError('bad chart in pool')
            if page == 4:
                self.assertEqual((kw['wave']['stage'], kw['wave']['pages']), (3, [4, 5, 6]))
                p4_started.set()
                self.assertTrue(failure_saved.wait(4))
                self.assertFalse(kw['cancel_event'].is_set())
            return self.worker(**kw)

        run = SimpleNamespace(conversation=SimpleNamespace(poll=poll_failure))
        with self.assertRaisesRegex(RuntimeError, '^Slide authoring failed: P03: bad chart in pool$'):
            self.run_job(6, cfg=cfg, director_brief=brief, slide_runner=fail_one, load_locks=locks, run=run)
        self.assertCountEqual(started, [1, 2, 3, 4])
        rows = self.state()['pages']
        self.assertEqual([rows[str(p)]['status'] for p in range(1, 7)],
                         ['done', 'done', 'failed', 'done', 'pending', 'pending'])
        self.assertEqual((self.job/rows['4']['png']).read_bytes(), lock_png)
        self.assertEqual(user_pages.fingerprint((self.job/'waves/master.pptx').read_bytes(), 4), locked_fp)
        self.assertFalse((self.job/'waves/pool-p05-context.json').exists())

        waiting = {p: threading.Event() for p in (3, 5)}
        exited = {p: threading.Event() for p in waiting}

        def wait_for_pause(**kw):
            page = kw['page']
            waiting[page].set()
            self.assertTrue(kw['cancel_event'].wait(4))
            time.sleep(0.05)
            exited[page].set()

        def poll_pause():
            if all(event.is_set() for event in waiting.values()):
                raise TaskPaused('pause pool')

        run = SimpleNamespace(conversation=SimpleNamespace(poll=poll_pause))
        with self.assertRaisesRegex(TaskPaused, 'pause pool'):
            self.run_job(6, cfg=cfg, director_brief=brief, slide_runner=wait_for_pause, load_locks=locks, run=run)
        self.assertTrue(all(event.is_set() for event in exited.values()))
        self.assertEqual(self.state()['pages']['4'], rows['4'])
        self.assertFalse((self.job/'waves/pool-p06-context.json').exists())

        with patch.object(wa, 'ThreadPoolExecutor', wraps=wa.ThreadPoolExecutor) as executor:
            out = self.run_job(6, cfg={'wave_pool_concurrency': 100}, director_brief=brief, load_locks=locks)
        executor.assert_called_once_with(max_workers=10)
        self.assertEqual(out['reused_pages'], [1, 2, 4])
        self.assertEqual(out['locked_pages_preserved'], [4])
        self.assertEqual(user_pages.fingerprint((self.job/out['delivery_path']).read_bytes(), 4), locked_fp)

    def test_merge_art_packs_digest_and_critique_summary(self):
        folders = {p: self.job/f'waves/p{p:02d}' for p in (3, 2, 1)}
        digest = self.job/'waves/art-packs-digest.json'
        pack_path = 'waves/art-pack.json'
        result = wa.merge_slide_study_artifacts(self.job, folders)
        self.assertEqual(result, dict(merged_receipts=0, copied_references=0, merged_recipes=0))
        self.assertFalse(digest.exists())
        invalid = folders[3]/pack_path
        invalid.parent.mkdir(parents=True)
        invalid.write_text('{"surface_plan": NaN}')
        self.assertEqual(wa.merge_slide_study_artifacts(self.job, folders), result)
        self.assertFalse(digest.exists())

        reference = 'references/pinterest/same.png'
        collision = self.job/'references/pinterest/wave-p02/same.png'
        collision.parent.mkdir(parents=True)
        collision.write_bytes(b'previous')
        for page in (1, 2):
            folder = folders[page]
            source = folder/reference
            source.parent.mkdir(parents=True)
            source.write_bytes(self.green if page == 1 else png('red'))
            save_json(folder/pack_path, dict(page=99, surface_plan={'tone': f'tone {page}'},
                      mandatory_devices=['frame'], selected_references=[dict(file=reference, role='layout',
                      verbose_evidence='omit from digest')], hero_assets=[dict(file='assets/hero.png',
                      status='ready', verbose_evidence='omit from digest')], rejected_summary=f'rejected {page}'))
        critique = '保留外边距' * 150
        receipts = folders[1]/'design-critique'
        old, latest = receipts/'z-older.json', receipts/'a-latest.json'
        save_json(old, {'pages': [1], 'critique': 'old critique'})
        save_json(latest, {'pages': [1], 'critique': critique})
        os.utime(old, (1000, 1000))
        os.utime(latest, (2000, 2000))
        (receipts/'symlink.json').symlink_to(old)

        result = wa.merge_slide_study_artifacts(self.job, folders)
        self.assertEqual(result, dict(merged_receipts=0, copied_references=2, merged_recipes=0))
        renamed = f'references/pinterest/wave-p02/same-{hashlib.sha256(png("red")).hexdigest()[:12]}.png'
        self.assertEqual(json.loads(digest.read_bytes()), {'pages': [
            dict(page=1, surface_plan={'tone': 'tone 1'}, mandatory_devices=['frame'],
                 selected_references=[dict(file='references/pinterest/wave-p01/same.png', role='layout')],
                 hero_assets=[dict(file='assets/hero.png', status='ready')], rejected_summary='rejected 1',
                 critique_notes=critique[:600]),
            dict(page=2, surface_plan={'tone': 'tone 2'}, mandatory_devices=['frame'],
                 selected_references=[dict(file=renamed, role='layout')],
                 hero_assets=[dict(file='assets/hero.png', status='ready')], rejected_summary='rejected 2'),
        ]})
        self.assertEqual((self.job/renamed).read_bytes(), png('red'))
        self.assertEqual(collision.read_bytes(), b'previous')
        invalid.unlink()
        invalid.symlink_to(folders[1]/pack_path)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            wa.merge_slide_study_artifacts(self.job, folders)

    def test_v18_sol_r1_blockers_regression(self):
        from unittest.mock import patch
        import wave_workflow as ww

        sd = self.job/'waves/p01'
        (sd/'exports').mkdir(parents=True, exist_ok=True)
        # Blocker #1: Stale delivery.json pointing OUTSIDE exports/ + hidden .pptx-export-* temp file must be rejected
        old_outside = sd/'old-build/prev.pptx'
        old_outside.parent.mkdir(parents=True, exist_ok=True)
        old_bytes = fixtures.rich_page('stale prior revision', 'blue')
        old_outside.write_bytes(old_bytes)
        save_json(sd/'delivery.json', {'path': 'old-build/prev.pptx', 'sha256': hashlib.sha256(old_bytes).hexdigest()})
        snap = ww._snapshot_exports(sd)
        # Simulate in-progress atomic temp export written during timed-out attempt
        temp_export = sd/'exports/.pptx-export-12345.pptx'
        temp_export.write_bytes(fixtures.rich_page('partial temp', 'red'))
        with self.assertRaisesRegex(ValueError, 'no fresh valid 1-slide PPTX'):
            ww._find_single_slide_pptx(sd, 1, expected_rel='exports/slide-p01-deadbeef.pptx',
                                       before_snapshot=snap, salvage=True)
        # Re-exporting exact duplicate bytes under a different name during salvage is also rejected
        dup_export = sd/'exports/slide-p01.pptx'
        dup_export.write_bytes(old_bytes)
        with self.assertRaisesRegex(ValueError, 'no fresh valid 1-slide PPTX'):
            ww._find_single_slide_pptx(sd, 1, expected_rel='exports/slide-p01-deadbeef.pptx',
                                       before_snapshot=snap, salvage=True)
        # Re-exporting exact duplicate bytes under expected_rel during salvage is ALSO rejected
        fresh_export = sd/'exports/slide-p01-deadbeef.pptx'
        fresh_export.write_bytes(old_bytes)
        with self.assertRaisesRegex(ValueError, 'no fresh valid 1-slide PPTX'):
            ww._find_single_slide_pptx(sd, 1, expected_rel='exports/slide-p01-deadbeef.pptx',
                                       before_snapshot=snap, salvage=True)
        # validator_fn skips an invalid first candidate and accepts the next valid fresh candidate
        fresh_bytes = fixtures.rich_page('brand new revision', 'green')
        alt_export = sd/'exports/slide-p01-alt.pptx'
        alt_export.write_bytes(fresh_bytes)
        bad_bytes = fixtures.rich_page('fails guard', 'red')
        fresh_export.write_bytes(bad_bytes)
        checked = []
        def reject_bad(path, data):
            checked.append(path.name)
            if data == bad_bytes:
                raise ValueError('guard blocked')
        found, raw = ww._find_single_slide_pptx(sd, 1, expected_rel='exports/slide-p01-deadbeef.pptx',
                                                before_snapshot=snap, validator_fn=reject_bad, salvage=True)
        self.assertEqual(checked, ['slide-p01-deadbeef.pptx', 'slide-p01-alt.pptx'])
        self.assertEqual((found, raw), (alt_export, fresh_bytes))

        # Blocker #2: Even when pdftoppm exists, if PowerPoint returns None, NEVER run bare soffice or return Scout PNG
        scout_ref = sd/'tmp/scout-r1/candidate-1-secret.png'
        scout_ref.parent.mkdir(parents=True, exist_ok=True)
        scout_ref.write_bytes(png('red'))
        import macos_powerpoint_render as mpr
        with patch('shutil.which', return_value='/usr/bin/pdftoppm'), \
             patch.object(mpr, 'render_pdf', return_value=(None, {})):
            out_path, out_bytes = ww._render_single_slide_png(alt_export, sd, 1, raw=fresh_bytes)
        self.assertEqual((out_path, out_bytes), (None, None))
        self.assertFalse((sd/'exports/slide-p01.png').exists())

        # Blocker #3: Accepting revised PPTX with png=None invalidates stale pending/previews/canvas cache
        flushed = []
        fake_canvas = SimpleNamespace(lock=threading.Lock(), pending={1: ('old', b'png')}, ready={1: {'png': b'png'}})
        fake_reporter = SimpleNamespace(pending={1: (self.job, Path('old.png'))}, canvas_inputs={1: 'old'},
                                        previews={1: 'deadbeef'}, dirty=False, canvas=fake_canvas,
                                        event=lambda *a, **k: None, flush=lambda **k: flushed.append(True))
        def no_png_worker(**kw):
            p = kw['slide_dir']/'exports/out.pptx'
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(fresh_bytes)
            return {'pptx': p, 'png': None}
        self.run_job(1, reporter=fake_reporter, slide_runner=no_png_worker)
        self.assertNotIn(1, fake_reporter.pending)
        self.assertNotIn(1, fake_reporter.previews)
        self.assertNotIn(1, fake_canvas.pending)
        self.assertNotIn(1, fake_canvas.ready)
        self.assertTrue(flushed)
