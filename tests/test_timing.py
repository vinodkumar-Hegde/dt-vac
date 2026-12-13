import unittest
from timing import assess

class Timing(unittest.TestCase):
    def test_delayed_explanation(self):
        self.assertEqual(assess([dict(id="ink", start_ms=100, source_ms=2000, dub_ms=2500)])["rate"], 1)

    def test_equal_duration_can_hide_swapped_concepts(self):
        events = [dict(id="A", source_ms=1000, dub_ms=3000),
                  dict(id="B", source_ms=3000, dub_ms=1000)]
        self.assertEqual(assess(events)["failed"], ["A", "B"])

    def test_missing_speech_counts_as_failure(self):
        self.assertEqual(assess([dict(id="A", source_ms=0)])["rate"], 0)

    def test_silent_writing(self):
        with self.assertRaises(ValueError):
            assess([dict(id="A", source_ms=None, dub_ms=200)])
