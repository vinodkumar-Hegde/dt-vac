"""Transcript timing and segmentation. Unit tests use hand-made ASR results.
The RealModels test needs the local ASR environment and macOS `say`, which
produces synthetic speech with known words."""
import json
import logging
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests import synthetic


def w(word, start, end, score=0.9):
    return {"word": word, "start": start, "end": end, "score": score}


def asr(*segments):
    return {"model": "fake", "segments": [
        {"start": words[0]["start"] if words[0]["start"] is not None else 0.0,
         "end": words[-1]["end"] if words[-1]["end"] is not None else 99.0,
         "text": " ".join(x["word"] for x in words), "words": list(words)}
        for words in segments]}


class Words(unittest.TestCase):
    def test_times_move_onto_the_timeline(self):
        from dtvox.transcribe import flatten_words
        words = flatten_words(asr([w("Hello", 0.5, 0.9), w("there.", 1.0, 1.4)]), origin_ms=2000)
        self.assertEqual([(x["id"], x["start_ms"], x["end_ms"]) for x in words],
                         [("w00001", 2500, 2900), ("w00002", 3000, 3400)])

    def test_unaligned_words_are_interpolated_and_flagged(self):
        from dtvox.transcribe import flatten_words
        raw = asr([w("Give", 1.0, 1.2), {"word": "500"}, {"word": "mg"}, w("now.", 2.0, 2.3)])
        words = flatten_words(raw)
        self.assertEqual([x["flags"] for x in words],
                         [[], ["time_interpolated"], ["time_interpolated"], []])
        self.assertEqual((words[1]["start_ms"], words[1]["end_ms"]), (1200, 1600))
        self.assertEqual((words[2]["start_ms"], words[2]["end_ms"]), (1600, 2000))

    def test_low_scores_are_flagged_and_order_is_kept(self):
        from dtvox.transcribe import flatten_words
        words = flatten_words(asr([w("a", 1.0, 1.5), w("b", 1.4, 1.6, 0.1)]))
        self.assertEqual(words[1]["flags"], ["low_alignment_score"])
        self.assertGreaterEqual(words[1]["start_ms"], words[0]["start_ms"])


class Segments(unittest.TestCase):
    def build(self, *words, **settings):
        from dtvox.transcribe import build_segments, flatten_words
        return build_segments(flatten_words(asr(list(words))), settings)

    def test_pauses_and_sentence_ends_bound_segments(self):
        segments = self.build(w("The", 1.0, 1.1), w("heart", 1.15, 1.5), w("pumps.", 1.55, 2.0),
                              w("Look", 2.3, 2.6), w("here", 2.65, 2.9),   # 300 ms after a full stop
                              w("at", 3.2, 3.3), w("this", 3.35, 3.6),     # 300 ms mid sentence
                              w("valve.", 4.2, 4.7))                       # 600 ms pause
        self.assertEqual([s["text"] for s in segments],
                         ["The heart pumps.", "Look here at this", "valve."])
        self.assertEqual([(s["start_ms"], s["end_ms"]) for s in segments],
                         [(1000, 2000), (2300, 3600), (4200, 4700)])
        self.assertEqual(segments[0]["review"], "unreviewed")
        self.assertEqual(segments[1]["words"], ["w00004", "w00007"])

    def test_long_runs_are_cut_at_their_widest_gap(self):
        words = []
        for i in range(40):  # 20 s of continuous speech with one 300 ms breath at 10 s
            start = i * 0.5 + (0.3 if i >= 20 else 0.0)
            words.append(w("w%d" % i, start, start + 0.45))
        segments = self.build(*words)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]["end_ms"], 9950)
        self.assertEqual(segments[1]["start_ms"], 10300)
        for segment in segments:
            self.assertLessEqual(segment["end_ms"] - segment["start_ms"], 12000)

    def test_segments_are_valid_dub_input_and_carry_flags(self):
        from dtvox import dub
        segments = self.build(w("Give", 1.0, 1.2), {"word": "500"}, w("mg.", 2.0, 2.3),
                              w("Next.", 3.5, 3.9, 0.1))
        self.assertEqual(segments[0]["flags"], ["time_interpolated"])
        self.assertEqual(segments[1]["flags"], ["low_alignment_score"])
        dub.validate_segments(segments, media_end_ms=10000)


@unittest.skipUnless(synthetic.available(), "ffmpeg is required")
class Files(unittest.TestCase):
    def setUp(self):
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.video = self.dir / "lecture.mp4"
        synthetic.make_click_video(self.video, audio_offset=0.5)
        self.fake = asr([w("Hello", 0.6, 0.9), w("class.", 1.0, 1.4)])

    def test_outputs_are_written_together_and_source_is_untouched(self):
        from dtvox import transcribe
        before = self.video.read_bytes()
        summary = transcribe.transcribe(self.video, self.dir, asr=self.fake)
        self.assertEqual((summary["words"], summary["segments"], summary["origin_ms"]), (2, 1, 0))
        rows = [json.loads(l) for l in (self.dir / "segments.jsonl").read_text().splitlines()]
        self.assertEqual((rows[0]["start_ms"], rows[0]["end_ms"], rows[0]["text"]),
                         (600, 1400, "Hello class."))
        self.assertEqual(len((self.dir / "words.jsonl").read_text().splitlines()), 2)
        self.assertNotIn("Hello", (self.dir / "transcript.json").read_text())
        self.assertEqual(self.video.read_bytes(), before)

    def test_existing_outputs_and_bad_inputs_are_refused(self):
        from dtvox import transcribe
        transcribe.transcribe(self.video, self.dir, asr=self.fake)
        with self.assertRaises(transcribe.TranscribeError):
            transcribe.transcribe(self.video, self.dir, asr=self.fake)
        transcribe.transcribe(self.video, self.dir, asr=self.fake, overwrite=True)
        with self.assertRaises(transcribe.TranscribeError):
            transcribe.transcribe(self.video, self.dir / "missing", asr=self.fake)
        with self.assertRaises(transcribe.TranscribeError) as caught:
            transcribe.run_asr(self.video, python="/nonexistent/python")
        self.assertEqual(caught.exception.code, "asr_unavailable")
        silent = self.dir / "silent.mp4"
        synthetic._ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=1",
                          "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent))
        other = self.dir / "o"
        other.mkdir()
        with self.assertRaises(transcribe.TranscribeError):
            transcribe.transcribe(silent, other, asr=self.fake)
        self.assertEqual(list(other.iterdir()), [])


def _asr_ready():
    from dtvox.transcribe import asr_python
    return (os.path.isfile(asr_python()) and shutil.which("say") is not None
            and synthetic.available())


@unittest.skipUnless(_asr_ready(), "needs the local ASR environment and macOS say")
class RealModels(unittest.TestCase):
    """Synthetic speech from the operating system, so the words are known."""

    def test_known_words_come_back_at_the_right_place_on_the_timeline(self):
        import subprocess
        from dtvox import transcribe
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        with tempfile.TemporaryDirectory() as directory:
            d = Path(directory)
            subprocess.run(["say", "-o", str(d / "a.aiff"),
                            "The left ventricle pumps blood to the body."], check=True)
            subprocess.run(["say", "-o", str(d / "b.aiff"),
                            "Now look at the mitral valve."], check=True)
            # speech A at 2.0 s and speech B at 9.0 s of a 14 s lecture
            synthetic._ffmpeg(
                "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=14",
                "-i", str(d / "a.aiff"), "-i", str(d / "b.aiff"), "-filter_complex",
                "[1:a]adelay=2000:all=1[a];[2:a]adelay=9000:all=1[b];"
                "[a][b]amix=inputs=2:normalize=0,apad=whole_dur=14[m]",
                "-map", "0:v", "-map", "[m]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-t", "14", str(d / "lecture.mp4"))
            summary = transcribe.transcribe(d / "lecture.mp4", d, model="small")
            segments = [json.loads(l) for l in (d / "segments.jsonl").read_text().splitlines()]
            text = " ".join(s["text"] for s in segments).lower()
            for expected in ("ventricle", "blood", "mitral", "valve"):
                self.assertIn(expected, text)
            self.assertEqual(len(segments), 2, [s["text"] for s in segments])
            self.assertLessEqual(abs(segments[0]["start_ms"] - 2000), 300)
            self.assertLessEqual(abs(segments[1]["start_ms"] - 9000), 300)
            self.assertGreater(segments[1]["start_ms"] - segments[0]["end_ms"], 3000)
            print("\n    real ASR: segment starts %d and %d ms (speech placed at 2000 and 9000), "
                  "%.1fx real time" % (segments[0]["start_ms"], segments[1]["start_ms"],
                                       summary["speed"]))


if __name__ == "__main__":
    unittest.main()
