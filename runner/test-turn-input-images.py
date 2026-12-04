"""Transport/trajectory fixture. Unit tests are offline; --live DIR makes one local Codex turn."""
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zlib

from durable import AppServer, task_configuration
from trajectory import Trajectory, record


def png(color):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 96, 96, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes(color)*96)*96)) + chunk(b"IEND", b""))


def rows(run):
    return [json.loads(x) for x in (run.root/"events.jsonl").read_text().splitlines()]


def fixtures(folder):
    job = folder/"workspace"
    job.mkdir(mode=0o700, parents=True)
    (job/"first.png").write_bytes(png((255, 0, 0)))
    (job/"second.png").write_bytes(png((0, 0, 255)))
    task = {"id": str(uuid.uuid4()), "brief": "Identify two image inputs", "pages": 1}
    run = Trajectory({"_task_default_model":"gpt-6.2-sol","_task_default_reasoning_effort":"xhigh"}, task, folder/"archive")
    return job, run


def live(folder):
    folder.mkdir(mode=0o700, exist_ok=False)
    job, run = fixtures(folder)
    prompt = "In attachment order, name the solid color of each of the two attached images in English. Reply with just the two color names. Do not use tools."
    config = task_configuration(job, web_search="disabled")
    config.update(model="gpt-6.2-sol", model_provider="openai", forced_login_method="chatgpt", model_reasoning_effort="xhigh")
    config["features"]["image_generation"] = False
    pending = []
    try:
        run.begin("visual-review", job, prompt, ["codex", "app-server"], input_images_recording=AppServer.input_images_recording)
        with AppServer(cwd=job, config=config, on_event=pending.append) as server:
            server.on_turn_input = lambda state, info: record(run, "turn_input", state, info)
            thread = server.start_thread(model="gpt-6.2-sol", ephemeral=True)
            assert thread.get("model") == "gpt-6.2-sol" and thread.get("modelProvider", "openai") == "openai"
            ident = thread["thread"]["id"]
            turn = server.start_turn(ident, prompt, images=["first.png", "second.png"], client_message_id=str(uuid.uuid4()))["id"]
            done = server.wait_turn(ident, turn, timeout=300)
            answer = server.result_text(ident, turn)
            for e in pending:
                run.consume(e)
        assert done["status"] == "completed"
        run.end(result=answer)
        run.finish("complete", job)
    except BaseException as error:
        if not run.events.closed:
            run.end(error=type(error).__name__)
            run.finish("failed", job)
        raise
    receipts = [e["data"] for e in rows(run) if e["kind"] == "phase.input_images"]
    assert len(receipts) == 1 and receipts[0]["turn_id"] == turn
    assert [i["sha256"] for i in receipts[0]["images"]] == [hashlib.sha256((job/n).read_bytes()).hexdigest() for n in ("first.png","second.png")]
    print(json.dumps({"archive": str(run.root), "thread_id": ident, "turn_id": turn, "answer": answer,
                      "sha256": [i["sha256"] for i in receipts[0]["images"]]}))
    assert re.search(r"\bred\b.*\bblue\b", answer, re.I | re.S)


class CapturedInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.job, self.run = fixtures(self.folder)
        self.server = AppServer(cwd=self.job, config=task_configuration(self.job))
        self.addCleanup(self.server.close)
        for out in (self.run.steps, self.run.catalog, self.run.events):
            self.addCleanup(out.close)
        self.run.begin("review",self.job,"prompt",["codex","app-server"],input_images_recording=self.server.input_images_recording)
        self.server.on_turn_input = lambda state,info: record(self.run,"turn_input",state,info)

    def receipts(self,kind):
        return [e["data"] for e in rows(self.run) if e["kind"]==kind]

    def test_model_facing_files_and_acknowledged_receipt_survive_overwrites_and_replay(self):
        seen = []
        def request(method, params, **_):
            files = [Path(e["path"]) for e in params["input"] if e["type"] == "localImage"]
            self.assertTrue(all(not p.is_relative_to(self.job) for p in files))
            (self.job/"first.png").write_bytes(png((0,255,0)))
            seen.append([hashlib.sha256(p.read_bytes()).hexdigest() for p in files])
            return {"turn":{"id":"original" if len(seen)<3 else "new","status":"completed"}}
        with patch.object(self.server,"request",side_effect=request):
            for message in ("same","same","different"):
                self.server.start_turn("thread","prompt",images=["first.png","second.png","first.png"],client_message_id=message)
        accepted=self.receipts("phase.input_images")
        self.assertEqual([a["turn_id"] for a in accepted],["original","new"])
        self.assertEqual(len(self.receipts("phase.input_images_replay")),1)
        self.assertEqual(seen[0],seen[1])
        self.assertNotEqual(seen[1],seen[2])
        for receipt,actual in zip(accepted,(seen[0],seen[2])):
            self.assertEqual([i["sha256"] for i in receipt["images"]],actual)
            self.assertEqual([i["index"] for i in receipt["images"]],[0,1,2])
            self.assertEqual([i["path"] for i in receipt["images"]],["first.png","second.png","first.png"])

    def test_uncertain_is_not_ack_and_no_image_is_explicit(self):
        with patch.object(self.server,"request",side_effect=TimeoutError()):
            with self.assertRaises(TimeoutError):
                self.server.start_turn("t","unanswered",images=["first.png"],client_message_id="old")
        self.assertFalse(self.receipts("phase.input_images"))
        self.assertEqual(self.receipts("phase.input_images_unconfirmed")[0]["outcome"],"unknown")
        with patch.object(self.server,"request",return_value={"turn":{"id":"new","status":"completed"}}):
            self.server.start_turn("t","new",images=[],client_message_id="new")
        self.assertEqual(self.receipts("phase.input_images")[0]["images"],[])

    def test_runtime_records_only_the_named_transport_and_export_implementations(self):
        with patch("trajectory.subprocess.run") as command:
            command.return_value.stdout="fixture-version"
            self.run.runtime()
        records=[json.loads(line) for line in (self.run.root/"artifacts.jsonl").read_text().splitlines()]
        source={r["source"]["path"]:r for r in records if r["role"]=="runtime-source"}
        repo=Path(__file__).resolve().parents[1]
        for name in ("training_export.py","training_images.py","training_input_images.py","workflow/app_server.py"):
            original=repo/name if "/" in name else repo/"runner"/name
            self.assertEqual(source[name]["original"]["raw_sha256"],hashlib.sha256(original.read_bytes()).hexdigest())
        self.assertNotIn(repo,self.run.roots)
        self.assertFalse(any(k.startswith("workflow/") and k!="workflow/app_server.py" for k in source))

    def test_scope_and_redaction(self):
        outside=self.folder/"outside.png"
        outside.write_bytes(b"secret outside the workspace")
        (self.job/"escape").symlink_to(self.folder)
        with patch.object(self.server,"request") as send:
            for bad in (str(outside),"escape/outside.png","../outside.png"):
                with self.assertRaises((ValueError,RuntimeError)):
                    self.server.start_turn("t","bad",images=[bad])
            send.assert_not_called()
        self.run.cfg['token']='secret-fixture-key'
        (self.job/'redacted.png').write_bytes(b'\x89PNG\xffsecret-fixture-key')
        with patch.object(self.server,'request',return_value={'turn':{'id':'t0','status':'completed'}}):
            self.server.start_turn("t","redaction",images=["redacted.png"])
        image=self.receipts("phase.input_images")[0]["images"][0]
        self.assertIn("gap", image);self.assertNotIn("sha256", image)
        self.assertFalse(any(b"secret-fixture-key" in p.read_bytes() for p in (self.run.root/"raw-blobs").iterdir()))


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--live":
        live(Path(sys.argv[2]).resolve())
    else:
        unittest.main()
