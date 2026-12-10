#!/usr/bin/env python3
"""Build a training dataset from observable agent trajectories.

Walks ``<trajectory-root>/<task_id>/<run_id>/`` directories written by
``runner/trajectory.py`` and emits ``pptx-sft-episode/v1`` episodes together
with an index and a yield report.

    python3 tools/build-sft-dataset.py --trajectory-root trajectory --out dataset
    python3 tools/build-sft-dataset.py --trajectory-root trajectory --out dataset --materialize

``--materialize`` hardlinks every referenced image into ``<out>/img/<ab>/<sha>``
so the output directory is self-contained and can be copied to a trainer.

Use --format both --max-tokens 131072 to export v2 OpenAI and ShareGPT
JSONL with a shared, verified image store.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "runner"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import sft_pipeline  # noqa: E402
from training_export import EPISODE_SCHEMA, build_episode  # noqa: E402


def _iter_runs(root: Path):
    for manifest in sorted(root.glob("*/*/manifest.json")):
        yield manifest.parent


def _publish_legacy_image(source: Path, target: Path, sha: str) -> int:
    if sft_pipeline._existing_image(target, sha) is not None:
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / 'image'
        try:
            os.link(source, staged, follow_symlinks=False)
        except OSError:
            shutil.copyfile(source, staged, follow_symlinks=False)
        if staged.is_symlink() or sft_pipeline._sha256(staged) != sha:
            raise ValueError(f'staged image SHA-256 mismatch for {source}')
        written = 0
        try:
            os.link(staged, target)
            written = 1
        except FileExistsError:
            pass
        except OSError:
            # Serialize same-directory publishers on filesystems without hardlinks.
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                fcntl.flock(directory_fd, fcntl.LOCK_EX)
                if not os.path.lexists(target):
                    staged.rename(target)
                    written = 1
            finally:
                os.close(directory_fd)
    if sft_pipeline._existing_image(target, sha) is None:
        raise ValueError(f'missing published dataset image {target}')
    return written


def _materialize(episode: dict, run_root: Path, out: Path, linked: dict) -> int:
    written = 0
    for image in episode["images"]:
        relative = Path(image.get("path") or "")
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError(f"invalid archive image path {relative}")
        source = sft_pipeline._checked_path(run_root, relative)
        sha = image.get("sha256")
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
            raise ValueError(f"missing or invalid image SHA-256 for {relative}")
        if not source.is_file():
            raise ValueError(f"missing archive image {source}")
        if sft_pipeline._sha256(source) != sha:
            raise ValueError(f"archive image SHA-256 mismatch for {source}")
        suffix = source.suffix.lower() or Path(image.get("source_path") or "").suffix.lower() or ".img"
        target = sft_pipeline._checked_path(out, linked.get(sha) or f"img/{sha[:2]}/{sha}{suffix}")
        written += _publish_legacy_image(source, target, sha)
        linked[sha] = target.relative_to(out).as_posix()
        image["path"] = linked[sha]
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trajectory-root", default="trajectory")
    parser.add_argument("--out", default="dataset")
    parser.add_argument("--status", default="complete",
                        help="required manifest status ('' to accept any)")
    parser.add_argument("--min-trainable-turns", type=int,
                        help="minimum trainable turns per sample (v1: 2, v2: 1)")
    parser.add_argument("--require-images", action="store_true",
                        help="drop episodes that reference no captured image")
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument("--rewrite-run", action="store_true",
                        help="also write episode.json back into each run directory")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--format", choices=("llamafactory", "openai", "both", "v1"), default=None,
                        help="output format (default: llamafactory 128K multimodal; v1 when --rewrite-run is set)")
    parser.add_argument("--openai-image-mode", choices=("data_url", "relative"), default="data_url",
                        help="embed verified images or use dataset-root-relative paths")
    parser.add_argument("--openai-max-images", type=int, default=0,
                        help="max images per OpenAI example (0=unlimited for open-source trainers; pass 10 for OpenAI cloud)")
    parser.add_argument("--max-tokens", type=int, default=131072, help="v2 token limit (0 disables)")
    parser.add_argument("--max-tool-chars", type=int, default=4000)
    parser.add_argument("--include-gapped", action="store_true")
    parser.add_argument("--require-review-pass", action="store_true")
    parser.add_argument("--val-ratio", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    if args.format is None:
        args.format = "v1" if args.rewrite_run else "llamafactory"
    use_v2 = args.format != "v1"
    if args.min_trainable_turns is None:
        args.min_trainable_turns = 1 if use_v2 else 2

    root = Path(args.trajectory_root)
    out = Path(args.out)
    if not root.is_dir():
        print(f"no trajectory root: {root}", file=sys.stderr)
        return 2

    if use_v2:
        if args.rewrite_run:
            parser.error("--rewrite-run is only supported for --format v1 exports")
        if args.openai_max_images is not None and args.openai_max_images < 0:
            parser.error("--openai-max-images must be non-negative")
        if min(args.max_tokens, args.max_tool_chars, args.min_trainable_turns) < 0:
            parser.error("v2 limits must be non-negative")
        if not 0 <= args.val_ratio <= 1:
            parser.error("--val-ratio must be between 0 and 1")
        try:
            report = sft_pipeline.export(root, out, args)
        except (ValueError, OSError) as error:
            print(str(error), file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(bool(report["failed"]))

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
            sft_pipeline.publish(target, dataset_episode, indent=1)
        if args.rewrite_run and not args.dry_run:
            sft_pipeline.publish(run_root / "episode.json", episode, indent=1)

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
        sft_pipeline.publish(out / "index.jsonl", index_lines, jsonl=True)
        sft_pipeline.publish(out / "report.json",
                             {**counts, "unique_images": len(linked),
                              "trajectory_root": str(root), "out": str(out)},
                             indent=2)

    print(json.dumps({**counts, "unique_images": len(linked)}, ensure_ascii=False, indent=2))
    return int(args.materialize and bool(counts["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
