"""Studio page backend. Test-double speech adapter, no ASR model: the
transcript files are written by the test."""
import importlib.util
import json
import logging
import tempfile
import time
import unittest
from pathlib import Path

from tests import synthetic
from tests.test_voice import READY, tone_wav

HAVE = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx2", "multipart"))


@unittest.skipUnless(READY and HAVE, "needs cryptography, ffmpeg, fastapi and httpx2")
class Studio(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from dtvox.studio.app import create_app
        from dtvox.voice import enroll
        from dtvox.voice.registry import Registry
        from dtvox.voice.store import Store
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        paths = (str(self.dir / "store"), str(self.dir / "keys" / "k.key"))
        self.registry = Registry(Store.initialise(*paths))
        self.registry.create_faculty("FAC-0001", "Test Person")
        version = enroll.enroll(self.registry, "FAC-0001", tone_wav(self.dir / "ref.wav"),
                                ["en", "hi"], ["lecture_dubbing"],
                                {"evidence_ref": "C", "expires_at": "2099-01-01"})
        self.registry.approve("FAC-0001", version, actor="reviewer")
        self.workspace = self.dir / "studio"
        self.client = TestClient(create_app(str(self.workspace), "test-tone", paths))
        self.video = self.dir / "lecture.mp4"
        synthetic.make_vfr(self.video)

    def upload(self):
        with open(self.video, "rb") as handle:
            response = self.client.post("/api/lectures", files={"media": ("my lecture.mp4", handle)})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def wait(self, lecture_id, key):
        for _ in range(200):
            state = self.client.get("/api/lectures/" + lecture_id).json()
            if state.get(key, {}).get("status") in ("done", "failed"):
                return state
            time.sleep(0.05)
        self.fail("step did not finish")

    def give_transcript(self, lecture_id):
        rows = [dict(id="s0001", start_ms=200, end_ms=900, text="hello class", flags=[]),
                dict(id="s0002", start_ms=1600, end_ms=2400, text="look at this", flags=[])]
        (self.workspace / lecture_id / "segments.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n")
        return rows

    def test_page_and_status(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("DT-VOX Studio", page.text)
        status = self.client.get("/api/status").json()
        self.assertEqual([p["faculty_id"] for p in status["profiles"]], ["FAC-0001"])
        self.assertTrue(status["speech_model"]["ready"])

    def test_upload_reports_what_the_video_is_and_keeps_a_private_copy(self):
        state = self.upload()
        probe = state["probe"]
        self.assertEqual((probe["video"]["timing"], probe["video"]["frames"]),
                         ("variable", len(synthetic.kept_frames())))
        self.assertIn("variable_frame_timing", [w["code"] for w in probe["warnings"]])
        copy = self.workspace / state["id"] / state["source"]
        self.assertEqual(copy.read_bytes(), self.video.read_bytes())
        self.assertEqual(self.client.get("/api/lectures").json()["lectures"][0]["name"],
                         "my lecture.mp4")
        ranged = self.client.get("/api/lectures/%s/video" % state["id"],
                                 headers={"Range": "bytes=0-9"})
        self.assertEqual((ranged.status_code, len(ranged.content)), (206, 10))

    def test_non_video_and_unknown_ids_are_refused(self):
        bad = self.client.post("/api/lectures", files={"media": ("x.mp4", b"not a video")})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(list(self.workspace.iterdir()), [])
        for path in ("/api/lectures/L0000000000", "/api/lectures/..%2Fx", "/api/lectures/abc/video"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_dub_needs_a_transcript_then_builds_a_verified_file(self):
        lecture_id = self.upload()["id"]
        body = {"faculty_id": "FAC-0001", "language": "en"}
        self.assertEqual(self.client.post("/api/lectures/%s/dub" % lecture_id, json=body)
                         .status_code, 409)
        self.give_transcript(lecture_id)
        self.assertEqual(self.client.post("/api/lectures/%s/dub" % lecture_id, json=body)
                         .status_code, 200)
        state = self.wait(lecture_id, "dub_en")
        report = state["dub_en"]
        self.assertEqual(report["status"], "done", report)
        self.assertTrue(report["video"]["video_packets_identical"])
        self.assertTrue(report["source_unchanged"])
        self.assertEqual(report["summary"]["placed"], 2)
        dubbed = self.client.get("/api/lectures/%s/video?language=en" % lecture_id)
        self.assertEqual(dubbed.status_code, 200)
        self.assertEqual(self.client.get("/api/lectures/%s/video?language=hi" % lecture_id)
                         .status_code, 404)

    def test_other_languages_use_typed_text_and_skip_empty_segments(self):
        lecture_id = self.upload()["id"]
        self.give_transcript(lecture_id)
        body = {"faculty_id": "FAC-0001", "language": "hi"}
        self.assertEqual(self.client.post("/api/lectures/%s/dub" % lecture_id, json=body)
                         .status_code, 409)  # nothing typed yet
        saved = self.client.put("/api/lectures/%s/translations/hi" % lecture_id,
                                json={"texts": {"s0001": "नमस्ते दोस्तों", "s0002": "  "}})
        self.assertEqual(saved.json()["segments"], 1)
        self.client.post("/api/lectures/%s/dub" % lecture_id, json=body)
        report = self.wait(lecture_id, "dub_hi")["dub_hi"]
        self.assertEqual((report["summary"]["segments"], report["skipped_without_text"]), (1, 1))
        self.assertEqual(self.client.put("/api/lectures/%s/translations/en" % lecture_id,
                                         json={"texts": {}}).status_code, 422)

    def test_consent_still_applies(self):
        lecture_id = self.upload()["id"]
        self.give_transcript(lecture_id)
        self.registry.revoke("FAC-0001", actor="admin")
        self.client.post("/api/lectures/%s/dub" % lecture_id,
                         json={"faculty_id": "FAC-0001", "language": "en"})
        report = self.wait(lecture_id, "dub_en")["dub_en"]
        self.assertEqual((report["status"], report["code"]), ("failed", "profile_revoked"))
        self.assertEqual(self.client.get("/api/status").json()["profiles"], [])

    def test_delete_removes_the_studio_copy_only(self):
        lecture_id = self.upload()["id"]
        self.assertEqual(self.client.delete("/api/lectures/" + lecture_id).status_code, 200)
        self.assertFalse((self.workspace / lecture_id).exists())
        self.assertTrue(self.video.exists())


if __name__ == "__main__":
    unittest.main()
