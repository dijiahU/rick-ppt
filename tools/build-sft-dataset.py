#!/usr/bin/env python3
"""Build a training dataset from observable agent trajectories.

Walks ``<trajectory-root>/<task_id>/<run_id>/`` directories written by
``runner/trajectory.py`` and emits ``pptx-sft-episode/v1`` episodes together
with an index and a yield report.

    python3 tools/build-sft-dataset.py --trajectory-root trajectory --out dataset
    python3 tools/build-sft-dataset.py --trajectory-root trajectory --out dataset --materialize

``--materialize`` hardlinks every referenced image into ``<out>/img/<ab>/<sha>``
so the output directory is self-contained and can be copied to a trainer.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "runner"))

from training_export import EPISODE_SCHEMA, build_episode  # noqa: E402


def _iter_runs(root: Path):
    for manifest in sorted(root.glob("*/*/manifest.json")):
        yield manifest.parent


def _materialize(episode: dict, run_root: Path, out: Path, linked: dict) -> int:
    written = 0
    for image in episode["images"]:
        relative = Path(image.get("path") or "")
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError(f"invalid archive image path {relative}")
        source = run_root / relative
        sha = image.get("sha256")
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
            raise ValueError(f"missing or invalid image SHA-256 for {relative}")
        if not source.resolve().is_relative_to(run_root.resolve()) or not source.is_file():
            raise ValueError(f"missing archive image {source}")
        if _sha256(source) != sha:
            raise ValueError(f"archive image SHA-256 mismatch for {source}")
        suffix = source.suffix.lower() or Path(image.get("source_path") or "").suffix.lower() or ".img"
        target = out / linked[sha] if sha in linked else out / "img" / sha[:2] / f"{sha}{suffix}"
        if not target.parent.resolve().is_relative_to(out.resolve()):
            raise ValueError(f"image path outside dataset: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() and not target.is_symlink():
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                staged = Path(tmp) / "image"
                try:
                    os.link(source, staged)
                except OSError:
                    shutil.copyfile(source, staged)
                if _sha256(staged) != sha:
                    raise ValueError(f"staged image SHA-256 mismatch for {source}")
                try:
                    os.link(staged, target)
                    written += 1
                except FileExistsError:
                    pass
                except OSError:
                    # Serialize same-directory fallback publishers on filesystems without
                    # hardlinks. A process interruption cannot expose a partial upload.
                    directory_fd = os.open(target.parent, os.O_RDONLY)
                    try:
                        fcntl.flock(directory_fd, fcntl.LOCK_EX)
                        if not os.path.lexists(target):
                            staged.rename(target)
                            written += 1
                    finally:
                        os.close(directory_fd)
        if target.is_symlink() or not target.is_file() or _sha256(target) != sha:
            raise ValueError(f"existing dataset image SHA-256 or file type mismatch for {target}")
        linked[sha] = target.relative_to(out).as_posix()
        image["path"] = linked[sha]
    return written


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _publish_episode(path: Path, episode: dict) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as stream:
        staged = Path(stream.name)
        try:
            json.dump(episode, stream, ensure_ascii=False, indent=1)
            stream.flush()
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trajectory-root", default="trajectory")
    parser.add_argument("--out", default="dataset")
    parser.add_argument("--status", default="complete",
                        help="required manifest status ('' to accept any)")
    parser.add_argument("--min-trainable-turns", type=int, default=2)
    parser.add_argument("--require-images", action="store_true",
                        help="drop episodes that reference no captured image")
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument("--rewrite-run", action="store_true",
                        help="also write episode.json back into each run directory")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.trajectory_root)
    out = Path(args.out)
    if not root.is_dir():
        print(f"no trajectory root: {root}", file=sys.stderr)
        return 2

    if not args.dry_run:
        (out / "episodes").mkdir(parents=True, exist_ok=True)

    linked: dict[str, str] = {}
    index_lines = []
    counts = {"runs": 0, "exported": 0, "skipped_status": 0, "skipped_turns": 0,
              "skipped_images": 0, "failed": 0, "images": 0, "bytes": 0}

    for run_root in _iter_runs(root):
        counts["runs"] += 1
        try:
            manifest = json.loads((run_root / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            counts["failed"] += 1
            continue

        if args.status and manifest.get("status") != args.status:
            counts["skipped_status"] += 1
            continue

        try:
            episode, system_prompt = build_episode(run_root)
        except Exception as error:  # keep going; one bad run must not stop a build
            counts["failed"] += 1
            index_lines.append({"run": str(run_root), "error": type(error).__name__})
            continue

        stats = episode["meta"]["stats"]
        if stats["trainable_turns"] < args.min_trainable_turns:
            counts["skipped_turns"] += 1
            continue
        if args.require_images and not stats["images"]:
            counts["skipped_images"] += 1
            continue

        if system_prompt:
            episode["turns"].insert(0, {"role": "system", "trainable": False, "content": system_prompt})

        dataset_episode = episode
        if args.materialize and not args.dry_run:
            if args.rewrite_run:
                dataset_episode = deepcopy(episode)
            try:
                _materialize(dataset_episode, run_root, out, linked)
            except (ValueError, OSError) as error:
                counts["failed"] += 1
                index_lines.append({"run": str(run_root), "error": str(error)})
                print(f"Failed to materialize {run_root}: {error}", file=sys.stderr)
                continue

        counts["exported"] += 1
        counts["images"] += stats["images"]
        counts["bytes"] += stats["assistant_chars"]

        if not args.dry_run:
            target = out / "episodes" / f"{episode['episode_id']}.json"
            _publish_episode(target, dataset_episode)
        if args.rewrite_run and not args.dry_run:
            _publish_episode(run_root / "episode.json", episode)

        index_lines.append({
            "episode_id": episode["episode_id"],
            "schema": EPISODE_SCHEMA,
            "task_id": episode["meta"]["source"]["task_id"],
            "run_id": episode["meta"]["source"]["run_id"],
            "model": episode["meta"]["source"]["model"],
            "status": episode["meta"]["source"]["status"],
            "stats": stats,
            "gap_codes": sorted({g.get("code") for g in episode["meta"]["gaps"] if g.get("code")}),
            "system_prompt_available": episode["meta"]["system_prompt_available"],
        })

    if not args.dry_run:
        with (out / "index.jsonl").open("w", encoding="utf-8") as fh:
            for row in index_lines:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        (out / "report.json").write_text(
            json.dumps({**counts, "unique_images": len(linked),
                        "trajectory_root": str(root), "out": str(out)},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")

    print(json.dumps({**counts, "unique_images": len(linked)}, ensure_ascii=False, indent=2))
    return int(args.materialize and bool(counts["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
