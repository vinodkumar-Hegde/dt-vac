import hashlib
import io
import json
import logging
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from dtvox import log
from dtvox.probe import (
    ProbeError,
    build_inventory,
    frame_timeline_from_inventory,
    main,
    probe,
)
from tests import synthetic


def video(index=0, **extra):
    stream = dict(index=index, codec_type="video", codec_name="h264", time_base="1/1000",
                  start_pts=0, start_time="0.000000", r_frame_rate="30/1",
                  avg_frame_rate="30/1", width=160, height=120,
                  disposition=dict(default=1, attached_pic=0),
                  tags=dict(title="Private lecture title"))
    stream.update(extra)
    return stream


def audio(index=1, start_pts=0, **extra):
    stream = dict(index=index, codec_type="audio", codec_name="aac", time_base="1/1000",
                  start_pts=start_pts, sample_rate="16000", channels=1,
                  disposition=dict(default=1))
    stream.update(extra)
    return stream


def codes(inventory):
    return [w["code"] for w in inventory["warnings"]]


class Inventory(unittest.TestCase):
    def test_audio_offset_is_reported_and_not_removed(self):
        inventory = build_inventory(dict(streams=[video(), audio(start_pts=436)], format={}))
        sound = inventory["streams"][1]
        self.assertEqual((sound["start_ms"], sound["offset_from_video_ms"]), (436, 436))
        self.assertIn("audio_video_offset", codes(inventory))

    def test_offset_is_relative_to_a_late_starting_video(self):
        inventory = build_inventory(dict(
            streams=[video(start_pts=1000), audio(start_pts=0)], format={}))
        self.assertEqual(inventory["streams"][0]["start_ms"], 1000)
        self.assertEqual(inventory["streams"][1]["offset_from_video_ms"], -1000)

    def test_cover_art_is_not_the_lecture_video(self):
        cover = video(0, disposition=dict(default=1, attached_pic=1))
        inventory = build_inventory(dict(streams=[cover, video(1), audio(2)], format={}))
        self.assertEqual(inventory["reference_video_index"], 1)
        self.assertNotIn("multiple_video_streams", codes(inventory))

    def test_audio_only_file(self):
        inventory = build_inventory(dict(streams=[audio(0)], format={}))
        self.assertIsNone(inventory["reference_video_index"])
        self.assertIn("no_video", codes(inventory))

    def test_tags_are_not_copied(self):
        inventory = build_inventory(dict(streams=[video()], format=dict(tags=dict(artist="x"))))
        self.assertNotIn("Private lecture title", json.dumps(inventory))
        self.assertIn("no_audio", codes(inventory))

    def test_frame_anomalies_become_warnings(self):
        raw = [dict(stream_index=0, pts=p, flags="___") for p in (0, 33, 33, 900)]
        raw.append(dict(stream_index=0, flags="___"))
        inventory = build_inventory(dict(streams=[video(nb_frames="9"), audio()], format={}), raw)
        for code in ("variable_frame_timing", "duplicate_pts", "missing_pts",
                     "frame_count_mismatch"):
            self.assertIn(code, codes(inventory))
        self.assertEqual(inventory["video_timing"]["frame_count"], 3)


class Logging(unittest.TestCase):
    def test_log_lines_are_json(self):
        stream = io.StringIO()
        log.configure("INFO", stream)
        self.addCleanup(log.configure, "CRITICAL", io.StringIO())
        log.get_logger("test").info("probe_finished", extra={"frames": 38})
        entry = json.loads(stream.getvalue())
        self.assertEqual((entry["event"], entry["frames"], entry["level"]),
                         ("probe_finished", 38, "INFO"))


@unittest.skipUnless(synthetic.available(), "ffmpeg and ffprobe are required")
class SyntheticMedia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.temp.name)
        cls.vfr_mp4 = cls.dir / "vfr.mp4"
        cls.vfr_mkv = cls.dir / "vfr.mkv"
        cls.pcm_mkv = cls.dir / "pcm.mkv"
        cls.cfr_mp4 = cls.dir / "cfr.mp4"
        synthetic.make_vfr(cls.vfr_mp4)
        synthetic.remux(cls.vfr_mp4, cls.vfr_mkv)
        synthetic.make_vfr(cls.pcm_mkv, audio_codec="pcm_s16le")
        synthetic.make_cfr(cls.cfr_mp4)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_every_variable_frame_time_is_recovered_exactly(self):
        inventory = probe(self.vfr_mp4, include_frames=True)
        timeline = frame_timeline_from_inventory(inventory)
        expected = [Fraction(n * 1000, synthetic.FPS) for n in synthetic.kept_frames()]
        measured = [timeline.frame_time(i) * 1000 for i in range(len(timeline))]
        self.assertEqual(measured, expected)
        self.assertEqual(inventory["video_timing"]["timing"], "variable")
        self.assertIn("variable_frame_timing", codes(inventory))
        self.assertTrue(inventory["streams"][0]["has_b_frames"])

    def test_long_hold_maps_to_the_held_frame(self):
        timeline = frame_timeline_from_inventory(probe(self.vfr_mp4, include_frames=True))
        kept = synthetic.kept_frames()
        # Source frame 20 is shown from 667 ms until frame 25 at 833 ms.
        self.assertEqual(kept[timeline.frame_at_ms(800)], 20)
        self.assertEqual(kept[timeline.frame_at_ms(834)], 25)

    def test_remux_keeps_frame_times_within_one_millisecond(self):
        mp4 = frame_timeline_from_inventory(probe(self.vfr_mp4, include_frames=True))
        mkv = frame_timeline_from_inventory(probe(self.vfr_mkv, include_frames=True))
        self.assertEqual(len(mp4), len(mkv))
        for index in range(len(mp4)):
            self.assertLessEqual(abs(mp4.frame_time(index) - mkv.frame_time(index)) * 1000, 1)
        self.assertEqual(probe(self.vfr_mkv)["video_timing"]["timing"], "variable")

    def test_audio_start_offset_survives(self):
        exact = probe(self.pcm_mkv)["streams"][1]
        self.assertEqual((exact["start_ms"], exact["offset_from_video_ms"]), (500, 500))
        # AAC adds encoder priming, so its container start is slightly earlier.
        inventory = probe(self.vfr_mp4)
        lossy = inventory["streams"][1]
        self.assertTrue(400 <= lossy["start_ms"] <= 500, lossy["start_ms"])
        self.assertEqual(lossy["start_ms"], lossy["offset_from_video_ms"])
        self.assertIn("audio_video_offset", codes(inventory))

    def test_constant_clip_has_no_timing_warnings(self):
        inventory = probe(self.cfr_mp4)
        self.assertEqual(inventory["video_timing"]["timing"], "constant")
        self.assertEqual(inventory["video_timing"]["frame_count"], synthetic.TOTAL_FRAMES)
        self.assertEqual(codes(inventory), [])

    def test_probing_does_not_modify_the_source(self):
        before = hashlib.sha256(self.vfr_mp4.read_bytes()).hexdigest()
        probe(self.vfr_mp4, include_frames=True)
        self.assertEqual(hashlib.sha256(self.vfr_mp4.read_bytes()).hexdigest(), before)

    def test_command_line_writes_inventory(self):
        out = self.dir / "probe.json"
        self.assertEqual(main([str(self.vfr_mp4), "--out", str(out), "--frames",
                               "--log-level", "critical"]), 0)
        saved = json.loads(out.read_text())
        self.assertEqual(saved["schema"], "dtvox.probe/1")
        self.assertEqual(len(saved["frames"]["pts"]), len(synthetic.kept_frames()))
        self.assertEqual(saved["file"]["name"], "vfr.mp4")

    def test_bad_inputs_fail_cleanly(self):
        with self.assertRaises(ProbeError):
            probe(self.dir / "missing.mp4")
        garbage = self.dir / "garbage.mp4"
        garbage.write_bytes(b"not media")
        with self.assertRaises(ProbeError):
            probe(garbage)
        self.assertEqual(main([str(garbage), "--log-level", "critical"]), 2)


if __name__ == "__main__":
    unittest.main()
