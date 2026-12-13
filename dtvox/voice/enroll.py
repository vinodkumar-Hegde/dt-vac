"""Turn one authorized recording into stored reference speech.

Accepts audio or video. Audio is extracted with dtvox.audio so the media clock
handling stays in one place, then the cleanest speech window is selected,
trimmed and measured. Nothing is trained. The stored clip and its transcript
are what zero-shot models reuse on every later run.
"""
import os
import shutil
import subprocess
import tempfile

from ..audio import AudioError, extract_audio
from . import errors as E
from . import quality
from .errors import VoiceError

REFERENCE_SAMPLE_RATE = 24000


def _denoise(source, target, ffmpeg="ffmpeg"):
    done = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", source,
                           "-af", "afftdn=nf=-25", "-c:a", "pcm_s16le", target],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise VoiceError(E.INVALID_INPUT, "Denoising failed: " + done.stderr.strip()[-200:])


def prepare_reference(source, transcript=None, language="en", settings=None, denoise=False):
    """Return (wav_bytes, reference_description, preprocessing_settings)."""
    settings = dict(quality.DEFAULTS, **(settings or {}))
    work = tempfile.mkdtemp(prefix="dtvox-enroll-")
    try:
        full = os.path.join(work, "full.wav")
        try:
            extract_audio(source, full, sample_rate=REFERENCE_SAMPLE_RATE)
        except AudioError as error:
            raise VoiceError(E.INVALID_INPUT, str(error)) from None
        rate, samples = quality.read_wav(full)
        start, end = quality.select_segment(rate, samples, settings)
        segment = samples[start:end]
        metrics = quality.measure(rate, segment)
        comparison = None
        if denoise:
            raw_path, clean_path = os.path.join(work, "raw.wav"), os.path.join(work, "clean.wav")
            quality.write_wav(raw_path, rate, segment)
            _denoise(raw_path, clean_path)
            _, cleaned = quality.read_wav(clean_path)
            cleaned_metrics = quality.measure(rate, cleaned)
            comparison = {"untreated": metrics, "denoised": cleaned_metrics}
            # Denoising can damage timbre. Keep untreated speech unless it clearly helps.
            if cleaned_metrics["snr_db"] >= metrics["snr_db"] + 3:
                segment, metrics = cleaned, cleaned_metrics
                comparison["used"] = "denoised"
            else:
                comparison["used"] = "untreated"
        warnings = quality.check(metrics, settings)
        whole = quality.measure(rate, samples)
        if transcript and whole["speech_ms"] - metrics["speech_ms"] > 500:
            raise VoiceError(E.INVALID_INPUT, "The recording has more speech than the selected "
                             "%d ms reference, so the transcript would not match it. Supply a "
                             "shorter clip with its transcript, or enroll without a transcript "
                             "and set it after listening." % metrics["duration_ms"])
        final = os.path.join(work, "reference.wav")
        quality.write_wav(final, rate, segment)
        with open(final, "rb") as handle:
            data = handle.read()
        reference = {
            "sample_rate": rate, "language": language, "metrics": metrics, "warnings": warnings,
            "transcript": transcript.strip() if transcript else None,
            "transcript_status": "provided" if transcript else "missing",
            "selected_from_ms": start * 1000 // rate, "selected_to_ms": end * 1000 // rate,
            "source_duration_ms": whole["duration_ms"], "denoise_comparison": comparison,
        }
        return data, reference, {"sample_rate": rate, "selection": settings,
                                 "denoise": bool(comparison and comparison["used"] == "denoised")}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def enroll(registry, faculty_id, source, languages, scope, consent, transcript=None,
           reference_language="en", settings=None, denoise=False, actor=None):
    registry.get(faculty_id)  # unknown ids fail before any audio is read
    data, reference, preprocessing = prepare_reference(
        source, transcript, reference_language, settings, denoise)
    return registry.add_version(faculty_id, data, reference, languages, scope, consent,
                                preprocessing=preprocessing, actor=actor)


def _check_same_speaker(registry, faculty_id, record, data, verifier):
    """Compare a new clip with the enrollment clip of the latest usable version."""
    from .lecture import verify
    from .store import Store
    usable = [v for v in record["versions"] if v["status"] in ("approved", "pending")]
    if not usable:
        raise VoiceError(E.NO_APPROVED_PROFILE, "No version to compare the clip with.")
    base = usable[-1]
    work = tempfile.mkdtemp(prefix="dtvox-clip-")
    try:
        candidate = os.path.join(work, "clip.wav")
        with open(candidate, "wb") as handle:
            handle.write(data)
        path = Store.blob_path(faculty_id, base["version"], base["reference"]["file"])
        with registry.store.decrypted(path, ".wav") as reference_path:
            detail = verify(verifier, reference_path, candidate)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    detail.update(verifier=verifier.name, threshold=verifier.threshold,
                  match=detail["score"] >= verifier.threshold)
    return detail


def add_reference(registry, faculty_id, source, language, version=None, new_version=False,
                  transcript=None, settings=None, denoise=False, actor=None, verifier=None,
                  allow_speaker_mismatch=False):
    """Add a clip of the same person in another language. Returns the version.

    With new_version the approved version's clips and consent are carried
    into a new pending version first. That version then needs approval.
    """
    record = registry.get(faculty_id)
    data, reference, _ = prepare_reference(source, transcript, language, settings, denoise)
    speaker_match = None
    if verifier is not None:
        detail = _check_same_speaker(registry, faculty_id, record, data, verifier)
        if not detail["match"] and not allow_speaker_mismatch:
            registry._audit("reference_refused", faculty_id, code=E.SPEAKER_MISMATCH,
                            language=language, actor=actor)
            raise VoiceError(E.SPEAKER_MISMATCH, "The clip does not match the enrolled voice "
                             "(score %.2f, threshold %.2f)." % (detail["score"],
                                                               detail["threshold"]), review=True)
        speaker_match = dict(detail, overridden=not detail["match"])
    if new_version:
        version = registry.derive_version(faculty_id, version, actor=actor)
    elif version is None:
        pending = [v["version"] for v in record["versions"] if v["status"] == "pending"]
        if not pending:
            raise VoiceError(E.INVALID_TRANSITION, "No pending version. Use new_version to "
                             "start one from the approved version.")
        version = pending[-1]
    registry.add_reference(faculty_id, version, data, reference, actor=actor,
                           speaker_match=speaker_match)
    return version
