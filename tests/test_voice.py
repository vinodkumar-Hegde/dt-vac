"""Voice profile tests. All audio here is synthetic tones. The speech adapter
and the speaker verifier are TEST DOUBLES: these tests prove storage,
authorization, reuse after restart and revocation. They prove nothing about
voice similarity or speech quality."""
import array
import datetime
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import synthetic

HAVE_CRYPTO = importlib.util.find_spec("cryptography") is not None
READY = HAVE_CRYPTO and synthetic.available()
ROOT = Path(__file__).resolve().parent.parent
CONSENT = {"evidence_ref": "CONSENT-TEST-1", "expires_at": "2099-01-01"}


def tone_wav(path, frequency=220.0, seconds=6.0, rate=24000, gaps=True, amplitude=9000):
    """Speech-shaped test signal: tone bursts with short pauses over faint noise."""
    from dtvox.voice import quality
    samples = array.array("h")
    state = 12345
    for n in range(int(seconds * rate)):
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        noise = (state % 41) - 20
        t = n / rate
        voiced = (0.5 < t < seconds - 0.5) and not (gaps and (t % 1.5) > 1.3)
        value = amplitude * math.sin(2 * math.pi * frequency * t) if voiced else 0
        samples.append(int(max(-32768, min(32767, value + noise))))
    quality.write_wav(path, rate, samples)
    return path


class Clock:
    def __init__(self):
        self.value = datetime.datetime(2026, 12, 13, tzinfo=datetime.timezone.utc)

    def __call__(self):
        return self.value


@unittest.skipUnless(READY, "needs the cryptography package and ffmpeg")
class VoiceCase(unittest.TestCase):
    def setUp(self):
        from dtvox.voice.registry import Registry
        from dtvox.voice.store import Store
        import logging
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.store_dir, self.key_file = self.dir / "store", self.dir / "keys" / "k.key"
        self.clock = Clock()
        self.registry = Registry(Store.initialise(self.store_dir, self.key_file), self.clock)

    def enroll(self, faculty_id="FAC-0001", frequency=220.0, approve=True,
               languages=("hi", "mr", "ml"), scope=("preview", "lecture_dubbing"), **options):
        from dtvox.voice import enroll
        if faculty_id not in self.registry.store.faculty_ids():
            self.registry.create_faculty(faculty_id, "Test Person " + faculty_id, "Anatomy")
        source = tone_wav(self.dir / ("ref_%s_%d.wav" % (faculty_id, frequency)), frequency)
        version = enroll.enroll(self.registry, faculty_id, source, languages, scope,
                                dict(CONSENT), actor="admin", **options)
        if approve:
            self.registry.approve(faculty_id, version, actor="reviewer")
        return version

    def refused(self, code, function, *args, **kwargs):
        from dtvox.voice.errors import VoiceError
        with self.assertRaises(VoiceError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception


class Authorization(VoiceCase):
    def test_unknown_id_is_refused_for_review(self):
        error = self.refused("unknown_faculty", self.registry.authorize, "FAC-9999", "hi", "lecture")
        self.assertTrue(error.review)

    def test_pending_profile_allows_preview_but_not_lecture_use(self):
        self.enroll(approve=False)
        self.assertEqual(self.registry.authorize("FAC-0001", "hi", "preview")["version"], 1)
        self.refused("no_approved_profile", self.registry.authorize, "FAC-0001", "hi", "lecture")

    def test_preview_needs_preview_consent(self):
        self.enroll(approve=False, scope=("lecture_dubbing",))
        self.refused("scope_not_permitted", self.registry.authorize, "FAC-0001", "hi", "preview")

    def test_wrong_language_is_refused(self):
        self.enroll(languages=("hi",))
        self.refused("language_not_approved", self.registry.authorize, "FAC-0001", "ml", "lecture")

    def test_expired_consent_is_refused(self):
        self.enroll()
        self.clock.value = datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
        self.refused("consent_expired", self.registry.authorize, "FAC-0001", "hi", "lecture")

    def test_enrollment_needs_consent_evidence_and_future_expiry(self):
        from dtvox.voice import enroll
        self.registry.create_faculty("FAC-0002", "Test Person")
        source = tone_wav(self.dir / "r.wav")
        self.refused("invalid_input", enroll.enroll, self.registry, "FAC-0002", source,
                     ["hi"], ["preview"], {"evidence_ref": "", "expires_at": "2099-01-01"})
        self.refused("consent_expired", enroll.enroll, self.registry, "FAC-0002", source,
                     ["hi"], ["preview"], {"evidence_ref": "C", "expires_at": "2020-01-01"})

    def test_suspend_blocks_and_reinstate_restores(self):
        self.enroll()
        self.registry.suspend("FAC-0001", actor="admin", reason="query")
        self.refused("profile_suspended", self.registry.authorize, "FAC-0001", "hi", "lecture")
        self.registry.reinstate("FAC-0001", actor="admin")
        self.assertEqual(self.registry.authorize("FAC-0001", "hi", "lecture")["version"], 1)

    def test_new_approved_version_supersedes_the_old_one(self):
        self.enroll(frequency=220)
        self.enroll(frequency=330)
        self.assertEqual(self.registry.authorize("FAC-0001", "hi", "lecture")["version"], 2)
        self.refused("version_superseded", self.registry.authorize, "FAC-0001", "hi", "lecture", 1)

    def test_lifecycle_actions_need_an_actor_and_a_valid_state(self):
        self.enroll(approve=False)
        self.refused("invalid_input", self.registry.approve, "FAC-0001")
        self.refused("invalid_transition", self.registry.suspend, "FAC-0001", actor="a")

    def test_one_faculty_cannot_use_another_voice(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter
        self.enroll("FAC-0001", 220)
        self.enroll("FAC-0002", 330, languages=("hi",))
        first = jobs.run(self.registry, jobs.submit(self.registry, "FAC-0001", "hi", "text"),
                         ToneTestAdapter())
        second = jobs.run(self.registry, jobs.submit(self.registry, "FAC-0002", "hi", "text"),
                          ToneTestAdapter())
        self.assertNotEqual(first["extra"]["base_hz"], second["extra"]["base_hz"])
        self.assertNotEqual(first["output"], second["output"])
        # A job cannot be pointed at a version that belongs to someone else's consent.
        self.refused("language_not_approved", jobs.submit, self.registry, "FAC-0002", "ml", "t")


class Storage(VoiceCase):
    def test_nothing_private_is_readable_on_disk(self):
        self.enroll()
        blob = b"".join(p.read_bytes() for p in self.store_dir.rglob("*")
                        if p.is_file() and p.name not in ("audit.jsonl", "store.json", ".lock"))
        self.assertNotIn(b"Test Person", blob)
        self.assertNotIn(b"RIFF", blob)
        self.assertNotIn(b"Anatomy", blob)
        audit = (self.store_dir / "audit.jsonl").read_text()
        self.assertNotIn("Test Person", audit)
        self.assertEqual(oct(os.stat(self.key_file).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(self.store_dir).st_mode & 0o777), "0o700")

    def test_wrong_key_and_moved_files_are_rejected(self):
        from dtvox.voice import crypto
        from dtvox.voice.store import Store
        self.enroll("FAC-0001", 220)
        self.enroll("FAC-0002", 330)
        other = crypto.create_key_file(self.dir / "keys" / "other.key")
        self.refused("store_error", Store.open, self.store_dir, other)
        a = self.store_dir / "faculty" / "FAC-0001" / "v1" / "reference.wav"
        b = self.store_dir / "faculty" / "FAC-0002" / "v1" / "reference.wav"
        a.write_bytes(b.read_bytes())  # swap in another person's reference
        self.refused("store_error", self.registry.store.read, "faculty/FAC-0001/v1/reference.wav")

    def test_store_and_key_must_stay_apart_and_out_of_git(self):
        from dtvox.voice.store import Store
        self.refused("store_error", Store.initialise, self.dir / "s2", self.dir / "s2" / "k.key")
        self.refused("store_error", Store.initialise, ROOT / "private" / "s", self.dir / "k2" / "k")
        self.refused("store_error", Store.initialise, self.store_dir, self.dir / "k3" / "k")

    def test_loose_key_permissions_are_refused(self):
        from dtvox.voice import crypto
        os.chmod(self.key_file, 0o644)
        self.refused("store_error", crypto.load_key, self.key_file)

    def test_bad_ids_cannot_escape_the_store(self):
        for bad in ("../x", "a/b", "", "ab", "x" * 70, ".."):
            self.refused("invalid_input", self.registry.create_faculty, bad, "n")


class Enrollment(VoiceCase):
    def test_reference_is_trimmed_measured_and_pending(self):
        version = self.enroll(approve=False)
        item = self.registry.get("FAC-0001")["versions"][version - 1]
        metrics = item["reference"]["metrics"]
        self.assertEqual(item["status"], "pending")
        self.assertLess(metrics["duration_ms"], 5400)  # half-second silences trimmed
        self.assertGreater(metrics["snr_db"], 30)
        self.assertEqual(metrics["clipped_ratio"], 0)
        self.assertEqual(metrics["speaker_count"], "not_checked")
        self.assertEqual(item["reference"]["transcript_status"], "missing")

    def test_video_source_is_accepted(self):
        from dtvox.voice import enroll
        self.registry.create_faculty("FAC-0003", "Test Person")
        wav = tone_wav(self.dir / "v.wav")
        video = self.dir / "v.mp4"
        synthetic._ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=6",
                          "-i", str(wav), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                          "-c:a", "aac", "-shortest", str(video))
        before = video.read_bytes()
        version = enroll.enroll(self.registry, "FAC-0003", video, ["hi"], ["preview"],
                                dict(CONSENT))
        self.assertEqual(version, 1)
        self.assertEqual(video.read_bytes(), before)

    def test_clipped_short_and_silent_references_are_rejected(self):
        from dtvox.voice import enroll
        self.registry.create_faculty("FAC-0004", "Test Person")
        cases = {"clipped": tone_wav(self.dir / "c.wav", amplitude=60000),
                 "short": tone_wav(self.dir / "s.wav", seconds=2.5),
                 "silent": tone_wav(self.dir / "z.wav", amplitude=0)}
        for name, source in cases.items():
            with self.subTest(name):
                self.refused("reference_quality", enroll.enroll, self.registry, "FAC-0004",
                             source, ["hi"], ["preview"], dict(CONSENT))
        self.assertEqual(self.registry.get("FAC-0004")["versions"], [])

    def test_long_recording_selects_a_window_and_refuses_a_whole_clip_transcript(self):
        from dtvox.voice import enroll
        self.registry.create_faculty("FAC-0005", "Test Person")
        source = tone_wav(self.dir / "long.wav", seconds=25)
        self.refused("invalid_input", enroll.enroll, self.registry, "FAC-0005", source,
                     ["hi"], ["preview"], dict(CONSENT), transcript="whole recording text")
        version = enroll.enroll(self.registry, "FAC-0005", source, ["hi"], ["preview"],
                                dict(CONSENT))
        reference = self.registry.get("FAC-0005")["versions"][version - 1]["reference"]
        self.assertLessEqual(reference["metrics"]["duration_ms"], 10300)
        self.assertEqual(reference["source_duration_ms"], 25000)

    def test_denoise_comparison_is_recorded(self):
        version = self.enroll(approve=False, denoise=True)
        comparison = self.registry.get("FAC-0001")["versions"][version - 1]["reference"][
            "denoise_comparison"]
        self.assertIn(comparison["used"], ("untreated", "denoised"))
        self.assertIn("snr_db", comparison["denoised"])

    def test_model_needing_a_transcript_is_refused_until_one_is_set(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter

        class NeedsTranscript(ToneTestAdapter):
            requires_transcript = True

        self.enroll(approve=False)
        job = jobs.submit(self.registry, "FAC-0001", "hi", "text", purpose="preview")
        self.refused("transcript_required", jobs.run, self.registry, job, NeedsTranscript())
        self.registry.set_transcript("FAC-0001", 1, "reference words", actor="admin")
        self.assertEqual(jobs.run(self.registry, job, NeedsTranscript())["status"], "done")
        self.assertNotIn("reference words", json.dumps(self.registry.summary("FAC-0001")))


class LanguageReferences(VoiceCase):
    """Clips of the same person in more than one language."""

    def add(self, language, frequency, **options):
        from dtvox.voice import enroll
        source = tone_wav(self.dir / ("extra_%s.wav" % language), frequency)
        return enroll.add_reference(self.registry, "FAC-0001", source, language,
                                    actor="admin", **options)

    def pitch(self, language, text="some text"):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter
        job_id = jobs.submit(self.registry, "FAC-0001", language, text)
        result = jobs.run(self.registry, job_id, ToneTestAdapter())
        return result["extra"]["base_hz"], result["reference_used"]

    def test_selection_order(self):
        from dtvox.voice.registry import select_reference
        en, hi, ml = (dict(language=l, sha256=l) for l in ("en", "hi", "ml"))
        only_english = {"reference": en}
        with_hindi = {"reference": en, "references": {"hi": hi}}
        with_both = {"reference": en, "references": {"hi": hi, "ml": ml}}
        self.assertEqual(select_reference(only_english, "ml"), (en, "enrollment_clip"))
        self.assertEqual(select_reference(with_hindi, "hi"), (hi, "same_language"))
        self.assertEqual(select_reference(with_hindi, "ml"), (hi, "indian_language_fallback"))
        self.assertEqual(select_reference(with_hindi, "en"), (en, "same_language"))
        self.assertEqual(select_reference(with_both, "ml"), (ml, "same_language"))
        self.assertEqual(select_reference(with_both, "mr"), (hi, "indian_language_fallback"))
        tamil_only = {"reference": en, "references": {"ta": dict(language="ta", sha256="ta")}}
        self.assertEqual(select_reference(tamil_only, "ml")[1], "indian_language_fallback")

    def test_each_language_uses_its_best_clip(self):
        self.enroll(frequency=220, approve=False, languages=("hi", "mr", "ml", "en"))
        self.add("hi", 330)
        self.registry.approve("FAC-0001", actor="reviewer")
        english, used_en = self.pitch("en")
        hindi, used_hi = self.pitch("hi")
        malayalam, used_ml = self.pitch("ml")
        self.assertNotEqual(english, hindi)
        self.assertEqual(hindi, malayalam)
        self.assertEqual((used_en["language"], used_en["selected"]), ("en", "same_language"))
        self.assertEqual((used_hi["language"], used_hi["selected"]), ("hi", "same_language"))
        self.assertEqual((used_ml["language"], used_ml["selected"]),
                         ("hi", "indian_language_fallback"))

    def test_approved_version_is_not_changed_in_place(self):
        self.enroll(frequency=220, languages=("hi", "mr", "ml", "en"))
        self.refused("invalid_transition", self.add, "hi", 330)
        self.refused("invalid_transition", self.add, "hi", 330, version=1)
        before, _ = self.pitch("ml")
        version = self.add("hi", 330, new_version=True)
        self.assertEqual(version, 2)
        record = self.registry.get("FAC-0001")
        self.assertEqual([v["status"] for v in record["versions"]], ["approved", "pending"])
        self.assertEqual(record["versions"][1]["derived_from"], 1)
        self.assertEqual(self.pitch("ml", "other text")[0], before)  # still version 1
        self.registry.approve("FAC-0001", 2, actor="reviewer")
        after, used = self.pitch("ml", "third text")
        self.assertNotEqual(after, before)
        self.assertEqual(used["language"], "hi")
        self.assertEqual(self.pitch("en")[1]["language"], "en")  # English clip carried forward
        self.assertEqual(self.registry.get("FAC-0001")["versions"][0]["status"], "superseded")

    def test_duplicate_and_unknown_languages_are_refused(self):
        self.enroll(frequency=220, approve=False)
        self.add("hi", 330)
        self.refused("invalid_input", self.add, "hi", 440)
        self.refused("invalid_input", self.add, "en", 440)  # the enrollment clip's language
        self.refused("invalid_input", self.add, "xx", 440)
        self.refused("reference_quality", self.add, "mr", 440, settings={"min_speech_ms": 60000})

    def test_extra_clips_are_encrypted_marked_and_purged_on_revocation(self):
        self.enroll(frequency=220, approve=False)
        self.add("hi", 330, transcript=None)
        self.registry.set_transcript("FAC-0001", 1, "hindi words", actor="a", language="hi")
        clip = self.registry.get("FAC-0001")["versions"][0]["references"]["hi"]
        self.assertEqual((clip["speaker_match"], clip["transcript"]), ("not_checked", "hindi words"))
        self.assertNotIn("hindi words", json.dumps(self.registry.summary("FAC-0001")))
        stored = self.store_dir / "faculty" / "FAC-0001" / "v1" / "reference_hi.wav"
        self.assertFalse(stored.read_bytes().startswith(b"RIFF"))
        self.registry.revoke("FAC-0001", actor="admin")
        self.assertFalse(stored.exists())
        self.assertEqual(self.registry.get("FAC-0001")["versions"][0]["references"], {})


class Jobs(VoiceCase):
    def run_job(self, language="hi", text="namaste", **options):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter
        job_id = jobs.submit(self.registry, "FAC-0001", language, text, **options)
        return job_id, jobs.run(self.registry, job_id, ToneTestAdapter())

    def test_identical_request_reuses_cached_audio(self):
        self.enroll()
        _, first = self.run_job()
        _, second = self.run_job()
        _, other = self.run_job(text="different")
        self.assertEqual((first["cache_hit"], second["cache_hit"], other["cache_hit"]),
                         (False, True, False))
        self.assertEqual(first["output"], second["output"])
        self.assertTrue(first["adapter"]["test_double"])
        self.assertNotIn("text", first)
        self.assertEqual(first["review_flags"], [])

    def test_audio_too_short_for_its_text_is_flagged(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter

        class Truncating(ToneTestAdapter):
            name = "test-truncating"

            def synthesize(self, text, language, reference_path, reference_text, output_path):
                return super().synthesize(text[:3], language, reference_path, None, output_path)

        self.enroll()
        job_id = jobs.submit(self.registry, "FAC-0001", "ml", "a sentence that needs time")
        result = jobs.run(self.registry, job_id, Truncating())
        self.assertEqual(result["review_flags"], ["implausible_duration"])

    def test_adapter_flags_survive_a_cache_hit(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter

        class Unsure(ToneTestAdapter):
            name = "test-unsure"

            def synthesize(self, *args):
                return dict(super().synthesize(*args), review_flags=["alignment_failed"])

        self.enroll()
        for expected_hit in (False, True):
            job_id = jobs.submit(self.registry, "FAC-0001", "ml", "same text")
            result = jobs.run(self.registry, job_id, Unsure())
            self.assertEqual((result["cache_hit"], result["review_flags"]),
                             (expected_hit, ["alignment_failed"]))

    def test_revocation_blocks_queued_finished_and_cached_work(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter
        self.enroll()
        done_id, _ = self.run_job()
        queued_id = jobs.submit(self.registry, "FAC-0001", "mr", "queued text")
        self.registry.revoke("FAC-0001", actor="admin", reason="consent withdrawn")
        self.refused("profile_revoked", jobs.run, self.registry, queued_id, ToneTestAdapter())
        self.refused("profile_revoked", jobs.deliver, self.registry, done_id, self.dir / "o.wav")
        self.refused("profile_revoked", jobs.submit, self.registry, "FAC-0001", "hi", "namaste")
        self.assertFalse((self.dir / "o.wav").exists())
        self.assertEqual(jobs.status(self.registry, queued_id)["status"], "blocked")
        self.assertFalse(jobs.status(self.registry, done_id)["authorized_now"])
        leftovers = [p.name for p in (self.store_dir / "faculty" / "FAC-0001").rglob("*.wav")]
        self.assertEqual(leftovers, [])
        self.refused("profile_revoked", self.enroll)  # no silent re-enrollment

    def test_suspension_blocks_delivery_of_finished_audio(self):
        from dtvox.voice import jobs
        self.enroll()
        job_id, _ = self.run_job()
        self.registry.suspend("FAC-0001", actor="admin")
        self.refused("profile_suspended", jobs.deliver, self.registry, job_id, self.dir / "o.wav")

    def test_expiry_between_queue_and_run_blocks_the_job(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter
        self.enroll()
        job_id = jobs.submit(self.registry, "FAC-0001", "hi", "text")
        self.clock.value = datetime.datetime(2099, 6, 1, tzinfo=datetime.timezone.utc)
        self.refused("consent_expired", jobs.run, self.registry, job_id, ToneTestAdapter())

    def test_unsupported_language_and_unknown_job(self):
        from dtvox.voice import jobs
        from dtvox.voice.adapters import ToneTestAdapter

        class HindiOnly(ToneTestAdapter):
            languages = ("hi",)

        self.enroll()
        job_id = jobs.submit(self.registry, "FAC-0001", "ml", "text")
        self.refused("language_unsupported_by_model", jobs.run, self.registry, job_id, HindiOnly())
        self.refused("unknown_job", jobs.status, self.registry, "0" * 32)


class LectureRouting(VoiceCase):
    def route(self, metadata, frequency=None, **options):
        from dtvox.voice import lecture
        media = verifier = None
        if frequency:
            media = tone_wav(self.dir / ("lecture_%d.wav" % frequency), frequency, seconds=4)
            verifier = lecture.ZeroCrossingTestVerifier()
        return lecture.route_upload(self.registry, metadata, media, verifier, **options)

    def test_matching_lecture_is_bound_to_the_approved_version(self):
        self.enroll(frequency=220)
        result = self.route({"lecture_id": "L1", "faculty_id": "FAC-0001",
                             "languages": ["hi", "mr", "ml"]}, frequency=220)
        self.assertEqual((result["decision"], result["version"]), ("bound", 1))
        self.assertTrue(result["speaker"]["test_double"])

    def test_everything_uncertain_goes_to_review(self):
        self.enroll("FAC-0001", 220, languages=("hi",))
        self.enroll("FAC-0002", 330, approve=False)
        cases = [
            ({"languages": ["hi"]}, 220, "missing_faculty_id"),
            ({"faculty_ids": ["FAC-0001", "FAC-0002"], "languages": ["hi"]}, 220, "ambiguous_faculty"),
            ({"faculty_id": "FAC-7777", "languages": ["hi"]}, 220, "unknown_faculty"),
            ({"faculty_id": "FAC-0002", "languages": ["hi"]}, 330, "no_approved_profile"),
            ({"faculty_id": "FAC-0001", "languages": ["hi", "ml"]}, 220, "language_not_approved"),
            ({"faculty_id": "FAC-0001", "languages": ["hi"]}, 330, "speaker_mismatch"),
            ({"faculty_id": "FAC-0001", "languages": ["hi"]}, None, "speaker_unverified"),
        ]
        for metadata, frequency, reason in cases:
            with self.subTest(reason):
                result = self.route(metadata, frequency)
                self.assertEqual((result["decision"], result["reason"]), ("review", reason))
                self.assertNotIn("version", result)

    def test_unverified_speaker_needs_an_explicit_override(self):
        self.enroll()
        result = self.route({"faculty_id": "FAC-0001", "languages": ["hi"]},
                            allow_unverified_speaker=True)
        self.assertEqual(result["decision"], "bound")
        self.assertFalse(result["speaker"]["checked"])


@unittest.skipUnless(READY, "needs the cryptography package and ffmpeg")
class RestartReuse(unittest.TestCase):
    """Each command is a fresh interpreter, so nothing survives in memory."""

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
        return json.loads(done.stdout if expect in (0, 4) else done.stderr)

    def test_enroll_once_then_reuse_across_restarts_until_revoked(self):
        reference = tone_wav(self.dir / "reference.wav", 220)
        self.cli("init")
        self.cli("faculty-add", "--id", "FAC-0001", "--name", "Test Person", "--subject", "Anatomy")
        self.cli("enroll", "--id", "FAC-0001", "--source", reference, "--languages", "hi,mr,ml",
                 "--consent-ref", "CONSENT-TEST-1", "--consent-expires", "2099-01-01",
                 "--actor", "admin")
        preview = self.cli("preview", "--id", "FAC-0001", "--language", "hi", "--text",
                           "preview text", "--adapter", "test-tone", "--out", self.dir / "p.wav")
        self.assertEqual(preview["purpose"], "preview")
        self.cli("synthesize", "--id", "FAC-0001", "--language", "hi", "--text", "x",
                 "--adapter", "test-tone", "--out", self.dir / "no.wav", expect=3)
        self.cli("approve", "--id", "FAC-0001", "--actor", "reviewer")

        texts = {"hi": "नमस्ते, आज हम हृदय के बारे में पढ़ेंगे।",
                 "mr": "नमस्कार, आज आपण हृदयाबद्दल शिकणार आहोत.",
                 "ml": "നമസ്കാരം, ഇന്ന് നമ്മൾ ഹൃദയത്തെക്കുറിച്ച് പഠിക്കും."}
        pitches = set()
        for language, text in texts.items():
            result = self.cli("synthesize", "--id", "FAC-0001", "--language", language,
                              "--text", text, "--adapter", "test-tone",
                              "--out", self.dir / (language + ".wav"))
            self.assertEqual((result["version"], result["status"]), (1, "done"))
            self.assertTrue((self.dir / (language + ".wav")).stat().st_size > 1000)
            pitches.add(result["extra"]["base_hz"])
        self.assertEqual(len(pitches), 1)  # the same stored reference every time

        metadata = self.dir / "lecture2.json"
        metadata.write_text(json.dumps({"lecture_id": "LECTURE-2", "faculty_id": "FAC-0001",
                                        "languages": ["hi", "mr", "ml"]}))
        lecture = tone_wav(self.dir / "lecture2.wav", 220, seconds=4)
        routed = self.cli("upload", "--metadata", metadata, "--media", lecture,
                          "--verifier", "test-zero-crossing")
        self.assertEqual((routed["decision"], routed["version"]), ("bound", 1))
        other = tone_wav(self.dir / "other.wav", 400, seconds=4)
        mismatch = self.cli("upload", "--metadata", metadata, "--media", other,
                            "--verifier", "test-zero-crossing", expect=4)
        self.assertEqual(mismatch["reason"], "speaker_mismatch")

        actions = [entry["action"] for entry in self.cli("audit")]
        self.assertEqual(actions.count("enrolled"), 1)  # no re-enrollment, nothing retrained
        self.assertEqual(actions.count("job_done"), 4)

        hindi_clip = tone_wav(self.dir / "hindi_clip.wav", 330)
        added = self.cli("add-reference", "--id", "FAC-0001", "--source", hindi_clip,
                         "--language", "hi", "--new-version", "--actor", "admin")
        self.assertEqual((added["version"], added["status"], added["reference_languages"]),
                         (2, "pending", ["en", "hi"]))
        self.cli("approve", "--id", "FAC-0001", "--version", 2, "--actor", "reviewer")
        later = self.cli("synthesize", "--id", "FAC-0001", "--language", "ml", "--text",
                         texts["ml"], "--adapter", "test-tone", "--overwrite",
                         "--out", self.dir / "ml.wav")
        self.assertEqual((later["version"], later["reference_used"]["language"],
                          later["cache_hit"]), (2, "hi", False))

        self.cli("revoke", "--id", "FAC-0001", "--actor", "admin", "--reason", "withdrawn")
        refusal = self.cli("synthesize", "--id", "FAC-0001", "--language", "hi", "--text",
                           texts["hi"], "--adapter", "test-tone", "--overwrite",
                           "--out", self.dir / "hi.wav", expect=3)
        self.assertEqual(refusal["error"], "profile_revoked")
        self.assertEqual(self.cli("upload", "--metadata", metadata, expect=4)["reason"],
                         "profile_revoked")


if __name__ == "__main__":
    unittest.main()
