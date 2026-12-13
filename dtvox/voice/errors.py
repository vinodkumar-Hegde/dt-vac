"""Typed failures. Every refusal carries a stable code for logs, tests and APIs."""


class VoiceError(RuntimeError):
    """A voice operation was refused or failed.

    review=True means a person must decide. The system never falls back to a
    different voice.
    """

    def __init__(self, code, message, review=False):
        super().__init__(message)
        self.code = code
        self.review = review

    def as_dict(self):
        return {"error": self.code, "message": str(self), "review": self.review}


# Authorization
UNKNOWN_FACULTY = "unknown_faculty"
NO_APPROVED_PROFILE = "no_approved_profile"
PROFILE_SUSPENDED = "profile_suspended"
PROFILE_REVOKED = "profile_revoked"
CONSENT_EXPIRED = "consent_expired"
LANGUAGE_NOT_APPROVED = "language_not_approved"
SCOPE_NOT_PERMITTED = "scope_not_permitted"
VERSION_SUPERSEDED = "version_superseded"
# Lecture routing
MISSING_FACULTY_ID = "missing_faculty_id"
AMBIGUOUS_FACULTY = "ambiguous_faculty"
SPEAKER_MISMATCH = "speaker_mismatch"
SPEAKER_UNVERIFIED = "speaker_unverified"
MULTIPLE_SPEAKERS = "multiple_speakers"
# Enrollment and synthesis
INVALID_INPUT = "invalid_input"
REFERENCE_QUALITY = "reference_quality"
TRANSCRIPT_REQUIRED = "transcript_required"
LANGUAGE_UNSUPPORTED = "language_unsupported_by_model"
INVALID_TRANSITION = "invalid_transition"
STORE_ERROR = "store_error"
UNKNOWN_JOB = "unknown_job"
