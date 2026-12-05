"""Retention plan for completed trajectory runs. The event and artifact ledgers stay immutable."""
from collections import defaultdict
from functools import lru_cache
import fcntl
import gzip
import json
from pathlib import Path
import re
import stat
import time

from trajectory_artifacts import atomic_write, cas_directory, directory_lock, file_hash, link_file, share_raw
from trajectory_replay import read_json, snapshot_files

BENCH = Path(__file__).resolve().parents[1] / 'benchmarks/PresentBench/runs/coverage30'
PENDING = '.trajectory-compact-v1.pending'
FROZEN_PILOT = 'b1f1d895-879b-4638-84b1-9baa74c9b65b'
SHA = re.compile(r'[0-9a-f]{64}')
TEXT = {'.py', '.xml', '.json', '.md', '.txt', '.rels', '.csv', '.yml', '.yaml',
        '.sh', '.html', '.css', '.js', '.ts'}
FONTS = {'.ttf', '.otf', '.ttc', '.otc'}
IMAGES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg', '.avif', '.bmp', '.tiff'}


@lru_cache(maxsize=1)
def pilot_tasks():
    ids = {FROZEN_PILOT}
    try:
        source = (BENCH / 'verify_pilot_images.py').read_text()
    except FileNotFoundError:
        return ids
    match = re.search(r'''(?m)^TASK\s*=\s*['"]([\da-f-]{36})['"]''', source)
    if match:
        ids.add(match[1])
    return ids


def protected_task(task):
    return task.name in pilot_tasks()


def regular_files(folder):
    """Walk a private archive without following links or overlooking unreadable subtrees."""
    if not stat.S_ISDIR(folder.lstat().st_mode):
        raise ValueError(f'Invalid archive directory: {folder}')
    for path in folder.iterdir():
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            yield from regular_files(path)
        elif stat.S_ISREG(mode):
            yield path
        else:
            raise ValueError(f'Invalid archive entry: {path}')


def rows(path):
    with path.open('rb') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def release(path):
    info = path.stat()
    path.unlink()
    return info.st_blocks * 512 if info.st_nlink == 1 else 0


def collect_cas(cas, hashes):
    freed = 0
    with directory_lock(cas):
        for sha in hashes:
            path = cas / sha
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                freed += release(path)
    return freed


class RunPlan:
    """Read and validate all retention decisions before changing storage."""
    def __init__(self, run):
        if protected_task(run.parent):
            raise ValueError('Frozen historical pilot trajectory')
        if (run / 'prepared-review-inputs.json').exists():
            raise ValueError('Frozen historical review sidecar present')
        self.run = run
        self.files = set(regular_files(run))
        self.manifest = read_json(run / 'manifest.json')
        if self.manifest.get('export_errors'):
            raise ValueError(f'Refusing compaction with recorded export_errors: {run}')
        catalog = rows(run / 'artifacts.jsonl')
        events = rows(run / 'events.jsonl')
        self.keep = set()
        self.fonts = set()
        self.checks = {}
        self.aliases = {}
        self.views = defaultdict(set)
        self.compress = []
        self.discard = set()
        self.raw = self.blob_paths('raw-blobs')
        self.safe = self.blob_paths('blobs')

        if self.manifest['status'] == 'complete':
            if len({r['id'] for r in catalog}) != self.manifest['artifacts']:
                raise ValueError(f'Incomplete artifact ledger: {run}')
            if len(events) != self.manifest['event_count'] or len(events) != self.manifest['last_sequence']:
                raise ValueError(f'Incomplete event ledger: {run}')
        references, bound = self.episode_references()
        self.keep_observations(events, catalog, bound, references)
        self.index_catalog(catalog, references)
        # A sidecar can directly reference an uncataloged raw blob or artifact.
        for value in references:
            group, _, name = value.partition('/')
            if group in ('raw-blobs', 'blobs') and SHA.fullmatch(name):
                if name in self.raw or name in self.safe:
                    self.keep.add(name)
            elif value in self.safe:
                self.keep.add(value)
            elif value in self.raw:
                self.require_original(value)
            elif group == 'artifacts':
                path = self.alias(value)
                if path in self.files and path not in self.aliases:
                    sha = file_hash(path)
                    self.require_original(sha)
                    self.expect(path, sha)
        self.index_snapshots(bound)
        for sha in list(self.keep):
            self.keep.update(self.views.get(sha, ()))
        for path, sha in self.aliases.items():
            if sha in self.keep:
                self.expect(path, sha)
            elif path in self.files:
                self.discard.add(path)
        for group in (self.raw, self.safe):
            for sha in self.keep.intersection(group):
                self.expect(group[sha], sha)
        self.discard.update(path for group in (self.raw, self.safe) for sha, path in group.items()
                            if sha not in self.keep)
        self.verify()

    def episode_references(self):
        run = self.run
        primary = run / 'episode.json'
        if primary not in self.files and self.manifest['status'] == 'complete':
            raise ValueError(f'Missing completed episode: {run}')
        evidence = [read_json(p) for p in sorted(run.glob('episode*.json'))]
        for sidecar in ('art-director-episodes.json', 'external-review-episodes.json'):
            if run / sidecar in self.files:
                evidence.append(read_json(run / sidecar))
        if primary not in self.files:
            # Stale/incomplete runs may still have usable training observations.
            from training_export import build_episode
            evidence.append(build_episode(run)[0])
        references = set()
        bound = set()
        layout = run / 'layout-rounds.jsonl'
        if layout in self.files:
            evidence.extend(rows(layout))
        task_layout = run.parent / layout.name
        if task_layout.exists():
            if not stat.S_ISREG(task_layout.lstat().st_mode):
                raise ValueError(f'Invalid layout sidecar: {task_layout}')
            # A task-level reference can belong to a sibling run.
            for value in strings(rows(task_layout)):
                references.add(value.removeprefix(run.name + '/'))
        for doc in evidence:
            if isinstance(doc, dict) and doc.get('schema') == 'pptx-sft-episode/v1':
                # Tool output and binding filenames can describe many other versions.
                references.update(strings(doc.get('task', {}).get('attachments', [])))
                bound.update(strings([im.get('binding') for im in doc['images']]))
                bound.update(strings(doc.get('meta', {}).get('gaps', [])))
            elif isinstance(doc, dict) and doc.get('schema') == 'pptx-sft-episode/v2':
                references.update(strings(doc.get('images', [])))
                bound.update(strings(doc.get('meta', {}).get('gaps', [])))
                for turn in doc.get('turns', []):
                    for field in ('structured_ref', 'response_ref', 'prompt_ref', 'schema_ref', 'text_ref'):
                        self.keep_ref(turn.get(field) or {})
            elif isinstance(doc, dict) and doc.get('schema') in ('pptx-art-director-episodes/v1', 'pptx-external-review-episodes/v1'):
                evidence.extend(doc.get('sessions', []))
            elif isinstance(doc, dict) and doc.get('schema') == 'pptx-layout-round/v1':
                references.update(strings([doc.get('before'), doc.get('after'), doc.get('critique'),
                                           (doc.get('patch') or {}).get('slide_xml_before'),
                                           (doc.get('patch') or {}).get('slide_xml_after')]))
                bound.update([doc.get('before_snapshot'), doc.get('after_snapshot')])
            else:
                references.update(strings(doc))
            if isinstance(doc, dict):
                for image in doc.get('images', []):
                    if isinstance(image, dict) and image.get('sha256'):
                        sha = image['sha256']
                        self.require_original(sha)
                        if str(image.get('path', '')).startswith('artifacts/'):
                            self.expect(self.alias(image['path']), sha)
        return references, bound | references

    def keep_observations(self, events, catalog, bound, references):
        run = self.run
        # Keep exact observations as well as brackets used to explain image gaps.
        from training_images import ImageViews
        resolver = ImageViews(run, self.manifest, events, catalog)
        for event in events:
            data = event['data']
            if event['kind'] in ('host.tool_result', 'design_critique.result') or event['kind'].startswith('external_turn.'):
                for obj in [data, *data.get('parts', ()), *data.get('images', ())]:
                    if obj.get('artifact_id'):
                        references.add(obj['artifact_id'])
                    for field in ('prompt_ref', 'schema_ref', 'response_ref', 'structured_ref', 'text_ref'):
                        self.keep_ref(obj.get(field) or {})
            if event['kind'].startswith('phase.input'):
                for field in ('supplied_prompt', 'prompt_ref'):
                    self.keep_ref(data.get(field) or {})
            if event['kind'] == 'item.completed':
                item = data.get('item') or {}
                itype = item.get('type')
                if itype == 'image_view':
                    artifact, binding = resolver.resolve(event)
                    bound.update(s['id'] for s in binding['snapshots'])
                    if artifact:
                        self.keep_ref(artifact['original'])
                elif itype in ('mcp_tool_call', 'image_generation', 'image_generation_call'):
                    res = item.get('result')
                    objs = []
                    if isinstance(res, str) and res.strip():
                        val = res.strip()
                        references.add(val)
                        references.add(Path(val).name)
                    elif isinstance(res, dict):
                        objs.append(res)
                        if isinstance(res.get('content'), list):
                            objs.extend(p for p in res['content'] if isinstance(p, dict))
                    for obj in objs:
                        if obj.get('type') == 'image':
                            if obj.get('artifact_id'):
                                references.add(obj['artifact_id'])
                            for k in ('raw_sha256', 'sha256'):
                                if obj.get(k):
                                    self.require_original(obj[k])
                        for k in ('path', 'file', 'image'):
                            val = obj.get(k)
                            if isinstance(val, str) and val.strip():
                                references.add(val.strip())
                                references.add(Path(val.strip()).name)
        for phase in self.manifest.get('phases', []):
            self.keep_ref(phase.get('supplied_prompt') or {})
            bound.update([phase.get('before_snapshot'), phase.get('after_snapshot')])

    def index_catalog(self, catalog, references):
        run = self.run
        for row in catalog:
            ref = row['original']
            sha = ref.get('raw_sha256')
            self.note_file(row['name'], ref)
            alias = row.get('path')
            if alias:
                path = self.alias(alias)
                if not sha or not SHA.fullmatch(sha):
                    raise ValueError(f'Invalid catalog digest: {alias}')
                self.aliases[path] = sha
                source = row.get('source') or {}
                scoped = '$' + str(source.get('scope', '')).upper() + '/' + str(source.get('path', ''))
                if (row['id'] in references or alias in references or ('raw-blobs/' + sha) in references
                        or row['role'] in ('tool-images', 'tool-result-images', 'external-input-images', 'input-images')):
                    self.keep_ref(ref)
                elif (Path(row['name']).suffix.lower() in IMAGES
                        or (row.get('content_type') or '').startswith('image/')):
                    keys = {sha, 'blobs/' + sha, row['id'],
                            source.get('path'), row['name'], scoped}
                    if not references.isdisjoint(keys):
                        self.keep_ref(ref)
            if row.get('final_path'):
                final = run / row['final_path']
                if final.parent != run / 'final':
                    raise ValueError('Invalid final path')
                self.expect(final, sha)
                self.keep_ref(ref)
        for final in (run / 'final').glob('*.pptx'):
            if final not in self.checks:
                self.checks[final] = file_hash(final)
            self.keep.add(self.checks[final])

    def index_snapshots(self, bound):
        run = self.run
        for p in snapshot_files(run):
            snap = read_json(p)
            twin = p.with_suffix('.json.gz') if p.suffix == '.json' else None
            if twin in self.files and gzip.decompress(twin.read_bytes()) != p.read_bytes():
                raise ValueError(f'Conflicting snapshot indexes: {p}')
            for name, ref in snap['files'].items():
                self.note_file(name, ref)
            if snap.get('reason') == 'interval' and snap['id'] not in bound:
                self.discard.add(p)
                if twin in self.files:
                    self.discard.add(twin)
            elif p.suffix == '.json':
                self.compress.append(p)

    def blob_paths(self, directory):
        return {p.name: p for p in self.files if p.parent == self.run / directory and SHA.fullmatch(p.name)}

    def alias(self, value):
        path = Path(value)
        if path.parts[:1] != ('artifacts',) or '..' in path.parts:
            raise ValueError(f'Invalid artifact path: {value}')
        return self.run / path

    def expect(self, path, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha) or path not in self.files:
            raise ValueError(f'Required archive file unavailable: {path}')
        if self.checks.setdefault(path, sha) != sha:
            raise ValueError(f'Conflicting hashes for {path}')

    def require_original(self, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise ValueError('Invalid required image digest')
        self.expect(self.run / 'raw-blobs' / sha, sha)
        self.keep.add(sha)

    def keep_ref(self, ref):
        for key, group in (('raw_sha256', 'raw-blobs'), ('sha256', 'blobs')):
            sha = ref.get(key)
            if sha:
                self.expect(self.run / group / sha, sha)
                self.keep.add(sha)

    def note_file(self, name, ref):
        raw, safe = ref.get('raw_sha256'), ref.get('sha256')
        if raw and safe:
            self.views[raw].add(safe)
        ext = Path(name).suffix.lower()
        if ext in FONTS or (ext in TEXT and ref.get('raw_bytes', 0) <= 8 * 1024**2):
            self.keep_ref(ref)
            if ext in FONTS and raw:
                self.fonts.add(raw)

    def verify(self):
        verified = {}
        for path, wanted in self.checks.items():
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f'Invalid archive file: {path}')
            key = info.st_dev, info.st_ino
            if key not in verified:
                verified[key] = file_hash(path)
            if verified[key] != wanted:
                raise ValueError(f'SHA-256 mismatch: {path}')

    def deduplicate(self, cas):
        # Validate every source before allowing any of its aliases into the global store.
        aliases = defaultdict(list)
        for path, sha in self.aliases.items():
            if path in self.files:
                aliases[sha].append(path)
        for sha, source in self.raw.items():
            others = aliases[sha]
            if sha in self.safe:
                others.append(self.safe[sha])
            if file_hash(source) != sha:
                raise ValueError(f'Invalid original: {source}')
            for path in others:
                if not path.samefile(source) and file_hash(path) != sha:
                    raise ValueError(f'Invalid alias: {path}')
            with directory_lock(cas):
                share_raw(cas, source, source, sha)
                for path in others:
                    if not path.samefile(source):
                        link_file(source, path)

    def apply(self, cas):
        self.verify()
        if not self.discard and not self.compress and self.manifest.get('compacted', {}).get('version') == 1:
            (self.run / PENDING).unlink(missing_ok=True)
            return
        freed = 0
        for src in self.compress:
            target = src.with_suffix('.json.gz')
            data = src.read_bytes()
            if not target.exists():
                atomic_write(target, gzip.compress(data, compresslevel=6, mtime=0))
                freed -= target.stat().st_blocks * 512
            freed += release(src)
        for path in sorted(self.discard):
            freed += release(path)
        pruned = (self.raw.keys() | self.safe.keys()) - self.keep
        freed += collect_cas(cas, self.raw.keys() - self.keep)
        self.verify()
        receipt = {'version': 1, 'reclaimed_bytes': freed, 'pruned_blobs': len(pruned),
                   'kept_blobs': len((self.raw.keys() | self.safe.keys()) & self.keep)}
        self.manifest['compacted'] = receipt
        atomic_write(self.run / 'manifest.json',
                     (json.dumps(self.manifest, ensure_ascii=False, separators=(',', ':')) + '\n').encode())
        (self.run / PENDING).unlink(missing_ok=True)


def is_recent_recording(run, manifest, now, window=7200):
    if manifest.get('status') != 'recording':
        return False
    latest = manifest.get('capture_updated_at', 0) / 1000
    for p in regular_files(run):
        latest = max(latest, p.stat().st_mtime)
    return now - latest < window


def compact_finished(run):
    """The last recorder drains only requests made after successful episode export."""
    task = run.parent
    if protected_task(task):
        return
    try:
        with directory_lock(task, fcntl.LOCK_EX | fcntl.LOCK_NB):
            if (task / '.lock').exists() or any(task.glob('*/.lock')):
                return
            now = time.time()
            for sibling in task.iterdir():
                if sibling.is_symlink() or not sibling.is_dir():
                    continue
                if (sibling / 'prepared-review-inputs.json').exists():
                    return
                mpath = sibling / 'manifest.json'
                if mpath.is_file() and not mpath.is_symlink():
                    if is_recent_recording(sibling, read_json(mpath), now):
                        return
            cas = cas_directory(task.parent)
            for folder in sorted(task.iterdir()):
                if folder.is_symlink() or not folder.is_dir() or not (folder / PENDING).is_file():
                    continue
                plan = RunPlan(folder)
                if plan.manifest['status'] == 'complete':
                    plan.apply(cas)
    except BlockingIOError:
        # A live sibling (normally the review coordinator) still uses render-input.
        return
