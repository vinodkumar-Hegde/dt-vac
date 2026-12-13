"""Timeline placement and video integrity. Synthetic tones and test doubles."""
import array
import json
import logging
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from tests import synthetic
from tests.test_voice import READY, ROOT, tone_wav

RATE = 44100


def tone_clip(path, speech_ms, lead_ms=200, tail_ms=300, rate=24000):
    """Silence, a tone of speech_ms, silence. Like model output with padding."""
    import math
    from dtvox.voice import quality
    samples = array.array("h")
    for n in range((lead_ms + speech_ms + tail_ms) * rate // 1000):
        t_ms = n * 1000 / rate
        voiced = lead_ms <= t_ms < lead_ms + speech_ms
        samples.append(int(9000 * math.sin(2 * math.pi * 300 * n / rate)) if voiced else 0)
    quality.write_wav(path, rate, samples)


def read_track(path):
    with wave.open(str(path), "rb") as handle:
        return handle.getframerate(), array.array("h", handle.readframes(handle.getnframes()))


def loud_ranges(rate, samples, threshold=500):
    """[(start_ms, end_ms)] of stretches with signal, merged across 30 ms."""
    ranges, start, last = [], None, None
    for index, value in enumerate(samples):
        if abs(value) > threshold:
            if start is None:
                start = index
            elif index - last > rate * 30 // 1000:
                ranges.append((start, last))
                start = index
            last = index
    if start is not None:
        ranges.append((start, last))
    return [(a * 1000 // rate, b * 1000 // rate) for a, b in ranges]


@unittest.skipUnless(synthetic.available(), "ffmpeg is required")
class Placement(unittest.TestCase):
    def setUp(self):
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def build(self, segments, durations, media_end_ms=10000, **settings):
        from dtvox import dub
        calls = iter(durations)

        def synthesize(segment, wav_path):
            tone_clip(wav_path, next(calls))
            return {"job_id": "job-" + segment["id"]}

        target = self.dir / "dub.wav"
        report = dub.build_track(segments, synthesize, target, media_end_ms, settings)
        return report, read_track(target)

    def test_speech_starts_where_the_original_started_and_gaps_are_silent(self):
        segments = [dict(id="a", start_ms=1000, end_ms=2500, text="x"),
                    dict(id="b", start_ms=4000, end_ms=5000, text="y"),
                    dict(id="c", start_ms=7000, end_ms=9000, text="z")]
        report, (rate, samples) = self.build(segments, [1200, 900, 1500])
        self.assertEqual((rate, len(samples)), (RATE, 10 * RATE))  # exactly the lecture length
        ranges = loud_ranges(rate, samples)
        self.assertEqual(len(ranges), 3)
        for (start, _), segment in zip(ranges, segments):
            self.assertLessEqual(abs(start - segment["start_ms"]), 30)
        # Silent writing between 2.5 s and 4 s stays digitally silent.
        self.assertEqual(max(abs(x) for x in samples[2600 * rate // 1000:3900 * rate // 1000]), 0)
        self.assertEqual(max(abs(x) for x in samples[:900 * rate // 1000]), 0)
        summary = report["summary"]
        self.assertTrue(summary["complete"])
        self.assertLessEqual(summary["max_onset_error_ms"], 30)
        self.assertEqual(summary["within_500_ms"], 1)
        self.assertEqual([e["status"] for e in report["segments"]], ["fits"] * 3)

    def test_long_speech_uses_the_following_pause_before_changing_pace(self):
        segments = [dict(id="a", start_ms=1000, end_ms=2000, text="x"),
                    dict(id="b", start_ms=4000, end_ms=5000, text="y")]
        report, _ = self.build(segments, [2500, 800], max_overflow_ms=3000)
        first = report["segments"][0]
        self.assertEqual((first["status"], first["tempo"]), ("runs_into_pause", 1.0))
        self.assertGreater(first["overflow_ms"], 1300)
        self.assertLessEqual(first["placed_end_ms"], 4000 - 150)

    def test_overrun_past_the_original_end_is_capped(self):
        segments = [dict(id="a", start_ms=1000, end_ms=2000, text="x")]  # nothing follows
        report, (rate, samples) = self.build(segments, [1900])
        self.assertEqual(report["segments"][0]["status"], "runs_into_pause")
        report, _ = self.build(segments, [2150])   # 2000 ms allowed: slot + 1000
        entry = report["segments"][0]
        self.assertEqual(entry["status"], "pace_adjusted")
        self.assertLessEqual(entry["placed_end_ms"], 3000)
        report, _ = self.build(segments, [2600])   # would need 1.3x
        self.assertEqual(report["segments"][0]["status"], "review_too_long")
        report, _ = self.build(segments, [2600], max_overflow_ms=2000)
        self.assertEqual(report["segments"][0]["status"], "runs_into_pause")

    def test_slightly_long_speech_is_sped_up_and_never_overlaps(self):
        segments = [dict(id="a", start_ms=1000, end_ms=2000, text="x"),
                    dict(id="b", start_ms=3000, end_ms=4000, text="y")]
        report, (rate, samples) = self.build(segments, [2000, 800])  # 1850 ms available
        first = report["segments"][0]
        self.assertEqual(first["status"], "pace_adjusted")
        self.assertTrue(1.0 < first["tempo"] <= 1.12)
        ranges = loud_ranges(rate, samples)
        self.assertLessEqual(ranges[0][1], 3000 - 140)
        self.assertLessEqual(abs(ranges[1][0] - 3000), 30)

    def test_speech_that_cannot_fit_is_left_out_and_flagged_not_cut(self):
        segments = [dict(id="a", start_ms=1000, end_ms=2000, text="x"),
                    dict(id="b", start_ms=3000, end_ms=4000, text="y")]
        report, (rate, samples) = self.build(segments, [4000, 800])
        self.assertEqual(report["segments"][0]["status"], "review_too_long")
        self.assertFalse(report["segments"][0]["placed"])
        self.assertEqual(report["summary"]["not_placed"], ["a"])
        self.assertFalse(report["summary"]["complete"])
        self.assertEqual(report["summary"]["within_500_ms"], 0.5)
        self.assertEqual(len(loud_ranges(rate, samples)), 1)  # only b is audible

    def test_last_segment_cannot_run_past_the_end_of_the_lecture(self):
        segments = [dict(id="a", start_ms=9000, end_ms=9800, text="x")]
        report, (rate, samples) = self.build(segments, [3000])
        self.assertFalse(report["segments"][0]["placed"])
        self.assertEqual(len(samples), 10 * RATE)

    def test_bad_segment_lists_are_rejected(self):
        from dtvox import dub
        good = dict(id="a", start_ms=0, end_ms=1000, text="x")
        cases = [[], [dict(good), dict(good)],
                 [good, dict(id="b", start_ms=500, end_ms=1500, text="y")],
                 [dict(good, end_ms=0)], [dict(good, text=" ")], [dict(good, start_ms=1.5)],
                 [dict(id="a", start_ms=0, end_ms=10)], [dict(good, start_ms=20000, end_ms=21000)]]
        for segments in cases:
            with self.assertRaises(dub.DubError):
                dub.validate_segments(segments, media_end_ms=10000)

    def test_failed_build_leaves_no_partial_track(self):
        from dtvox import dub

        def refuse(segment, wav_path):
            raise RuntimeError("profile revoked")

        target = self.dir / "dub.wav"
        with self.assertRaises(RuntimeError):
            dub.build_track([dict(id="a", start_ms=0, end_ms=1000, text="x")], refuse,
                            target, 5000)
        self.assertEqual(list(self.dir.iterdir()), [])


@unittest.skipUnless(synthetic.available(), "ffmpeg is required")
class VideoIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.temp.name)
        cls.track = cls.dir / "track.wav"
        synthetic._ffmpeg("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=44100:duration=3",
                          "-c:a", "pcm_s16le", str(cls.track))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def check(self, name, make):
        from dtvox import dub
        source = self.dir / (name + ".mp4")
        make(source)
        before = dub.file_digest(source)
        output = self.dir / (name + "_dubbed.mp4")
        result = dub.mux(source, self.track, output)
        self.assertTrue(result["video_packets_identical"] and result["frame_times_identical"])
        self.assertEqual(dub.file_digest(source), before)
        self.assertLessEqual(abs(result["audio_start_ms"]), 50)
        return source, output, result

    def test_variable_frame_timing_and_b_frames_survive(self):
        _, _, result = self.check("vfr", synthetic.make_vfr)
        self.assertEqual(result["frames"], len(synthetic.kept_frames()))

    def test_late_starting_video_keeps_its_offset(self):
        from dtvox.probe import probe
        _, output, _ = self.check("late", lambda p: synthetic.make_click_video(p, video_offset=1.0))
        self.assertEqual(probe(output)["streams"][0]["start_ms"], 1000)

    def test_video_without_audio_can_be_dubbed(self):
        self.check("silent", lambda p: synthetic._ffmpeg(
            "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(p)))

    def test_changed_video_is_detected(self):
        from dtvox import dub
        source = self.dir / "orig.mp4"
        synthetic.make_click_video(source)
        reencoded = self.dir / "reencoded.mp4"
        synthetic._ffmpeg("-i", str(source), "-c:v", "libx264", "-crf", "40", "-c:a", "copy",
                          str(reencoded))
        with self.assertRaises(dub.DubError) as caught:
            dub.verify_video_unchanged(source, reencoded)
        self.assertEqual(caught.exception.code, "video_changed")
        retimed = self.dir / "retimed.mp4"
        synthetic._ffmpeg("-itsoffset", "0.5", "-i", str(source), "-c", "copy", str(retimed))
        with self.assertRaises(dub.DubError):
            dub.verify_video_unchanged(source, retimed)

    def test_output_cannot_replace_the_lecture_or_the_track(self):
        from dtvox import dub
        source = self.dir / "guard.mp4"
        synthetic.make_click_video(source)
        before = dub.file_digest(source)
        for target in (source, self.track):
            with self.assertRaises(dub.DubError):
                dub.mux(source, self.track, target, overwrite=True)
        self.assertEqual(dub.file_digest(source), before)


@unittest.skipUnless(READY, "needs the cryptography package and ffmpeg")
class DubCommand(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.base = [sys.executable, "-m", "dtvox.voice", "--store", str(self.dir / "store"),
                     "--key-file", str(self.dir / "keys" / "k.key")]

    def cli(self, *args, expect=0):
        done = subprocess.run(self.base + [str(a) for a in args], cwd=ROOT,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, expect, done.stderr)
        return json.loads(done.stdout if expect == 0 else done.stderr.strip().splitlines()[-1])

    def test_dubbed_lecture_from_segments_then_refused_after_revocation(self):
        from dtvox import dub
        video = self.dir / "lecture.mp4"
        synthetic.make_vfr(video)  # variable timing, B-frames, about 2.9 s
        segments = self.dir / "segments.jsonl"
        segments.write_text("\n".join(json.dumps(s, ensure_ascii=False) for s in [
            dict(id="s1", start_ms=200, end_ms=900, text="नमस्ते दोस्तों"),      # 13 chars, 0.8 s
            dict(id="s2", start_ms=1600, end_ms=2400, text="आज हृदय पढ़ेंगे")]) + "\n")
        self.cli("init")
        self.cli("faculty-add", "--id", "FAC-0001", "--name", "Test Person")
        self.cli("enroll", "--id", "FAC-0001", "--source", tone_wav(self.dir / "ref.wav"),
                 "--languages", "hi", "--consent-ref", "C", "--consent-expires", "2099-01-01")
        self.cli("approve", "--id", "FAC-0001", "--actor", "reviewer")
        before = dub.file_digest(video)
        args = ["dub", "--id", "FAC-0001", "--language", "hi", "--video", video,
                "--segments", segments, "--adapter", "test-tone",
                "--out-audio", self.dir / "hi.wav", "--out-video", self.dir / "hi.mp4",
                "--report", self.dir / "hi.json"]
        result = self.cli(*args)
        self.assertTrue(result["summary"]["complete"])
        self.assertTrue(result["video"]["video_packets_identical"])
        self.assertTrue(result["video"]["frame_times_identical"])
        self.assertTrue(result["source_unchanged"])
        self.assertEqual(dub.file_digest(video), before)
        self.assertTrue(result["adapter"]["test_double"])
        report = json.loads((self.dir / "hi.json").read_text())
        self.assertNotIn("नमस्ते", json.dumps(report, ensure_ascii=False))  # no text in reports
        self.assertLessEqual(report["summary"]["max_onset_error_ms"], 40)
        rate, samples = read_track(self.dir / "hi.wav")
        self.assertLessEqual(abs(len(samples) * 1000 // rate - dub.media_end_ms(video)), 34)
        self.cli(*args, expect=3)  # outputs exist
        self.cli("revoke", "--id", "FAC-0001", "--actor", "admin")
        refused = self.cli(*args, "--overwrite", expect=3)
        self.assertEqual(refused["error"], "profile_revoked")


if __name__ == "__main__":
    unittest.main()
