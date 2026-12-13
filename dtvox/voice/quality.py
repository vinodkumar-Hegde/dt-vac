"""Measure and select reference speech using the standard library only.

Works on mono 16-bit PCM WAV. Energy based: it finds speech-like regions,
picks the densest window, trims silence and reports clipping and noise. It
cannot tell how many people are speaking. That check needs a speaker model or
a listener, and the result says so.
"""
import array
import math
import wave

from .errors import INVALID_INPUT, REFERENCE_QUALITY, VoiceError

FRAME_MS = 20
CLIP_LEVEL = 32700
DEFAULTS = {
    "target_ms": 10000,     # window handed to zero-shot models
    "min_speech_ms": 3000,
    "max_clipped_ratio": 0.001,
    "min_snr_db": 15.0,
    "pad_ms": 100,
    "step_ms": 500,
}


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise VoiceError(INVALID_INPUT, "Expected mono 16-bit PCM WAV.")
        rate = handle.getframerate()
        samples = array.array("h", handle.readframes(handle.getnframes()))
    return rate, samples


def write_wav(path, rate, samples):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())


def _db(rms):
    return 20 * math.log10(max(rms, 1.0) / 32768.0)


def frame_levels(rate, samples):
    """dBFS of each 20 ms frame."""
    size = rate * FRAME_MS // 1000
    levels = []
    for start in range(0, len(samples) - size + 1, size):
        frame = samples[start:start + size]
        levels.append(_db(math.sqrt(sum(x * x for x in frame) / size)))
    return levels


def speech_mask(levels):
    """Frames at least 10 dB above the quiet tenth of the recording."""
    if not levels:
        return [], -96.0
    ordered = sorted(levels)
    floor = ordered[len(ordered) // 10]
    threshold = max(floor + 10.0, -50.0)
    return [level > threshold for level in levels], floor


def measure(rate, samples):
    levels = frame_levels(rate, samples)
    mask, floor = speech_mask(levels)
    speech = [l for l, m in zip(levels, mask) if m]
    peak = max((abs(x) for x in samples), default=0)
    clipped = sum(1 for x in samples if abs(x) >= CLIP_LEVEL)
    speech_db = (10 * math.log10(sum(10 ** (l / 10) for l in speech) / len(speech))
                 if speech else -96.0)
    return {
        "duration_ms": len(samples) * 1000 // rate,
        "speech_ms": len(speech) * FRAME_MS,
        "speech_ratio": round(len(speech) / len(levels), 3) if levels else 0.0,
        "peak_dbfs": round(_db(peak), 1),
        "clipped_ratio": round(clipped / len(samples), 6) if samples else 0.0,
        "noise_floor_dbfs": round(floor, 1),
        "speech_level_dbfs": round(speech_db, 1),
        "snr_db": round(speech_db - floor, 1),
        "speaker_count": "not_checked",
    }


def select_segment(rate, samples, settings=None):
    """Return (start_sample, end_sample) of the best reference window."""
    cfg = dict(DEFAULTS, **(settings or {}))
    levels = frame_levels(rate, samples)
    mask, _ = speech_mask(levels)
    if not any(mask):
        raise VoiceError(REFERENCE_QUALITY, "No speech-like audio found in the reference.")
    window = min(len(mask), cfg["target_ms"] // FRAME_MS)
    step = max(1, cfg["step_ms"] // FRAME_MS)
    running = [0]
    for flag in mask:
        running.append(running[-1] + flag)
    best_start, best_score = 0, -1
    for start in range(0, len(mask) - window + 1, step):
        score = running[start + window] - running[start]
        if score > best_score:
            best_start, best_score = start, score
    first = next(i for i in range(best_start, best_start + window) if mask[i])
    last = next(i for i in range(best_start + window - 1, best_start - 1, -1) if mask[i])
    size = rate * FRAME_MS // 1000
    pad = rate * cfg["pad_ms"] // 1000
    return max(0, first * size - pad), min(len(samples), (last + 1) * size + pad)


def check(metrics, settings=None):
    """Raise when a reference is unusable. Return warnings for marginal ones."""
    cfg = dict(DEFAULTS, **(settings or {}))
    if metrics["speech_ms"] < cfg["min_speech_ms"]:
        raise VoiceError(REFERENCE_QUALITY, "Reference has %d ms of speech. At least %d ms "
                         "is required." % (metrics["speech_ms"], cfg["min_speech_ms"]))
    if metrics["clipped_ratio"] > cfg["max_clipped_ratio"]:
        raise VoiceError(REFERENCE_QUALITY, "Reference is clipped (%.2f%% of samples)."
                         % (metrics["clipped_ratio"] * 100))
    warnings = []
    if metrics["snr_db"] < cfg["min_snr_db"]:
        warnings.append("low_snr")
    if metrics["peak_dbfs"] < -20:
        warnings.append("quiet_recording")
    return warnings


# Speaking rate bounds in written characters per second, spaces excluded.
# Measured complete outputs on 2026-12-13 ran at 9 to 13. Truncated ones ran above 30.
MIN_CHARS_PER_SECOND = 4.0
MAX_CHARS_PER_SECOND = 25.0


def speaking_rate(text, duration_ms):
    characters = sum(1 for c in text if not c.isspace())
    return characters / max(duration_ms / 1000.0, 0.001)


def plausible_duration(text, duration_ms):
    """False when audio is too short or long to contain the text.

    A cheap guard against dropped or looping speech. Passing it does not show
    the words are right. That needs recognition or a listener.
    """
    return MIN_CHARS_PER_SECOND <= speaking_rate(text, duration_ms) <= MAX_CHARS_PER_SECOND
