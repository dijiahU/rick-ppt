"""Training-ready episode export for observable agent trajectories.

Input is one run directory written by ``runner/trajectory.py``. Output is a
single JSON episode (``pptx-sft-episode/v1``) that maps every exposed item to a
chat turn with an explicit ``trainable`` flag.

Rules this module enforces:

* Never invent an observation. A referenced image with no captured artifact
  becomes an explicit gap, never a silent empty turn.
* Only model-produced content is trainable. Inputs, tool output, images and
  recovered file state are not.
* Shell commands are normalized into typed actions. The model should learn
  "edit this file" or "run this script", not the shell dialect that happened to
  express it, and pure exploration is collapsed instead of trained verbatim.
* No private reasoning, no reconstructed model requests. What was not exposed
  stays unexposed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from training_input_images import InputImages

EPISODE_SCHEMA = "pptx-sft-episode/v1"

# Shell verbs that only look at the workspace. Trained verbatim they would teach
# shell fluency and drown the design signal.
_READ_VERBS = {
    "rg", "grep", "cat", "sed", "ls", "head", "tail", "find", "pwd", "wc",
    "stat", "file", "tree", "printf", "echo", "mkdir", "diff", "column", "jq",
}

_HEREDOC = re.compile(r"<<-?\s*'?(?P<tag>[A-Za-z_][A-Za-z0-9_]*)'?\s*\n(?P<body>.*?)(?:\n(?P=tag)\b)", re.S)
_SHELL_WRAP = re.compile(r"^\s*(?:/bin/)?(?:zsh|bash|sh)\s+-l?c\s+", re.S)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _basename(value: str | None) -> str:
    return (value or "").rsplit("/", 1)[-1]


def _image_kind(name: str, source_path: str) -> str:
    """Classify a captured image by the role it played in the run."""
    base = name.lower()
    src = (source_path or "").lower()
    if "/references/" in src or base.endswith(("-ref.jpg", "-ref.png")):
        return "reference_asset"
    if "reading-page" in base:
        return "render_reading"
    if "contact" in base:
        return "contact_sheet"
    if "state-page" in base or "native-state" in base:
        return "reveal_state"
    if "page-" in base:
        return "render"
    if "crop" in base or "zoom" in base:
        return "crop"
    return "image"


def _extract_script(command: str) -> tuple[str, str] | None:
    """Return (language, body) for an inline interpreter heredoc, else None."""
    match = _HEREDOC.search(command)
    if not match:
        return None
    body = match.group("body")
    language = "python" if "python" in command[: match.start()] or "from pptx" in body else "shell"
    if language == "python" and not (
        "pptx" in body or "write_text" in body or "json.dump" in body or "PIL" in body
    ):
        language = "shell"
    return language, body


def _first_word(command: str) -> str:
    stripped = _SHELL_WRAP.sub("", command).strip().lstrip("\"'")
    return stripped.split()[0] if stripped.split() else ""


def normalize_command(command: str) -> dict | None:
    """Map one shell invocation to a typed action, or None when it is pure noise."""
    command = command or ""
    if "apply_patch" in command:
        return {"name": "apply_patch", "args": {"patch": command}}

    script = _extract_script(command)
    if script:
        language, body = script
        if language == "python":
            return {"name": "run_script", "args": {"language": "python", "code": body.strip()}}
        return {"name": "shell", "args": {"command": command.strip()}}

    word = _first_word(command)
    if word in _READ_VERBS:
        return {"name": "read", "args": {"command": command.strip()}}
    return {"name": "shell", "args": {"command": command.strip()}}


def _system_prompt(run_root: Path, manifest: dict) -> str | None:
    """Return the supplied prompt for the first phase, if its bytes were archived."""
    for phase in manifest.get("phases", []):
        supplied = phase.get("supplied_prompt") or {}
        sha = supplied.get("raw_sha256") or supplied.get("sha256")
        if not sha:
            continue
        for candidate in (run_root / "raw-blobs" / sha, run_root / "blobs" / sha):
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8", errors="replace")
    return None


def build_episode(run_root: str | Path, *, prepared_review_inputs=None) -> tuple[dict, str | None]:
    """Build one training episode from one run directory."""
    run_root = Path(run_root)
    manifest_path = run_root / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"missing manifest.json in {run_root}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    events = sorted(_read_jsonl(run_root / "events.jsonl"), key=lambda e: e.get("seq", 0))
    from training_images import ImageViews
    artifact_rows = _read_jsonl(run_root / "artifacts.jsonl")
    image_views = ImageViews(run_root, manifest, events, artifact_rows)
    input_images = InputImages(run_root, manifest, events, image_views, prepared_review_inputs)

    request = {}
    for event in events:
        if event.get("kind") == "capture.started":
            request = (event.get("data") or {}).get("request") or {}
            break

    task = {
        "brief": request.get("brief"),
        "lang": request.get("language"),
        "title": request.get("title"),
        "constraints": {
            "pages": request.get("pages"),
            "aspect": "16:9",
            "style": request.get("style") or None,
        },
        "attachments": _attachments(request.get("attachments")),
    }

    images: list[dict] = []
    turns: list[dict] = []
    gaps: list[dict] = []
    pending_reads: dict | None = None

    def flush_reads():
        nonlocal pending_reads
        if pending_reads is not None:
            turns.append({
                "role": "assistant",
                "trainable": True,
                "tool_call": pending_reads,
                "collapse": "consecutive_reads",
            })
            pending_reads = None

    for event in events:
        if event.get("kind") == "turn.started" or str(event.get("kind", "")).startswith("phase.input_images"):
            receipt = input_images.receipt(event, gaps)
            if receipt is not None and receipt[0].get("images") != []:
                flush_reads()
                input_images.add_turn(receipt, event, images, turns, gaps, _image_entry)
            continue
        if event.get("kind") != "item.completed":
            continue
        item = (event.get("data") or {}).get("item") or {}
        kind = item.get("type")
        stage = event.get("stage")

        if kind == "agent_message":
            text = (item.get("text") or "").strip()
            if not text:
                continue
            flush_reads()
            turns.append({"role": "assistant", "trainable": True, "content": text, "phase": stage})

        elif kind == "dynamic_tool_call":
            flush_reads()
            turns.append({
                "role": "assistant",
                "trainable": True,
                "tool_call": {"name": item.get("tool") or "tool", "args": item.get("arguments") or {}},
                "phase": stage,
            })

        elif kind == "file_change":
            flush_reads()
            for change in item.get("changes") or []:
                turns.append({
                    "role": "assistant",
                    "trainable": True,
                    "tool_call": {
                        "name": "edit_file" if change.get("kind") == "update" else "write_file",
                        "args": {"path": change.get("path"), "content": change.get("diff")},
                    },
                    "phase": stage,
                })

        elif kind == "command_execution":
            action = normalize_command(item.get("command") or "")
            output = (item.get("aggregated_output") or "").strip()
            if action is None:
                continue
            if action["name"] == "read":
                if pending_reads is None:
                    pending_reads = {"name": "read", "args": {"commands": []}}
                pending_reads["args"]["commands"].append(action["args"]["command"])
                continue
            flush_reads()
            turns.append({"role": "assistant", "trainable": True, "tool_call": action, "phase": stage})
            if output:
                turns.append({
                    "role": "tool",
                    "trainable": False,
                    "content": [{"type": "text", "text": output[:16000]}],
                    "phase": stage,
                })

        elif kind == "image_view":
            flush_reads()
            source_path = item.get("path") or ""
            artifact, binding = image_views.resolve(event)
            observation = {"item_id": item.get("id"), "event_seq": event.get("seq"),
                           "phase_id": event.get("phase_id"), "binding": binding}
            if not artifact:
                gaps.append({"code": "uncaptured_image_view", "path": source_path, "seq": event.get("seq"),
                             **observation})
                turns.append({
                    "role": "tool",
                    "trainable": False,
                    "content": [{"type": "text", "text": "[observation not captured]"}],
                    "phase": stage,
                })
                continue
            images.append({**_image_entry(len(images), artifact, source_path), **observation})
            turns.append({
                "role": "tool",
                "trainable": False,
                "content": [{"type": "image", "ref": len(images) - 1}],
                "phase": stage,
            })

        elif kind == "image_generation":
            flush_reads()
            turns.append({
                "role": "assistant",
                "trainable": True,
                "tool_call": {"name": "generate_image", "args": {
                    "prompt": item.get("prompt"),
                    "size": item.get("size"),
                    "quality": item.get("quality"),
                }},
                "phase": stage,
            })

        elif kind == "web_search":
            flush_reads()
            action = item.get("action") or {}
            turns.append({
                "role": "assistant",
                "trainable": True,
                "tool_call": {"name": "web_search", "args": {
                    "type": action.get("type"),
                    "queries": action.get("queries") or ([item["query"]] if item.get("query") else []),
                }},
                "phase": stage,
            })
            results = item.get("results") or []
            if results:
                turns.append({
                    "role": "tool",
                    "trainable": False,
                    "content": [{"type": "text", "text": _search_summary(results)}],
                    "phase": stage,
                })
            else:
                gaps.append({"code": "search_results_not_exposed", "seq": event.get("seq")})

    flush_reads()
    gaps.extend(input_images.remaining_gaps())

    for gap in (manifest.get("capture_gaps") or []):
        gaps.append({"code": gap.get("code"), "detail": gap.get("detail"), "phase_id": gap.get("phase_id")})

    return {
        "episode_id": f"ppt-{(manifest.get('task_id') or '')[:8]}-{(manifest.get('run_id') or '')[:8]}",
        "schema": EPISODE_SCHEMA,
        "task": task,
        "images": images,
        "turns": turns,
        "meta": {
            "source": {
                "trajectory_schema": manifest.get("schema"),
                "task_id": manifest.get("task_id"),
                "run_id": manifest.get("run_id"),
                "plugin": ((manifest.get("execution") or {}).get("plugin") or {}).get("version")
                          or (manifest.get("plugin") or {}).get("version"),
                "model": ((manifest.get("execution") or {}).get("model_selection") or {}).get("model"),
                "status": manifest.get("status"),
                "source_mode": manifest.get("source_mode"),
            },
            "gaps": gaps,
            "labels": "assistant_only",
            "stats": _stats(turns, images),
            "system_prompt_available": _system_prompt(run_root, manifest) is not None,
        },
    }, _system_prompt(run_root, manifest)


def _attachments(raw) -> list[dict]:
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    out = []
    for entry in raw if isinstance(raw, list) else []:
        out.append({
            "name": entry.get("name"),
            "sha256": entry.get("sha256"),
            "size": entry.get("size"),
        })
    return out


def _image_entry(ref: int, artifact: dict, source_path: str) -> dict:
    original = artifact.get("original") or {}
    name = artifact.get("name") or ""
    return {
        "ref": ref,
        "kind": _image_kind(name, source_path),
        "path": artifact.get("path"),
        "sha256": original.get("raw_sha256") or original.get("sha256"),
        "bytes": original.get("bytes"),
        "artifact_id": artifact.get("id"),
        "cause_event_seq": artifact.get("cause_event_seq"),
        "source_path": source_path,
    }


def _search_summary(results: list[dict]) -> str:
    lines = []
    for entry in results[:12]:
        title = entry.get("title") or entry.get("domain") or ""
        url = entry.get("url") or ""
        snippet = (entry.get("snippet") or "").strip().replace("\n", " ")[:300]
        lines.append(f"- {title} | {url} | {snippet}")
    return "\n".join(lines)


def _stats(turns: list[dict], images: list[dict]) -> dict:
    assistant_chars = sum(len(t.get("content") or "") for t in turns if t.get("role") == "assistant")
    return {
        "turns": len(turns),
        "trainable_turns": sum(1 for t in turns if t.get("trainable")),
        "tool_turns": sum(1 for t in turns if t.get("role") == "tool"),
        "images": len(images),
        "assistant_chars": assistant_chars,
    }


def write_episode(run_root: str | Path, *, filename: str = "episode.json", prepared_review_inputs=None) -> Path:
    """Write ``episode.json`` next to the run's manifest. Safe to call twice."""
    run_root = Path(run_root)
    episode, system_prompt = build_episode(run_root, prepared_review_inputs=prepared_review_inputs)
    if system_prompt:
        episode["turns"].insert(0, {
            "role": "system",
            "trainable": False,
            "content": system_prompt,
        })
    target = run_root / filename
    with tempfile.NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8", delete=False) as out:
        temp = Path(out.name)
        try:
            json.dump(episode, out, ensure_ascii=False, indent=1)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target

def build_episode_v2(run_root):
    """Return the masked, phase- and observation-bound training projection."""
    from training_episode_v2 import Projection
    return Projection(run_root).episode


def write_episode_v2(run_root, *, missing_only=False):
    from training_episode_v2 import Projection
    return Projection(run_root).write(missing_only=missing_only)


def write_layout_rounds(run_root):
    from layout_rounds import write_layout_rounds as write
    return write(run_root)
