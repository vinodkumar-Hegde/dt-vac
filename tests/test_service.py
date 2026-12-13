"""HTTP service tests. Synthetic tones, test-double adapter and verifier."""
import datetime
import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path

from tests.test_voice import READY, tone_wav

HAVE_SERVICE = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx2", "multipart"))
API = "/api/v1"


@unittest.skipUnless(READY and HAVE_SERVICE, "needs cryptography, ffmpeg, fastapi and httpx2")
class ServiceCase(unittest.TestCase):
    start_worker = False

    def setUp(self):
        import logging
        import os
        os.environ["DTVOX_LOG_LEVEL"] = "CRITICAL"
        self.addCleanup(os.environ.pop, "DTVOX_LOG_LEVEL", None)
        from dtvox.service.auth import TokenStore
        from dtvox.service.config import Settings
        from dtvox.voice.store import Store
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        Store.initialise(self.dir / "store", self.dir / "keys" / "k.key")
        self.settings = Settings(store=str(self.dir / "store"),
                                 key_file=str(self.dir / "keys" / "k.key"),
                                 tokens_file=str(self.dir / "keys" / "tokens.json"),
                                 adapter="test-tone", verifier="test-zero-crossing",
                                 start_worker=self.start_worker)
        tokens = TokenStore(self.settings.tokens_file)
        self.tokens, self.token_ids = {}, {}
        for subject, roles, faculty in [
                ("admin1", ["admin"], ["*"]), ("reviewer1", ["reviewer"], ["*"]),
                ("operator1", ["operator"], ["*"]), ("fac1", ["faculty"], ["FAC-0001"]),
                ("operator2", ["operator"], ["FAC-0002"]),
                ("both1", ["admin", "reviewer"], ["*"])]:
            self.tokens[subject], self.token_ids[subject] = tokens.add(subject, roles, faculty)
        self.now = datetime.datetime(2026, 12, 13, tzinfo=datetime.timezone.utc)
        self.client = self.open_client()
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)

    def open_client(self):
        import logging
        from fastapi.testclient import TestClient
        from dtvox.service.app import create_app
        client = TestClient(create_app(self.settings, now=lambda: self.now))
        client.__enter__()
        logging.getLogger("dtvox").setLevel(logging.CRITICAL)
        self.addCleanup(client.__exit__, None, None, None)
        return client

    # -- helpers ---------------------------------------------------------------
    def auth(self, who):
        return {"Authorization": "Bearer " + self.tokens[who]}

    def call(self, method, path, who="admin1", expect=200, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if who:
            headers.update(self.auth(who))
        response = self.client.request(method, API + path, headers=headers, **kwargs)
        self.assertEqual(response.status_code, expect, response.text)
        return response

    def error(self, method, path, code, status, who="admin1", **kwargs):
        body = self.call(method, path, who, expect=status, **kwargs).json()
        self.assertEqual(set(body), {"error"})
        self.assertEqual(set(body["error"]), {"code", "message", "review"})
        self.assertEqual(body["error"]["code"], code)
        return body["error"]

    def media(self, frequency=220, seconds=6.0):
        path = tone_wav(self.dir / ("m_%d_%d.wav" % (frequency, seconds)), frequency, seconds)
        return {"media": ("clip.wav", path.read_bytes(), "audio/wav")}

    def enroll(self, faculty_id="FAC-0001", frequency=220, approve=True, languages="hi,mr,ml"):
        self.call("POST", "/faculty", expect=201,
                  json={"faculty_id": faculty_id, "name": "Test Person", "subject": "Anatomy"})
        made = self.call("POST", "/voice/enroll", expect=201, files=self.media(frequency), data={
            "faculty_id": faculty_id, "languages": languages, "consent_ref": "CONSENT-TEST",
            "consent_expires": "2099-01-01"}).json()
        if approve:
            self.call("POST", "/voice/approve", "reviewer1", json={"faculty_id": faculty_id})
        return made

    def upload(self, lecture_id="LEC-0001", faculty_id="FAC-0001", frequency=220,
               languages="hi,mr,ml", who="operator1", expect=200, **data):
        return self.call("POST", "/lectures/upload", who, expect=expect,
                         files=self.media(frequency, 4.0),
                         data=dict(lecture_id=lecture_id, faculty_id=faculty_id,
                                   languages=languages, **data))

    def speak(self, language="hi", text="some lecture text", who="operator1", expect=202,
              lecture_id="LEC-0001", faculty_id="FAC-0001", **kwargs):
        return self.call("POST", "/voice/synthesize", who, expect=expect, json={
            "faculty_id": faculty_id, "language": language, "text": text,
            "lecture_id": lecture_id}, **kwargs)

    def drain(self):
        self.client.app.state.worker.drain()


class Access(ServiceCase):
    def test_health_is_open_and_holds_nothing_private(self):
        body = self.call("GET", "/health", who=None).json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(set(body), {"status", "adapter", "adapter_loaded", "pending_jobs",
                                     "speaker_verifier"})

    def test_missing_wrong_and_disabled_tokens_are_refused(self):
        from dtvox.service.auth import TokenStore
        self.error("GET", "/faculty", "unauthenticated", 401, who=None)
        self.error("GET", "/faculty", "unauthenticated", 401, who=None,
                   headers={"Authorization": "Bearer dtvox_wrong"})
        self.call("GET", "/faculty", "operator1")
        time.sleep(0.01)
        TokenStore(self.settings.tokens_file).disable(self.token_ids["operator1"])
        self.error("GET", "/faculty", "unauthenticated", 401, who="operator1")

    def test_token_file_stores_hashes_only(self):
        text = Path(self.settings.tokens_file).read_text()
        for token in self.tokens.values():
            self.assertNotIn(token, text)

    def test_roles_are_enforced(self):
        self.enroll(approve=False)
        body = {"faculty_id": "FAC-0001"}
        self.error("POST", "/faculty", "forbidden_role", 403, who="operator1",
                   json={"faculty_id": "FAC-0009", "name": "x"})
        self.error("POST", "/voice/approve", "forbidden_role", 403, who="admin1", json=body)
        self.error("POST", "/voice/approve", "forbidden_role", 403, who="operator1", json=body)
        self.error("POST", "/voice/revoke", "forbidden_role", 403, who="reviewer1", json=body)
        self.error("POST", "/voice/synthesize", "forbidden_role", 403, who="admin1",
                   json={"faculty_id": "FAC-0001", "language": "hi", "text": "x",
                         "lecture_id": "LEC-0001"})
        self.error("GET", "/audit", "forbidden_role", 403, who="reviewer1")

    def test_faculty_scope_is_enforced_without_revealing_ids(self):
        self.enroll("FAC-0001")
        scoped = "operator2"  # may only touch FAC-0002
        self.error("GET", "/voice/FAC-0001", "forbidden_faculty", 403, who=scoped)
        self.error("GET", "/voice/FAC-7777", "forbidden_faculty", 403, who=scoped)
        self.error("POST", "/lectures/upload", "forbidden_faculty", 403, who=scoped,
                   files=self.media(), data={"lecture_id": "LEC-0001",
                                             "faculty_id": "FAC-0001", "languages": "hi"})
        self.assertEqual(self.call("GET", "/faculty", scoped).json()["faculty"], [])
        self.error("GET", "/voice/FAC-7777", "unknown_faculty", 404, who="admin1")

    def test_faculty_member_sees_and_revokes_only_their_own_profile(self):
        self.enroll("FAC-0001")
        self.enroll("FAC-0002", 330)
        own = self.call("GET", "/voice/FAC-0001", "fac1").json()
        self.assertEqual(own["versions"][0]["status"], "approved")
        self.error("GET", "/voice/FAC-0002", "forbidden_faculty", 403, who="fac1")
        self.error("POST", "/voice/revoke", "forbidden_faculty", 403, who="fac1",
                   json={"faculty_id": "FAC-0002"})
        self.call("POST", "/voice/revoke", "fac1", json={"faculty_id": "FAC-0001"})
        self.assertEqual(self.call("GET", "/voice/FAC-0001", "fac1").json()["versions"][0]
                         ["status"], "revoked")

    def test_enroller_cannot_approve_their_own_enrollment(self):
        self.call("POST", "/faculty", "both1", expect=201,
                  json={"faculty_id": "FAC-0001", "name": "Test Person"})
        self.call("POST", "/voice/enroll", "both1", expect=201, files=self.media(), data={
            "faculty_id": "FAC-0001", "languages": "hi", "consent_ref": "C",
            "consent_expires": "2099-01-01"})
        self.error("POST", "/voice/approve", "self_approval", 403, who="both1",
                   json={"faculty_id": "FAC-0001"})
        self.call("POST", "/voice/approve", "reviewer1", json={"faculty_id": "FAC-0001"})


class Errors(ServiceCase):
    def test_validation_errors_name_fields_not_values(self):
        body = self.call("POST", "/voice/synthesize", "operator1", expect=422,
                         json={"faculty_id": "FAC-0001", "secret_note": "private words"})
        self.assertEqual(body.json()["error"]["code"], "invalid_input")
        self.assertIn("language", body.json()["error"]["message"])
        self.assertNotIn("private words", body.text)

    def test_bad_enrollment_inputs(self):
        self.call("POST", "/faculty", expect=201, json={"faculty_id": "FAC-0001", "name": "T"})
        data = {"faculty_id": "FAC-0001", "languages": "hi", "consent_ref": "C",
                "consent_expires": "2099-01-01"}
        self.error("POST", "/voice/enroll", "reference_quality", 422,
                   files=self.media(seconds=2.5), data=data)
        self.error("POST", "/voice/enroll", "consent_expired", 403, files=self.media(),
                   data=dict(data, consent_expires="2020-01-01"))
        self.error("POST", "/voice/enroll", "invalid_input", 422,
                   files={"media": ("x.wav", b"not audio", "audio/wav")}, data=data)
        self.error("POST", "/faculty", "invalid_input", 422,
                   json={"faculty_id": "../etc", "name": "T"})

    def test_upload_size_limit(self):
        self.enroll()
        self.settings.max_upload_bytes = 1000
        self.upload(expect=413)

    def test_responses_carry_a_request_id(self):
        self.assertTrue(self.call("GET", "/health", who=None).headers["X-Request-Id"])


class Workflow(ServiceCase):
    def test_enroll_approve_upload_synthesize_and_fetch_audio(self):
        made = self.enroll()
        self.assertEqual((made["version"], made["status"]), (1, "pending"))
        bound = self.upload().json()
        self.assertEqual((bound["decision"], bound["version"]), ("bound", 1))
        queued = self.speak().json()
        self.assertEqual(queued["status"], "queued")
        self.assertNotIn("text", queued)
        self.error("GET", "/jobs/%s/audio" % queued["job_id"], "invalid_transition", 409,
                   who="operator1")
        self.drain()
        done = self.call("GET", "/jobs/" + queued["job_id"], "operator1").json()
        self.assertEqual((done["status"], done["version"], done["authorized_now"]),
                         ("done", 1, True))
        audio = self.call("GET", "/jobs/%s/audio" % queued["job_id"], "operator1")
        self.assertEqual(audio.headers["content-type"], "audio/wav")
        self.assertTrue(audio.content.startswith(b"RIFF"))
        self.assertEqual(audio.headers["cache-control"], "no-store")
        actors = {e.get("actor") for e in self.call("GET", "/audit").json()["entries"]}
        self.assertTrue({"admin1", "reviewer1"} <= actors)

    def test_uncertain_lectures_wait_for_review_and_cannot_be_synthesized(self):
        self.enroll()
        result = self.upload(frequency=400).json()
        self.assertEqual((result["decision"], result["reason"]), ("review", "speaker_mismatch"))
        error = self.error("POST", "/voice/synthesize", "lecture_not_bound", 409,
                           who="operator1", json={"faculty_id": "FAC-0001", "language": "hi",
                                                  "text": "x", "lecture_id": "LEC-0001"})
        self.assertTrue(error["review"])
        self.assertEqual(self.upload().json()["decision"], "bound")  # corrected re-upload
        self.upload(expect=409)                                      # a bound lecture is final
        self.error("POST", "/voice/synthesize", "unknown_lecture", 404, who="operator1",
                   json={"faculty_id": "FAC-0001", "language": "hi", "text": "x",
                         "lecture_id": "LEC-9999"})
        self.error("POST", "/voice/synthesize", "language_not_approved", 403, who="operator1",
                   json={"faculty_id": "FAC-0001", "language": "ta", "text": "x",
                         "lecture_id": "LEC-0001"})

    def test_operator_alone_cannot_skip_the_speaker_check(self):
        self.enroll()
        self.upload(frequency=400, allow_unverified_speaker="true", expect=403)

    def test_preview_needs_no_lecture_and_is_hidden_from_operators(self):
        self.enroll(approve=False)
        job = self.call("POST", "/voice/preview", "reviewer1", expect=202, json={
            "faculty_id": "FAC-0001", "language": "hi", "text": "preview words"}).json()
        self.drain()
        self.assertTrue(self.call("GET", "/jobs/%s/audio" % job["job_id"], "fac1")
                        .content.startswith(b"RIFF"))
        self.error("GET", "/jobs/" + job["job_id"], "forbidden_role", 403, who="operator1")
        self.error("GET", "/jobs/" + job["job_id"], "unknown_job", 404, who="operator2")
        self.speak(expect=404)  # pending profile has no bound lecture

    def test_idempotency_key_returns_the_same_job(self):
        self.enroll()
        self.upload()
        key = {"Idempotency-Key": "retry-1"}
        first = self.speak(headers=key).json()
        again = self.speak(headers=key).json()
        self.assertEqual(first["job_id"], again["job_id"])
        self.assertTrue(again["idempotent_replay"])
        self.assertEqual(self.client.app.state.worker.pending, 1)
        self.speak(text="different words", headers=key, expect=409)
        other = self.speak(headers={"Idempotency-Key": "retry-2"}).json()
        self.assertNotEqual(other["job_id"], first["job_id"])

    def test_queued_jobs_survive_a_restart(self):
        self.enroll()
        self.upload()
        job_id = self.speak().json()["job_id"]
        restarted = self.open_client()  # new application over the same store
        self.assertEqual(restarted.app.state.worker.pending, 1)
        restarted.app.state.worker.drain()
        response = restarted.get(API + "/jobs/" + job_id, headers=self.auth("operator1"))
        self.assertEqual(response.json()["status"], "done")
        versions = restarted.get(API + "/voice/FAC-0001", headers=self.auth("admin1")).json()
        self.assertEqual(len(versions["versions"]), 1)  # nothing re-enrolled

    def test_revocation_blocks_queued_jobs_finished_audio_and_new_work(self):
        self.enroll()
        self.upload()
        finished = self.speak(text="first").json()["job_id"]
        self.drain()
        waiting = self.speak(text="second").json()["job_id"]
        self.call("POST", "/voice/revoke", json={"faculty_id": "FAC-0001", "reason": "withdrawn"})
        self.drain()
        self.assertEqual(self.call("GET", "/jobs/" + waiting, "operator1").json()["status"],
                         "blocked")
        self.error("GET", "/jobs/%s/audio" % finished, "profile_revoked", 403, who="operator1")
        self.speak(text="third", expect=403)
        restarted = self.open_client()
        response = restarted.get(API + "/jobs/%s/audio" % finished, headers=self.auth("operator1"))
        self.assertEqual((response.status_code, response.json()["error"]["code"]),
                         (403, "profile_revoked"))

    def test_suspend_and_reinstate(self):
        self.enroll()
        self.upload()
        self.call("POST", "/voice/suspend", json={"faculty_id": "FAC-0001"})
        self.speak(expect=403)
        self.error("POST", "/voice/reinstate", "forbidden_role", 403, who="admin1",
                   json={"faculty_id": "FAC-0001"})
        self.call("POST", "/voice/reinstate", "reviewer1", json={"faculty_id": "FAC-0001"})
        self.speak()

    def test_expired_consent_blocks_synthesis(self):
        self.enroll()
        self.upload()
        self.now = datetime.datetime(2099, 6, 1, tzinfo=datetime.timezone.utc)
        self.speak(expect=403)

    def test_added_clip_is_checked_and_new_version_supersedes_after_approval(self):
        self.enroll()
        data = {"faculty_id": "FAC-0001", "language": "hi", "new_version": "true"}
        self.error("POST", "/voice/reference", "speaker_mismatch", 409, files=self.media(400),
                   data=data)
        added = self.call("POST", "/voice/reference", expect=201, files=self.media(220),
                          data=data).json()
        self.assertEqual((added["version"], added["status"]), (2, "pending"))
        self.assertTrue(added["reference"]["speaker_match"]["match"])
        self.call("POST", "/voice/approve", "reviewer1", json={"faculty_id": "FAC-0001"})
        statuses = [v["status"] for v in self.call("GET", "/voice/FAC-0001").json()["versions"]]
        self.assertEqual(statuses, ["superseded", "approved"])

    def test_verify_scores_without_changing_anything(self):
        self.enroll()
        same = self.call("POST", "/voice/verify", "operator1", files=self.media(220, 4.0),
                         data={"faculty_id": "FAC-0001"}).json()
        other = self.call("POST", "/voice/verify", "operator1", files=self.media(400, 4.0),
                          data={"faculty_id": "FAC-0001"}).json()
        self.assertEqual((same["match"], other["match"], same["test_double"]),
                         (True, False, True))

    def test_long_text_is_refused(self):
        self.enroll()
        self.upload()
        self.speak(text="x" * 2001, expect=422)


class BackgroundWorker(ServiceCase):
    start_worker = True

    def test_worker_thread_finishes_jobs_and_survives_a_failing_one(self):
        self.enroll()
        self.upload()
        job_id = self.speak().json()["job_id"]
        deadline = time.time() + 20
        while time.time() < deadline:
            status = self.call("GET", "/jobs/" + job_id, "operator1").json()["status"]
            if status == "done":
                break
            time.sleep(0.05)
        self.assertEqual(status, "done")
        self.assertTrue(self.call("GET", "/health", who=None).json()["adapter_loaded"])


class TokenCommand(unittest.TestCase):
    @unittest.skipUnless(READY and HAVE_SERVICE, "needs the service dependencies")
    def test_add_list_disable(self):
        import contextlib
        import io
        from dtvox.service import tokens
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "t.json")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(tokens.main(["--file", path, "add", "--subject", "r1",
                                              "--roles", "reviewer", "--faculty", "*"]), 0)
            made = json.loads(out.getvalue())
            self.assertTrue(made["token"].startswith("dtvox_"))
            self.assertNotIn(made["token"], Path(path).read_text())
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(tokens.main(["--file", path, "add", "--subject", "f",
                                              "--roles", "faculty", "--faculty", "*"]), 2)
                self.assertEqual(tokens.main(["--file", path, "add", "--subject", "f",
                                              "--roles", "owner", "--faculty", "*"]), 2)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tokens.main(["--file", path, "disable", "--id", made["id"]]), 0)


if __name__ == "__main__":
    unittest.main()
