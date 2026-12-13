"""Versioned voice profiles keyed by faculty id, with lifecycle and authorization.

A profile version is immutable evidence of one enrollment: the reference
speech, how it was prepared, and what the consent covers. Only its status
changes: pending -> approved -> suspended <-> approved, superseded when a newer
version is approved, and revoked from any state. Revocation deletes the
reference speech and every output made from it and cannot be undone.

authorize() is the single gate. Enrollment preview, lecture routing, synthesis
and delivery all call it, each time, with the current clock.
"""
import copy
import datetime
import hashlib

from .. import log
from . import errors as E
from .errors import VoiceError
from .store import Store, check_id

SCHEMA = "dtvox.voice-profile/1"
PENDING, APPROVED, SUSPENDED, SUPERSEDED, REVOKED = (
    "pending", "approved", "suspended", "superseded", "revoked")
SCOPE_FOR_PURPOSE = {"preview": "preview", "lecture": "lecture_dubbing"}
LANGUAGES = ("hi", "mr", "ml", "te", "ta", "kn", "bn", "gu", "en")
logger = log.get_logger("voice.registry")


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_time(text):
    """ISO date or datetime. Values without a zone are UTC."""
    try:
        value = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        raise VoiceError(E.INVALID_INPUT, "Invalid date or time: use ISO 8601.") from None
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


class Registry:
    def __init__(self, store, now=utc_now):
        self.store = store
        self.now = now

    # -- records -----------------------------------------------------------
    def _load(self, faculty_id):
        record = self.store.read_json(Store.record_path(faculty_id))
        if record is None:
            raise VoiceError(E.UNKNOWN_FACULTY, "No faculty with this id.", review=True)
        return record

    def _save(self, record):
        self.store.write_json(Store.record_path(record["faculty_id"]), record)

    def _audit(self, action, faculty_id, **fields):
        entry = {"ts": self.now().isoformat(), "action": action, "faculty_id": faculty_id}
        entry.update({k: v for k, v in fields.items() if v is not None})
        self.store.audit(entry)
        logger.info(action, extra={k: v for k, v in entry.items() if k not in ("ts", "action")})

    @staticmethod
    def _version(record, version):
        for item in record["versions"]:
            if item["version"] == version:
                return item
        raise VoiceError(E.INVALID_INPUT, "No such profile version.")

    def create_faculty(self, faculty_id, name, subject=None, actor=None):
        check_id(faculty_id)
        with self.store.lock():
            if self.store.exists(Store.record_path(faculty_id)):
                raise VoiceError(E.INVALID_INPUT, "Faculty id already exists.")
            self._save({"schema": SCHEMA, "faculty_id": faculty_id, "name": name,
                        "subject": subject, "created_at": self.now().isoformat(),
                        "versions": []})
            self._audit("faculty_created", faculty_id, actor=actor)

    def get(self, faculty_id):
        return self._load(faculty_id)

    def summary(self, faculty_id):
        """Profile without transcripts or embeddings, for listings."""
        record = copy.deepcopy(self._load(faculty_id))
        for item in record["versions"]:
            reference = item.get("reference") or {}
            if reference.get("transcript"):
                reference["transcript"] = "<%d characters>" % len(reference["transcript"])
            item.pop("embeddings", None)
        return record

    def list(self):
        return [{"faculty_id": i, "versions": [
            {"version": v["version"], "status": v["status"]}
            for v in self._load(i)["versions"]]} for i in self.store.faculty_ids()]

    # -- enrollment --------------------------------------------------------
    def add_version(self, faculty_id, reference_wav, reference, languages, scope, consent,
                    preprocessing=None, pronunciation=None, actor=None):
        """Store prepared reference speech as a new pending version."""
        languages = sorted(set(languages))
        unknown = [l for l in languages if l not in LANGUAGES]
        if unknown or not languages:
            raise VoiceError(E.INVALID_INPUT, "Unknown or missing language codes: %s" % unknown)
        scope = sorted(set(scope))
        if not scope or any(s not in SCOPE_FOR_PURPOSE.values() for s in scope):
            raise VoiceError(E.INVALID_INPUT, "Scope must be from: preview, lecture_dubbing.")
        if not consent.get("evidence_ref") or not consent.get("expires_at"):
            raise VoiceError(E.INVALID_INPUT, "Consent evidence reference and expiry are required.")
        expires = parse_time(consent["expires_at"])
        if expires <= self.now():
            raise VoiceError(E.CONSENT_EXPIRED, "Consent has already expired.")
        with self.store.lock():
            record = self._load(faculty_id)
            if any(v["status"] == REVOKED and v.get("revoked_all") for v in record["versions"]):
                raise VoiceError(E.PROFILE_REVOKED, "Consent was withdrawn for this faculty. "
                                 "A new enrollment needs a new faculty record decision.")
            number = len(record["versions"]) + 1
            self.store.write(Store.blob_path(faculty_id, number, "reference.wav"), reference_wav)
            reference = dict(reference, file="reference.wav",
                             sha256=hashlib.sha256(reference_wav).hexdigest())
            record["versions"].append({
                "version": number, "status": PENDING, "created_at": self.now().isoformat(),
                "approved_languages": languages, "usage_scope": scope,
                "consent": {"evidence_ref": consent["evidence_ref"],
                            "expires_at": expires.isoformat(),
                            "granted_at": consent.get("granted_at")},
                "reference": reference, "preprocessing": preprocessing or {},
                "pronunciation": pronunciation or {}, "models": {}, "embeddings": {},
                "history": [{"at": self.now().isoformat(), "action": "enrolled", "actor": actor}],
            })
            self._save(record)
            self._audit("enrolled", faculty_id, version=number, actor=actor)
        return number

    def set_transcript(self, faculty_id, version, transcript, actor=None):
        with self.store.lock():
            record = self._load(faculty_id)
            item = self._version(record, version)
            if item["status"] != PENDING:
                raise VoiceError(E.INVALID_TRANSITION, "Only a pending version can be edited.")
            item["reference"].update(transcript=transcript.strip(), transcript_status="provided")
            self._save(record)
            self._audit("transcript_set", faculty_id, version=version, actor=actor)

    # -- lifecycle ---------------------------------------------------------
    def _transition(self, faculty_id, version, action, allowed, new_status, actor, reason):
        if not actor:
            raise VoiceError(E.INVALID_INPUT, "An actor is required for this action.")
        with self.store.lock():
            record = self._load(faculty_id)
            if version is None:
                candidates = [v for v in record["versions"] if v["status"] in allowed]
                if not candidates:
                    raise VoiceError(E.INVALID_TRANSITION, "No version can be %s." % action)
                item = candidates[-1]
            else:
                item = self._version(record, version)
                if item["status"] not in allowed:
                    raise VoiceError(E.INVALID_TRANSITION, "A %s version cannot be %s."
                                     % (item["status"], action))
            if new_status == APPROVED:
                if parse_time(item["consent"]["expires_at"]) <= self.now():
                    raise VoiceError(E.CONSENT_EXPIRED, "Consent has expired.")
                for other in record["versions"]:
                    if other is not item and other["status"] in (APPROVED, SUSPENDED):
                        other["status"] = SUPERSEDED
            item["status"] = new_status
            item["history"].append({"at": self.now().isoformat(), "action": action,
                                    "actor": actor, "reason": reason})
            self._save(record)
            self._audit(action, faculty_id, version=item["version"], actor=actor)
            return item["version"]

    def approve(self, faculty_id, version=None, actor=None, reason=None):
        return self._transition(faculty_id, version, "approved", (PENDING,), APPROVED, actor, reason)

    def suspend(self, faculty_id, version=None, actor=None, reason=None):
        return self._transition(faculty_id, version, "suspended", (APPROVED,), SUSPENDED, actor, reason)

    def reinstate(self, faculty_id, version=None, actor=None, reason=None):
        return self._transition(faculty_id, version, "reinstated", (SUSPENDED,), APPROVED, actor, reason)

    def revoke(self, faculty_id, actor=None, reason=None):
        """Withdraw every version. Deletes reference speech and all outputs."""
        if not actor:
            raise VoiceError(E.INVALID_INPUT, "An actor is required for this action.")
        with self.store.lock():
            record = self._load(faculty_id)
            for item in record["versions"]:
                item["status"] = REVOKED
                item["revoked_all"] = True
                item["reference"] = {"purged": True}
                item["models"], item["embeddings"], item["pronunciation"] = {}, {}, {}
                item["history"].append({"at": self.now().isoformat(), "action": "revoked",
                                        "actor": actor, "reason": reason})
                self.store.remove_tree(Store.version_dir(faculty_id, item["version"]))
            self._save(record)
            self._audit("revoked", faculty_id, actor=actor)

    # -- the gate ----------------------------------------------------------
    def authorize(self, faculty_id, language, purpose, version=None):
        """Return the exact version permitted for this use, or raise VoiceError."""
        try:
            binding = self._authorize(faculty_id, language, purpose, version)
        except VoiceError as error:
            self._audit("authorization_refused", faculty_id, code=error.code,
                        language=language, purpose=purpose, version=version)
            raise
        return binding

    def _authorize(self, faculty_id, language, purpose, version):
        if purpose not in SCOPE_FOR_PURPOSE:
            raise VoiceError(E.INVALID_INPUT, "Unknown purpose.")
        record = self._load(faculty_id)
        versions = record["versions"]
        allowed = (APPROVED, PENDING) if purpose == "preview" else (APPROVED,)
        if version is None:
            usable = [v for v in versions if v["status"] in allowed]
            item = usable[-1] if usable else (versions[-1] if versions else None)
        else:
            item = self._version(record, version)
        if item is None:
            raise VoiceError(E.NO_APPROVED_PROFILE, "No voice has been enrolled.", review=True)
        status = item["status"]
        if status == REVOKED:
            raise VoiceError(E.PROFILE_REVOKED, "This voice profile was revoked.")
        if status == SUSPENDED:
            raise VoiceError(E.PROFILE_SUSPENDED, "This voice profile is suspended.")
        if status == SUPERSEDED:
            raise VoiceError(E.VERSION_SUPERSEDED, "A newer profile version replaced this one.")
        if status not in allowed:
            raise VoiceError(E.NO_APPROVED_PROFILE, "The voice profile is not approved for "
                             "lecture use.", review=True)
        if parse_time(item["consent"]["expires_at"]) <= self.now():
            raise VoiceError(E.CONSENT_EXPIRED, "Consent for this voice has expired.")
        if SCOPE_FOR_PURPOSE[purpose] not in item["usage_scope"]:
            raise VoiceError(E.SCOPE_NOT_PERMITTED, "Consent does not cover this use.")
        if language not in item["approved_languages"]:
            raise VoiceError(E.LANGUAGE_NOT_APPROVED, "Consent does not cover this language.")
        return {"faculty_id": faculty_id, "version": item["version"], "language": language,
                "purpose": purpose, "reference_sha256": item["reference"]["sha256"]}

    def version_record(self, faculty_id, version):
        return self._version(self._load(faculty_id), version)
