"""Speaker verification tests.

Unit tests use fakes. The RealEncoder tests run only where the ZONOS3-Mini
speaker encoder is installed, and use voices bundled with that model.
"""
import os
import tempfile
import unittest
from pathlib import Path

from tests import synthetic
from tests.test_voice import HAVE_CRYPTO, READY, VoiceCase, tone_wav

HOME = Path(os.environ.get("ZONOS3_HOME") or Path.home() / ".dtvox" / "models" / "ZONOS3-Mini")
VOICES = HOME / "assets" / "default_voices"
INSTALLED = ((HOME / ".venv" / "bin" / "python").is_file()
             and (HOME / "servers" / "ggml" / "gguf" / "spk-encoder.gguf").is_file()
             and (VOICES / "AmericanFemale.mp3").is_file() and synthetic.available())


class Scoring(unittest.TestCase):
    def test_cosine(self):
        from dtvox.voice.speaker import cosine
        self.assertAlmostEqual(cosine([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(cosine([1, 0], [0, 1]), 0.0)
        self.assertAlmostEqual(cosine([1, 0], [-1, 0]), -1.0)
        self.assertEqual(cosine([0, 0], [1, 0]), 0.0)

    def test_long_recordings_are_cut_into_spread_windows_and_silence_is_skipped(self):
        from dtvox.voice import quality
        from dtvox.voice.speaker import speech_windows
        with tempfile.TemporaryDirectory() as directory:
            short = tone_wav(Path(directory) / "short.wav", seconds=8, rate=16000)
            self.assertEqual(len(speech_windows(short, directory)), 1)
            long = tone_wav(Path(directory) / "long.wav", seconds=62, rate=16000)
            windows = speech_windows(long, directory)
            self.assertEqual(len(windows), 5)
            for path in windows:
                rate, samples = quality.read_wav(path)
                self.assertLessEqual(len(samples) / rate, 10.5)
            silent = tone_wav(Path(directory) / "silent.wav", seconds=20, rate=16000, amplitude=0)
            self.assertEqual(speech_windows(silent, directory), [])

    def test_missing_encoder_and_threshold_override(self):
        from dtvox.voice.errors import VoiceError
        from dtvox.voice.speaker import Zonos3SpeakerVerifier
        verifier = Zonos3SpeakerVerifier(home="/nonexistent", threshold=0.7)
        self.assertEqual(verifier.threshold, 0.7)
        with self.assertRaises(VoiceError) as caught:
            verifier.embed(["x.wav"])
        self.assertEqual(caught.exception.code, "verifier_unavailable")

    def test_median_and_consistency_over_windows(self):
        from dtvox.voice.speaker import Zonos3SpeakerVerifier

        class Fake(Zonos3SpeakerVerifier):
            vectors = None

            def embed(self, paths):
                return [[1.0, 0.0]] + self.vectors[:len(paths) - 1]

        with tempfile.TemporaryDirectory() as directory:
            long = tone_wav(Path(directory) / "long.wav", seconds=32, rate=16000)
            one_voice = Fake()
            one_voice.vectors = [[1.0, 0.1], [1.0, 0.2], [1.0, 0.0]]
            detail = one_voice.compare(long, long)
            self.assertTrue(detail["consistent"])
            self.assertGreater(detail["score"], 0.9)
            two_voices = Fake()
            two_voices.vectors = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.1]]
            detail = two_voices.compare(long, long)
            self.assertFalse(detail["consistent"])


@unittest.skipUnless(READY, "needs the cryptography package and ffmpeg")
class VerifierInWorkflow(VoiceCase):
    def verifier(self):
        from dtvox.voice.lecture import ZeroCrossingTestVerifier
        return ZeroCrossingTestVerifier()

    def add(self, frequency, **options):
        from dtvox.voice import enroll
        source = tone_wav(self.dir / ("clip_%d.wav" % frequency), frequency)
        return enroll.add_reference(self.registry, "FAC-0001", source, "hi", actor="admin",
                                    verifier=self.verifier(), **options)

    def test_matching_clip_is_recorded_as_a_match(self):
        self.enroll(frequency=220, approve=False)
        self.add(220)
        match = self.registry.get("FAC-0001")["versions"][0]["references"]["hi"]["speaker_match"]
        self.assertTrue(match["match"])
        self.assertFalse(match["overridden"])

    def test_other_speaker_clip_is_refused_and_no_version_is_created(self):
        self.enroll(frequency=220)
        error = self.refused("speaker_mismatch", self.add, 400, new_version=True)
        self.assertTrue(error.review)
        record = self.registry.get("FAC-0001")
        self.assertEqual(len(record["versions"]), 1)
        self.assertIn("reference_refused", [e["action"] for e in self.registry.store.audit_entries()])

    def test_override_is_possible_and_recorded(self):
        self.enroll(frequency=220, approve=False)
        self.add(400, allow_speaker_mismatch=True)
        match = self.registry.get("FAC-0001")["versions"][0]["references"]["hi"]["speaker_match"]
        self.assertEqual((match["match"], match["overridden"]), (False, True))

    def test_inconsistent_lecture_goes_to_review(self):
        from dtvox.voice import lecture

        class TwoVoices(lecture.SpeakerVerifier):
            name, threshold = "fake", 0.5

            def compare(self, reference_path, candidate_path):
                return {"score": 0.8, "windows": [0.1, 0.8, 0.9], "consistent": False}

        self.enroll(frequency=220)
        media = tone_wav(self.dir / "lecture.wav", 220, seconds=4)
        result = lecture.route_upload(self.registry, {"faculty_id": "FAC-0001",
                                                      "languages": ["hi"]}, media, TwoVoices())
        self.assertEqual((result["decision"], result["reason"]), ("review", "multiple_speakers"))

    def test_unavailable_verifier_goes_to_review_not_through(self):
        from dtvox.voice import lecture
        from dtvox.voice.speaker import Zonos3SpeakerVerifier
        self.enroll(frequency=220)
        media = tone_wav(self.dir / "lecture.wav", 220, seconds=6)
        result = lecture.route_upload(self.registry, {"faculty_id": "FAC-0001",
                                                      "languages": ["hi"]}, media,
                                      Zonos3SpeakerVerifier(home="/nonexistent"))
        self.assertEqual((result["decision"], result["reason"]), ("review", "verifier_unavailable"))


@unittest.skipUnless(INSTALLED and HAVE_CRYPTO, "needs the installed speaker encoder")
class RealEncoder(VoiceCase):
    """Voices bundled with the model. Not faculty, not a similarity benchmark."""

    def clip(self, name, *sources):
        target = self.dir / name
        inputs, filters = [], ""
        for index, source in enumerate(sources):
            inputs += ["-i", str(VOICES / source)]
            filters += "[%d:a]" % index
        synthetic._ffmpeg(*inputs, "-filter_complex", filters + "concat=n=%d:v=0:a=1" % len(sources),
                          "-ac", "1", "-ar", "16000", str(target))
        return target

    def setUp(self):
        super().setUp()
        from dtvox.voice import enroll
        from dtvox.voice.speaker import Zonos3SpeakerVerifier
        self.real = Zonos3SpeakerVerifier()
        self.registry.create_faculty("BENCH-1", "Bundled voice")
        enroll.enroll(self.registry, "BENCH-1", VOICES / "AmericanFemale.mp3", ["hi"],
                      ["lecture_dubbing"], {"evidence_ref": "BUNDLED", "expires_at": "2099-01-01"})
        self.registry.approve("BENCH-1", actor="bench")
        self.metadata = {"lecture_id": "L", "faculty_id": "BENCH-1", "languages": ["hi"]}

    def route(self, media):
        from dtvox.voice import lecture
        return lecture.route_upload(self.registry, self.metadata, media, self.real)

    def test_same_voice_binds_other_voice_and_mixed_voices_go_to_review(self):
        same = self.route(self.clip("same.wav", "AmericanFemale.mp3"))
        self.assertEqual(same["decision"], "bound", same)
        self.assertGreater(same["speaker"]["score"], self.real.threshold)
        self.assertFalse(same["speaker"]["test_double"])
        other = self.route(self.clip("other.wav", "AmericanMale.mp3"))
        self.assertEqual((other["decision"], other["reason"]), ("review", "speaker_mismatch"))
        mixed = self.route(self.clip("mixed.wav", "AmericanFemale.mp3", "AmericanMale.mp3",
                                     "AmericanFemale.mp3"))
        self.assertEqual(mixed["decision"], "review")
        self.assertIn(mixed["reason"], ("multiple_speakers", "speaker_mismatch"))
        print("\n    real verifier scores: same %.3f, other %.3f, mixed windows %s" % (
            same["speaker"]["score"], other["speaker"]["score"], mixed["speaker"]["windows"]))


if __name__ == "__main__":
    unittest.main()
