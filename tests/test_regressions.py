"""Regression tests for defects found in independent review."""
import hashlib
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path

from dtvox import audio, probe, safeio
from tests import synthetic
from timing import assess


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class DuplicateEventIds(unittest.TestCase):
    def test_duplicate_silent_events_are_rejected(self):
        with self.assertRaises(ValueError):
            assess([dict(id="A", source_ms=None), dict(id="A", source_ms=None),
                    dict(id="B", source_ms=0, dub_ms=0)])

    def test_silent_then_spoken_duplicate_is_rejected(self):
        with self.assertRaises(ValueError):
            assess([dict(id="A", source_ms=None), dict(id="A", source_ms=10, dub_ms=10)])

    def test_spoken_then_silent_duplicate_is_rejected(self):
        with self.assertRaises(ValueError):
            assess([dict(id="A", source_ms=10, dub_ms=10), dict(id="A", source_ms=None)])

    def test_distinct_silent_events_are_still_allowed(self):
        result = assess([dict(id="A", source_ms=None), dict(id="B", source_ms=None),
                         dict(id="C", source_ms=100, dub_ms=150)])
        self.assertEqual(result["rate"], 1)


class OutputGuards(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.source = self.dir / "source.bin"
        self.source.write_bytes(b"recording")

    def test_equivalent_paths_and_links_are_the_source(self):
        (self.dir / "sub").mkdir()
        symlink, hardlink = self.dir / "link.out", self.dir / "hard.out"
        os.symlink(self.source, symlink)
        os.link(self.source, hardlink)
        chained = self.dir / "chain.out"
        os.symlink(symlink, chained)
        for output in (self.source, self.dir / "sub" / ".." / "source.bin",
                       symlink, hardlink, chained):
            with self.assertRaises(safeio.OutputPathError, msg=str(output)):
                safeio.check_outputs(self.source, [output], overwrite=True)

    def test_existing_and_duplicate_outputs_are_refused(self):
        existing = self.dir / "old.json"
        existing.write_text("keep")
        with self.assertRaises(safeio.OutputPathError):
            safeio.check_outputs(self.source, [self.dir / "new.wav", existing])
        with self.assertRaises(safeio.OutputPathError):
            safeio.check_outputs(self.source, [self.dir / "a", self.dir / "a"])
        with self.assertRaises(safeio.OutputPathError):
            safeio.check_outputs(self.source, [self.dir / "missing_dir" / "a"])
        safeio.check_outputs(self.source, [self.dir / "new.wav", existing], overwrite=True)

    def test_failed_staging_leaves_nothing_behind(self):
        keep = self.dir / "keep.json"
        keep.write_text("old")
        with self.assertRaises(RuntimeError):
            with safeio.staged([self.dir / "a.wav", keep]) as (first, second):
                Path(first).write_text("partial")
                raise RuntimeError("boom")
        self.assertEqual(keep.read_text(), "old")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["keep.json", "source.bin"])

    def test_symlinked_output_is_replaced_not_followed(self):
        other = self.dir / "other.txt"
        other.write_text("unrelated")
        link = self.dir / "out.json"
        os.symlink(other, link)
        with safeio.staged([link]) as (temporary,):
            Path(temporary).write_text("new")
        self.assertEqual(other.read_text(), "unrelated")
        self.assertFalse(link.is_symlink())
        self.assertEqual(link.read_text(), "new")


@unittest.skipUnless(synthetic.available(), "ffmpeg and ffprobe are required")
class MediaOverwrite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.temp.name)
        cls.source = cls.dir / "lecture.mp4"
        synthetic.make_click_video(cls.source)
        cls.digest = digest(cls.source)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def leftovers(self):
        return [p.name for p in self.dir.iterdir() if p.name.startswith(".dtvox-tmp-")]

    def test_probe_out_cannot_replace_the_source(self):
        link = self.dir / "probe_link.json"
        os.symlink(self.source, link)
        hard = self.dir / "probe_hard.json"
        os.link(self.source, hard)
        for out in (self.source, self.dir / "." / "lecture.mp4", link, hard):
            self.assertEqual(probe.main([str(self.source), "--out", str(out),
                                         "--log-level", "critical"]), 2, str(out))
            self.assertEqual(digest(self.source), self.digest, str(out))
        self.assertTrue(link.is_symlink())

    def test_probe_out_still_writes_and_replaces_its_own_output(self):
        out = self.dir / "probe.json"
        for _ in range(2):
            self.assertEqual(probe.main([str(self.source), "--out", str(out),
                                         "--log-level", "critical"]), 0)
        self.assertEqual(json.loads(out.read_text())["schema"], "dtvox.probe/1")
        self.assertEqual(self.leftovers(), [])

    def test_existing_sidecar_is_protected(self):
        wav = self.dir / "sidecar.wav"
        sidecar = Path(str(wav) + ".json")
        sidecar.write_text("reviewed metadata")
        code = audio.main([str(self.source), "--out", str(wav), "--log-level", "critical"])
        self.assertEqual(code, 2)
        self.assertEqual(sidecar.read_text(), "reviewed metadata")
        self.assertFalse(wav.exists())  # refused before any processing
        self.assertEqual(audio.main([str(self.source), "--out", str(wav), "--overwrite",
                                     "--log-level", "critical"]), 0)
        self.assertEqual(json.loads(sidecar.read_text())["schema"], "dtvox.audio/1")

    def test_sidecar_path_cannot_be_the_source(self):
        wav = self.dir / "trap.wav"
        os.symlink(self.source, str(wav) + ".json")
        self.assertEqual(audio.main([str(self.source), "--out", str(wav), "--overwrite",
                                     "--log-level", "critical"]), 2)
        self.assertEqual(digest(self.source), self.digest)
        self.assertFalse(wav.exists())

    def test_wav_symlink_to_source_is_refused(self):
        link = self.dir / "audio_link.wav"
        os.symlink(self.source, link)
        with self.assertRaises(audio.AudioError):
            audio.extract_audio(self.source, link, overwrite=True)
        self.assertEqual(digest(self.source), self.digest)

    def test_failed_extraction_leaves_no_partial_outputs(self):
        silent = self.dir / "silent.mp4"
        synthetic._ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=1",
                          "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent))
        wav = self.dir / "none.wav"
        with self.assertRaises(audio.AudioError):
            audio.extract_audio(silent, wav, sidecar=str(wav) + ".json")
        self.assertFalse(wav.exists())
        self.assertFalse(Path(str(wav) + ".json").exists())
        self.assertEqual(self.leftovers(), [])

    def test_failed_overwrite_keeps_previous_outputs(self):
        wav = self.dir / "previous.wav"
        audio.extract_audio(self.source, wav, sidecar=str(wav) + ".json")
        before = digest(wav), Path(str(wav) + ".json").read_text()
        with self.assertRaises(audio.AudioError):
            audio.extract_audio(self.source, wav, stream_index=99, overwrite=True,
                                sidecar=str(wav) + ".json")
        self.assertEqual((digest(wav), Path(str(wav) + ".json").read_text()), before)
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
