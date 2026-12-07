from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import stat
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit

from lxml import etree
from PIL import Image

from . import portable_lock as fcntl

from .common import CT, PptxError, atomic_json, now, parse, sha256
from .relationships import resolve_target, source_part
from .manifest import affected_slides, changed_paths, manifest

MAX_FILES = 50000
MAX_UNCOMPRESSED = 2 * 1024**3


def safe_extract(source, target):
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_FILES or sum(i.file_size for i in entries) > MAX_UNCOMPRESSED:
            raise PptxError("Package exceeds extraction limits (50k entries / 2 GiB)")
        seen = set()
        for entry in entries:
            name = entry.filename
            p = PurePosixPath(name)
            mode = entry.external_attr >> 16
            if (not name or p.is_absolute() or ".." in p.parts or "\\" in name or
                    ":" in name or "\x00" in name or str(p).casefold() in seen or
                    stat.S_ISLNK(mode)):
                raise PptxError(f"Unsafe or duplicate ZIP member: {name}")
            seen.add(str(p).casefold())
        for entry in entries:
            dest = target / entry.filename
            if entry.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as src, dest.open("xb") as dst:
                    shutil.copyfileobj(src, dst)


def pack(root, output):
    files = manifest(root)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(root / name, name)
    with zipfile.ZipFile(output) as archive:
        bad = archive.testzip()
        if bad or "[Content_Types].xml" not in archive.namelist():
            raise PptxError(f"ZIP verification failed: {bad}")


class Workspace:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.root = self.home / "workspace"
        self.state_path = self.home / "state.json"
        self.state = json.loads(self.state_path.read_text())
        self.migrate_state()

    def migrate_state(self):
        if self.state.get("version") not in (1, 2) or self.state.get("workspace") != str(self.root):
            raise PptxError(f"Invalid workspace state: {self.state_path}")
        self.state.update(version=2)
        self.state.setdefault("interactive_baseline", {})
        self.state.setdefault("interactive_dirty", False)
        self.state.setdefault("native_dirty", self.state.get("dirty", False))
        self.state.setdefault("interactive", False)
        self.state.setdefault("latest_bundle", None)

    def sidecar_manifest(self):
        path = self.home / "interactive" / "deck"
        return manifest(path) if path.exists() else {}

    def save(self):
        atomic_json(self.state_path, self.state)

    @contextmanager
    def lock(self):
        with (self.home / ".lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            self.state = json.loads(self.state_path.read_text())
            self.migrate_state()
            try:
                yield self
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def refresh(self):
        current = manifest(self.root)
        files = changed_paths(self.state["baseline"], current)
        sidecar_files = changed_paths(self.state["interactive_baseline"], self.sidecar_manifest())
        self.state.update(dirty=bool(files or sidecar_files), native_dirty=bool(files),
                          interactive_dirty=bool(sidecar_files), interactive_changed_files=sidecar_files,
                          changed_files=files,
                          changed_slides=affected_slides(self.root, files))
        self.save()
        return current

    def check_original(self):
        for p in (Path(self.state["source"]), self.home / "original.pptx"):
            if not p.is_file() or sha256(p) != self.state["source_hash"]:
                raise PptxError(f"Protected original changed or missing: {p}")


def discover(cwd):
    cwd = Path(cwd).resolve()
    for parent in [cwd, *cwd.parents]:
        if (parent / "state.json").is_file() and (parent / "workspace").is_dir():
            return [Workspace(parent)]
        found = sorted((parent / ".pptx-agent").glob("*/state.json"))
        if found:
            return [w for p in found if (w := Workspace(p.parent)).state.get("active")]
    return []


def select(path=None):
    if path:
        p = Path(path).resolve()
        return Workspace(p.parent if p.name in {"workspace", "state.json"} else p)
    found = discover(Path.cwd())
    if len(found) != 1:
        raise PptxError("Choose an active workspace with --workspace PATH" if found else
                        "No active workspace. Run pptx unpack FILE.pptx first.")
    return found[0]


def unpack(source, base=None):
    from .validator import validate
    source = Path(source).resolve(strict=True)
    if source.suffix.lower() != ".pptx" or not zipfile.is_zipfile(source):
        raise PptxError("Input must be a ZIP-based .pptx file")
    parent = Path(base).resolve() if base else source.parent / ".pptx-agent"
    parent.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^\w.-]+", "-", source.stem, flags=re.UNICODE).strip(".-")[:80] or "deck"
    home = parent / slug
    index = 2
    while home.exists():
        home = parent / f"{slug}-{index}"
        index += 1
    with tempfile.TemporaryDirectory(prefix=".unpack-", dir=parent) as temporary:
        stage = Path(temporary)
        root = stage / "workspace"
        root.mkdir()
        safe_extract(source, root)
        result = validate(root)
        result.require()
        shutil.copyfile(source, stage / "original.pptx")
        (stage / "original.pptx").chmod(0o444)
        for name in ("renders", "snapshots", "output"):
            (stage / name).mkdir()
        initial = manifest(root)
        atomic_json(stage / "state.json", {
            "version": 2, "source": str(source), "source_hash": sha256(source),
            "workspace": str(home / "workspace"), "active": True, "dirty": False,
            "changed_files": [], "changed_slides": [], "baseline": initial,
            "original_manifest": initial, "last_validation": {"at": now(), **result.to_dict()},
            "last_render": None, "latest_output": None, "stop_failures": 0})
        # Reserve destination without replacing an existing workspace.
        home.mkdir()
        for child in stage.iterdir():
            shutil.move(str(child), home / child.name)
    return Workspace(home)


def _slim_png(image, size):
    if (image.format != 'PNG' or size <= 600 * 1024 or image.width * image.height < 400_000
            or image.n_frames != 1):
        return None
    if 'A' in image.getbands() or 'transparency' in image.info:
        if image.convert('RGBA').getchannel('A').getextrema()[0] < 254:
            return None
    with image.convert('RGB') as rgb:
        rgb.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        rgb.save(output, 'JPEG', quality=88, subsampling=0, optimize=True)
        return output.getvalue() if output.tell() * 100 <= size * 65 else None


def _prepare_slim(root, *, task_root=None):
    """Compute reference-safe media slimming plan without mutating disk yet."""
    root = Path(root)
    stats = dict(removed_orphans=0, orphan_bytes_saved=0, deduped_files=0, dedup_bytes_saved=0,
                 compressed_pngs=0, png_bytes_saved=0)
    files = manifest(root)  # Reject symlinks anywhere before walking or writing parts.
    media = {name.casefold(): name for name in files if name.startswith('ppt/media/')}
    if not media:
        return stats, set(), {}, {}
    if len(media) != sum(name.startswith('ppt/media/') for name in files):
        raise PptxError('Ambiguous case-insensitive media part names')
    used = set()
    relations = {}
    for name in files:
        if not name.endswith('.rels'):
            continue
        source = source_part(name)
        tree = parse(root / name)
        links = []
        for rel in tree.findall('{*}Relationship'):
            if rel.get('TargetMode', '').casefold() == 'external':
                continue
            target = rel.get('Target', '')
            part = media.get(resolve_target(source, target).casefold())
            if part is not None:
                used.add(part)
                links.append((rel, part))
        if links:
            relations[name] = tree, source, links

    removed = set(media.values()) - used
    stats['removed_orphans'] = len(removed)
    stats['orphan_bytes_saved'] = sum(files[name]['size'] for name in removed)
    types = parse(root / '[Content_Types].xml')
    defaults = {e.get('Extension').lower(): e.get('ContentType') for e in types.findall('{*}Default')}
    overrides = {unquote(e.get('PartName')).lstrip('/').casefold(): e for e in types.findall('{*}Override')}
    canonical, redirects, created = {}, {}, {}
    for name in sorted(used):
        suffix = PurePosixPath(name).suffix.lower().lstrip('.')
        override = overrides.get(name.casefold())
        mime = override.get('ContentType') if override is not None else defaults.get(suffix)
        keys = [(files[name]['hash'], 'extension', suffix)]
        if mime:
            keys.append((files[name]['hash'], 'mime', mime))
        same = min((canonical[key] for key in keys if key in canonical), default=None)
        for key in keys:
            canonical[key] = same or name
        if same is not None:
            redirects[name] = same
            removed.add(name)
            stats['deduped_files'] += 1
            stats['dedup_bytes_saved'] += files[name]['size']

    occupied = {name.casefold() for name in files}
    jpegs = {files[name]['hash']: name for name in sorted(used - removed, reverse=True)
             if name.lower().endswith(('.jpg', '.jpeg'))}
    for name in sorted(used - removed):
        size = files[name]['size']
        if not name.lower().endswith('.png') or size <= 600 * 1024:
            continue
        with Image.open(root / name) as image:
            jpeg = _slim_png(image, size)
        if jpeg is None:
            continue
        digest = hashlib.sha256(jpeg).hexdigest()
        if digest in jpegs:
            redirects[name] = jpegs[digest]
            removed.add(name)
            stats['compressed_pngs'] += 1
            stats['png_bytes_saved'] += size
            continue
        base = name[:-4]
        target = base + '.jpg'
        index = 2
        while target.casefold() in occupied:
            target = f'{base}-{index}.jpg'
            index += 1
        jpegs[digest] = target
        occupied.add(target.casefold())
        redirects[name] = target
        created[target] = jpeg
        removed.add(name)
        stats['compressed_pngs'] += 1
        stats['png_bytes_saved'] += size - len(jpeg)
    if not removed:
        return stats, set(), {}, {}

    # Check explicit task_root AND every ancestor containing references/ without
    # stopping early on a decoy nested request.json or decision-plan.json.
    candidates = []
    if task_root is not None:
        candidates.append(Path(task_root).resolve())
    candidates.extend(root.resolve().parents)
    checked = set()
    for directory in candidates:
        if directory in checked:
            continue
        checked.add(directory)
        if (directory / 'references').is_dir():
            if '.' in __package__:
                from ..candidate_save import reference_digests
            else:
                from candidate_save import reference_digests
            protected = reference_digests(directory)
            if protected:
                for name in sorted(media.values()):
                    if files[name]['hash'] in protected:
                        raise ValueError(f'Reference-only media embedded in candidate: {name} matches '
                                         f'{protected[files[name]["hash"]]}')

    updates = {}
    for name, (tree, source, links) in relations.items():
        changed = False
        for rel, part in links:
            if part not in redirects:
                continue
            dest = redirects[part]
            dest = redirects.get(dest, dest)
            uri = urlsplit(rel.get('Target'))
            path = '/' + dest if uri.path.startswith('/') else posixpath.relpath(dest, posixpath.dirname(source) or '.')
            rel.set('Target', uri._replace(path=quote(path, safe='/')).geturl())
            changed = True
        if changed:
            updates[name] = etree.tostring(tree, encoding='UTF-8', xml_declaration=True)
    changed_types = False
    for name in removed:
        override = overrides.get(name.casefold())
        if override is not None:
            types.remove(override)
            changed_types = True
    if stats['compressed_pngs'] and defaults.get('jpg') != 'image/jpeg':
        default = next((e for e in types.findall('{*}Default') if e.get('Extension').lower() == 'jpg'), None)
        if default is None:
            default = etree.SubElement(types, f'{{{CT}}}Default', Extension='jpg')
        default.set('ContentType', 'image/jpeg')
        changed_types = True
    if changed_types:
        updates['[Content_Types].xml'] = etree.tostring(types, encoding='UTF-8', xml_declaration=True)
    return stats, removed, created, updates


@contextmanager
def _staged_slim(root, *, task_root=None):
    """Apply slimming and keep original backups until the enclosing operation succeeds."""
    root = Path(root)
    stats, removed, created, updates = _prepare_slim(root, task_root=task_root)
    if not removed:
        yield stats
        return
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.slim-') as temp:
        staging = Path(temp)
        originals, installed = {}, []
        try:
            for i, (name, body) in enumerate({**created, **updates}.items()):
                (staging / f'new-{i}').write_bytes(body)
            for i, name in enumerate(sorted(removed | updates.keys())):
                backup = staging / f'old-{i}'
                os.replace(root / name, backup)
                originals[name] = backup
            for i, name in enumerate((*created, *updates)):
                os.replace(staging / f'new-{i}', root / name)
                installed.append(name)
            yield stats
        except BaseException:
            for name in installed:
                if name not in originals and (root / name).exists():
                    (root / name).unlink()
            for name, backup in originals.items():
                if backup.exists():
                    os.replace(backup, root / name)
            raise


def slim_workspace_media(root, *, task_root=None):
    """Rewrite only referenced media targets, before freezing the export baseline."""
    with _staged_slim(root, task_root=task_root) as stats:
        return stats


def export(ws, output=None, *, slim=True, task_root=None):
    from contextlib import nullcontext
    from .renderer import render_package
    from .relationships import slide_parts
    from .validator import validate
    with ws.lock():
        ws.check_original()
        source = Path(ws.state["source"])
        wanted = Path(output).absolute() if output else source.with_name(source.stem + "-edited.pptx")
        resolved = wanted.resolve()
        if (resolved == source or resolved == ws.home / "original.pptx" or
                resolved.is_relative_to(ws.root) or resolved.suffix.lower() != ".pptx"):
            raise PptxError("Export must target a new .pptx outside the workspace and original")
        prior_state = json.loads(json.dumps(ws.state))
        try:
            with (_staged_slim(ws.root, task_root=task_root) if slim else nullcontext()):
                before = ws.refresh()
                result = validate(ws.root)
                from .interactive_validate import validate_interactive
                interactive = validate_interactive(ws.root, require_runtime=True)
                result.errors.extend(interactive["errors"])
                sidecar_before = ws.sidecar_manifest()
                ws.state["last_validation"] = {"at": now(), **result.to_dict()}
                ws.save()
                result.require()
                from compatibility import inspect as inspect_compatibility
                compatibility=inspect_compatibility(ws.root)
                wanted.parent.mkdir(parents=True, exist_ok=True)
                # A sibling temporary file preserves atomic, no-overwrite hard-link
                # publication on Landlock ABI 1, which prohibits cross-directory links.
                with tempfile.NamedTemporaryFile(prefix=".pptx-export-", suffix=".pptx", dir=wanted.parent) as temporary:
                    candidate = Path(temporary.name)
                    pack(ws.root, candidate)
                    rendered = render_package(candidate, ws.home / "renders", expected_pages=len(slide_parts(ws.root)))
                    ws.check_original()
                    if changed_paths(before, manifest(ws.root)):
                        raise PptxError("Workspace changed during export; retry after edits finish")
                    if changed_paths(sidecar_before, ws.sidecar_manifest()):
                        raise PptxError("Interactive scene changed during export; retry after edits finish")
                    baseline = {}
                    with zipfile.ZipFile(candidate) as archive:
                        for info in archive.infolist():
                            with archive.open(info) as stream:
                                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                            baseline[info.filename] = {'hash': digest, 'size': info.file_size}
                    if changed_paths(before, baseline):
                        raise PptxError('Packed parts differ from workspace; retry after edits finish')
                    # link() is atomic and refuses existing files, including racing writers.
                    dest = wanted
                    suffix = 2
                    while True:
                        try:
                            os.link(candidate, dest)
                            break
                        except FileExistsError:
                            dest = wanted.with_name(f"{wanted.stem}-{suffix}.pptx")
                            suffix += 1
                    ws.state.update(baseline=baseline, native_dirty=False, dirty=ws.state["interactive_dirty"], changed_files=[], changed_slides=[],
                                    last_render=rendered, latest_output=str(dest), stop_failures=0)
                    compatibility.update(artifact=str(dest),artifact_sha256=sha256(dest))
                    report_path=ws.home/("compatibility-"+compatibility['artifact_sha256'][:12]+".json")
                    atomic_json(report_path,compatibility)
                    ws.state['last_compatibility']={'report':str(report_path),**compatibility}
                    ws.save()
                return dest
        except BaseException:
            ws.state = prior_state
            ws.save()
            raise
