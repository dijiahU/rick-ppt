#!/usr/bin/env python3
"""Preview or apply content-addressed deduplication and training-data retention."""
import argparse
from collections import Counter
from contextlib import ExitStack
import fcntl
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from trajectory_artifacts import assert_safe_dir, cas_directory, directory_lock
from trajectory_compact import BENCH, PENDING, SHA, RunPlan, collect_cas, is_recent_recording, protected_task, regular_files
from trajectory_replay import read_json


def stats(entries, font_keys):
    unique = dict(entries.values())
    total = sum(unique.values())
    fonts = sum(unique[k] for k in font_keys if k in unique)
    return {'files': len(entries), 'unique_inodes': len(unique), 'allocated_bytes': total,
            'shared_font_bytes': fonts, 'bytes_excluding_shared_fonts': total - fonts}


def inventory(folders):
    result = {}
    for folder in folders:
        for p in regular_files(folder):
            info = p.stat()
            result[p] = ((info.st_dev, info.st_ino), info.st_blocks * 512)
    return result


def projection(entries, plans, cas):
    """Model link topology without creating even a temporary in the archive."""
    if not plans:
        return entries
    result = entries.copy()
    cas_device = next(p for p in (cas, cas.parent, cas.parent.parent) if p.exists()).stat().st_dev
    for plan in plans:
        for sha, p in plan.raw.items():
            canonical = cas / sha
            if p.stat().st_dev == cas_device:
                result.setdefault(canonical, result[p] if p.stat().st_mode & 0o777 == 0o400
                                  else (canonical, result[p][1]))
                result[p] = result[canonical]
            if sha in plan.safe and entries[plan.safe[sha]][0][0] == entries[p][0][0]:
                result[plan.safe[sha]] = result[p]
        for alias, sha in plan.aliases.items():
            if alias in result and sha in plan.raw and entries[alias][0][0] == entries[plan.raw[sha]][0][0]:
                result[alias] = result[plan.raw[sha]]
    for plan in plans:
        result.pop(plan.run / PENDING, None)
        for p in plan.discard:
            result.pop(p, None)
        for p in plan.compress:
            target = p.with_suffix('.json.gz')
            result.pop(p)
            if target not in result:
                size = len(gzip.compress(p.read_bytes(), compresslevel=6, mtime=0))
                block = os.statvfs(p).f_frsize
                result[target] = (target, (size + block - 1) // block * block)
    # Catalogs excluded from this invocation may also have links into the CAS.
    observed = Counter(key for key, _ in entries.values())
    counts = Counter(key for key, _ in result.values())
    for p, (key, _) in list(result.items()):
        if p.parent == cas and SHA.fullmatch(p.name) and counts[key] == 1:
            if p not in entries or p.stat().st_nlink <= observed[key]:
                del result[p]
    return result


def idle_runs(task, now):
    if (task / '.lock').exists():
        return [], 'task lock'
    runs = []
    for run in sorted(task.iterdir()):
        if run.is_symlink():
            raise ValueError(f'Invalid entry: {run}')
        if not run.is_dir():
            continue
        if (run / '.lock').exists():
            return [], 'run lock'
        if (run / 'prepared-review-inputs.json').exists():
            return [], 'frozen historical sidecar'
        path = run / 'manifest.json'
        if not path.is_file() or path.is_symlink():
            return [], 'missing run manifest'
        m = read_json(path)
        status = m['status']
        if status == 'recording':
            if is_recent_recording(run, m, now):
                return [], 'recent recording'
        elif status not in {'complete', 'failed', 'interrupted', 'cancelled', 'canceled'}:
            return [], f'nonterminal status {status}'
        runs.append(run)
    return runs, None if runs else 'no archived runs'


def verify_task(root, task):
    run = subprocess.run([sys.executable, '-B', '-W', 'error', str(BENCH / 'verify_trajectory.py'),
                          task.name, '--root', str(root)], capture_output=True, text=True)
    if not run.stdout:
        raise ValueError(run.stderr.strip() or 'Verifier produced no report')
    report = json.loads(run.stdout)
    errors = {r['run_id']: r['problems'] for r in report['runs'] if r['problems']}
    return {'exit_code': run.returncode, 'runs': len(report['runs']),
            'verified_author_runs': report['verified_author_runs'], 'problems': errors}


def process(root, apply=False, verify=False):
    root = Path(root)
    assert_safe_dir(root, 'trajectory root')
    root = root.resolve(strict=True)
    report = {'mode': 'apply' if apply else 'dry-run', 'root': str(root), 'tasks': {},
              'errors': {}, 'scope': 'eligible tasks and shared CAS; allocated regular-file blocks'}
    cas = root / '_cas' / 'raw-blobs'
    if cas.parent.is_symlink() or cas.is_symlink():
        raise ValueError('Invalid CAS directory')
    tasks = {}
    plans = []
    with ExitStack() as locks:
        for task in sorted(root.iterdir()):
            if task.name.startswith(('.', '_')) or not task.is_dir() or task.is_symlink():
                continue
            detail = report['tasks'][task.name] = {}
            if protected_task(task):
                detail['skipped'] = 'frozen historical pilot'
                continue
            try:
                locks.enter_context(directory_lock(task, fcntl.LOCK_EX | fcntl.LOCK_NB))
                runs, reason = idle_runs(task, time.time())
                if reason:
                    detail['skipped'] = reason
                    continue
                candidates = [RunPlan(run) for run in runs]
                complete = any(p.manifest['status'] == 'complete' for p in candidates)
                if verify and complete:
                    check = detail['verification_before'] = verify_task(root, task)
                    if check['exit_code'] or check['problems']:
                        raise ValueError('Baseline trajectory verification failed')
                tasks[task] = complete
                plans.extend(candidates)
                detail['runs'] = len(runs)
            except BlockingIOError:
                detail['skipped'] = 'active recording or maintenance lock'
            except (OSError, ValueError, TypeError, KeyError, EOFError) as exc:
                report['errors'][task.name] = str(exc)

        folders = list(tasks)
        if cas.parent.exists():
            folders.append(cas.parent)
        before = inventory(folders)
        font_paths = {p.raw[h] for p in plans for h in p.fonts}
        font_paths.update(cas / h for p in plans for h in p.fonts)
        font_paths.update(a for p in plans for a, h in p.aliases.items() if h in p.fonts)
        def measured(entries):
            return stats(entries, {entries[p][0] for p in font_paths if p in entries})
        report['before'] = measured(before)
        if not apply:
            report['estimated_after'] = measured(projection(before, plans, cas))
            report['estimated_reclaimed_bytes'] = report['before']['allocated_bytes'] - report['estimated_after']['allocated_bytes']
            return report
        if plans:
            cas = cas_directory(root)
            if cas.parent not in folders:
                folders.append(cas.parent)
            for plan in plans:
                if plan.run.parent.name not in report['errors']:
                    try:
                        plan.deduplicate(cas)
                    except (OSError, ValueError) as exc:
                        report['errors'][plan.run.parent.name] = str(exc)
            for plan in plans:
                if plan.run.parent.name not in report['errors']:
                    try:
                        plan.apply(cas)
                    except (OSError, ValueError) as exc:
                        report['errors'][plan.run.parent.name] = str(exc)
            collect_cas(cas, (p.name for p in cas.iterdir() if SHA.fullmatch(p.name)))
        if verify:
            for task, complete in tasks.items():
                if complete:
                    check = report['tasks'][task.name]['verification_after'] = verify_task(root, task)
                    if check['exit_code'] or check['problems']:
                        report['errors'][task.name] = 'Post-compaction trajectory verification failed'
        report['after'] = measured(inventory(folders))
        report['reclaimed_bytes'] = report['before']['allocated_bytes'] - report['after']['allocated_bytes']
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1] / 'trajectory')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='preview only (default)')
    mode.add_argument('--apply', action='store_true', help='deduplicate and compact eligible tasks')
    parser.add_argument('--verify', action='store_true', help='run the PresentBench integrity gate')
    args = parser.parse_args()
    report = process(args.root, args.apply, args.verify)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(bool(report['errors']))


if __name__ == '__main__':
    raise SystemExit(main())
