"""Adapter tests against a fake local HTTP server. No model is involved."""
import base64
import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path

from tests.test_voice import tone_wav


class FakeModel(http.server.BaseHTTPRequestHandler):
    requests = []
    durations = []
    capped = []
    laci_languages = []
    fail = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = {"status": "ok", "laci_languages": FakeModel.laci_languages}
        self._send(200, json.dumps(body).encode(), "application/json")

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.requests.append(payload)
        if FakeModel.fail:
            return self._send(400, b'{"detail": "bad language"}', "application/json")
        with tempfile.TemporaryDirectory() as directory:
            seconds = FakeModel.durations.pop(0) if FakeModel.durations else 1
            wav = tone_wav(Path(directory) / "o.wav", 300, seconds=seconds, rate=44100)
            headers = {"X-Seed": str(payload["seed"]), "X-Decoder": "keep2_plain"}
            if payload.get("laci"):
                capped = FakeModel.capped.pop(0) if FakeModel.capped else False
                headers["X-Laci"] = json.dumps({"capped": capped, "attempts": 8 if capped else 0})
            self._send(200, wav.read_bytes(), "audio/wav", headers)

    def _send(self, status, body, content_type, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


class Zonos3AdapterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeModel.requests.clear()
        FakeModel.durations.clear()
        FakeModel.capped.clear()
        FakeModel.laci_languages = []
        FakeModel.fail = False
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.reference = tone_wav(self.dir / "ref.wav", seconds=3)

    def adapter(self, **options):
        from dtvox.voice.zonos3 import Zonos3Adapter
        return Zonos3Adapter(self.url, **options)

    def test_request_carries_reference_language_and_stable_seed(self):
        adapter = self.adapter()
        out = self.dir / "out.wav"
        extra = adapter.synthesize("नमस्ते दोस्तों", "hi", self.reference, None, out)
        again = adapter.synthesize("नमस्ते दोस्तों", "hi", self.reference, None, self.dir / "o2.wav")
        sent = FakeModel.requests[0]
        self.assertEqual((sent["language"], sent["stream"], sent["format"], sent["speaker_mode"]),
                         ("hi", False, "wav", "reference"))
        self.assertEqual(base64.b64decode(sent["speaker_audio_base64"]),
                         self.reference.read_bytes())
        self.assertEqual(extra["seed"], again["seed"])
        self.assertEqual(extra["decoder"], "keep2_plain")
        self.assertTrue(out.read_bytes().startswith(b"RIFF"))
        self.assertTrue(adapter.health())

    def test_truncated_audio_is_retried_with_the_next_seed(self):
        text = "x" * 60  # needs 2.4 to 15 s to be plausible
        FakeModel.durations.extend([1, 1, 5])
        extra = self.adapter().synthesize(text, "ml", self.reference, None, self.dir / "o.wav")
        self.assertEqual([a["plausible"] for a in extra["attempts"]], [False, False, True])
        seeds = [r["seed"] for r in FakeModel.requests]
        self.assertEqual(seeds, [seeds[0], seeds[0] + 1, seeds[0] + 2])
        self.assertEqual(extra["seed"], seeds[2])

    def test_guarded_language_retries_until_the_alignment_is_clean(self):
        FakeModel.laci_languages = ["ml"]
        FakeModel.durations.extend([5, 5, 5])
        FakeModel.capped.extend([True, True, False])
        extra = self.adapter().synthesize("x" * 60, "ml", self.reference, None, self.dir / "o.wav")
        self.assertTrue(all(r["laci"] for r in FakeModel.requests))
        self.assertEqual([a["aligned"] for a in extra["attempts"]], [False, False, True])
        self.assertEqual(extra["review_flags"], [])

    def test_guarded_language_that_never_aligns_is_flagged(self):
        FakeModel.laci_languages = ["ml"]
        FakeModel.durations.extend([5] * 6)
        FakeModel.capped.extend([True] * 6)
        extra = self.adapter().synthesize("x" * 60, "ml", self.reference, None, self.dir / "o.wav")
        self.assertEqual(len(extra["attempts"]), 6)
        self.assertEqual(extra["review_flags"], ["alignment_failed"])

    def test_unguarded_server_is_flagged_as_unchecked(self):
        FakeModel.durations.append(5)
        extra = self.adapter().synthesize("x" * 60, "ml", self.reference, None, self.dir / "o.wav")
        self.assertFalse(FakeModel.requests[0]["laci"])
        self.assertEqual(extra["review_flags"], ["alignment_unchecked"])

    def test_retries_stop_and_keep_the_last_attempt(self):
        FakeModel.durations.extend([1, 1, 1, 1])
        extra = self.adapter().synthesize("x" * 60, "ml", self.reference, None, self.dir / "o.wav")
        self.assertEqual(len(extra["attempts"]), 3)
        self.assertFalse(extra["attempts"][-1]["plausible"])

    def test_mode_is_part_of_the_revision(self):
        self.assertNotEqual(self.adapter().revision,
                            self.adapter(speaker_mode="embedding").revision)
        from dtvox.voice.errors import VoiceError
        with self.assertRaises(VoiceError):
            self.adapter(speaker_mode="other")

    def test_only_loopback_servers_are_allowed(self):
        from dtvox.voice.errors import VoiceError
        from dtvox.voice.zonos3 import Zonos3Adapter
        for url in ("http://example.com:1919", "https://127.0.0.1:1919",
                    "http://192.168.1.20:1919", "http://127.0.0.1.example.com"):
            with self.assertRaises(VoiceError, msg=url):
                Zonos3Adapter(url)
        Zonos3Adapter("http://localhost:1919")

    def test_server_errors_and_outages_are_typed(self):
        from dtvox.voice.errors import VoiceError
        from dtvox.voice.zonos3 import Zonos3Adapter
        FakeModel.fail = True
        with self.assertRaises(VoiceError) as caught:
            self.adapter().synthesize("x", "hi", self.reference, None, self.dir / "o.wav")
        self.assertEqual(caught.exception.code, "model_error")
        with self.assertRaises(VoiceError) as caught:
            Zonos3Adapter("http://127.0.0.1:9", timeout=2).synthesize(
                "x", "hi", self.reference, None, self.dir / "o.wav")
        self.assertEqual(caught.exception.code, "model_unavailable")

    def test_unsupported_language_is_refused_before_any_request(self):
        from dtvox.voice.errors import VoiceError
        with self.assertRaises(VoiceError):
            self.adapter().check("fr", {})
        self.assertEqual(FakeModel.requests, [])


if __name__ == "__main__":
    unittest.main()
