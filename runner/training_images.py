"""Resolve a recorded image view to the archived bytes for that observation."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from functools import lru_cache
import hashlib
from pathlib import Path, PurePosixPath
import re

from trajectory_replay import read_json


def _relative(name):
    if not isinstance(name, str) or not name or "\x00" in name:
        return None
    path = PurePosixPath(name)
    return path.as_posix() if path.parts and not path.is_absolute() and ".." not in path.parts else None


def _raw_hash(record):
    return record.get("raw_sha256", record.get("sha256"))


def _item_key(event):
    return (event.get("phase_id"), event.get("thread_id"), event.get("turn_index"),
            event["data"]["item"].get("id"))


class ImageViews:
    def __init__(self, run_root, manifest, events, artifacts):
        self.root = Path(run_root).resolve()
        self.by_source = defaultdict(list)
        for row in artifacts:
            source = row.get("source") or {}
            path = _relative(source.get("path"))
            role = row.get("role")
            is_image = role in ("images", "input-images") or (role not in ("documents", "files")
                                     and (row.get("content_type") or "").startswith("image/"))
            if path and source.get("scope") and is_image:
                self.by_source[source["scope"], path].append(row)
        self.starts = {}
        self.snapshot_seqs = defaultdict(list)
        self.snapshot_ids = {}
        scopes = {}
        for event in events:
            data = event.get("data") or {}
            if event.get("kind") == "workspace.snapshot":
                scope, sid, seq = data.get("scope"), data.get("snapshot_id"), event.get("seq")
                if not scope or not isinstance(sid, str) or not isinstance(seq, int):
                    continue
                self.snapshot_seqs[scope].append(seq)
                self.snapshot_ids[seq] = sid
                scopes[sid] = scope
            elif event.get("kind") == "item.started" and (data.get("item") or {}).get("type") == "image_view":
                self.starts[_item_key(event)] = event.get("seq")
        self.phase_scopes = {p["id"]: scopes.get(p.get("before_snapshot"))
                             for p in manifest.get("phases", []) if p.get("id")}
        self.snapshot = lru_cache(maxsize=4)(self._read_snapshot)
        self.content_hash = lru_cache(maxsize=256)(self._content_hash)

    def _archive_file(self, relative):
        name = _relative(relative)
        if not name:
            return None
        try:
            path = self.root / name
            # Archive aliases are regular files or hardlinks. Never follow a symbolic link.
            if path.resolve(strict=True) == path and path.is_file():
                return path
        except (OSError, RuntimeError):
            pass
        return None

    def _read_snapshot(self, sid):
        if not isinstance(sid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", sid):
            return {}
        path = self._archive_file(f"snapshots/{sid}.json") or self._archive_file(f"snapshots/{sid}.json.gz")
        if path:
            try:
                value = read_json(path)
                if isinstance(value, dict) and isinstance(value.get("files"), dict):
                    return value
            except (OSError, ValueError, EOFError):
                pass
        return {}

    def _content_hash(self, relative):
        path = self._archive_file(relative)
        if path:
            try:
                h = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        h.update(block)
                return h.hexdigest()
            except OSError:
                pass
        return None

    def exact_artifact(self, scope, path, expected_sha, artifact_id=None):
        """Find a catalog image at this source with the expected on-disk bytes."""
        if not isinstance(expected_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_sha):
            return None
        for row in self.by_source.get((scope, _relative(path)), []):
            if artifact_id is not None and row.get("id") != artifact_id:
                continue
            alias = _relative(row.get("path"))
            if (alias and alias.startswith("artifacts/") and _raw_hash(row.get("original") or {}) == expected_sha
                    and self.content_hash(alias) == expected_sha):
                return row
        return None

    def resolve(self, event):
        item = event["data"]["item"]
        name = item.get("path") or ""
        if name.startswith("$"):
            token, _, name = name.partition("/")
            scope = token[1:].lower()
        else:
            scope = self.phase_scopes.get(event.get("phase_id"))
        path = _relative(name)
        seq = event.get("seq")
        start = self.starts.get(_item_key(event))
        evidence = {"scope": scope, "relative_path": path, "start_seq": start, "snapshots": []}
        candidates = self.by_source.get((scope, path), [])
        if not candidates or not isinstance(seq, int):
            return None, {**evidence, "reason": "missing_scoped_image"}

        if self.snapshot_ids:
            timeline = self.snapshot_seqs.get(scope, [])
            before = bisect_left(timeline, start or seq) - 1
            after = bisect_right(timeline, seq)
            if start is None or start > seq or before < 0 or after == len(timeline):
                return None, {**evidence, "reason": "missing_observation_bracket"}
            versions = set()
            for point in timeline[before:after + 1]:
                sid = self.snapshot_ids[point]
                snapshot = self.snapshot(sid)
                record = (snapshot.get("files") or {}).get(path) or {}
                evidence["snapshots"].append({"seq": point, "id": sid})
                if (snapshot.get("id") != sid or snapshot.get("scope") != scope or not _raw_hash(record)
                        or any(f.get("path") == path for f in snapshot.get("unavailable", []))):
                    return None, {**evidence, "reason": "missing_scoped_snapshot_file"}
                versions.add((_raw_hash(record), record.get("mtime_ns")))
            if len(versions) != 1:
                return None, {**evidence, "reason": "scoped_file_changed_during_view"}
            expected = next(iter(versions))[0]
            evidence["method"] = "bracketing_snapshots"
        else:
            # A legacy catalog without any snapshot events can identify a unique captured
            # version at this precise source path. Mark that weaker provenance explicitly.
            hashes = {_raw_hash(a.get("original") or {}) for a in candidates}
            if len(hashes) != 1 or None in hashes:
                return None, {**evidence, "reason": "ambiguous_legacy_scoped_version"}
            expected = next(iter(hashes))
            evidence["method"] = "legacy_unique_scoped_version"
        artifact = self.exact_artifact(scope, path, expected)
        if artifact:
            return artifact, evidence
        return None, {**evidence, "reason": "missing_or_corrupt_scoped_artifact"}
