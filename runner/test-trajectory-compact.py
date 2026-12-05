"""Offline tests for shared immutable storage, retention and strict replay."""
import errno
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from trajectory import REPO_ROOT, Trajectory, digest
from trajectory_compact import BENCH, FROZEN_PILOT, RunPlan, pilot_tasks
from trajectory_replay import list_run, read_json, restore_snapshot

RUNNER = Path(__file__).resolve().parent


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(self.temp).resolve()
        self.archive = self.base / 'archive'
        self.job = self.base / 'job'
        self.job.mkdir()

    def recorder(self, task=None, **cfg):
        run = Trajectory(cfg, {'id': task or str(uuid.uuid4())}, self.archive)
        self.addCleanup(self.close, run)
        return run

    @staticmethod
    def close(run):
        if not run.events.closed:
            run.finish('interrupted')

    def command(self, script, *args):
        return subprocess.run([sys.executable, '-B', '-W', 'error', str(script), *map(str, args)],
                              cwd=self.base, capture_output=True, text=True)

    def prune(self, root, *args):
        result = self.command(RUNNER / 'prune_trajectories.py', '--root', root, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_shared_inodes_secrets_and_cross_device_fallback(self):
        runs = [self.recorder(token='private-credential')]
        runs.extend((self.recorder(runs[0].task['id']), self.recorder()))
        data = b'\xffimmutable-font'
        sha = digest(data)
        cas = self.archive / '_cas/raw-blobs'
        for run in runs:
            row = run.artifact(data, 'font.ttc', 'files')
            for path in (run.root / 'raw-blobs' / sha, run.root / 'blobs' / sha, run.root / row['path']):
                self.assertTrue(path.samefile(cas / sha))
                self.assertEqual(path.stat().st_mode & 0o777, 0o400)

        secret = b'\xff' * (1024 * 1024 - 3) + b'private-credential'
        before = set(cas.iterdir())
        ref = runs[0].store_stream(io.BytesIO(secret))
        self.assertIsNone(ref['raw_sha256'])
        self.assertEqual(before, set(cas.iterdir()))
        self.assertNotIn(b'private-credential', (runs[0].root / 'blobs' / ref['sha256']).read_bytes())
        link = os.link
        def across(src, dst):
            if (src.parent == cas) != (dst.parent == cas):
                raise OSError(errno.EXDEV, 'different devices')
            link(src, dst)
        with patch('trajectory_artifacts.os.link', side_effect=across):
            row = runs[0].artifact(b'second', 'font.otf', 'files')
        local = runs[0].root / row['path']
        self.assertEqual(local.read_bytes(), b'second')
        self.assertFalse(local.samefile(cas / digest(b'second')))
        self.assertEqual(local.stat().st_mode & 0o777, 0o400)

    def test_pilot_is_read_from_verifier_with_fixed_fallback(self):
        second = str(uuid.uuid4())
        with patch('trajectory_compact.BENCH', self.base):
            pilot_tasks.cache_clear()
            self.addCleanup(pilot_tasks.cache_clear)
            self.assertEqual(pilot_tasks(), {FROZEN_PILOT})
            (self.base / 'verify_pilot_images.py').write_text(f'TASK = "{second}"')
            pilot_tasks.cache_clear()
            self.assertEqual(pilot_tasks(), {FROZEN_PILOT, second})
            with self.assertRaisesRegex(ValueError, 'Frozen historical pilot'):
                self.recorder(second)
        self.assertFalse((self.archive / second).exists())

    def test_redaction_scope_sampling_and_transient_preview(self):
        run = self.recorder()
        self.assertEqual(run.clean_text(str(REPO_ROOT / 'runner')), '$REPO/runner')
        self.assertEqual(run.register(REPO_ROOT), 'repo')
        self.assertIsNone(run.snapshot(REPO_ROOT, 'phase.before'))
        self.assertNotIn(REPO_ROOT, run.roots)
        for name in ('output/tmp42/preview.pptx', 'nested/output/tmp-a/preview.pptx', 'job.pending', 'job.tmp'):
            path = self.job / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(self.base / 'already-gone')
        (self.job / 'vanished.tmp').symlink_to(self.base, target_is_directory=True)
        (self.job / 'preview.pptx').write_bytes(b'stable')
        run.sample(self.job)
        self.assertFalse(list((run.root / 'snapshots').iterdir()))
        run.cfg['trajectory_interval_snapshots'] = True
        run.sample(self.job)
        index, = (run.root / 'snapshots').iterdir()
        self.assertEqual(read_json(index)['files'].keys(), {'preview.pptx'})
        self.assertEqual(read_json(index)['reason'], 'interval')
        self.assertFalse(run.gaps)
        run.sample(self.job)
        self.assertEqual([index], list((run.root / 'snapshots').iterdir()))

    def author(self, **cfg):
        run = self.recorder(**cfg)
        viewed = b'\xffobserved image'
        for name, data in [('a.py', str(REPO_ROOT / 'runner').encode()), ('a.xml', b'<p/>'),
                           ('page.png', viewed), ('intermediate.pdf', b'%PDF-intermediate'),
                           ('unused.png', b'\xffunused'), ('font.ttf', b'\xffshared font')]:
            (self.job / name).write_bytes(data)
        run.begin('author', self.job, 'supplied prompt', [], input_images_recording='host-frozen-input/v1')
        info = {'request_id': 'req', 'thread_id': 'thread', 'client_message_id': 'message',
                'transport': 'codex-app-server', 'observation': 'host_frozen_local_image'}
        run.turn_input('prepared', {**info, 'text': 'turn prompt', 'images': []})
        run.turn_input('accepted', {**info, 'turn_id': 'turn'})
        run.consume({'type': 'thread.started', 'thread_id': 'thread'})
        run.consume({'type': 'turn.started'})
        marker = self.job / 'marker.txt'
        marker.write_text('one')
        unused = run.snapshot(self.job, 'interval')
        run.snapshot(self.job, 'after.command_execution')
        marker.write_text('two')
        bound = run.snapshot(self.job, 'interval')
        item = {'type': 'image_view', 'id': 'view', 'path': '$TASK/page.png'}
        for kind in ('item.started', 'item.completed'):
            run.consume({'type': kind, 'item': item})
        run.consume({'type': 'item.completed', 'item': {'id': 'answer', 'type': 'agent_message', 'text': 'done'}})
        version = run.artifact(b'\xffsecond projection', 'v2.jpg', 'images')
        layout = run.artifact(b'\xffround evidence', 'round.webp', 'images')
        (run.root / 'episode-v2.json').write_text(json.dumps({'images': [version['path']]}))
        (run.root / 'layout-rounds.jsonl').write_text(json.dumps({'thumbnail_sha256': layout['original']['sha256']}) + '\n')
        intermediate = run.artifact(b'PKintermediate', 'draft.pptx', 'render-input')
        self.assertTrue((run.root / intermediate['path']).exists())
        final = run.artifact(b'PKfinal', 'deliver.pptx', 'delivered', final=True)
        run.emit('delivery.completed', {'artifact_sha256': final['original']['raw_sha256']})
        run.end(result='done')
        return run, unused, bound, intermediate

    def test_finish_retention_gzip_binding_and_real_gate(self):
        run, unused, bound, intermediate = self.author()
        original_hashes = {}
        def export_and_freeze(root):
            path = write_episode(root)
            for p in [*root.glob('episode*.json'), *root.glob('*.jsonl'), *root.glob('final/*'), root/'README.md']:
                original_hashes[p] = digest(p.read_bytes())
            return path
        from training_export import write_episode
        with patch('training_export.write_episode', side_effect=export_and_freeze):
            root = run.finish('complete')
        for p, sha in original_hashes.items():
            self.assertEqual(digest(p.read_bytes()), sha)
        self.assertFalse((root / intermediate['path']).exists())
        self.assertFalse(list((root / 'snapshots').glob('*.json')))
        self.assertFalse((root / 'snapshots' / (unused + '.json.gz')).exists())
        self.assertIn(bound, {s['id'] for s in list_run(root)['snapshots']})
        episode = read_json(root / 'episode.json')
        image, = episode['images']
        self.assertIn(bound, [s['id'] for s in image['binding']['snapshots']])
        for data in (b'%PDF-intermediate', b'PKintermediate', b'\xffunused'):
            sha = digest(data)
            for folder in (root/'raw-blobs', root/'blobs', self.archive/'_cas/raw-blobs'):
                self.assertFalse((folder/sha).exists())
        plan = RunPlan(root)
        for data in (b'PKfinal', b'\xffobserved image', b'\xffsecond projection', b'\xffround evidence',
                     b'<p/>', b'supplied prompt', b'turn prompt', b'\xffshared font'):
            self.assertEqual((root/'raw-blobs'/digest(data)).read_bytes(), data)
        self.assertEqual((root/'blobs'/digest(b'$REPO/runner')).read_bytes(), b'$REPO/runner')
        self.assertIn(digest(str(REPO_ROOT / 'runner').encode()), plan.keep)
        self.assertGreater(plan.manifest['compacted']['pruned_blobs'], 0)
        check = self.command(BENCH / 'verify_trajectory.py', run.task['id'], '--root', self.archive)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        verified, = json.loads(check.stdout)['runs']
        self.assertEqual(verified['problems'], [])
        self.assertEqual(verified['image_verification']['verified_view_events'], 1)
        out = self.base / 'partial'
        with self.assertRaisesRegex(ValueError, 'Original bytes unavailable'):
            restore_snapshot(root, bound, out)
        self.assertFalse(out.exists())

    def test_gzip_exact_replay_and_export_failure(self):
        run = self.recorder()
        (self.job / 'source.py').write_text('print(42)')
        sid = run.snapshot(self.job, 'phase.before')
        run.finish('complete')
        out = self.base / 'restored'
        restore_snapshot(run.root, sid, out)
        self.assertEqual((out / 'source.py').read_text(), 'print(42)')
        failed = self.recorder()
        sid = failed.snapshot(self.job, 'phase.after')
        with patch('training_export.write_episode', side_effect=OSError('disk full')), self.assertLogs('trajectory'):
            failed.finish('complete')
        self.assertTrue((failed.root / 'snapshots' / (sid + '.json')).exists())
        self.assertNotIn('compacted', read_json(failed.root/'manifest.json'))

    def test_child_render_inputs_live_until_parent_finishes(self):
        parent = self.recorder()
        child = self.recorder(parent.task['id'])
        parent.emit('review.child', {'run_id': child.run_id, 'role': 'content'})
        row = child.artifact(b'PKdraft', 'draft.pptx', 'render-input')
        child.finish('complete')
        self.assertTrue((child.root / row['path']).is_file())
        self.assertNotIn('compacted', read_json(child.root/'manifest.json'))
        self.assertEqual(self.prune(self.archive, '--apply')['tasks'][parent.task['id']]['skipped'],
                         'active recording or maintenance lock')
        parent.finish('complete')
        self.assertFalse((child.root/row['path']).exists())
        self.assertIn('compacted', read_json(child.root/'manifest.json'))

    def test_opt_out_and_raw_view_collisions(self):
        author = self.recorder()
        child = self.recorder(author.task['id'], trajectory_compact_on_finish=False)
        author.emit('review.child', {'run_id': child.run_id, 'role': 'visual'})
        first = child.artifact(str(REPO_ROOT).encode(), 'source.txt', 'files')['original']
        second = child.artifact(b'$REPO', 'other.txt', 'files')['original']
        self.assertEqual(first['sha256'], second['raw_sha256'])
        self.assertTrue((child.root / 'blobs' / first['sha256']).samefile(
            self.archive / '_cas/raw-blobs' / second['raw_sha256']))
        index = child.snapshot(self.job, 'phase.after')
        child.finish('complete')
        author.finish('complete')
        self.assertTrue((child.root / 'snapshots' / (index + '.json')).exists())
        self.assertNotIn('compacted', read_json(child.root / 'manifest.json'))

    def test_historical_cli_dry_apply_protections_and_idempotence(self):
        run, _, _, intermediate = self.author(trajectory_compact_on_finish=False)
        run.finish('complete')
        root = self.base / 'history'
        task = root / run.task['id']
        shutil.copytree(run.root.parent, task)
        folder = task / run.run_id
        pilot = root / FROZEN_PILOT
        pilot.mkdir()
        sentinel = pilot / 'frozen'
        sentinel.write_bytes(b'frozen')
        pilot_stat = sentinel.stat()
        locked = root / str(uuid.uuid4())
        shutil.copytree(task, locked)
        (locked / '.lock').touch()
        recent = root / str(uuid.uuid4())
        shutil.copytree(task, recent)
        manifest = recent / run.run_id / 'manifest.json'
        m = read_json(manifest)
        m['status'] = 'recording'
        manifest.write_text(json.dumps(m))
        before = {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in root.rglob('*')}
        for flags in [(), ('--dry-run',)]:
            preview = self.prune(root, *flags)
            self.assertEqual(preview['mode'], 'dry-run')
            self.assertLess(preview['estimated_after']['allocated_bytes'], preview['before']['allocated_bytes'])
            self.assertEqual(before, {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in root.rglob('*')})
        result = self.prune(root, '--apply', '--verify')
        self.assertFalse(result['errors'])
        self.assertFalse(result['tasks'][task.name]['verification_after']['problems'])
        self.assertGreater(result['reclaimed_bytes'], 0)
        self.assertFalse((folder/intermediate['path']).exists())
        for data in (b'<p/>', b'\xffshared font'):
            sha = digest(data)
            for name in ('raw-blobs', 'blobs'):
                self.assertTrue((folder/name/sha).samefile(root/'_cas/raw-blobs'/sha))
        self.assertEqual(result['tasks'][pilot.name]['skipped'], 'frozen historical pilot')
        self.assertEqual(sentinel.stat(), pilot_stat)
        self.assertEqual(result['tasks'][locked.name]['skipped'], 'task lock')
        self.assertEqual(result['tasks'][recent.name]['skipped'], 'recent recording')
        self.assertTrue((locked/run.run_id/intermediate['path']).is_file())
        self.assertEqual(self.prune(root, '--apply')['reclaimed_bytes'], 0)
        old = time.time() - 8000
        m['capture_updated_at'] = int(old * 1000)
        manifest.write_text(json.dumps(m))
        for p in recent.rglob('*'):
            os.utime(p, (old, old))
        result = self.prune(root, '--apply')
        self.assertNotIn('skipped', result['tasks'][recent.name])
        self.assertEqual(read_json(manifest)['status'], 'recording')

    def test_corrupt_required_image_refuses_cleanup(self):
        run, _, _, intermediate = self.author(trajectory_compact_on_finish=False)
        run.finish('complete')
        path = run.root / read_json(run.root/'episode.json')['images'][0]['path']
        path.unlink()
        path.write_bytes(b'wrong')
        before = (run.root / 'manifest.json').read_bytes()
        check = self.command(RUNNER/'prune_trajectories.py', '--root', self.archive, '--apply')
        self.assertEqual(check.returncode, 1)
        self.assertIn('SHA-256 mismatch', json.loads(check.stdout)['errors'][run.task['id']])
        self.assertEqual((run.root/'manifest.json').read_bytes(), before)
        self.assertTrue((run.root/intermediate['path']).is_file())


if __name__ == '__main__':
    unittest.main()
