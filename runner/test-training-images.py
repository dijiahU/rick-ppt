"""Regression tests for scoped, time-specific training image observations."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from training_images import ImageViews


class ImageViewsTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        (self.root / "snapshots").mkdir(parents=True)
        (self.root / "artifacts/images").mkdir(parents=True)
        self.events = []
        self.artifacts = []
        self.manifest = {"phases": [{"id": "author", "before_snapshot": "s1"}]}

    def artifact(self, content, *, scope="task", path="renders/slide-1.png"):
        ident = str(len(self.artifacts) + 1)
        alias = "artifacts/images/" + ident + ".png"
        (self.root / alias).write_bytes(content)
        sha = hashlib.sha256(content).hexdigest()
        row = {"id": ident, "role": "images", "source": {"scope": scope, "path": path},
               "path": alias, "original": {"raw_sha256": sha}}
        self.artifacts.append(row)
        return row

    def snapshot(self, seq, record, *, unavailable=()):
        sid = "s" + str(seq)
        scope, path = record["source"]["scope"], record["source"]["path"]
        snapshot = {"id": sid, "scope": scope, "files": {path: record["original"]},
                    "unavailable": [{"path": p} for p in unavailable]}
        (self.root / "snapshots" / (sid + ".json")).write_text(json.dumps(snapshot))
        self.events.append({"kind": "workspace.snapshot", "seq": seq, "data": {"scope": scope, "snapshot_id": sid}})

    def view(self, seq, *, path="$TASK/renders/slide-1.png", ident="watch"):
        item = {"type": "image_view", "id": ident, "path": path}
        event = {"kind": "item.started", "seq": seq, "phase_id": "author", "data": {"item": item}}
        complete = {**event, "kind": "item.completed", "seq": seq + 1}
        self.events.extend([event, complete])
        return complete

    def resolver(self):
        return ImageViews(self.root, self.manifest, sorted(self.events, key=lambda x: x["seq"]), self.artifacts)

    def test_two_versions_at_same_path_and_decoys(self):
        self.artifact(b"wrong scope", scope="workspace-2")
        self.artifact(b"wrong folder", path="another/slide-1.png")
        first = self.artifact(b"initial")
        self.snapshot(1, first)
        view1 = self.view(2)
        self.snapshot(4, first)
        last = self.artifact(b"revised")
        self.snapshot(5, last)
        view2 = self.view(6, path="./renders/slide-1.png", ident="second")
        self.snapshot(8, last)
        match = self.resolver()
        for event, row, bracket in ((view1, first, [1, 4]), (view2, last, [5, 8])):
            selected, evidence = match.resolve(event)
            self.assertEqual(selected, row)
            self.assertEqual(evidence["method"], "bracketing_snapshots")
            self.assertEqual([s["seq"] for s in evidence["snapshots"]], bracket)

    def test_before_after_disagree_or_partial(self):
        first, second = self.artifact(b"first"), self.artifact(b"second")
        self.snapshot(1, first)
        view = self.view(2)
        self.snapshot(4, second)
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "scoped_file_changed_during_view")
        self.snapshot(4, first, unavailable=["renders/slide-1.png"])
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "missing_scoped_snapshot_file")

    def test_missing_snapshots_never_downgrade_to_legacy(self):
        first = self.artifact(b"x")
        self.snapshot(1, first)
        view = self.view(2)
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "missing_observation_bracket")
        self.snapshot(4, first)
        (self.root / "snapshots/s1.json").unlink()
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "missing_scoped_snapshot_file")

    def test_snapshotless_legacy_identity_and_integrity(self):
        self.artifact(b"other", path="other/slide-1.png")
        target = self.artifact(b"correct")
        view = self.view(2)
        row, evidence = self.resolver().resolve(view)
        self.assertEqual(row, target)
        self.assertEqual(evidence["method"], "legacy_unique_scoped_version")
        (self.root / target["path"]).write_bytes(b"corrupt")
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "missing_or_corrupt_scoped_artifact")
        self.artifact(b"changed")
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "ambiguous_legacy_scoped_version")

    def test_forbids_cross_directory_symlink_and_nonimage_aliases(self):
        outside = self.root.parent / "outside.png"
        outside.write_bytes(b"private")
        row = self.artifact(b"private")
        alias = self.root / row["path"]
        alias.unlink()
        alias.symlink_to(outside)
        view = self.view(2)
        self.assertIsNone(self.resolver().resolve(view)[0])
        self.assertIsNone(self.resolver().resolve(self.view(5, path="$TASK/../renders/slide-1.png"))[0])
        row.update(role="documents", content_type="image/png")
        self.assertEqual(self.resolver().resolve(view)[1]["reason"], "missing_scoped_image")

    def test_direct_input_alias_obeys_receipt_id_and_hash(self):
        snap = self.artifact(b"same")
        direct = self.artifact(b"same")
        direct["role"] = "input-images"
        direct["path"] = "artifacts/input-images/second.png"
        alias = self.root / direct["path"]
        alias.parent.mkdir()
        alias.write_bytes(b"same")
        sha = snap["original"]["raw_sha256"]
        match = self.resolver()
        self.assertEqual(match.exact_artifact("task", "./renders/slide-1.png", sha, direct["id"]), direct)
        self.assertIsNone(match.exact_artifact("task", "renders/slide-1.png", sha, "missing"))
        self.assertIsNone(match.exact_artifact("other", "renders/slide-1.png", sha))
        self.assertIsNone(match.exact_artifact("task", "slide-1.png", sha))
        self.assertIsNone(match.exact_artifact("task", "renders/slide-1.png", "a" * 64))
        self.assertEqual(match.snapshot(None), {})


if __name__ == "__main__":
    unittest.main()
