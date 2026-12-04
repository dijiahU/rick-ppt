"""Regression tests for ordered, masked host inputs and historical review evidence."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from training_export import build_episode
from training_input_images import REPLAY_SCHEMA


class DirectInputTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.phase = {"id": "phase-1", "name": "visual-1", "before_snapshot": "before",
                      "supplied_prompt": {"raw_sha256": "a" * 64}}
        self.manifest = {"run_id": "review", "task_id": "deck", "phases": [self.phase]}
        (self.root / "manifest.json").write_text(json.dumps(self.manifest))
        self.slots = []
        catalog = []
        frozen = {}
        for i, data in enumerate((b"opening page", b"closing page")):
            sha = hashlib.sha256(data).hexdigest()
            path = f"page-{i+1}.png"
            archive = self.root / "artifacts" / "input-images" / f"a{i}-{path}"
            archive.parent.mkdir(exist_ok=True, parents=True)
            archive.write_bytes(data)
            scope = "task"
            self.slots.append({"index": i, "scope": scope, "path": path, "artifact_id": f"a{i}", "sha256": sha})
            frozen[path] = {"raw_sha256": sha}
            catalog.append({"id": f"a{i}", "role": "input-images", "content_type": "image/png", "name": path,
                            "path": str(archive.relative_to(self.root)), "original": {"raw_sha256": sha},
                            "source": {"scope": scope, "path": path}})
        (self.root / "artifacts.jsonl").write_text("".join(json.dumps(r) + "\n" for r in catalog))
        (self.root / "snapshots").mkdir()
        (self.root / "snapshots" / "before.json").write_text(json.dumps({"scope": "task", "id": "before", "files": frozen}))

    def episode(self, records, replay=None):
        records = [("turn.started", {}), *records,
                   ("item.completed", {"item": {"type": "agent_message", "text": "Reviewed"}})]
        with (self.root / "events.jsonl").open("w") as stream:
            for seq, (kind, data) in enumerate(records, 1):
                stream.write(json.dumps({"kind": kind, "seq": seq, "phase_id": "phase-1", "stage": "visual-1",
                                         "data": data}) + "\n")
        return build_episode(self.root, prepared_review_inputs=replay)[0]

    def test_acknowledged_inputs_keep_order_mask_and_identity(self):
        receipt = {"thread_id": "thread", "turn_id": "turn", "images": self.slots}
        ep = self.episode([("phase.input_images", receipt), ("phase.input_images", receipt),
                           ("phase.input_images", {"thread_id": "thread", "turn_id": "next", "images": []})])
        self.assertEqual([t["role"] for t in ep["turns"]], ["user", "assistant"])
        turn = ep["turns"][0]
        self.assertFalse(turn["trainable"])
        self.assertEqual(turn["input_provenance"], "host_transport")
        self.assertEqual([p["ref"] for p in turn["content"]], [0, 1])
        self.assertEqual([i["sha256"] for i in ep["images"]], [s["sha256"] for s in self.slots])

    def test_unavailable_slot_never_borrows_another_image(self):
        self.slots[0]["artifact_id"] = self.slots[1]["artifact_id"]
        ep = self.episode([("phase.input_images", {"turn_id": "t", "images": self.slots})])
        self.assertEqual([p["type"] for p in ep["turns"][0]["content"]], ["text", "image"])
        self.assertEqual(ep["images"][0]["input_index"], 1)
        self.assertEqual(ep["meta"]["gaps"][0]["code"], "uncaptured_input_image")

    def test_conflicting_or_unconfirmed_submissions_are_not_image_observations(self):
        first = {"thread_id": "thread", "turn_id": "one", "images": self.slots}
        other = {**first, "images": self.slots[:1]}
        ep = self.episode([("phase.input_images", first), ("phase.input_images", other),
                           ("phase.input_images_prepared", {"images": self.slots}),
                           ("phase.input_images_unconfirmed", {"prepared_event_seq": 4, "outcome": "unknown"})])
        self.assertFalse(ep["images"])
        self.assertCountEqual([g["code"] for g in ep["meta"]["gaps"]],
                              ["conflicting_input_image_receipt", "input_image_delivery_unconfirmed"])

    def test_historical_replay_is_explicit_and_bound_to_frozen_files(self):
        no_replay = self.episode([])
        self.assertFalse(no_replay["images"])
        self.assertEqual(no_replay["meta"]["gaps"][0]["code"], "legacy_review_input_images_unrecorded")
        replay = {"schema": REPLAY_SCHEMA, "task_id": "deck", "run_id": "review",
                  "manifest_sha256": hashlib.sha256((self.root / "manifest.json").read_bytes()).hexdigest(),
                  "phases": [{"phase_id": "phase-1", "before_snapshot": "before",
                              "prompt_sha256": "a"*64, "images": self.slots}]}
        ep = self.episode([], replay)
        self.assertEqual(len(ep["images"]), 2)
        self.assertEqual(ep["turns"][0]["input_provenance"], "historical_prepared_review")
        self.slots[0]["sha256"] = self.slots[1]["sha256"]
        self.assertEqual(len(self.episode([], replay)["images"]), 1)
        replay["manifest_sha256"] = "b"*64
        with self.assertRaisesRegex(ValueError, "archived run"):
            self.episode([], replay)


if __name__ == "__main__":
    unittest.main()
