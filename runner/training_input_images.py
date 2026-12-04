"""Bind direct input images to a host receipt or an explicitly audited historical phase."""
import hashlib
import json
from pathlib import Path


REPLAY_FILE = "prepared-review-inputs.json"
REPLAY_SCHEMA = "pptx-prepared-review-inputs/v1"


class InputImages:
    def __init__(self, root, manifest, events, image_views, replay=None):
        self.phases = {p["id"]: p for p in manifest.get("phases", []) if p.get("id")}
        self.image_views = image_views
        self.new_phases = set()
        acknowledged = {}
        self.conflicting_turns = set()
        for event in events:
            if event.get("kind") == "phase.input_images":
                data = event["data"]
                self.new_phases.add(event.get("phase_id"))
                key = (data.get("thread_id"), data.get("turn_id") or data.get("client_message_id"))
                if key[1] and key in acknowledged and acknowledged[key] != data:
                    self.conflicting_turns.add(key)
                acknowledged[key] = data
        self.seen_legacy = set()
        self.seen_receipts = set()
        self.pending = {}
        self.replay_phases = {}
        root = Path(root)
        if replay is None and (root / REPLAY_FILE).is_file():
            replay = json.loads((root / REPLAY_FILE).read_text(encoding="utf-8"))
        if replay is not None:
            if (replay.get("schema") != REPLAY_SCHEMA or replay.get("task_id") != manifest.get("task_id")
                    or replay.get("run_id") != manifest.get("run_id")
                    or replay.get("manifest_sha256") != hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()):
                raise ValueError("Historical review image evidence does not match the archived run")
            for phase in replay["phases"]:
                pid = phase["phase_id"]
                original = self.phases.get(pid, {})
                if (pid in self.replay_phases or not original
                        or (original.get("supplied_prompt") or {}).get("raw_sha256") != phase["prompt_sha256"]
                        or original.get("before_snapshot") != phase["before_snapshot"]):
                    raise ValueError("Historical review image evidence does not match the archived phase")
                self.replay_phases[pid] = phase

    def receipt(self, event, gaps):
        """Return a recorded input list, once, at its position in the conversation."""
        kind, data, pid = event.get("kind"), event.get("data") or {}, event.get("phase_id")
        if kind == "phase.input_images_prepared":
            if data.get("images"):
                self.pending[event["seq"]] = pid
            return None
        if kind in ("phase.input_images", "phase.input_images_replay", "phase.input_images_unconfirmed"):
            seq = data.get("prepared_event_seq")
            if seq in self.pending:
                self.pending.pop(seq)
                if kind == "phase.input_images_unconfirmed" and data.get("outcome") != "rejected":
                    gaps.append({"code": "input_image_delivery_unconfirmed", "phase_id": pid,
                                 "seq": event["seq"], "prepared_event_seq": seq, "outcome": data.get("outcome")})
        if kind == "phase.input_images":
            request_id = data.get("turn_id") or data.get("client_message_id")
            if request_id:
                key = data.get("thread_id"), request_id
                if key in self.seen_receipts:
                    return None
                self.seen_receipts.add(key)
                if key in self.conflicting_turns:
                    gaps.append({"code": "conflicting_input_image_receipt", "seq": event["seq"], "phase_id": pid})
                    return None
            return data, "host_transport"
        if kind != "turn.started" or pid in self.new_phases or pid in self.seen_legacy:
            return None
        self.seen_legacy.add(pid)
        phase = self.phases.get(pid, {})
        if phase.get("input_images_recording"):
            return None
        if pid in self.replay_phases:
            return self.replay_phases[pid], "historical_prepared_review"
        if str(phase.get("name", "")).startswith(("visual-", "content-first-", "content-evidence-")):
            gaps.append({"code": "legacy_review_input_images_unrecorded", "phase_id": pid, "seq": event["seq"]})
        return None

    def remaining_gaps(self):
        return [{"code": "input_image_delivery_unconfirmed", "phase_id": pid, "prepared_event_seq": seq}
                for seq, pid in self.pending.items()]

    def add_turn(self, receipt, event, images, turns, gaps, image_entry):
        data, provenance = receipt
        slots = data.get("images")
        if not isinstance(slots, list):
            gaps.append({"code": "invalid_input_image_receipt", "phase_id": event.get("phase_id"), "seq": event["seq"]})
            return
        if not slots:
            return
        frozen = None
        if provenance == "historical_prepared_review":
            frozen = self.image_views.snapshot(data["before_snapshot"])
        parts = []
        for index, slot in enumerate(slots):
            record = slot if isinstance(slot, dict) else {}
            scope, path, sha = record.get("scope"), record.get("path"), record.get("sha256")
            artifact = None
            if record.get("index") == index and not record.get("gap") and isinstance(path, str) and isinstance(sha, str):
                if frozen is not None:
                    scope = frozen.get("scope")
                    matches = bool(isinstance(scope, str) and frozen.get("id") == data["before_snapshot"]
                                   and (frozen.get("files", {}).get(path) or {}).get("raw_sha256") == sha)
                else:
                    matches = bool(isinstance(scope, str) and scope and isinstance(record.get("artifact_id"), str))
                if matches:
                    artifact = self.image_views.exact_artifact(scope, path, sha, record.get("artifact_id"))
            if artifact is None:
                gaps.append({"code": "uncaptured_input_image", "seq": event["seq"], "phase_id": event.get("phase_id"),
                             "index": index, "path": path, "reason": record.get("gap") or "unverified_image"})
                parts.append({"type": "text", "text": "[input image not captured]"})
                continue
            ref = len(images)
            entry = image_entry(ref, artifact, "$" + scope.upper() + "/" + path)
            entry.update(input_provenance=provenance, input_index=index, phase_id=event.get("phase_id"),
                         event_seq=event["seq"])
            images.append(entry)
            part = {"type": "image", "ref": ref}
            if record.get("detail") is not None:
                part["detail"] = record["detail"]
            parts.append(part)
        turn = {"role": "user", "trainable": False, "content": parts, "phase": event.get("stage"),
                "phase_id": event.get("phase_id"), "event_seq": event["seq"], "input_provenance": provenance}
        for field in ("thread_id", "turn_id", "client_message_id", "transport", "observation",
                      "prepared_event_seq", "before_snapshot", "prompt_sha256"):
            if data.get(field) is not None:
                turn[field] = data[field]
        turns.append(turn)
