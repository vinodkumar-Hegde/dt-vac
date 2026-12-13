import unittest
from fractions import Fraction

from dtvox.timeline import (
    build_frame_timeline,
    parse_fraction,
    round_half_up,
    stream_local_to_timeline_ms,
    ticks_to_ms,
)


def packets(pts_list, duration=0, flags="___"):
    return [dict(stream_index=0, pts=p, duration=duration, flags=flags) for p in pts_list]


class Parsing(unittest.TestCase):
    def test_fractions(self):
        self.assertEqual(parse_fraction("30000/1001"), Fraction(30000, 1001))
        self.assertEqual(parse_fraction("0.436000"), Fraction(436, 1000))
        for undefined in (None, "N/A", "0/0", ""):
            self.assertIsNone(parse_fraction(undefined))

    def test_rounding_is_symmetric_in_direction(self):
        self.assertEqual(round_half_up(Fraction(1, 2)), 1)
        self.assertEqual(round_half_up(Fraction(-1, 2)), 0)
        self.assertEqual(round_half_up(Fraction(-3, 2)), -1)
        self.assertEqual(ticks_to_ms(3003, Fraction(1, 90000)), 33)


class Frames(unittest.TestCase):
    def test_decode_order_is_sorted_into_presentation_order(self):
        timeline = build_frame_timeline(packets([0, 1536, 512, 1024, 2560, 2048], 512),
                                        0, Fraction(1, 15360))
        self.assertEqual(timeline.pts, (0, 512, 1024, 1536, 2048, 2560))
        self.assertEqual(timeline.stats()["timing"], "constant")

    def test_variable_timing_is_detected_and_kept(self):
        timeline = build_frame_timeline(packets([0, 33, 67, 1100, 1133]), 0, Fraction(1, 1000))
        stats = timeline.stats()
        self.assertEqual(stats["timing"], "variable")
        self.assertEqual(stats["max_delta_ms"], 1033.0)
        self.assertEqual(stats["longest_hold_frame"], 2)
        # The held frame stays on screen for the whole pause.
        for ms in (67, 500, 1099):
            self.assertEqual(timeline.frame_at_ms(ms), 2)
        self.assertEqual(timeline.frame_at_ms(1100), 3)

    def test_millisecond_time_base_jitter_is_not_variable(self):
        pts = [round_half_up(Fraction(n * 1001, 30)) for n in range(300)]
        timeline = build_frame_timeline(packets(pts), 0, Fraction(1, 1000))
        self.assertEqual(set(timeline.deltas()), {33, 34})
        self.assertEqual(timeline.stats()["timing"], "constant")

    def test_frame_start_round_trips_through_lookup(self):
        timeline = build_frame_timeline(packets([3003 * n for n in range(2000)], 3003),
                                        0, Fraction(1, 90000))
        for index in range(len(timeline)):
            self.assertEqual(timeline.frame_at_ms(timeline.frame_start_ms(index)), index)

    def test_lookup_outside_the_video_returns_none(self):
        timeline = build_frame_timeline(packets([500, 533], 33), 0, Fraction(1, 1000))
        self.assertIsNone(timeline.frame_at_ms(499))  # start offset is preserved
        self.assertEqual(timeline.frame_at_ms(565), 1)
        self.assertIsNone(timeline.frame_at_ms(566))
        self.assertEqual(timeline.end_time, Fraction(566, 1000))

    def test_last_frame_duration_falls_back_to_median_spacing(self):
        timeline = build_frame_timeline(packets([0, 40, 80]), 0, Fraction(1, 1000))
        self.assertEqual(timeline.last_duration, 40)

    def test_unpresented_packets_are_counted_not_kept(self):
        raw = (packets([0, 40, 80]) + packets([40]) + packets([-40], flags="_D_")
               + [dict(stream_index=0, flags="___")] + [dict(stream_index=1, pts=7)])
        timeline = build_frame_timeline(raw, 0, Fraction(1, 1000))
        self.assertEqual(timeline.pts, (0, 40, 80))
        self.assertEqual((timeline.dropped_duplicate_pts, timeline.dropped_discard,
                          timeline.dropped_missing_pts), (1, 1, 1))

    def test_empty_stream(self):
        timeline = build_frame_timeline([], 0, Fraction(1, 1000))
        self.assertEqual(timeline.stats()["timing"], "unknown")
        self.assertIsNone(timeline.frame_at_ms(0))


class Offsets(unittest.TestCase):
    def test_extracted_audio_time_maps_back_to_the_timeline(self):
        self.assertEqual(stream_local_to_timeline_ms(1200, Fraction(436, 1000)), 1636)
        self.assertEqual(stream_local_to_timeline_ms(100, Fraction(-21, 1000)), 79)


if __name__ == "__main__":
    unittest.main()
