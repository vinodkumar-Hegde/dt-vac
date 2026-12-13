import hashlib
import json
import logging
import tempfile
import unittest
import wave
from pathlib import Path

from dtvox.audio import (
    AudioError,
    build_command,
    choose_origin_ms,
    extract_audio,
    main,
    pick_audio_stream,
)
from tests import synthetic

TOLERANCE_MS = 1


class Choices(unittest.TestCase):
    def test_default_audio_stream_is_preferred(self):
        streams = [dict(index=0, codec_type="video"),
                   dict(index=1, codec_type="audio", disposition=dict(default=0)),
                   dict(index=2, codec_type="audio", disposition=dict(default=1))]
        self.assertEqual(pick_audio_stream(streams)["index"], 2)
        self.assertEqual(pick_audio_stream(streams, 1)["index"], 1)
        with self.assertRaises(AudioError):
            pick_audio_stream(streams, 0)
        with self.assertRaises(AudioError):
            pick_audio_stream(streams[:1])

    def test_origin_stays_zero_for_ordinary_files(self):
        for start in (None, -100, 0, 479, 30000):
            self.assertEqual(choose_origin_ms(start), 0)
        self.assertEqual(choose_origin_ms(11379, max_leading_silence_ms=5000), 11000)

    def test_command_never_stretches_audio(self):
        command = build_command("in.mp4", "out.wav", 1, 0)
        self.assertIn("-copyts", command)
        self.assertIn("aresample=16000:async=1:first_pts=0", command)


@unittest.skipUnless(synthetic.available(), "ffmpeg and ffprobe are required")
class SyntheticAudio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.temp.name)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def extract(self, source, **options):
        target = self.dir / (source.stem + ".wav")
        result = extract_audio(source, target, overwrite=True, **options)
        return result, [result["origin_ms"] + t for t in synthetic.click_onsets_ms(target)]

    def assert_clicks(self, measured, expected):
        self.assertEqual(len(measured), len(expected), measured)
        for got, want in zip(measured, expected):
            self.assertLessEqual(abs(got - want), TOLERANCE_MS, (measured, expected))

    def test_lecture_style_mp4_with_aac(self):
        source = self.dir / "plain.mp4"
        synthetic.make_click_video(source)
        result, clicks = self.extract(source)
        self.assert_clicks(clicks, synthetic.CLICKS_MS)
        self.assertEqual(result["origin_ms"], 0)
        with wave.open(str(self.dir / "plain.wav")) as handle:
            self.assertEqual((handle.getframerate(), handle.getnchannels(),
                              handle.getsampwidth()), (16000, 1, 2))

    def test_late_aac_audio_with_priming_lands_on_the_timeline(self):
        source = self.dir / "late_aac.mp4"
        synthetic.make_click_video(source, audio_offset=0.5)
        result, clicks = self.extract(source)
        # The container reports the priming start, earlier than the real audio.
        self.assertLess(result["source"]["start_ms"], 500)
        self.assert_clicks(clicks, [ms + 500 for ms in synthetic.CLICKS_MS])

    def test_late_pcm_audio(self):
        source = self.dir / "late_pcm.mkv"
        synthetic.make_click_video(source, audio_offset=0.5, audio_codec="pcm_s16le")
        _, clicks = self.extract(source)
        self.assert_clicks(clicks, [ms + 500 for ms in synthetic.CLICKS_MS])

    def test_late_video_does_not_move_the_audio(self):
        source = self.dir / "late_video.mp4"
        synthetic.make_click_video(source, video_offset=1.0)
        _, clicks = self.extract(source)
        self.assert_clicks(clicks, synthetic.CLICKS_MS)

    def test_gap_in_audio_becomes_silence_not_drift(self):
        source = self.dir / "gap.mkv"
        synthetic.make_click_audio(source, "aselect='not(between(t,0.5,1.0))'")
        _, clicks = self.extract(source)
        self.assert_clicks(clicks, synthetic.CLICKS_MS)

    def test_audio_before_zero_is_trimmed(self):
        source = self.dir / "negative.mkv"
        synthetic.make_click_audio(
            source, extra=("-output_ts_offset", "-0.1", "-avoid_negative_ts", "disabled"))
        result, clicks = self.extract(source)
        self.assertEqual(result["source"]["start_ms"], -100)
        self.assert_clicks(clicks, [ms - 100 for ms in synthetic.CLICKS_MS])

    def test_stereo_44100_source(self):
        source = self.dir / "stereo.m4a"
        synthetic.make_click_audio(source, stereo=True, sample_rate=44100, audio_codec="aac")
        _, clicks = self.extract(source)
        self.assert_clicks(clicks, synthetic.CLICKS_MS)

    def test_large_start_offset_moves_the_origin(self):
        source = self.dir / "offset.ts"
        synthetic.make_click_video(source, extra=("-output_ts_offset", "10", "-f", "mpegts"))
        result, clicks = self.extract(source, max_leading_silence_ms=5000)
        self.assertEqual(result["origin_ms"], 11000)
        # The MPEG-TS muxer adds its own 1.4 s delay to the requested 10 s.
        self.assert_clicks(clicks, [ms + 11400 for ms in synthetic.CLICKS_MS])
        zero_result, zero_clicks = self.extract(source)
        self.assertEqual(zero_result["origin_ms"], 0)
        self.assert_clicks(zero_clicks, [ms + 11400 for ms in synthetic.CLICKS_MS])

    def test_source_is_untouched_and_outputs_are_guarded(self):
        source = self.dir / "guard.mp4"
        synthetic.make_click_video(source)
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        target = self.dir / "guard_out.wav"
        extract_audio(source, target)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
        with self.assertRaises(AudioError):
            extract_audio(source, target)
        with self.assertRaises(AudioError):
            extract_audio(source, source, overwrite=True)
        with self.assertRaises(AudioError):
            extract_audio(self.dir / "missing.mp4", self.dir / "x.wav")

    def test_command_line_writes_sidecar(self):
        source = self.dir / "cli.mp4"
        synthetic.make_click_video(source, audio_offset=0.5)
        target = self.dir / "cli_out.wav"
        self.assertEqual(main([str(source), "--out", str(target), "--log-level", "critical"]), 0)
        sidecar = json.loads(Path(str(target) + ".json").read_text())
        self.assertEqual((sidecar["schema"], sidecar["origin_ms"]), ("dtvox.audio/1", 0))
        self.assertEqual(main([str(source), "--out", str(target), "--log-level", "critical"]), 2)


if __name__ == "__main__":
    unittest.main()
