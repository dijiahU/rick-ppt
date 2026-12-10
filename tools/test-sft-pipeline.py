"""Exercise v2 dataset exports through the CLI and check intermediate cleaning."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('build_sft_dataset', Path(__file__).with_name('build-sft-dataset.py'))
dataset = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dataset)
pipeline = dataset.sft_pipeline


def text(value):
    return {'type': 'text', 'text': value}


def image(ref):
    return {'type': 'image', 'ref': ref}


def turn(role, content=None, phase='author', **fields):
    row = {'role': role, 'phase': phase, 'phase_id': phase, 'trainable': role == 'assistant', **fields}
    if content is not None:
        row['content'] = content
    return row


def action(name, args, ident, phase='author'):
    return turn('assistant', phase=phase, call_id=ident, tool_call={'name': name, 'args': args})


def episode(turns=None, *, images=(), gaps=(), pages=4, status='complete', **fields):
    return {
        'schema': 'pptx-sft-episode/v2',
        'task': {'constraints': {'pages': pages}, 'brief': 'original brief'},
        'images': list(images),
        'turns': turns if turns is not None else [turn('user', 'prompt'), turn('assistant', 'answer')],
        'meta': {'source': {'status': status, 'model': 'author-model'}, 'gaps': list(gaps)},
        **fields,
    }


def event(kind, **data):
    return {'kind': kind, 'data': data}


def review(round_number, required=None, **assessment):
    return event('review.result', round=round_number, content={'findings': required or []},
                 visual={'findings': [], 'design_assessment': assessment})


class Export(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'trajectory'
        self.root.mkdir()
        self.out = self.root.parent / 'dataset'

    def run_dir(self, task_id, run_id, doc=None, *, events=(), manifest=None):
        directory = self.root / task_id / run_id
        directory.mkdir(parents=True)
        if manifest is None:
            manifest = {'status': 'complete'}
        if manifest:
            self.write_json(directory / 'manifest.json', manifest)
        if doc is not None:
            self.write_json(directory / 'episode-v2.json', doc)
        if events:
            (directory / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
        return directory

    def write_json(self, path, doc):
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')

    def sidecar(self, run, family, *sessions):
        self.write_json(run / f'{family}-episodes.json',
                        {'schema': f'pptx-{family}-episodes/v1', 'sessions': sessions})

    def rows(self, file):
        return [json.loads(line) for line in (self.out / file).read_bytes().splitlines()]

    def build(self, *flags, fmt='both', root=None, expected=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = dataset.main(['--trajectory-root', str(root or self.root), '--out', str(self.out),
                                   '--format', fmt, *flags])
        self.assertEqual(status, expected, stderr.getvalue())
        return json.loads(stdout.getvalue())

    def test_reconstructs_family_and_routes_all_buckets(self):
        manifest = {'status': 'complete', 'child_runs': [{'run_id': 'content', 'role': 'content'}]}
        parent = self.run_dir(
            'task', 'parent', episode([
                turn('user', 'research prompt', 'research'), turn('assistant', 'research answer', 'research'),
                turn('user', 'unify prompt', 'author-unify'), turn('assistant', 'unify answer', 'author-unify'),
                turn('user', 'repair prompt', 'repair-2'), turn('assistant', 'repair answer', 'repair-2'),
            ]), manifest=manifest, events=[
                event('wave.child', run_id='slide', phase='slide-p02'),
                event('review.child', run_id='visual', role='visual'),
                review(1), review(2, [{'severity': 'required', 'pages': [3]}],
                                  readiness='ready', generated_look='clear',
                                  visual_craft={'composition': {'score': 6}, 'sequence': {'score': 7.5},
                                                'invalid': {'score': True}}),
                review(1, [{'severity': 'required', 'pages': [2]}]),
            ])
        slide = self.run_dir('task', 'slide', episode())
        self.sidecar(slide, 'external-review', episode([
            turn('user', 'review prompt', 'critique'),
            turn('assistant', 'review answer', 'critique', model='critic-model'),
        ], session_id='critique'))
        self.run_dir('task', 'visual', episode([
            turn('user', 'visual prompt', source='external_turn.prepared'),
            turn('assistant', 'visual answer', source='external_turn.result'),
        ]), events=[event('review.parent', run_id='parent', role='visual')])
        self.run_dir('task', 'content', episode())
        scout = self.run_dir('task', 'scout', episode(),
                             events=[event('wave.parent', run_id='parent', phase='scout-p03')])
        self.sidecar(scout, 'art-director', episode(session_id='scout'))
        self.sidecar(parent, 'art-director', episode(session_id='director'))

        report = self.build(root=self.root / 'task')
        self.assertEqual(report['linked_runs'], 4)
        self.assertEqual(report['by_role'],
                         {'design_scout': 2, 'slide_author': 1, 'visual_critic': 2, 'deck_orchestrator': 4})
        self.assertEqual((report['train_tasks'], report['val_tasks'], report['val']), (1, 0, 0))
        rows = self.rows('openai/train.jsonl')
        parent_rows = [r for r in rows if r['run_id'] == 'parent' and r['role'] == 'deck_orchestrator']
        self.assertEqual({r['phase'] for r in parent_rows}, {'research', 'author-unify', 'repair-2'})
        prefixes = {'research': 'research', 'author-unify': 'unify', 'repair-2': 'repair'}
        for row in parent_rows:
            prefix = prefixes[row['phase']]
            self.assertEqual([p['text'] for m in row['messages'] for p in m['content']],
                             [f'{prefix} prompt', f'{prefix} answer'])
        slide_row, = self.rows('openai/by_role/slide_author_train.jsonl')
        self.assertEqual(slide_row['parent_run_id'], 'parent')
        self.assertEqual(slide_row['quality'], {
            'status': 'complete', 'review_rounds': 2, 'required_content': 1, 'required_visual': 0,
            'readiness': 'ready', 'generated_look': 'clear', 'craft_mean_score': 6.75,
            'pages_with_required': [3], 'deck_clean': False, 'page_number': 2, 'page_clean': True,
            'critical_gaps': [], 'non_critical_gaps': [],
        })
        critics = self.rows('openai/by_role/visual_critic_train.jsonl')
        self.assertEqual(next(r['model'] for r in critics if r.get('session_id') == 'critique'), 'critic-model')
        self.assertEqual(next(r['parent_run_id'] for r in critics if r['run_id'] == 'visual'), 'parent')

        report = self.build('--require-review-pass')
        self.assertEqual(report['exported'], 2)
        self.assertEqual(report['skipped_review'], 7)

    def test_latest_review_without_craft_and_deck_wide_required(self):
        self.run_dir('task', 'single', episode(pages=1), events=[
            review(1), review(1, [{'severity': 'required', 'pages': []}]),
        ])
        self.build()
        row, = self.rows('openai/by_role/slide_author_train.jsonl')
        quality = row['quality']
        self.assertIsNone(quality['craft_mean_score'])
        self.assertIs(quality['deck_clean'], False)
        self.assertIs(quality['page_clean'], False)
        self.assertEqual(quality['pages_with_required'], [])

    def test_review_pass_blocks_deck_and_pages_for_unscoped_findings(self):
        for name in ('needs_revision', 'fail', 'failed', 'blocked', 'presentation'):
            receipt = review(1, readiness=name if name != 'presentation' else 'ready')
            if name == 'presentation':
                receipt['data']['content']['presentation_findings'] = ['missing-finding']
            self.run_dir(name, 'parent', episode(), events=[receipt])
            self.run_dir(name, 'slide', episode(),
                         events=[event('wave.parent', run_id='parent', phase='slide-p02')])
        self.assertEqual(self.build()['exported'], 10)
        for row in self.rows('openai/train.jsonl'):
            self.assertIs(row['quality']['deck_clean'], False)
            if row['role'] == 'slide_author':
                self.assertIs(row['quality']['page_clean'], False)
        filtered = self.build('--require-review-pass')
        self.assertEqual((filtered['exported'], filtered['skipped_review']), (0, 10))

    def test_review_presentation_ids_prove_other_pages_unaffected(self):
        receipt = review(1, [{'id': 'layout', 'severity': 'suggestion', 'pages': [2]}], readiness='ready')
        receipt['data']['content']['presentation_findings'] = ['layout']
        self.run_dir('task', 'parent', episode(), events=[receipt])
        for number in (1, 2):
            phase = f'slide-p0{number}'
            self.run_dir('task', phase, episode(), events=[event('wave.parent', run_id='parent', phase=phase)])
        report = self.build('--require-review-pass')
        self.assertEqual((report['exported'], report['skipped_review']), (1, 2))
        row, = self.rows('openai/train.jsonl')
        self.assertEqual(row['quality']['page_number'], 1)
        self.assertIs(row['quality']['page_clean'], True)
        self.assertIs(row['quality']['deck_clean'], False)

    def test_orphan_parent_events_still_route_and_record_parent(self):
        self.run_dir('task', 'slide', episode(),
                     events=[event('wave.parent', run_id='absent-wave', phase='slide-p04')])
        self.run_dir('task', 'critic', episode(),
                     events=[event('review.parent', run_id='absent-review', role='visual')])
        self.assertEqual(self.build()['linked_runs'], 2)
        slide, = self.rows('openai/by_role/slide_author_train.jsonl')
        self.assertEqual((slide['parent_run_id'], slide['phase'], slide['quality']['page_number']),
                         ('absent-wave', 'slide-p04', 4))
        critic, = self.rows('openai/by_role/visual_critic_train.jsonl')
        self.assertEqual(critic['parent_run_id'], 'absent-review')

    def test_single_page_multiple_phases_get_independent_roles_and_turns(self):
        authors = ('author', 'slide-p01')
        orchestration = ('research', 'repair-1', 'content-evidence', 'author-unify')
        turns = [turn(role, phase + '-' + role, phase) for phase in (*authors, *orchestration)
                 for role in ('user', 'assistant')]
        self.run_dir('task', 'mixed', episode(turns, pages=1))
        report = self.build()
        self.assertEqual(report['by_role']['slide_author'], 2)
        self.assertEqual(report['by_role']['deck_orchestrator'], 4)
        for row in self.rows('openai/train.jsonl'):
            phase = row['phase']
            self.assertEqual(row['role'], 'slide_author' if phase in authors else 'deck_orchestrator')
            self.assertEqual([m['content'][0]['text'] for m in row['messages']],
                             [phase + '-user', phase + '-assistant'])

    def test_filters_status_missing_turns_tokens_and_scoped_gaps(self):
        old = self.run_dir('task', 'missing', events=[event('capture.finished')], manifest={})
        (old / 'events.jsonl').write_text('malformed legacy events\n')
        self.run_dir('task', 'interrupted', episode(), manifest={'status': 'interrupted'})
        self.run_dir('task', 'empty', episode([turn('user', 'no training target')]))
        self.run_dir('task', 'long', episode([turn('user', 'prompt'), turn('assistant', '字' * 1400)]))
        self.run_dir('task', 'mixed', episode([
            turn('user', 'research prompt', 'research'), turn('assistant', 'research answer', 'research'),
            turn('user', 'repair prompt', 'repair'), turn('assistant', 'repair answer', 'repair'),
        ], gaps=[
            {'code': 'safe_text_unavailable', 'phase_id': 'repair'},
            {'code': 'hosted_search_observation_unavailable'},
            {'code': 'snapshot_incomplete', 'phase_id': 'research'},
        ]))
        report = self.build('--max-tokens', '100')
        for reason in ('skipped_status', 'skipped_missing_v2', 'skipped_turns',
                       'skipped_over_max_tokens', 'skipped_gaps'):
            self.assertEqual(report[reason], 1, reason)
        row, = self.rows('openai/train.jsonl')
        self.assertEqual(row['phase'], 'research')
        self.assertEqual(row['quality']['non_critical_gaps'],
                         ['hosted_search_observation_unavailable', 'snapshot_incomplete'])
        report = self.build('--status', '', '--include-gapped', '--max-tokens', '0')
        self.assertEqual(report['exported'], 4)
        repair = next(r for r in self.rows('openai/train.jsonl') if r['phase'] == 'repair')
        self.assertEqual(repair['quality']['critical_gaps'], ['safe_text_unavailable'])

    def test_deterministic_task_split_and_format_registration(self):
        for task in ('a', 'b', 'c', 'd'):
            self.run_dir(task, 'same-id', episode(pages=1))
            self.run_dir(task, 'second', episode())
        stale_info = self.out / 'llamafactory/dataset_info.json'
        stale_info.parent.mkdir(parents=True)
        self.write_json(stale_info, {'obsolete': True})
        for fmt in ('openai', 'llamafactory'):
            stale_role = self.out / fmt / 'by_role/slide_author.jsonl'
            stale_role.parent.mkdir(parents=True)
            stale_role.write_text('obsolete unsplit output\n')
        first = self.build('--seed', '97', '--val-ratio', '0.5')
        train = self.rows('openai/train.jsonl')
        validation = self.rows('openai/val.jsonl')
        train_tasks = {r['task_id'] for r in train}
        val_tasks = {r['task_id'] for r in validation}
        self.assertEqual((len(train), len(validation), len(train_tasks), len(val_tasks)), (4, 4, 2, 2))
        self.assertFalse(train_tasks & val_tasks)
        self.assertEqual(val_tasks, {r['task_id'] for r in self.rows('llamafactory/val.jsonl')})
        self.assertEqual(first, self.build('--seed', '97', '--val-ratio', '0.5'))
        self.assertEqual(validation, self.rows('openai/val.jsonl'))
        info = json.loads((self.out / 'dataset_info.json').read_bytes())
        self.assertFalse(stale_info.exists())
        self.assertEqual(info['train']['file_name'], 'llamafactory/train.jsonl')
        self.assertEqual(info['val']['file_name'], 'llamafactory/val.jsonl')
        self.assertEqual(info['val']['columns'], {'messages': 'conversations', 'images': 'images'})
        for role in pipeline.ROLES:
            for split in ('train', 'val'):
                name = f'{role}_{split}'
                self.assertEqual(info[name]['file_name'], f'llamafactory/by_role/{name}.jsonl')
                self.assertTrue((self.out / info[name]['file_name']).is_file())
        for fmt in ('openai', 'llamafactory'):
            self.assertFalse((self.out / fmt / 'by_role/slide_author.jsonl').exists())
            role_train = {row['task_id'] for row in self.rows(f'{fmt}/by_role/slide_author_train.jsonl')}
            role_val = {row['task_id'] for row in self.rows(f'{fmt}/by_role/slide_author_val.jsonl')}
            self.assertEqual(role_train, train_tasks)
            self.assertEqual(role_val, val_tasks)
            self.assertFalse(role_train & val_tasks)
            self.assertFalse(role_train & role_val)
        self.assertEqual(json.loads((self.out / 'report.json').read_bytes()), first)
        self.assertEqual(self.build('--val-ratio', '0')['val'], 0)
        self.assertEqual(self.build('--val-ratio', '1')['train'], 0)

    def test_dry_run_checks_formats_and_leaves_no_outputs(self):
        self.run_dir('task', 'single', episode())
        dry = self.build('--dry-run')
        self.assertFalse(self.out.exists())
        actual = self.build()
        self.assertEqual({**dry, 'dry_run': False}, actual)

    def test_formats_can_be_selected_independently(self):
        self.run_dir('task', 'single', episode())
        self.assertEqual(self.build(fmt='openai')['exported'], 1)
        self.assertFalse((self.out / 'llamafactory').exists())
        self.out = self.root.parent / 'sharegpt-only'
        self.assertEqual(self.build(fmt='llamafactory')['exported'], 1)
        self.assertFalse((self.out / 'openai').exists())

    def test_images_are_scoped_verified_and_shared_by_formats(self):
        a_sha = sha256(b'image A').hexdigest()
        b_sha = sha256(b'image B').hexdigest()
        doc = episode([
            turn('system', 'instructions', 'research'),
            turn('user', [text(' instructions '), image(12), text('<image> note')], 'research'),
            turn('tool', [image(12)], 'research', source='image_view'),
            turn('assistant', 'result', 'research'),
            turn('user', [image(8)], 'repair', source='phase.input_images'),
            action('write_file', {'code': "print('<image>')"}, 'same-id', 'repair'),
            turn('assistant', 'finished', 'repair'),
        ], images=[
            {'ref': 100, 'path': 'unused.png', 'sha256': a_sha},
            {'ref': 8, 'path': 'b.png', 'sha256': b_sha},
            {'ref': 12, 'path': 'a.png', 'sha256': a_sha},
        ])
        run = self.run_dir('task', 'images', doc)
        (run / 'a.png').write_bytes(b'image A')
        (run / 'b.png').write_bytes(b'image B')
        before = {p.name: p.read_bytes() for p in run.iterdir()}
        report = self.build('--openai-image-mode', 'relative')
        self.assertEqual(report['unique_images'], 2)
        a_path = f'img/{a_sha[:2]}/{a_sha}.png'
        b_path = f'img/{b_sha[:2]}/{b_sha}.png'
        share = {r['phase']: r for r in self.rows('llamafactory/train.jsonl')}
        self.assertEqual(share['research']['images'], [a_path, a_path])
        self.assertEqual(share['repair']['images'], [b_path])
        for row in share.values():
            messages = row['conversations']
            self.assertEqual(sum(m['value'].count('<image>') for m in messages), len(row['images']))
            if messages[0]['from'] == 'system':
                messages = messages[1:]
            self.assertEqual(len(messages) % 2, 0)
            self.assertTrue(all(m['from'] in ('human', 'observation') for m in messages[::2]))
            self.assertTrue(all(m['from'] in ('gpt', 'function_call') for m in messages[1::2]))
        self.assertIn('<image_tag> note', share['research']['conversations'][1]['value'])
        func, = [m for m in share['repair']['conversations'] if m['from'] == 'function_call']
        self.assertEqual(json.loads(func['value']), {'name': 'write_file', 'arguments': {'code': "print('<image>')"}})
        openai = {r['phase']: r for r in self.rows('openai/train.jsonl')}
        messages = openai['research']['messages']
        self.assertEqual(messages[1]['content'], [
            {'type': 'image_url', 'image_url': {'url': a_path}}, text('<image> note'),
        ])
        self.assertFalse(messages[2]['trainable'])
        self.assertEqual(messages[2]['tool_calls'][0]['function']['name'], 'image_view')
        self.assertEqual(messages[3]['tool_call_id'], messages[2]['tool_calls'][0]['id'])
        self.assertEqual(messages[3]['content'], [text('[image observation attached below]')])
        self.assertEqual(messages[4], {'role': 'user', 'trainable': False,
                                      'content': [{'type': 'image_url', 'image_url': {'url': a_path}}]})
        self.assertEqual(messages[-1]['trainable'], True)
        self.assertEqual(openai['research']['task'], doc['task'])
        self.assertEqual((self.out / a_path).read_bytes(), b'image A')
        self.assertEqual((self.out / b_path).read_bytes(), b'image B')
        info = json.loads((self.out / 'dataset_info.json').read_bytes())
        for row in self.rows(info['deck_orchestrator_train']['file_name']):
            self.assertTrue(all((self.out / path).is_file() for path in row['images']))
        self.assertEqual(before, {p.name: p.read_bytes() for p in run.iterdir()})

    def test_tool_images_are_user_inputs_and_data_urls_cost_only_image_tokens(self):
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8'
                               '/x8AAwMCAO+nl1sAAAAASUVORK5CYII=')
        digest = sha256(png).hexdigest()
        doc = episode([turn('user', 'inspect'), action('image_view', {}, 'view'),
                       turn('tool', [text('description'), image(0), text('other text')], call_id='view'),
                       turn('assistant', 'answer')],
                      images=[{'ref': 0, 'path': 'image.jpg', 'sha256': digest}])
        run = self.run_dir('task', 'run', doc)
        (run / 'image.jpg').write_bytes(png)

        output = self.build(fmt='openai')
        embedded, = self.rows('openai/train.jsonl')
        tool, attach = embedded['messages'][2:4]
        self.assertEqual(tool['role'], 'tool')
        self.assertEqual(tool['content'], [text('description'), text('other text')])
        self.assertEqual(tool['tool_call_id'], embedded['messages'][1]['tool_calls'][0]['id'])
        self.assertEqual((attach['role'], attach['trainable']), ('user', False))
        href = attach['content'][0]['image_url']['url']
        header, data = href.split(',', 1)
        self.assertEqual(header, 'data:image/png;base64')
        self.assertEqual(base64.b64decode(data), png)
        expected = pipeline._estimate(
            ['inspect', 'description', 'other text', 'answer', '{"name": "image_view", "arguments": {}}'], 1)
        self.assertEqual(pipeline._output_tokens({'openai': embedded}), expected)
        self.assertEqual(embedded['tokens'], expected)

        relative_report = self.build('--openai-image-mode', 'relative', fmt='openai')
        relative, = self.rows('openai/train.jsonl')
        self.assertEqual(relative['messages'][3]['content'][0]['image_url']['url'],
                         f'img/{digest[:2]}/{digest}.jpg')
        self.assertEqual(relative['tokens'], embedded['tokens'])
        self.assertEqual(relative_report['token_stats'], output['token_stats'])

    def test_exported_images_have_independent_inodes_and_leave_archive_read_only(self):
        digest = sha256(b'image').hexdigest()
        path = f'raw-blobs/{digest}.png'
        doc = episode([turn('user', [image(0)]), turn('assistant', 'answer')],
                      images=[{'ref': 0, 'path': path, 'sha256': digest}])
        run = self.run_dir('task', 'run', doc)
        source = run / path
        source.parent.mkdir()
        source.write_bytes(b'image')
        source.chmod(0o400)
        target = self.out / f'img/{digest[:2]}/{digest}.png'
        target.parent.mkdir(parents=True)
        os.link(source, target)  # Existing v2 output from before the image-copy fix.
        self.assertEqual(source.stat().st_ino, target.stat().st_ino)
        for previous_export in (True, False):
            with self.subTest(previous_export=previous_export):
                with patch.object(pipeline.os, 'link', side_effect=AssertionError('v2 cannot hardlink')):
                    self.build()
                self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
                target.write_bytes(b'modified output')
                self.assertEqual(source.read_bytes(), b'image')
                self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o400)
                target.unlink()

    def test_failed_export_preserves_existing_files_and_images(self):
        run = self.run_dir('task', 'a', episode())
        self.build()
        before = {p.relative_to(self.out): (p.read_bytes(), p.stat().st_ino)
                  for p in self.out.rglob('*') if p.is_file()}
        digest = sha256(b'new').hexdigest()
        self.write_json(run / 'episode-v2.json', episode(
            [turn('user', [image(0)]), turn('assistant', 'new export')],
            images=[{'ref': 0, 'path': 'new.png', 'sha256': digest}]))
        (run / 'new.png').write_bytes(b'new')
        broken = self.run_dir('task', 'z')
        (broken / 'episode-v2.json').write_text('broken JSON')
        report = self.build(expected=1)
        self.assertEqual(report['failed'], 1)
        after = {p.relative_to(self.out): (p.read_bytes(), p.stat().st_ino)
                 for p in self.out.rglob('*') if p.is_file()}
        self.assertEqual(after, before)

    def test_staging_write_failure_preserves_previous_dataset(self):
        run = self.run_dir('task', 'run', episode())
        self.build()
        before = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob('*') if p.is_file()}
        self.write_json(run / 'episode-v2.json', episode([turn('user', 'new'), turn('assistant', 'new')]))
        original_publish = pipeline.publish

        def fail_report(path, value, **options):
            if path.name == 'report.json':
                raise OSError('staging write failed')
            original_publish(path, value, **options)

        with patch.object(pipeline, 'publish', side_effect=fail_report), redirect_stderr(io.StringIO()):
            status = dataset.main(['--trajectory-root', str(self.root), '--out', str(self.out), '--format', 'both'])
        self.assertEqual(status, 2)
        after = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob('*') if p.is_file()}
        self.assertEqual(after, before)
        self.assertFalse(list(self.out.glob('.sft-*')))

    def test_rejects_bad_archive_paths_and_hashes_even_with_known_digest(self):
        contents = b'original'
        digest = sha256(contents).hexdigest()
        filenames = ['valid.png', 'bad.png', 'direct-link.png', 'dir-link/valid.png', '../valid.png']
        for i, filename in enumerate(filenames + [str(self.root / 'source.png')]):
            doc = episode([turn('user', [image(0)]), turn('assistant', 'yes')],
                          images=[{'ref': 0, 'path': filename, 'sha256': digest}])
            run = self.run_dir('task', f'run-{i}', doc)
            (run / 'valid.png').write_bytes(contents)
            (run / 'bad.png').write_bytes(b'wrong')
            (run / 'direct-link.png').symlink_to('valid.png')
            (run / 'dir-link').symlink_to(run, target_is_directory=True)
        (self.root / 'source.png').write_bytes(contents)
        for flags in (('--dry-run',), ()):
            report = self.build('--include-gapped', *flags, expected=1)
            self.assertEqual((report['exported'], report['failed'], report['unique_images']), (1, 5, 1))

    def test_rejects_corrupt_and_symlinked_dataset_images(self):
        digest = sha256(b'bytes').hexdigest()
        doc = episode([turn('user', [image(0)]), turn('assistant', 'yes')],
                      images=[{'ref': 0, 'path': 'media.png', 'sha256': digest}])
        run = self.run_dir('task', 'run', doc)
        (run / 'media.png').write_bytes(b'bytes')
        destination = self.out / 'img' / digest[:2] / f'{digest}.png'
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b'wrong')
        self.assertEqual(self.build(expected=1)['failed'], 1)
        self.assertEqual(destination.read_bytes(), b'wrong')
        destination.unlink()
        destination.symlink_to(run / 'media.png')
        self.assertEqual(self.build(expected=1)['failed'], 1)
        self.assertTrue(destination.is_symlink())

    def test_over_budget_filter_uses_cleaned_phase_size(self):
        phases = ('research', 'author', 'author-unify', 'repair-1', 'repair-2')
        turns = []
        for phase in phases:
            turns += [turn('user', 'x' * 70000, phase),
                      action('shell', {'command': 'process'}, 'same', phase),
                      turn('tool', 'T' * 300000, phase, call_id='same'),
                      turn('assistant', 'y' * 80000, phase)]
        self.assertGreater(pipeline._raw_tokens(turns), 500000)
        self.run_dir('task', 'parent', episode(turns))
        report = self.build()
        self.assertEqual(report['exported'], len(phases))
        self.assertEqual(report['skipped_over_max_tokens'], 0)
        lengths = report['tokens_by_role']['deck_orchestrator']
        self.assertGreater(lengths['before']['p50'], 100000)
        self.assertLess(lengths['after']['p50'], 41000)
        self.assertLessEqual(report['token_stats']['max'], 131072)

    def test_r2_blockers_rollback_uncertain_stale_formats_and_openai_10_image_cap(self):
        # 1. Mid-publish os.replace EACCES rolls back ALL already-replaced files
        run = self.run_dir('task-a', 'run-1', episode([turn('user', 'v1'), turn('assistant', 'v1')]))
        self.build('--format', 'both', '--seed', '42')
        before = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob('*') if p.is_file()}
        self.write_json(run / 'episode-v2.json', episode([turn('user', 'v2'), turn('assistant', 'v2')]))
        real_replace = os.replace

        def fail_openai_train(src, dst):
            if Path(dst).as_posix().endswith('openai/train.jsonl'):
                raise PermissionError(13, 'EACCES', str(dst))
            return real_replace(src, dst)

        with patch.object(pipeline.os, 'replace', side_effect=fail_openai_train), redirect_stderr(io.StringIO()):
            status = dataset.main(['--trajectory-root', str(self.root), '--out', str(self.out), '--format', 'both'])
        self.assertEqual(status, 2)
        after = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob('*') if p.is_file()}
        self.assertEqual(after, before)

        # 2. Re-running single format (--format openai --seed 97) cleans stale llamafactory & dataset_info.json
        self.build('--format', 'openai', '--seed', '97')
        self.assertFalse((self.out / 'dataset_info.json').exists())
        self.assertFalse((self.out / 'llamafactory/train.jsonl').exists())
        self.assertFalse((self.out / 'llamafactory/by_role/deck_orchestrator_train.jsonl').exists())

        # 3. Visual readiness='uncertain' must NOT pass --require-review-pass
        uncertain = {'round': 1, 'content': {'findings': [], 'pages_reviewed': [1]},
                     'visual': {'findings': [], 'pages_reviewed': [1],
                                'design_assessment': {'readiness': 'uncertain'}}}
        self.run_dir('task-uncertain', 'run-u', episode([turn('user', 'u'), turn('assistant', 'ok')]),
                     events=[{'kind': 'review.result', 'data': uncertain}])
        rep_u = self.build('--format', 'openai', '--require-review-pass', '--dry-run')
        self.assertEqual(rep_u['exported'], 0)
        self.assertGreaterEqual(rep_u['skipped_review'], 1)

        # 4. OpenAI image cap defaults to 0 (unlimited for open-source), and --openai-max-images 10 enforces OpenAI cloud cap
        imgs = []
        img_parts = []
        rdir = self.root / 'task-manyimg' / 'run-m'
        rdir.mkdir(parents=True)
        for i in range(12):
            data = f'PNGDATA-{i}'.encode()
            fn = f'img-{i}.png'
            (rdir / fn).write_bytes(data)
            imgs.append({'ref': i, 'path': fn, 'sha256': sha256(data).hexdigest()})
            img_parts.append(image(i))
        self.write_json(rdir / 'manifest.json', {'status': 'complete'})
        self.write_json(rdir / 'episode-v2.json', episode([turn('user', img_parts), turn('assistant', 'seen')], images=imgs))
        rep_default = self.build('--format', 'both', '--dry-run')
        self.assertEqual(rep_default['skipped_openai_max_images'], 0)
        self.assertEqual(rep_default['exported_by_format']['llamafactory'], rep_default['exported_by_format']['openai'])
        rep_cap10 = self.build('--format', 'both', '--openai-max-images', '10', '--dry-run')
        self.assertEqual(rep_cap10['skipped_openai_max_images'], 1)
        self.assertEqual(rep_cap10['exported_by_format']['llamafactory'], rep_cap10['exported_by_format']['openai'] + 1)
        # 5. Omitting --format defaults directly to LLaMA-Factory 128K multimodal export
        out_lf = self.out / 'default-lf'
        with redirect_stdout(io.StringIO()) as buf:
            rc = dataset.main(['--trajectory-root', str(self.root), '--out', str(out_lf)])
        self.assertEqual(rc, 0)
        rep_lf = json.loads(buf.getvalue())
        self.assertEqual(list(rep_lf['exported_by_format'].keys()), ['llamafactory'])
        self.assertTrue((out_lf / 'dataset_info.json').is_file())
        self.assertTrue((out_lf / 'llamafactory/train.jsonl').is_file())
        self.assertFalse((out_lf / 'openai').exists())


class Cleaning(unittest.TestCase):
    def test_compacts_only_adjacent_reads_and_preserves_authoring_signals(self):
        tools = ('run_script', 'write_file', 'edit_file', 'shell', 'pptx_update', 'image_view')
        code = 'some code' * 500
        assistant = 'assistant response' * 800
        turns = [turn('system', 'system prompt'),
                 turn('user', [text(' system prompt '), text('task metadata'), image(12)],
                      source='phase.input_images'),
                 action('read', {'command': 'cat skill.md'}, 'a'),
                 turn('tool', 'a' * 31000, call_id='a', exit_code=0),
                 action('read', {'command': 'cat fonts.txt'}, 'b'),
                 turn('tool', 'b' * 31000, call_id='b', exit_code=2),
                 turn('assistant', assistant),
                 action('read', {'command': 'cat final.txt'}, 'c'),
                 turn('tool', 'separate read', call_id='c')]
        for name in tools:
            turns += [action(name, {'code': code}, name),
                      turn('tool', [text('HEAD' + 'm' * 40000), image(3), text('m' * 30000 + 'TAIL')],
                           call_id=name)]
        before = json.dumps(turns)
        clean = list(pipeline._clean_turns(turns, 'slide_author', 32))
        self.assertEqual(json.dumps(turns), before)
        self.assertEqual(clean[1]['content'], [text('task metadata'), image(12)])
        self.assertEqual(clean[1]['source'], 'phase.input_images')
        self.assertEqual(clean[2]['tool_call']['args'], {'commands': ['cat skill.md', 'cat fonts.txt']})
        self.assertIn('exit codes: 0, 2', clean[3]['content'])
        self.assertGreater(len(clean[3]['content']), 32)
        self.assertLessEqual(len(clean[3]['content']), 600)
        self.assertEqual(clean[4]['content'], assistant)
        self.assertEqual(clean[5]['tool_call']['args'], {'commands': ['cat final.txt']})
        for cmd, result, name in zip(clean[7::2], clean[8::2], tools):
            self.assertEqual(cmd['tool_call'], {'name': name, 'args': {'code': code}})
            self.assertEqual(result['content'][1], image(3))
            clipped = ''.join(p['text'] for p in result['content'] if p['type'] == 'text')
            self.assertEqual(len(clipped), 32)
            self.assertTrue(clipped.startswith('HEAD'))
            self.assertTrue(clipped.endswith('TAIL'))
            self.assertIn('[truncated]', clipped)

    def test_does_not_merge_read_with_image_or_non_read(self):
        turns = [action('read', {'command': 'cat x'}, 'a'), turn('tool', [image(7)], call_id='a'),
                 action('read', {'command': 'cat y'}, 'b'), turn('tool', 'raw', call_id='b'),
                 action('shell', {'command': 'cat z | sort'}, 'c'), turn('tool', 'raw', call_id='c')]
        clean = list(pipeline._clean_turns(turns, 'deck_orchestrator', 4000))
        self.assertEqual(clean[:2], turns[:2])
        self.assertEqual(clean[2]['tool_call']['args'], {'commands': ['cat y']})
        self.assertEqual(clean[-2:], turns[-2:])
        self.assertEqual(list(pipeline._clean_turns(turns, 'visual_critic', 4000)), turns)

    def test_reindexes_references_per_sample_in_first_seen_order(self):
        turns = [turn('user', [image(20), image(2), image(20)])]
        catalog = [{'ref': n, 'path': str(n)} for n in (1, 2, 20)]
        cleaned, used = pipeline._reindex(turns, catalog)
        self.assertEqual(cleaned[0]['content'], [image(0), image(1), image(0)])
        self.assertEqual(used, [{'ref': 0, 'path': '20'}, {'ref': 1, 'path': '2'}])

    def test_prescribed_token_formula(self):
        self.assertEqual(pipeline._estimate(['界' * 14, 'a' * 38], 2), 2020)


if __name__ == '__main__':
    unittest.main()
