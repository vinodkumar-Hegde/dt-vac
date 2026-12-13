"""Synthesis jobs bound to one exact profile version.

Authorization is checked when a job is submitted, again immediately before
synthesis, and again before the result leaves the store. Outputs are cached
inside the profile version's directory, so revoking a profile deletes them and
a queued or finished job for a revoked profile can never be run or delivered.
"""
import hashlib
import os
import time
import uuid

from .. import log
from . import errors as E
from . import quality
from .errors import VoiceError
from .registry import select_reference
from .store import Store

logger = log.get_logger("voice.jobs")


def _cache_name(job, adapter, reference_sha):
    material = "\x1f".join([adapter.name, adapter.revision, job["language"],
                            str(job["version"]), reference_sha, job["text"]])
    return "out_%s.wav" % hashlib.sha256(material.encode()).hexdigest()[:32]


def _load(registry, job_id):
    job = registry.store.read_json(Store.job_path(job_id))
    if job is None:
        raise VoiceError(E.UNKNOWN_JOB, "No job with this id.")
    return job


def _save(registry, job):
    registry.store.write_json(Store.job_path(job["job_id"]), job)


def submit(registry, faculty_id, language, text, purpose="lecture", version=None,
           lecture_id=None):
    if not text or not text.strip():
        raise VoiceError(E.INVALID_INPUT, "Text is empty.")
    binding = registry.authorize(faculty_id, language, purpose, version)
    job = {"job_id": uuid.uuid4().hex, "faculty_id": faculty_id, "version": binding["version"],
           "language": language, "purpose": purpose, "lecture_id": lecture_id,
           "text": text.strip(), "status": "queued", "created_at": registry.now().isoformat()}
    _save(registry, job)
    registry._audit("job_queued", faculty_id, version=job["version"], job_id=job["job_id"],
                    language=language, purpose=purpose)
    return job["job_id"]


def _recheck(registry, job, stage):
    try:
        return registry.authorize(job["faculty_id"], job["language"], job["purpose"],
                                  job["version"])
    except VoiceError as error:
        job.update(status="blocked", blocked_code=error.code, blocked_at=stage)
        job.pop("output", None)
        _save(registry, job)
        raise


def run(registry, job_id, adapter):
    """Synthesize, or reuse an identical cached result. Returns the job."""
    job = _load(registry, job_id)
    binding = _recheck(registry, job, "synthesis")
    item = registry.version_record(job["faculty_id"], job["version"])
    reference, why = select_reference(item, job["language"])
    adapter.check(job["language"], reference)
    name = _cache_name(job, adapter, reference["sha256"])
    job["reference_used"] = {"language": reference.get("language"), "selected": why,
                             "sha256": reference["sha256"][:16]}
    output = Store.blob_path(job["faculty_id"], job["version"], name)
    started = time.perf_counter()
    cache_hit = registry.store.exists(output)
    extra = {}
    if not cache_hit:
        source = Store.blob_path(job["faculty_id"], job["version"], reference["file"])
        with registry.store.decrypted(source, ".wav") as reference_path:
            produced = os.path.join(os.path.dirname(reference_path), "output.wav")
            extra = adapter.synthesize(job["text"], job["language"], reference_path,
                                       reference.get("transcript"), produced) or {}
            with open(produced, "rb") as handle:
                data = handle.read()
            rate, samples = quality.read_wav(produced)
        registry.store.write(output, data)
        registry.store.write_json(output[:-4] + ".json", extra)  # flags travel with the audio
        job["duration_ms"] = len(samples) * 1000 // rate
        job["sample_rate"] = rate
    else:
        extra = registry.store.read_json(output[:-4] + ".json") or {}
        with registry.store.decrypted(output, ".wav") as cached:
            rate, samples = quality.read_wav(cached)
        job["duration_ms"], job["sample_rate"] = len(samples) * 1000 // rate, rate
    rate = quality.speaking_rate(job["text"], job["duration_ms"])
    job["chars_per_second"] = round(rate, 1)
    flags = [] if quality.plausible_duration(job["text"], job["duration_ms"]) else [
        "implausible_duration"]
    job["review_flags"] = flags + [f for f in (extra.get("review_flags") or [])
                                   if f not in flags]
    job.update(status="done", output=name, cache_hit=cache_hit,
               adapter={"name": adapter.name, "revision": adapter.revision,
                        "test_double": adapter.is_test_double},
               elapsed_s=round(time.perf_counter() - started, 3), extra=extra,
               finished_at=registry.now().isoformat())
    _save(registry, job)
    registry._audit("job_done", job["faculty_id"], version=job["version"], job_id=job_id,
                    language=job["language"], adapter=adapter.name, cache_hit=cache_hit)
    return public(job)


def read_output(registry, job_id):
    """Return the finished audio bytes after a final authorization check."""
    job = _load(registry, job_id)
    if job["status"] == "blocked":
        raise VoiceError(job["blocked_code"], "This job was blocked.")
    if job["status"] != "done":
        raise VoiceError(E.INVALID_TRANSITION, "The job has not finished.")
    _recheck(registry, job, "delivery")
    data = registry.store.read(Store.blob_path(job["faculty_id"], job["version"], job["output"]))
    if data is None:
        raise VoiceError(E.STORE_ERROR, "The stored output is missing.")
    registry._audit("job_delivered", job["faculty_id"], version=job["version"], job_id=job_id)
    return data


def deliver(registry, job_id, destination, overwrite=False):
    """Write the finished audio outside the store after a final check."""
    destination = os.fspath(destination)
    if os.path.exists(destination) and not overwrite:
        raise VoiceError(E.INVALID_INPUT, "Output file exists.")
    data = read_output(registry, job_id)
    with open(destination, "wb") as handle:
        handle.write(data)
    return destination


def public(job):
    """Job without its text."""
    return {k: v for k, v in job.items() if k != "text"}


def status(registry, job_id):
    """Stored job plus whether it would be authorized right now."""
    job = _load(registry, job_id)
    result = public(job)
    try:
        registry._authorize(job["faculty_id"], job["language"], job["purpose"], job["version"])
        result["authorized_now"] = True
    except VoiceError as error:
        result["authorized_now"] = False
        result["refusal"] = error.code
    return result


def mark(registry, job_id, status):
    """Record a progress state such as 'running'. Blocked and failed jobs stay as they are."""
    job = _load(registry, job_id)
    if job["status"] in ("queued", "running"):
        job["status"] = status
        _save(registry, job)


def fail(registry, job_id, code, message):
    """Record why a job did not finish, unless a recheck already blocked it."""
    job = _load(registry, job_id)
    if job["status"] not in ("blocked", "done"):
        job.update(status="failed", failed_code=code, failed_message=message)
        _save(registry, job)
        registry._audit("job_failed", job["faculty_id"], version=job["version"], job_id=job_id,
                        code=code)
