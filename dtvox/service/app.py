"""FastAPI application: /api/v1 routes over the voice profile workflow.

The service adds identity to the command line workflow. Every route needs a
bearer token with a role and a faculty scope, the token's subject becomes the
recorded actor, and every use of a voice still passes Registry.authorize.
State lives in the encrypted store, so a restart loses nothing.
"""
import contextlib
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from typing import List, Optional

from fastapi import Depends, FastAPI, File, Form, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import log
from ..audio import AudioError, extract_audio
from ..voice import enroll as enrollment
from ..voice import errors as E
from ..voice import jobs, lecture
from ..voice import zonos3  # noqa: F401  registers the adapter
from ..voice.errors import VoiceError
from ..voice.registry import Registry
from ..voice.store import Store, check_id
from .auth import AuthError, TokenStore
from .config import Settings
from .worker import Worker

logger = log.get_logger("service")
API = "/api/v1"

STATUS = {
    E.UNKNOWN_FACULTY: 404, E.UNKNOWN_JOB: 404, "unknown_lecture": 404,
    E.INVALID_INPUT: 422, E.REFERENCE_QUALITY: 422, E.TRANSCRIPT_REQUIRED: 422,
    E.LANGUAGE_UNSUPPORTED: 422,
    E.INVALID_TRANSITION: 409, E.VERSION_SUPERSEDED: 409, "idempotency_conflict": 409,
    "lecture_exists": 409, "lecture_not_bound": 409, "self_approval": 403,
    E.SPEAKER_MISMATCH: 409, E.SPEAKER_UNVERIFIED: 409, E.MULTIPLE_SPEAKERS: 409,
    E.NO_APPROVED_PROFILE: 403, E.PROFILE_SUSPENDED: 403, E.PROFILE_REVOKED: 403,
    E.CONSENT_EXPIRED: 403, E.LANGUAGE_NOT_APPROVED: 403, E.SCOPE_NOT_PERMITTED: 403,
    "model_unavailable": 503, "verifier_unavailable": 503, "upload_too_large": 413,
    E.STORE_ERROR: 500, "model_error": 502,
}


def error_body(code, message, review=False):
    return {"error": {"code": code, "message": message, "review": bool(review)}}


class FacultyCreate(BaseModel):
    faculty_id: str
    name: str = Field(min_length=1, max_length=200)
    subject: Optional[str] = Field(default=None, max_length=200)


class Lifecycle(BaseModel):
    faculty_id: str
    version: Optional[int] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class Revoke(BaseModel):
    faculty_id: str
    reason: Optional[str] = Field(default=None, max_length=500)


class Speak(BaseModel):
    faculty_id: str
    language: str
    text: str = Field(min_length=1)
    lecture_id: Optional[str] = None


def create_app(settings=None, now=None):
    settings = settings or Settings.from_env()
    state = {}

    @contextlib.asynccontextmanager
    async def lifespan(app):
        log.configure(os.environ.get("DTVOX_LOG_LEVEL", "INFO"))
        store = Store.open(settings.store, settings.key_file)
        registry = Registry(store, now) if now else Registry(store)
        worker = Worker(registry, settings.adapter, settings.adapter_idle_seconds)
        state.update(registry=registry, worker=worker, tokens=TokenStore(settings.tokens_file),
                     verifier=lecture.get_verifier(settings.verifier))
        app.state.worker, app.state.registry = worker, registry
        worker.recover()
        if settings.start_worker:
            worker.start()
        yield
        worker.stop()

    app = FastAPI(title="DT-VOX voice service", version="1", lifespan=lifespan,
                  docs_url=API + "/docs", openapi_url=API + "/openapi.json", redoc_url=None)

    # -- errors and logging ---------------------------------------------------
    @app.exception_handler(VoiceError)
    async def voice_error(request, error):
        return JSONResponse(error_body(error.code, str(error), error.review),
                            status_code=STATUS.get(error.code, 400))

    @app.exception_handler(AuthError)
    async def auth_error(request, error):
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
        return JSONResponse(error_body(error.code, str(error)), status_code=error.status,
                            headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Field names only. Submitted values may be private text.
        fields = sorted({".".join(str(p) for p in e["loc"][1:]) for e in error.errors()})
        return JSONResponse(error_body(E.INVALID_INPUT, "Invalid or missing fields: "
                                       + ", ".join(fields)), status_code=422)

    @app.exception_handler(Exception)
    async def unexpected(request, error):
        logger.error("request_crashed", extra={"kind": type(error).__name__})
        return JSONResponse(error_body("internal_error", "The request failed unexpectedly."),
                            status_code=500)

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        started = time.perf_counter()
        request.state.request_id = uuid.uuid4().hex[:12]
        response = await call_next(request)
        route = request.scope.get("route")
        logger.info("request", extra={
            "request_id": request.state.request_id, "method": request.method,
            "route": getattr(route, "path", "unmatched"), "status": response.status_code,
            "subject": getattr(request.state, "subject", None),
            "ms": round((time.perf_counter() - started) * 1000)})
        response.headers["X-Request-Id"] = request.state.request_id
        return response

    # -- shared helpers ---------------------------------------------------------
    def principal(request: Request, authorization: Optional[str] = Header(default=None)):
        who = state["tokens"].authenticate(authorization)
        request.state.subject = who.subject
        return who

    def registry():
        return state["registry"]

    @contextlib.contextmanager
    def saved_upload(upload: UploadFile):
        """Stream an upload to a private temporary file, enforcing the size cap."""
        directory = tempfile.mkdtemp(prefix="dtvox-upload-")
        try:
            suffix = os.path.splitext(upload.filename or "")[1][:10]
            suffix = suffix if suffix.replace(".", "").isalnum() else ""
            path = os.path.join(directory, "upload" + suffix)
            size = 0
            with open(path, "wb") as handle:
                while True:
                    chunk = upload.file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise VoiceError("upload_too_large", "The upload is larger than allowed.")
                    handle.write(chunk)
            if size == 0:
                raise VoiceError(E.INVALID_INPUT, "The uploaded file is empty.")
            yield path
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def languages_of(text):
        values = [part.strip() for part in (text or "").split(",") if part.strip()]
        if not values:
            raise VoiceError(E.INVALID_INPUT, "Give at least one language code.")
        return values

    def queue_job(who, body, purpose, version, idempotency_key):
        reg = registry()
        if len(body.text) > settings.max_text_chars:
            raise VoiceError(E.INVALID_INPUT, "Text is longer than %d characters."
                             % settings.max_text_chars)
        key_path = None
        fingerprint = hashlib.sha256(json.dumps(
            [purpose, body.faculty_id, body.language, body.text, body.lecture_id, version],
            ensure_ascii=False).encode()).hexdigest()
        if idempotency_key:
            key_path = "idempotency/%s.enc" % hashlib.sha256(
                ("%s\x1f%s" % (who.subject, idempotency_key)).encode()).hexdigest()
            with reg.store.lock():
                known = reg.store.read_json(key_path)
            if known:
                if known["fingerprint"] != fingerprint:
                    raise VoiceError("idempotency_conflict", "This idempotency key was used "
                                     "for a different request.")
                return dict(jobs.status(reg, known["job_id"]), idempotent_replay=True)
        job_id = jobs.submit(reg, body.faculty_id, body.language, body.text, purpose,
                             version=version, lecture_id=body.lecture_id)
        if key_path:
            reg.store.write_json(key_path, {"job_id": job_id, "fingerprint": fingerprint})
        state["worker"].enqueue(job_id)
        return jobs.status(reg, job_id)

    def load_job(who, job_id):
        reg = registry()
        check_id(job_id, "job id")
        job = reg.store.read_json(Store.job_path(job_id))
        if job is None or not who.can_access(job["faculty_id"]):
            raise VoiceError(E.UNKNOWN_JOB, "No job with this id.")
        if job["purpose"] == "preview":
            who.require_role("admin", "reviewer", "faculty")
        else:
            who.require_role("admin", "operator")
        return job

    # -- health -----------------------------------------------------------------
    @app.get(API + "/health")
    def health():
        worker = state["worker"]
        return {"status": "ok", "adapter": settings.adapter,
                "adapter_loaded": worker.adapter_loaded, "pending_jobs": worker.pending,
                "speaker_verifier": settings.verifier or None}

    # -- faculty ----------------------------------------------------------------
    @app.post(API + "/faculty", status_code=201)
    def create_faculty(body: FacultyCreate, who=Depends(principal)):
        who.require_role("admin")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        registry().create_faculty(body.faculty_id, body.name, body.subject, actor=who.subject)
        return {"faculty_id": body.faculty_id}

    @app.get(API + "/faculty")
    def list_faculty(who=Depends(principal)):
        who.require_role("admin", "reviewer", "operator")
        return {"faculty": [f for f in registry().list() if who.can_access(f["faculty_id"])]}

    # -- voice profiles ---------------------------------------------------------
    @app.get(API + "/voice/{faculty_id}")
    def get_voice(faculty_id: str, who=Depends(principal)):
        check_id(faculty_id)
        who.require_faculty(faculty_id)
        return registry().summary(faculty_id)

    @app.post(API + "/voice/enroll", status_code=201)
    def enroll_voice(who=Depends(principal), media: UploadFile = File(...),
                     faculty_id: str = Form(...), languages: str = Form(...),
                     consent_ref: str = Form(...), consent_expires: str = Form(...),
                     scope: str = Form("preview,lecture_dubbing"),
                     consent_granted: Optional[str] = Form(None),
                     reference_language: str = Form("en"),
                     transcript: Optional[str] = Form(None), denoise: bool = Form(False)):
        who.require_role("admin")
        check_id(faculty_id)
        who.require_faculty(faculty_id)
        reg = registry()
        with saved_upload(media) as path:
            version = enrollment.enroll(
                reg, faculty_id, path, languages_of(languages), languages_of(scope),
                {"evidence_ref": consent_ref, "expires_at": consent_expires,
                 "granted_at": consent_granted},
                transcript=transcript, reference_language=reference_language,
                denoise=denoise, actor=who.subject)
        item = reg.summary(faculty_id)["versions"][version - 1]
        return {"faculty_id": faculty_id, "version": version, "status": item["status"],
                "reference": item["reference"]}

    @app.post(API + "/voice/reference", status_code=201)
    def add_reference(who=Depends(principal), media: UploadFile = File(...),
                      faculty_id: str = Form(...), language: str = Form(...),
                      version: Optional[int] = Form(None), new_version: bool = Form(False),
                      transcript: Optional[str] = Form(None), denoise: bool = Form(False),
                      allow_speaker_mismatch: bool = Form(False)):
        who.require_role("admin")
        check_id(faculty_id)
        who.require_faculty(faculty_id)
        reg = registry()
        with saved_upload(media) as path:
            number = enrollment.add_reference(
                reg, faculty_id, path, language, version=version, new_version=new_version,
                transcript=transcript, denoise=denoise, actor=who.subject,
                verifier=state["verifier"], allow_speaker_mismatch=allow_speaker_mismatch)
        item = reg.summary(faculty_id)["versions"][number - 1]
        return {"faculty_id": faculty_id, "version": number, "status": item["status"],
                "reference": item["references"][language]}

    @app.post(API + "/voice/approve")
    def approve(body: Lifecycle, who=Depends(principal)):
        who.require_role("reviewer")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        reg = registry()
        record = reg.get(body.faculty_id)
        pending = [v for v in record["versions"] if v["status"] == "pending"
                   and body.version in (None, v["version"])]
        makers = {h.get("actor") for v in pending[-1:] for h in v["history"]
                  if h["action"] in ("enrolled", "derived", "reference_added")}
        if who.subject in makers:
            raise VoiceError("self_approval", "A version must be approved by someone other "
                             "than the person who enrolled it.")
        version = reg.approve(body.faculty_id, body.version, actor=who.subject,
                              reason=body.reason)
        return {"faculty_id": body.faculty_id, "version": version, "status": "approved"}

    @app.post(API + "/voice/suspend")
    def suspend(body: Lifecycle, who=Depends(principal)):
        who.require_role("admin", "reviewer")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        version = registry().suspend(body.faculty_id, body.version, actor=who.subject,
                                     reason=body.reason)
        return {"faculty_id": body.faculty_id, "version": version, "status": "suspended"}

    @app.post(API + "/voice/reinstate")
    def reinstate(body: Lifecycle, who=Depends(principal)):
        who.require_role("reviewer")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        version = registry().reinstate(body.faculty_id, body.version, actor=who.subject,
                                       reason=body.reason)
        return {"faculty_id": body.faculty_id, "version": version, "status": "approved"}

    @app.post(API + "/voice/revoke")
    def revoke(body: Revoke, who=Depends(principal)):
        who.require_role("admin", "faculty")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        registry().revoke(body.faculty_id, actor=who.subject, reason=body.reason)
        return {"faculty_id": body.faculty_id, "status": "revoked"}

    @app.post(API + "/voice/preview", status_code=202)
    def preview(body: Speak, who=Depends(principal),
                idempotency_key: Optional[str] = Header(default=None)):
        who.require_role("admin", "reviewer", "faculty")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        return queue_job(who, body, "preview", None, idempotency_key)

    @app.post(API + "/voice/synthesize", status_code=202)
    def synthesize(body: Speak, who=Depends(principal),
                   idempotency_key: Optional[str] = Header(default=None)):
        who.require_role("operator")
        check_id(body.faculty_id)
        who.require_faculty(body.faculty_id)
        if not body.lecture_id:
            raise VoiceError(E.INVALID_INPUT, "lecture_id is required. Upload the lecture first.")
        check_id(body.lecture_id, "lecture id")
        record = registry().store.read_json("lectures/%s.enc" % body.lecture_id)
        if record is None or record.get("faculty_id") != body.faculty_id:
            raise VoiceError("unknown_lecture", "No lecture with this id for this faculty.")
        if record["decision"] != "bound":
            raise VoiceError("lecture_not_bound", "This lecture is waiting for review (%s)."
                             % record.get("reason"), review=True)
        if body.language not in record["languages"]:
            raise VoiceError(E.LANGUAGE_NOT_APPROVED, "This lecture was not uploaded for "
                             "that language.")
        return queue_job(who, body, "lecture", record["version"], idempotency_key)

    @app.post(API + "/voice/verify")
    def verify(who=Depends(principal), media: UploadFile = File(...),
               faculty_id: str = Form(...), version: Optional[int] = Form(None)):
        who.require_role("admin", "reviewer", "operator")
        check_id(faculty_id)
        who.require_faculty(faculty_id)
        verifier = state["verifier"]
        if verifier is None:
            raise VoiceError("verifier_unavailable", "No speaker verifier is configured.")
        reg = registry()
        usable = [v for v in reg.get(faculty_id)["versions"]
                  if v["status"] in ("approved", "pending") and version in (None, v["version"])]
        if not usable:
            raise VoiceError(E.NO_APPROVED_PROFILE, "No usable version to compare with.")
        item = usable[-1]
        with saved_upload(media) as path:
            candidate = path + ".16k.wav"
            try:
                extract_audio(path, candidate)
            except AudioError as error:
                raise VoiceError(E.INVALID_INPUT, str(error)) from None
            blob = Store.blob_path(faculty_id, item["version"], item["reference"]["file"])
            with reg.store.decrypted(blob, ".wav") as reference_path:
                detail = lecture.verify(verifier, reference_path, candidate)
        detail.update(faculty_id=faculty_id, version=item["version"], verifier=verifier.name,
                      threshold=verifier.threshold, match=detail["score"] >= verifier.threshold,
                      test_double=verifier.is_test_double)
        reg._audit("speaker_verified", faculty_id, version=item["version"], actor=who.subject,
                   verifier=verifier.name, match=detail["match"])
        return detail

    # -- lectures -----------------------------------------------------------------
    @app.post(API + "/lectures/upload")
    def upload_lecture(who=Depends(principal), media: UploadFile = File(...),
                       lecture_id: str = Form(...), faculty_id: str = Form(...),
                       languages: str = Form(...),
                       allow_unverified_speaker: bool = Form(False)):
        who.require_role("operator")
        check_id(lecture_id, "lecture id")
        check_id(faculty_id)
        who.require_faculty(faculty_id)
        if allow_unverified_speaker:
            who.require_role("admin")  # skipping the speaker check needs a second role
        reg = registry()
        path = "lectures/%s.enc" % lecture_id
        existing = reg.store.read_json(path)
        if existing and (existing["decision"] == "bound"
                         or existing.get("faculty_id") != faculty_id):
            raise VoiceError("lecture_exists", "A lecture with this id already exists.")
        metadata = {"lecture_id": lecture_id, "faculty_id": faculty_id,
                    "languages": languages_of(languages)}
        with saved_upload(media) as media_path:
            result = lecture.route_upload(reg, metadata, media_path, state["verifier"],
                                          allow_unverified_speaker)
        result.update(faculty_id=faculty_id, uploaded_by=who.subject,
                      uploaded_at=reg.now().isoformat())
        result.setdefault("languages", metadata["languages"])
        reg.store.write_json(path, result)
        return result

    @app.get(API + "/lectures/{lecture_id}")
    def get_lecture(lecture_id: str, who=Depends(principal)):
        who.require_role("admin", "reviewer", "operator")
        check_id(lecture_id, "lecture id")
        record = registry().store.read_json("lectures/%s.enc" % lecture_id)
        if record is None or not who.can_access(record.get("faculty_id")):
            raise VoiceError("unknown_lecture", "No lecture with this id.")
        return record

    # -- jobs -----------------------------------------------------------------------
    @app.get(API + "/jobs/{job_id}")
    def get_job(job_id: str, who=Depends(principal)):
        load_job(who, job_id)
        return jobs.status(registry(), job_id)

    @app.get(API + "/jobs/{job_id}/audio")
    def get_job_audio(job_id: str, who=Depends(principal)):
        job = load_job(who, job_id)
        if job["status"] == "failed":
            raise VoiceError(job.get("failed_code") or "internal_error", "The job failed.")
        data = jobs.read_output(registry(), job_id)
        flags = ",".join(job.get("review_flags") or [])
        return Response(content=data, media_type="audio/wav",
                        headers={"X-Review-Flags": flags, "Cache-Control": "no-store"})

    # -- audit ----------------------------------------------------------------------
    @app.get(API + "/audit")
    def audit(who=Depends(principal), faculty_id: Optional[str] = None, limit: int = 200):
        who.require_role("admin")
        entries = [e for e in registry().store.audit_entries()
                   if who.can_access(e.get("faculty_id", ""))
                   and faculty_id in (None, e.get("faculty_id"))]
        return {"entries": entries[-max(1, min(limit, 1000)):]}

    return app
