"""Choose the voice for an uploaded lecture from trusted metadata.

The faculty id comes from the upload record, not from the audio. Audio is used
only to confirm that the speaker matches the enrolled reference. Anything
missing, ambiguous or mismatched goes to a person. No nearest voice is chosen.
"""
import os
import shutil
import tempfile

from ..audio import AudioError, extract_audio
from . import errors as E
from . import quality
from .errors import VoiceError
from .store import Store


class SpeakerVerifier:
    """Scores whether two recordings are the same speaker, 0 to 1."""

    name = "abstract"
    threshold = 0.5
    is_test_double = False

    def score(self, reference_path, candidate_path):
        raise NotImplementedError


class ZeroCrossingTestVerifier(SpeakerVerifier):
    """TEST DOUBLE. Compares zero-crossing rates of two WAV files.

    Enough to tell synthetic tones apart in tests. It is not speaker
    verification and must not be used on real speech.
    """

    name = "test-zero-crossing"
    threshold = 0.9
    is_test_double = True

    @staticmethod
    def _rate(path):
        """Zero crossings per second of voiced signal."""
        rate, samples = quality.read_wav(path)
        loud = [x for x in samples if abs(x) > 500]
        crossings = sum(1 for a, b in zip(loud, loud[1:]) if (a < 0) != (b < 0))
        return crossings * rate / max(len(loud), 1)

    def score(self, reference_path, candidate_path):
        a, b = self._rate(reference_path), self._rate(candidate_path)
        return 1 - abs(a - b) / max(a, b, 1e-9)


def verify(verifier, reference_path, candidate_path):
    """Score details from any verifier: at least {'score': float}."""
    if hasattr(verifier, "compare"):
        return verifier.compare(reference_path, candidate_path)
    return {"score": round(verifier.score(reference_path, candidate_path), 4)}


def get_verifier(name):
    if name in (None, "", "none"):
        return None
    if name == ZeroCrossingTestVerifier.name:
        return ZeroCrossingTestVerifier()
    from .speaker import Zonos3SpeakerVerifier
    if name == Zonos3SpeakerVerifier.name:
        return Zonos3SpeakerVerifier()
    raise VoiceError(E.INVALID_INPUT, "Unknown speaker verifier '%s'." % name)


VERIFIERS = ("test-zero-crossing", "zonos3-ownmect-s2")


def _review(registry, lecture_id, code, message, **fields):
    registry._audit("lecture_review", fields.get("faculty_id") or "-", code=code,
                    lecture_id=lecture_id)
    return dict(decision="review", reason=code, message=message, lecture_id=lecture_id, **fields)


def route_upload(registry, metadata, media_path=None, verifier=None,
                 allow_unverified_speaker=False):
    """Return {'decision': 'bound', ...} or {'decision': 'review', 'reason': code}."""
    lecture_id = metadata.get("lecture_id")
    ids = metadata.get("faculty_ids")
    if ids is None:
        ids = [metadata["faculty_id"]] if metadata.get("faculty_id") else []
    ids = list(dict.fromkeys(ids))
    languages = list(dict.fromkeys(metadata.get("languages") or []))
    if not ids:
        return _review(registry, lecture_id, E.MISSING_FACULTY_ID,
                       "The upload has no faculty id.")
    if len(ids) > 1:
        return _review(registry, lecture_id, E.AMBIGUOUS_FACULTY,
                       "The upload lists more than one faculty.")
    if not languages:
        return _review(registry, lecture_id, E.INVALID_INPUT, "No target languages given.")
    faculty_id = ids[0]
    bindings = []
    for language in languages:
        try:
            bindings.append(registry.authorize(faculty_id, language, "lecture"))
        except VoiceError as error:
            return _review(registry, lecture_id, error.code, str(error),
                           faculty_id=faculty_id, language=language)
    version = bindings[0]["version"]
    speaker = {"checked": False}
    if verifier is not None and media_path is not None:
        work = tempfile.mkdtemp(prefix="dtvox-verify-")
        try:
            candidate = os.path.join(work, "lecture.wav")
            try:
                extract_audio(media_path, candidate)
            except AudioError as error:
                return _review(registry, lecture_id, E.INVALID_INPUT, str(error),
                               faculty_id=faculty_id)
            reference = Store.blob_path(faculty_id, version, "reference.wav")
            try:
                with registry.store.decrypted(reference, ".wav") as reference_path:
                    detail = verify(verifier, reference_path, candidate)
            except VoiceError as error:
                return _review(registry, lecture_id, error.code, str(error),
                               faculty_id=faculty_id)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        score = detail["score"]
        speaker = dict(detail, checked=True, verifier=verifier.name,
                       threshold=verifier.threshold, test_double=verifier.is_test_double)
        if not detail.get("consistent", True):
            return _review(registry, lecture_id, E.MULTIPLE_SPEAKERS,
                           "Parts of the lecture do not sound like one speaker.",
                           faculty_id=faculty_id, speaker=speaker)
        if score < verifier.threshold:
            return _review(registry, lecture_id, E.SPEAKER_MISMATCH,
                           "The lecture speaker does not match the enrolled voice.",
                           faculty_id=faculty_id, speaker=speaker)
    elif not allow_unverified_speaker:
        return _review(registry, lecture_id, E.SPEAKER_UNVERIFIED,
                       "The speaker could not be checked against the enrolled voice.",
                       faculty_id=faculty_id)
    registry._audit("lecture_bound", faculty_id, version=version, lecture_id=lecture_id,
                    speaker_checked=speaker["checked"])
    return {"decision": "bound", "lecture_id": lecture_id, "faculty_id": faculty_id,
            "version": version, "languages": languages, "speaker": speaker}
