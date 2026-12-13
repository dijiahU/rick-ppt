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
        b1 = ImageQABroker({'image_qa_max_images': 3, 'image_qa_max_photo_images': 4}, d1, shared_quota=quota,
                           generator=lambda *a: None, reviewer=lambda *a: {})
        b2 = ImageQABroker({'image_qa_max_images': 3, 'image_qa_max_photo_images': 4}, d2, shared_quota=quota,
                           generator=lambda *a: None, reviewer=lambda *a: {})
        try:
            for i in range(3):
                b1._submit({'action': 'submit', 'request': f'img a{i}', 'subject_requirement': 'test'})
            b2._submit({'action': 'submit', 'request': 'img b0', 'subject_requirement': 'test'})
            with self.assertRaisesRegex(ValueError, 'Shared deck Image QA task limit reached'):
                b2._submit({'action': 'submit', 'request': 'img b1', 'subject_requirement': 'test'})
        finally:
            b1.close(); b2.close()

        # R2 #9: Wave resume seeds SharedImageQuota from persisted per-page image-qa receipts
        resumed = SharedImageQuota(6, photo_limit=2)
        p1_qa = self.job / 'pages' / 'p01' / 'image-qa'
        p2_qa = self.job / 'pages' / 'p02' / 'image-qa'
        p1_qa.mkdir(parents=True, exist_ok=True)
        p2_qa.mkdir(parents=True, exist_ok=True)
        (p1_qa / ('a' * 32 + '.json')).write_text(json.dumps({'id': 'a' * 32, 'style_mode': 'photorealistic', 'state': 'ready', 'quota_released': False, 'attempts': []}))
        (p2_qa / ('b' * 32 + '.json')).write_text(json.dumps({'id': 'b' * 32, 'style_mode': 'photorealistic', 'state': 'failed', 'quota_released': False, 'attempts': []}))
        (p2_qa / ('c' * 32 + '.json')).write_text(json.dumps({'id': 'c' * 32, 'style_mode': 'spot_art', 'state': 'ready', 'quota_released': False, 'attempts': []}))
        (p2_qa / ('d' * 32 + '.json')).write_text(json.dumps({'id': 'd' * 32, 'style_mode': 'photorealistic', 'state': 'cancelled', 'quota_released': True, 'attempts': []}))
        ww._restore_shared_image_quota(self.job, resumed)
        self.assertEqual((resumed.used, resumed.photo_used), (3, 2))
        self.assertFalse(resumed.reserve('photorealistic'))
        self.assertTrue(resumed.reserve('spot_art'))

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
        executor.assert_called_once_with(max_workers=24)
        self.assertEqual(out['reused_pages'], [1, 2, 4])
        self.assertEqual(out['locked_pages_preserved'], [4])
        self.assertEqual(user_pages.fingerprint((self.job/out['delivery_path']).read_bytes(), 4), locked_fp)

    def test_merge_art_packs_digest_retains_only_consistency_fields(self):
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
            save_json(folder/pack_path, dict(page=99, primary_layout_ref=reference, build_spec_md='full specification',
                      surface_plan={'surface_type': 'warm_paper', 'bg_hex': 'EEEEEE', 'tone': f'tone {page}'},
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
            dict(page=page, mode='scout', surface_type='warm_paper', bg_hex='EEEEEE',
                 primary_layout_ref=primary, mandatory_devices=['frame'],
                 hero_assets=['assets/hero.png'], spec_chars=len('full specification'))
            for page, primary in ((1, 'references/pinterest/wave-p01/same.png'), (2, renamed))
        ]})
        self.assertEqual((self.job/renamed).read_bytes(), png('red'))
        self.assertEqual(collision.read_bytes(), b'previous')
        invalid.unlink()
        invalid.symlink_to(folders[1]/pack_path)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            wa.merge_slide_study_artifacts(self.job, folders)

    def test_scout_and_pool_dispatch_showcase_then_crafted(self):
        brief = {'page_blueprint': [
            {'page': 2, 'craft_intensity': 'breathing'},
            {'page': 3, 'craft_intensity': 'crafted'},
            {'page': 4, 'weight': 'peak'},
            {'page': 5, 'craft_intensity': 'showcase'},
        ], 'production_waves': [{'pages': [1]}, {'pages': [2, 3, 4, 5]}]}
        order = []

        def scout(**kwargs):
            order.append(kwargs['page'])
            return {'mode': 'scout'}

        self.run_job(5, director_brief=brief, scout_runner=scout,
                     cfg={'wave_pool_concurrency': 1, 'wave_scout_concurrency': 1})
        expected = [4, 5, 3, 1, 2]
        self.assertEqual(order, expected)
        self.assertEqual(self.calls, expected)
        (self.job/'waves/state.json').unlink()
        self.calls.clear()
        self.run_job(5, director_brief=brief, cfg={'wave_pool_concurrency': 1})
        self.assertEqual(self.calls, [1, 4, 5, 3, 2])

    def test_digests_fit_twelve_dense_packs(self):
        folders = {p: self.job/f'waves/p{p:02d}' for p in range(1, 13)}
        for folder in folders.values():
            save_json(folder/'waves/art-pack.json', {
                'surface_plan': {'surface_type': 'dark_bleed', 'bg_hex': '000011', 'detail': '深' * 1000},
                'primary_layout_ref': '参考' * 300,
                'mandatory_devices': [{'device': '设备' * 500, 'how_native': '布局' * 500}] * 4,
                'hero_assets': [{'file': 'assets/' + '文件' * 500, 'role': 'unknown'}] * 6,
                'build_spec_md': '规格' * 4000,
            })
        wa.merge_slide_study_artifacts(self.job, folders)
        data = (self.job/'waves/art-packs-digest.json').read_bytes()
        self.assertLessEqual(len(data), 15_000)
        self.assertEqual(len(json.loads(data)['pages']), 12)

    def test_v26_slide_prompt_limits_global_lines_and_projects_reference_fields(self):
        import wave_workflow as ww
        ref = dict(id='#01', file='references/design-web/clay.png', aspect='mood_light')
        pack = dict(primary_layout_ref='#01', build_spec_md='Clay', selected_references=[ref])
        args = dict(page=1, total=1, wave=dict(stage=1, name='Act', pages=[1]), outline={},
                    wave_context={}, skill=fixtures.SKILL/'SKILL.md', art_pack=pack)

        def index(prompt):
            return json.loads(prompt.split('```json\n', 1)[1].split('```', 1)[0])['selected_references']

        legacy = ww._slide_prompt(**args, director_brief=None)
        self.assertEqual(index(legacy), [ref])
        self.assertNotIn('stance_one_liner', legacy)
        self.assertNotIn('sensory_anchor', legacy)
        direction = dict(stance_one_liner='让泥土\n说话', sensory_anchor='温润，不油亮')
        enriched = dict(ref, sensation_essence='薄边透光', recombined_form='用釉线托起标题')
        pack['selected_references'] = [dict(enriched, decisive_factor='skip', transfer_precondition='skip')]
        prompt = ww._slide_prompt(**args, director_brief=dict(visual_direction=direction))
        self.assertEqual(index(prompt), [enriched])
        self.assertIn('感受本质与重构机制', prompt)
        self.assertIn('禁抄外壳', prompt)
        self.assertEqual([line for line in prompt.splitlines() if 'stance_one_liner' in line or 'sensory_anchor' in line],
                         ['- 全局态度 (stance_one_liner) 让泥土 说话', '- 感受锚点 (sensory_anchor) 温润，不油亮'])

    def test_stage_callbacks_join_enrichment_and_pass_local_context(self):
        import wave_workflow as ww
        source = {'title': 'Campaign', 'purpose': '仅根据原稿核验', 'slides': [
            {'id': 'p1', 'title': 'Cover', 'role': 'cover'}, {'id': 'p2', 'title': 'Finding'}]}
        brief = {'subject': 'Campaign', 'visual_direction': {'register': 'documentary'},
                 'page_blueprint': [
                        {'page': 1, 'role': 'cover', 'intent': 'omit neighboring intent'},
                        {'page': 2, 'role': 'evidence', 'craft_intensity': 'showcase', 'intent': 'keep full row'},
                        {'page': 3, 'role': 'divider', 'surface_mood': 'warm', 'intent': 'omit third page intent'},
                        {'page': 4, 'role': 'closing'}]}
        save_json(self.job/'outline.json', source)
        save_json(self.job/'design-brief.json', brief)
        save_json(self.job/'content-media.json', {'items': [
            {'id': 'cover', 'page_hints': [1]}, {'id': 'case', 'page_hints': [2], 'file': 'assets/photo.jpg'}]})
        (self.job/'source-notes.md').write_text('Evidence' * 1500)
        seed = self.job/'seed.pptx'
        seed.write_bytes(fixtures.BLANK)
        worker_started, advisor_started = threading.Event(), threading.Event()
        stage_calls = []

        def phase(name, prompt, **opts):
            stage_calls.append((name, prompt, opts))
            if name == 'enrich-p02':
                worker_started.set()
                self.assertTrue(advisor_started.wait(3))
                save_json(opts['root']/ww._ENRICHMENT, {'page': 2, 'verified_facts': [{'locator': 'Material p. 9'}]})
            if name == 'slide-p02':
                (opts['root']/'exports/slide-p02.pptx').write_bytes(fixtures.BLANK)
            return '', 'fake-thread'

        def scout(cfg, folder, *, page, enrichment_future, content_media, spec_slot_override, **kwargs):
            if page == 1:
                self.assertTrue(enrichment_future.result(3)['skipped'])
                self.assertIsNone(spec_slot_override)
            else:
                self.assertTrue(worker_started.wait(3))
                advisor_started.set()
                self.assertEqual(enrichment_future.result(3)['verified_facts'][0]['locator'], 'Material p. 9')
                self.assertEqual([row['id'] for row in content_media], ['case'])
                self.assertEqual(spec_slot_override, 'scout_spec_fast')
            pack = {'primary_layout_ref': 'R1', 'build_spec_md': 'Published spec'}
            save_json(folder/'waves/art-pack.json', pack)
            return pack

        def callbacks(*args, scout_runner, slide_runner, unify_runner, **kwargs):
            wave = {'stage': 1, 'name': 'Act', 'pages': [1, 2]}
            folders = {p: self.job/'waves'/f'p{p:02d}' for p in (1, 2)}
            context = dict(wave=wave)
            for page, folder in folders.items():
                self.assertEqual(scout_runner(page=page, wave=wave, slide_dir=folder, seed_pptx=seed,
                                              wave_context=context, cancel_event=None)['mode'], 'scout')
            sliced = json.loads((folders[2]/'design-brief.json').read_bytes())
            self.assertEqual(sliced['page_blueprint'], [
                {'page': 1, 'role': 'cover'}, brief['page_blueprint'][1],
                {'page': 3, 'role': 'divider', 'surface_mood': 'warm'}])
            self.assertEqual(sliced['visual_direction'], brief['visual_direction'])
            self.assertEqual(json.loads((self.job/'design-brief.json').read_bytes()), brief)
            self.assertGreater((folders[2]/'source-notes.md').stat().st_size, 10_000)
            slide_runner(page=2, wave=wave, slide_dir=folders[2], seed_pptx=seed, wave_context=context,
                         cancel_event=None)
            master = self.job/'master.pptx'
            master.write_bytes(wa.init_master_skeleton(fixtures.BLANK, 2))
            unify_runner(master_path=master, overview_image=self.job/'over.png', locked_pages=set(), waves=[wave])
            return {'ok': True}

        # Coordinator normally stages the full source notes before the callbacks.
        for page in (1, 2):
            folder = self.job/'waves'/f'p{page:02d}'
            folder.mkdir(parents=True)
            (folder/'source-notes.md').write_bytes((self.job/'source-notes.md').read_bytes())
        cfg = {'plugin': str(fixtures.SKILL.parent.parent), '_single_codex': True,
               'wave_page_enrich_timeout_seconds': True,
               'wave_slide_effort_by_intensity': {'showcase': 'xhigh'},
               'scout_spec_slot_by_intensity': {'showcase': 'scout_spec_fast'}}
        with patch('tool_preparation.prepare_tool_manifest'), patch('claude_vision.available', return_value=True), \
                patch('gemini_art_scout.run_slide_art_scout', side_effect=scout), \
                patch.object(wa, 'run_wave_authoring', side_effect=callbacks), \
                patch.object(ww, '_check_worker_slide_guards'), patch.object(ww, '_slim_pptx_bytes', side_effect=lambda c, b, p: b), \
                patch.object(ww, '_render_single_slide_png', return_value=(None, self.green)):
            self.assertEqual(ww.run_staged_waves(SimpleNamespace(phase=phase), cfg, {}, self.job, {}, outline=source,
                                                base_prompt='', author_builder=None, reporter=None,
                                                skill=fixtures.SKILL/'SKILL.md'), {'ok': True})
        self.assertEqual([name for name, _, _ in stage_calls], ['enrich-p02', 'slide-p02', 'author-unify'])
        self.assertIn('Use only the supplied PDFs', stage_calls[0][1])
        self.assertEqual(stage_calls[0][2]['timeout'], 180)
        self.assertEqual(stage_calls[0][2]['reasoning_effort'], 'medium')
        self.assertIn(ww._ENRICHMENT, stage_calls[1][1])
        self.assertIn('20–30 turns', stage_calls[1][1])
        self.assertEqual(stage_calls[1][2]['reasoning_effort'], 'xhigh')
        self.assertEqual(stage_calls[2][2]['reasoning_effort'], 'high')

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

    def test_scout_gate_streams_builds_while_revisions_run(self):
        initial_pair, revising_pair = threading.Barrier(2), threading.Barrier(2)
        scout_saved, build_started, revised_started = (threading.Event() for _ in range(3))
        coordinator = threading.get_ident()
        notes = [dict(page=1, severity='note', instructions='Keep the headline'),
                 dict(page=2, severity='must_revise', instructions='Replace the prop'),
                 dict(page=3, severity='must_revise', instructions='Change the composition')]
        verdict = dict(approved_pages=[1, 4, 5], revisions=notes,
                       deck_consistency_rules=['Use matching book-title brackets'])

        def poll():
            if self.state()['pages']['2']['spec_status'] == 'scouted':
                scout_saved.set()

        def scout(*, page, wave, slide_dir, seed_pptx, wave_context, cancel_event, gate_feedback):
            self.assertTrue(seed_pptx.is_relative_to(slide_dir) and seed_pptx.is_file())
            self.assertIn(page, wave['pages'])
            self.assertFalse(cancel_event.is_set())
            self.assertNotIn(f'ref-{page}', wave_context['used_references'])
            if gate_feedback is None:
                if page <= 2:
                    initial_pair.wait(4)
                if page == 1:
                    self.assertTrue(scout_saved.wait(4))
                if page == 3:
                    self.assertIn('ref-2', wave_context['used_references'])
                return dict(mode='scout', selected_reference_hashes=[f'ref-{page}'] * 2,
                            scout_summary=f'Scout {page}', spec_meta={'title': f'Page {page}'})
            revising_pair.wait(4)
            self.assertEqual(gate_feedback, notes[page - 1]['instructions'])
            self.assertTrue((build_started if page == 2 else revised_started).wait(4))
            return dict(mode='scout', selected_reference_hashes=[f'revised-ref-{page}'])

        def gate(*, pages, state, slide_dirs, cancel_event):
            self.assertEqual(threading.get_ident(), coordinator)
            self.assertEqual(pages, [1, 2, 3, 4, 5])
            self.assertEqual(state, self.state())
            self.assertEqual({row['spec_status'] for row in state['pages'].values()}, {'scouted'})
            self.assertTrue(all(folder.is_dir() for folder in slide_dirs.values()))
            self.assertFalse(cancel_event.is_set())
            self.assertFalse(self.calls)
            save_json(self.job/'waves/director-gate.json', verdict)
            return verdict

        def build(*, page, wave, slide_dir, seed_pptx, wave_context, cancel_event,
                  prior_thread_id, revision_notes=None):
            receipt = slide_dir/'waves/director-gate.json'
            self.assertEqual(json.loads(receipt.read_bytes()), verdict)
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o400)
            self.assertEqual(wave_context['director_gate_rules'], verdict['deck_consistency_rules'])
            self.assertEqual(json.loads((slide_dir/f'waves/pool-p{page:02d}-context.json').read_bytes()), wave_context)
            rows = self.state()['pages']
            if page == 1:
                self.assertEqual(rows['2']['spec_status'], 'needs_revision')
                self.assertEqual(wave_context['director_gate_note'], 'Keep the headline')
                self.assertNotIn('ref-1', wave_context['used_references'])
                self.assertIn('ref-4', wave_context['used_references'])
                build_started.set()
            if page == 2:
                self.assertEqual(rows['2']['spec_status'], 'revised')
                self.assertEqual(rows['3']['spec_status'], 'needs_revision')
                self.assertEqual(wave_context['director_gate_note'], 'Replace the prop')
                self.assertNotIn('revised-ref-2', wave_context['used_references'])
                self.assertIn('ref-1', wave_context['used_references'])
                revised_started.set()
            if page > 3:
                self.assertNotIn('director_gate_note', wave_context)
            self.assertIsNone(revision_notes)
            return self.worker(page=page, wave=wave, slide_dir=slide_dir, seed_pptx=seed_pptx,
                               wave_context=wave_context, cancel_event=cancel_event, prior_thread_id=prior_thread_id)

        scout_callback, gate_callback = Mock(side_effect=scout), Mock(side_effect=gate)
        run = SimpleNamespace(conversation=SimpleNamespace(poll=poll))
        result = self.run_job(5, cfg={'wave_pool_concurrency': 2}, run=run, scout_runner=scout_callback,
                              gate_runner=gate_callback, slide_runner=build)
        gate_callback.assert_called_once()
        self.assertCountEqual([(c.kwargs['page'], c.kwargs['gate_feedback']) for c in scout_callback.call_args_list],
                              [(p, None) for p in range(1, 6)] + [(2, 'Replace the prop'), (3, 'Change the composition')])
        self.assertEqual(result['completed_pages'], [1, 2, 3, 4, 5])
        state = self.state()
        self.assertTrue(state['gate_done'])
        self.assertEqual(state['gate_result'], verdict)
        self.assertEqual(state['pages']['2']['selected_reference_hashes'], ['revised-ref-2'])
        self.assertEqual(state['pages']['2']['spec_meta'], {'title': 'Page 2'})
        self.assertEqual(state['pages']['5']['scout_summary'], 'Scout 5')

    def test_scout_without_gate_uses_stage_cap_and_keeps_scout_status(self):
        scout_pair, build_pair = threading.Barrier(2), threading.Barrier(2)

        def scout(**kw):
            self.assertIsNone(kw['gate_feedback'])
            if kw['page'] <= 2:
                scout_pair.wait(4)
            return dict(mode='scout', selected_reference_hashes=[f"ref-{kw['page']}"])

        def build(**kw):
            self.assertFalse(self.state().get('gate_done'))
            self.assertNotIn('director_gate_rules', kw['wave_context'])
            if kw['page'] <= 2:
                build_pair.wait(4)
            return self.worker(**kw)

        result = self.run_job(3, cfg={'wave_max_stage_pages': 2}, scout_runner=scout, slide_runner=build)
        self.assertEqual(result['completed_pages'], [1, 2, 3])
        self.assertEqual({row['spec_status'] for row in self.state()['pages'].values()}, {'scouted'})

    def test_scout_and_revision_exceptions_fall_back(self):
        def scout(**kw):
            page = kw['page']
            if page == 2:
                raise ValueError('scout failed')
            if page == 3:
                return dict(mode='fallback')
            path = kw['slide_dir']/'waves/slide-p01-spec.md'
            if kw['gate_feedback'] is not None:
                path.write_text('partial replacement')
                raise RuntimeError('revision failed')
            path.write_text('original design')
            return dict(mode='scout', selected_reference_hashes=['original-ref'], scout_summary='original',
                        spec_meta={'title': 'original spec'})

        def gate(**kw):
            self.assertEqual([row['spec_status'] for row in kw['state']['pages'].values()],
                             ['scouted', 'fallback', 'fallback'])
            return {'revisions': [dict(page=1, severity='must_revise', instructions='Use a larger hero')]}

        def build(**kw):
            if kw['page'] == 1:
                self.assertEqual((kw['slide_dir']/'waves/slide-p01-spec.md').read_text(), 'original design')
            return self.worker(**kw)

        callback = Mock(side_effect=scout)
        result = self.run_job(3, scout_runner=callback, gate_runner=gate, slide_runner=build)
        self.assertEqual(result['completed_pages'], [1, 2, 3])
        self.assertCountEqual([(c.kwargs['page'], c.kwargs['gate_feedback']) for c in callback.call_args_list],
                              [(1, None), (2, None), (3, None), (1, 'Use a larger hero')])
        rows = self.state()['pages']
        self.assertEqual((rows['1']['spec_status'], rows['1']['spec_error']), ('revised', 'revision failed'))
        self.assertEqual(rows['1']['spec_meta'], {'title': 'original spec'})
        self.assertEqual(rows['1']['selected_reference_hashes'], ['original-ref'])
        self.assertEqual((rows['2']['spec_status'], rows['2']['scout_mode'], rows['2']['spec_error']),
                         ('approved', 'fallback', 'scout failed'))
        self.assertEqual((rows['3']['spec_status'], rows['3']['scout_mode']), ('approved', 'fallback'))

    def test_scout_gate_resume_reuses_approved_and_revised_then_resets_on_new_outline(self):
        scout = Mock(return_value=dict(mode='scout'))
        gate = Mock(return_value={'revisions': [dict(page=2, severity='must_revise', instructions='New anchor')]})

        def build(**kw):
            if kw['page'] == 2:
                raise TaskPaused('after revision')
            return self.worker(**kw)

        with self.assertRaisesRegex(TaskPaused, 'after revision'):
            self.run_job(2, scout_runner=scout, gate_runner=gate, slide_runner=build, cfg={'wave_pool_concurrency': 1})
        rows = self.state()['pages']
        self.assertEqual((rows['1']['spec_status'], rows['1']['status']), ('approved', 'done'))
        self.assertEqual((rows['2']['spec_status'], rows['2']['status']), ('revised', 'pending'))
        (self.job/rows['1']['pptx']).unlink()
        self.calls.clear()
        self.assertEqual(self.run_job(2, scout_runner=scout, gate_runner=gate)['completed_pages'], [1, 2])
        self.assertCountEqual(self.calls, [1, 2])
        self.assertEqual(scout.call_count, 3)
        gate.assert_called_once()

        def check_reset(**kw):
            self.assertFalse(kw['state'].get('gate_done'))
            self.assertNotIn('gate_result', kw['state'])
            self.assertEqual([row['spec_status'] for row in kw['state']['pages'].values()], ['scouted', 'scouted'])
            return {'revisions': []}

        new_scout, new_gate = Mock(return_value=dict(mode='scout')), Mock(side_effect=check_reset)
        result = self.run_job(2, outline={'slides': [{'id': 'other-first'}, {'id': 'other-second'}]},
                              scout_runner=new_scout, gate_runner=new_gate)
        self.assertEqual(result['reused_pages'], [])
        self.assertEqual(new_scout.call_count, 2)
        new_gate.assert_called_once()

    def test_scout_pause_cancels_peers_and_stops_before_gate(self):
        peer_started, peer_stopped = threading.Event(), threading.Event()

        def scout(**kw):
            if kw['page'] == 1:
                self.assertTrue(peer_started.wait(4))
                raise TaskPaused('pause initial scout')
            self.assertEqual(kw['page'], 2)
            peer_started.set()
            self.assertTrue(kw['cancel_event'].wait(4))
            peer_stopped.set()
            return dict(mode='scout')

        callback, gate, build = Mock(side_effect=scout), Mock(), Mock()
        with self.assertRaisesRegex(TaskPaused, 'pause initial scout'):
            self.run_job(3, cfg={'wave_pool_concurrency': 2, 'wave_cancel_grace_seconds': 2},
                         scout_runner=callback, gate_runner=gate, slide_runner=build)
        self.assertTrue(peer_stopped.is_set())
        self.assertCountEqual([c.kwargs['page'] for c in callback.call_args_list], [1, 2])
        gate.assert_not_called()
        build.assert_not_called()

    def test_revision_pause_stops_build_pool_and_keeps_gate_checkpoint(self):
        build_started, build_stopped = threading.Event(), threading.Event()

        def scout(**kw):
            if kw['gate_feedback'] is not None:
                self.assertTrue(build_started.wait(4))
                raise TaskPaused('pause during gate revision')
            return dict(mode='scout')

        def build(**kw):
            self.assertEqual(kw['page'], 1)
            build_started.set()
            self.assertTrue(kw['cancel_event'].wait(4))
            build_stopped.set()
            return dict()

        gate = Mock(return_value={'revisions': [dict(page=2, severity='must_revise', instructions='Change the anchor')]})
        callback = Mock(side_effect=build)
        with self.assertRaisesRegex(TaskPaused, 'pause during gate revision'):
            self.run_job(3, cfg={'wave_pool_concurrency': 1, 'wave_cancel_grace_seconds': 2},
                         scout_runner=scout, gate_runner=gate, slide_runner=callback)
        self.assertTrue(build_stopped.is_set())
        callback.assert_called_once()
        self.assertTrue(self.state()['gate_done'])
        self.assertEqual(self.state()['pages']['2']['spec_status'], 'needs_revision')

    def test_build_failure_stops_dispatch_to_both_pools(self):
        revision_started, revision_stopped = threading.Event(), threading.Event()

        def scout(**kw):
            if kw['gate_feedback'] is not None:
                self.assertEqual(kw['page'], 2)
                revision_started.set()
                self.assertTrue(kw['cancel_event'].wait(4))
                revision_stopped.set()
            return dict(mode='scout')

        def build(**kw):
            self.assertEqual(kw['page'], 1)
            self.assertTrue(revision_started.wait(4))
            raise ValueError('build failed')

        gate = Mock(return_value={'revisions': [dict(page=p, severity='must_revise', instructions='Change hero')
                                                for p in (2, 3)]})
        scout_callback, build_callback = Mock(side_effect=scout), Mock(side_effect=build)
        with self.assertRaisesRegex(RuntimeError, '^Slide authoring failed: P01: build failed$'):
            self.run_job(4, cfg={'wave_pool_concurrency': 1, 'wave_cancel_grace_seconds': 2},
                         scout_runner=scout_callback, gate_runner=gate, slide_runner=build_callback)
        self.assertTrue(revision_stopped.is_set())
        build_callback.assert_called_once()
        self.assertEqual(scout_callback.call_count, 5)
        self.assertEqual(self.state()['pages']['1']['status'], 'failed')
        self.assertEqual(self.state()['pages']['3']['spec_status'], 'needs_revision')

    def test_scout_does_not_touch_locked_pages_and_all_locked_can_finish(self):
        locked = wa.graft_single_slide(wa.init_master_skeleton(fixtures.BLANK, 2),
                                       fixtures.rich_page('Keep my text', 'red'), 1)
        locked_fp = user_pages.fingerprint(locked, 1)

        def locks():
            return [dict(artifact=locked, pages=[1])], [dict(page=1, png=png('red'))]

        locked_file = self.job/'waves/p01/waves/slide-p01-spec.md'
        locked_file.parent.mkdir(parents=True)
        locked_file.write_text('do not replace')
        scout, gate = Mock(return_value=dict(mode='scout')), Mock(return_value={'revisions': []})
        result = self.run_job(2, scout_runner=scout, gate_runner=gate, load_locks=locks)
        self.assertEqual(result['locked_pages_preserved'], [1])
        self.assertEqual(self.calls, [2])
        self.assertEqual(scout.call_args.kwargs['page'], 2)
        self.assertEqual(gate.call_args.kwargs['pages'], [2])
        self.assertEqual(locked_file.read_text(), 'do not replace')
        self.assertEqual(user_pages.fingerprint((self.job/result['delivery_path']).read_bytes(), 1), locked_fp)

        def unify(**kw):
            self.assertEqual(kw['locked_pages'], {1})
            self.assertTrue(kw['overview_image'].is_file())
            return kw['master_path']

        result = self.run_job(1, scout_runner=scout, gate_runner=gate, load_locks=locks, unify_runner=unify)
        self.assertEqual(result['locked_pages_preserved'], [1])
        self.assertEqual(self.calls, [2])
        self.assertEqual(user_pages.fingerprint((self.job/result['delivery_path']).read_bytes(), 1), locked_fp)
        scout.assert_called_once()
        gate.assert_called_once()

    def test_outline_reset_clears_stale_specs_gate_crash_fails_open_and_checkpoints_early(self):
        locked = wa.graft_single_slide(wa.init_master_skeleton(fixtures.BLANK, 2),
                                       fixtures.rich_page('Locked slide', 'red'), 1)

        def locks():
            return [dict(artifact=locked, pages=[1])], [dict(page=1, png=png('red'))]

        p1_spec = self.job/'waves/p01/waves/slide-p01-spec.md'
        p2_waves = self.job/'waves/p02/waves'
        p1_spec.parent.mkdir(parents=True)
        p2_waves.mkdir(parents=True)
        p1_spec.write_text('locked spec untouched')

        def first_scout(**kw):
            (kw['slide_dir']/'waves/slide-p02-spec.md').write_text('old v1 spec')
            save_json(kw['slide_dir']/'waves/art-pack.json', {'version': 'old'})
            save_json(kw['slide_dir']/'waves/scout-fallback-handoff.json', {'old': True})
            return dict(mode='scout')

        def first_gate(**kw):
            save_json(self.job/'waves/director-gate.json', {'old_gate': True})
            return {'revisions': []}

        self.run_job(2, outline={'slides': [{'id': 'a'}, {'id': 'b'}]},
                     scout_runner=first_scout, gate_runner=first_gate, load_locks=locks)
        self.assertTrue((p2_waves/'art-pack.json').is_file())
        self.assertTrue((p2_waves/'slide-p02-spec.md').is_file())
        self.assertTrue((self.job/'waves/director-gate.json').is_file())

        checkpoints_before_build = []
        build_seen = []

        def on_ckpt():
            if not build_seen:
                checkpoints_before_build.append(1)

        def second_scout(**kw):
            self.assertEqual(kw['page'], 2)
            sw = kw['slide_dir']/'waves'
            self.assertFalse((sw/'art-pack.json').exists())
            self.assertFalse((sw/'slide-p02-spec.md').exists())
            self.assertFalse((sw/'scout-fallback-handoff.json').exists())
            self.assertFalse((sw/'director-gate.json').exists())
            self.assertFalse((self.job/'waves/director-gate.json').exists())
            return dict(mode='fallback')

        def crashing_gate(**kw):
            raise RuntimeError('gate crashed')

        def second_build(**kw):
            build_seen.append(kw['page'])
            self.assertGreaterEqual(len(checkpoints_before_build), 2)
            return self.worker(**kw)

        result = self.run_job(2, outline={'slides': [{'id': 'c'}, {'id': 'd'}]},
                              scout_runner=second_scout, gate_runner=crashing_gate,
                              slide_runner=second_build, load_locks=locks, on_checkpoint=on_ckpt)
        self.assertEqual(result['completed_pages'], [2])
        self.assertEqual(p1_spec.read_text(), 'locked spec untouched')
        state = self.state()
        self.assertTrue(state['gate_done'])
        self.assertTrue(state['gate_result'].get('skipped'))
        self.assertIn('gate crashed', state['gate_result'].get('reason', ''))
        saved_gate = json.loads((self.job/'waves/director-gate.json').read_bytes())
        self.assertTrue(saved_gate.get('skipped'))

    def test_gate_malformed_unhashable_page_and_receipt_write_failure_fail_open(self):
        malformed = {'revisions': [{'page': [], 'severity': 'must_revise'},
                                   {'page': True, 'severity': 'must_revise'},
                                   {'page': 1, 'severity': 'note', 'issues': [123]}],
                     'deck_consistency_rules': 'not-a-list'}
        res = self.run_job(2, outline={'slides': [{'id': 'm1'}, {'id': 'm2'}]},
                           scout_runner=lambda **kw: dict(mode='scout'),
                           gate_runner=lambda **kw: malformed)
        self.assertEqual(res['completed_pages'], [1, 2])
        self.assertTrue(self.state()['gate_done'])

        orig_save = wa._save

        def fail_gate_save(job, path, payload):
            if Path(path).name == 'director-gate.json':
                raise OSError('disk full')
            return orig_save(job, path, payload)

        with patch.object(wa, '_save', side_effect=fail_gate_save):
            res2 = self.run_job(2, outline={'slides': [{'id': 'm3'}, {'id': 'm4'}]},
                                scout_runner=lambda **kw: dict(mode='scout'),
                                gate_runner=lambda **kw: (_ for _ in ()).throw(RuntimeError('boom')))
        self.assertEqual(res2['completed_pages'], [1, 2])
        self.assertTrue(self.state()['gate_result'].get('skipped'))

    def test_merge_handles_list_shaped_synthesis_references(self):
        folders = {1: self.job/'waves/p01', 2: self.job/'waves/p02'}
        save_json(self.job/'outline.json', {'slides': [{'id': 's1'}, {'id': 's2'}]})
        for p, folder in folders.items():
            src = folder/'references/design-web/a.jpg'
            src.parent.mkdir(parents=True)
            src.write_bytes(png((p, 1, 2)))
        save_json(folders[1]/'design-study/synthesis.json', {
            'references': {'references/design-web/a.jpg': {'id': 'R1', 'status': 'reviewed'}},
            'sources': {'R1': 'references/design-web/a.jpg'},
        })
        save_json(folders[2]/'design-study/synthesis.json', {
            'review_status': 'author_fallback',
            'references': [{'id': 'P2R1', 'evidence': 'references/design-web/a.jpg'}],
            'sources': [{'id': 'P2R1', 'file': 'references/design-web/a.jpg'}],
        })
        res = wa.merge_slide_study_artifacts(self.job, folders)
        self.assertEqual(res['merged_receipts'], 2)
        syn = json.loads((self.job/'design-study/synthesis.json').read_bytes())
        self.assertIsInstance(syn['references'], dict)
        self.assertIn('references/design-web/wave-p02/a.jpg', syn['references'])
        self.assertEqual(syn['references']['references/design-web/wave-p02/a.jpg']['id'], 'P02_P2R1')

        # Hash-prefixed contact-sheet IDs (e.g. '#01' vs '01') must sanitize cleanly without collisions
        save_json(folders[1]/'decision-plan.json', {
            'references': [
                {'id': '#01', 'evidence': 'references/design-web/a.jpg', 'applications': [{'pages': ['local']}]},
                {'id': '01', 'evidence': 'references/design-web/a.jpg', 'applications': [{'pages': ['local']}]},
            ]
        })
        wa.merge_slide_study_artifacts(self.job, folders)
        merged_ids = [r['id'] for r in json.loads((self.job/'decision-plan.json').read_bytes())['references']]
        self.assertEqual(merged_ids, ['P01_01', 'P01_01_2'])

    def test_scout_concurrency_runs_independently_of_build_pool(self):
        four_scouts = threading.Barrier(4)
        active_builds = 0
        peak_builds = 0
        lock = threading.Lock()

        def scout(**kw):
            four_scouts.wait(4)
            return dict(mode='scout')

        def build(**kw):
            nonlocal active_builds, peak_builds
            with lock:
                active_builds += 1
                peak_builds = max(peak_builds, active_builds)
            time.sleep(0.05)
            with lock:
                active_builds -= 1
            return self.worker(**kw)

        res = self.run_job(4, cfg={'wave_pool_concurrency': 1, 'wave_scout_concurrency': 4},
                           scout_runner=scout, gate_runner=lambda **kw: {'revisions': []},
                           slide_runner=build)
        self.assertEqual(res['completed_pages'], [1, 2, 3, 4])
        self.assertEqual(peak_builds, 1)

    def test_source_only_detects_chinese_uploaded_pdf_and_no_web_phrases(self):
        import wave_workflow as ww
        for text in (
            '请仅用我上传的 PDF，勿联网',
            '仅用我上传的 PDF',
            '只依据上传的材料制作，不联网',
            '严格按照原稿，请勿上网查资料',
            'Do not search online; use only the uploaded PDF.',
        ):
            self.assertTrue(ww._source_only({'brief': text}), text)
        for open_text in (
            '制作一份 BMW 1 Series 发布演讲，可联网补充竞品数据与真实案例图',
            'Build an architectural keynote on modular timber housing.',
        ):
            self.assertFalse(ww._source_only({'brief': open_text}), open_text)


if __name__ == '__main__':
    unittest.main()
