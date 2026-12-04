#!/usr/bin/env python3
"""Tests for training_export (pptx-sft-episode/v1 projection)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from training_export import build_episode, normalize_command, write_episode  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _jsonl(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def _fixture(tmp: Path) -> Path:
    run = tmp / "task-1" / "run-1"
    prompt_sha = "a" * 64
    _write(run / "raw-blobs" / prompt_sha, "SYSTEM PROMPT BODY")
    _write(run / "artifacts" / "images" / "a1-reading-page-1.png", "png-bytes")
    _write(run / "artifacts" / "images" / "a2-page-2.png", "png-bytes-2")

    manifest = {
        "schema": "pptx-agent-trajectory/v2",
        "task_id": "task-1-uuid",
        "run_id": "run-1-uuid",
        "status": "complete",
        "source_mode": "live",
        "execution": {"model_selection": {"model": "test-model"}},
        "plugin": {"version": "0.0.0-test"},
        "phases": [{"supplied_prompt": {"raw_sha256": prompt_sha}}],
        "capture_gaps": [{"code": "sample_gap", "detail": "x", "phase_id": None}],
    }
    _write(run / "manifest.json", json.dumps(manifest))

    artifacts = [
        {"id": "a1", "name": "reading-page-1.png", "role": "images",
         "path": "artifacts/images/a1-reading-page-1.png", "cause_event_seq": 8,
         "source": {"scope": "workspace-3", "path": "reading-page-1.png"},
         "original": {"raw_sha256": hashlib.sha256(b"png-bytes").hexdigest(), "bytes": 9}},
        {"id": "a2", "name": "page-2.png", "role": "images",
         "path": "artifacts/images/a2-page-2.png", "cause_event_seq": 12,
         "source": {"scope": "workspace-3", "path": "page-2.png"},
         "original": {"raw_sha256": hashlib.sha256(b"png-bytes-2").hexdigest(), "bytes": 11}},
        {"id": "a3", "name": "a3-plan.md", "role": "documents",
         "path": "artifacts/documents/a3-plan.md", "cause_event_seq": 1,
         "original": {"raw_sha256": "d" * 64, "bytes": 1}},
    ]
    _jsonl(run / "artifacts.jsonl", artifacts)

    def item(seq, name, typ, **fields):
        return {"schema": "pptx-agent-trajectory/v2", "seq": seq, "kind": "item.completed",
                "stage": "author", "data": {"item": {"id": name, "type": typ, **fields}}}

    events = [
        {"schema": "pptx-agent-trajectory/v2", "seq": 1, "kind": "capture.started",
         "data": {"request": {"brief": "做一页", "language": "zh-CN", "pages": 1,
                              "attachments": json.dumps([{"name": "ref.jpg", "sha256": "e" * 64}])}}},
        item(2, "m1", "agent_message", text="我会先看参考图。"),
        item(3, "c1", "command_execution",
             command="/bin/zsh -lc \"rg --files -g '!**/.git/**'\"",
             aggregated_output="a.py\nb.py"),
        item(4, "c2", "command_execution",
             command="/bin/zsh -lc \"cat a.py\"", aggregated_output="print(1)"),
        item(5, "c3", "command_execution",
             command="/bin/zsh -lc \"/usr/bin/python - <<'PY'\nfrom pptx import Presentation\nprs = Presentation()\nPY\"",
             aggregated_output="ok"),
        item(6, "f1", "file_change",
             changes=[{"path": "$TASK/slides/slide_03.py", "kind": "add", "diff": "def build(s): pass"}]),
        item(7, "d1", "dynamic_tool_call", tool="pptx_study_reference",
             arguments={"file": "references/ref.jpg"}, status="completed", success=True),
        item(8, "v1", "image_view", path="$WORKSPACE-3/reading-page-1.png"),
        item(9, "v2", "image_view", path="$WORKSPACE-3/page-2.png"),
        item(10, "v3", "image_view", path="$WORKSPACE-3/missing-image.png"),
        item(11, "m2", "agent_message", text='{"summary":"未发现必改项。"}'),
    ]
    _jsonl(run / "events.jsonl", events)
    return run


def test_normalize():
    assert normalize_command("rg -n foo bar")["name"] == "read"
    assert normalize_command("/bin/zsh -lc 'ls -la'")["name"] == "read"
    script = normalize_command("/bin/zsh -lc \"/usr/bin/python - <<'PY'\nfrom pptx import Presentation\nPY\"")
    assert script["name"] == "run_script" and "Presentation" in script["args"]["code"]
    patch = normalize_command("/bin/zsh -lc 'apply_patch <<PATCH\n*** Begin Patch\nPATCH'")
    assert patch["name"] == "apply_patch"


def test_episode():
    with tempfile.TemporaryDirectory() as tmp:
        run = _fixture(Path(tmp))
        episode, system_prompt = build_episode(run)

        assert system_prompt == "SYSTEM PROMPT BODY"
        assert episode["schema"] == "pptx-sft-episode/v1"
        assert episode["task"]["brief"] == "做一页"
        assert episode["task"]["attachments"][0]["name"] == "ref.jpg"

        # Images resolve to captured artifacts; the missing one becomes a gap.
        kinds = [image["kind"] for image in episode["images"]]
        assert kinds == ["render_reading", "render"], kinds
        codes = [gap["code"] for gap in episode["meta"]["gaps"]]
        assert "uncaptured_image_view" in codes and "sample_gap" in codes

        turns = episode["turns"]
        # Consecutive reads collapse into a single trainable action.
        reads = [t for t in turns if t.get("tool_call", {}).get("name") == "read"]
        assert len(reads) == 1 and len(reads[0]["tool_call"]["args"]["commands"]) == 2

        # Script execution keeps the real code; the shell wrapper is gone.
        scripts = [t for t in turns if t.get("tool_call", {}).get("name") == "run_script"]
        assert len(scripts) == 1 and "Presentation" in scripts[0]["tool_call"]["args"]["code"]

        # Edits and tool calls are trainable; observations are not.
        writes = [t for t in turns if t.get("tool_call", {}).get("name") == "write_file"]
        assert writes and writes[0]["tool_call"]["args"]["content"].startswith("def build")
        calls = [t for t in turns if t.get("tool_call", {}).get("name") == "pptx_study_reference"]
        assert calls

        for turn in turns:
            if turn["role"] == "tool":
                assert turn["trainable"] is False
            if "type" in (turn.get("content") or {}):
                pass

        # Missing observation stays explicit instead of being invented.
        texts = [part.get("text") for t in turns if isinstance(t.get("content"), list)
                 for part in t["content"] if part.get("type") == "text"]
        assert "[observation not captured]" in texts

        # Document artifacts never become observations.
        refs = [t for t in turns if isinstance(t.get("content"), list)
                and any(p.get("type") == "image" for p in t["content"])]
        assert len(refs) == 2


def test_write_episode_is_idempotent():
    with tempfile.TemporaryDirectory() as tmp:
        run = _fixture(Path(tmp))
        first = write_episode(run)
        data_first = json.loads(Path(first).read_text(encoding="utf-8"))
        second = write_episode(run)
        data_second = json.loads(Path(second).read_text(encoding="utf-8"))
        assert data_first["turns"][0]["role"] == "system"
        assert data_first["episode_id"] == data_second["episode_id"]
        assert len(data_first["turns"]) == len(data_second["turns"])


if __name__ == "__main__":
    test_normalize()
    test_episode()
    test_write_episode_is_idempotent()
    print("training_export: all tests passed")
