"""Speaker verification with the ZONOS3-Mini speaker encoder.

The encoder (192-d, trained by its authors for speaker verification on
VoxCeleb2 and VoxBlink2) runs in the model's own environment through
scripts/zonos3_embed.py. Scores are cosine similarity between a clip and the
enrolled reference. The threshold comes from measured same-speaker and
different-speaker scores, see docs/BENCHMARKS.md. Audio never leaves this
machine.
"""
import json
import math
import os
import subprocess
import tempfile

from . import errors as E
from . import quality
from .errors import VoiceError
from .lecture import SpeakerVerifier

VERIFIER_UNAVAILABLE = "verifier_unavailable"
WINDOW_MS = 10000
MAX_WINDOWS = 5
MIN_SPEECH_MS = 3000


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def speech_windows(path, directory, window_ms=WINDOW_MS, max_windows=MAX_WINDOWS):
    """Cut up to max_windows speech-dense windows spread across a recording.

    A lecture is long and may hold silence, music or a second voice. Scoring
    several windows separately shows whether one voice is present throughout.
    """
    rate, samples = quality.read_wav(path)
    total_ms = len(samples) * 1000 // rate
    if total_ms <= window_ms * 1.5:
        spans = [(0, len(samples))]
    else:
        count = min(max_windows, max(1, total_ms // window_ms))
        stride = len(samples) // count
        spans = [(i * stride, min(len(samples), (i + 1) * stride)) for i in range(count)]
    paths = []
    for index, (start, end) in enumerate(spans):
        region = samples[start:end]
        try:
            a, b = quality.select_segment(rate, region, {"target_ms": window_ms})
        except VoiceError:
            continue  # no speech in this part
        clip = region[a:b]
        if quality.measure(rate, clip)["speech_ms"] < MIN_SPEECH_MS:
            continue
        target = os.path.join(directory, "window_%d.wav" % index)
        quality.write_wav(target, rate, clip)
        paths.append(target)
    return paths


class Zonos3SpeakerVerifier(SpeakerVerifier):
    name = "zonos3-ownmect-s2"
    revision = "2921b8821772"
    # Calibrated 2026-12-13, see docs/BENCHMARKS.md. At 0.60: no false accepts
    # in 12,480 English different-speaker pairs, 3.3% of same-speaker pairs
    # from different sessions rejected. Same-gender Malayalam speakers on one
    # recording setup score much closer together than that English set, which
    # is why this is well above the English equal-error point of 0.33.
    # A rejection only sends the lecture to a person. Override with
    # DTVOX_SPEAKER_THRESHOLD after calibrating on your own recordings
    # (scripts/calibrate_speaker_verifier.py).
    threshold = 0.60
    # Windows of one recording that disagree by more than this suggest more
    # than one speaker.
    max_spread = 0.35

    def __init__(self, home=None, threshold=None):
        self.home = home or os.environ.get("ZONOS3_HOME") or os.path.join(
            os.path.expanduser("~"), ".dtvox", "models", "ZONOS3-Mini")
        self.python = os.path.join(self.home, ".venv", "bin", "python")
        self.encoder = os.path.join(self.home, "servers", "ggml", "gguf", "spk-encoder.gguf")
        self.script = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "scripts", "zonos3_embed.py")
        override = threshold if threshold is not None else os.environ.get("DTVOX_SPEAKER_THRESHOLD")
        if override is not None:
            self.threshold = float(override)

    def embed(self, paths):
        if not (os.path.isfile(self.python) and os.path.isfile(self.encoder)):
            raise VoiceError(VERIFIER_UNAVAILABLE, "The speaker encoder is not installed. "
                             "See docs/LOCAL_SETUP.md.")
        try:
            done = subprocess.run([self.python, self.script, self.encoder, *paths],
                                  capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise VoiceError(VERIFIER_UNAVAILABLE, "The speaker encoder did not run: %s"
                             % error) from None
        if done.returncode != 0:
            raise VoiceError(VERIFIER_UNAVAILABLE, "The speaker encoder failed: "
                             + done.stderr.strip()[-300:])
        try:
            vectors = json.loads(done.stdout[done.stdout.index("["):])
        except ValueError:
            raise VoiceError(VERIFIER_UNAVAILABLE, "The speaker encoder returned no embeddings.") from None
        if len(vectors) != len(paths):
            raise VoiceError(VERIFIER_UNAVAILABLE, "The speaker encoder returned too few embeddings.")
        return vectors

    def compare(self, reference_path, candidate_path):
        """Score a recording against a reference. Returns details, including
        per-window scores for long recordings."""
        with tempfile.TemporaryDirectory(prefix="dtvox-spk-") as directory:
            windows = speech_windows(candidate_path, directory)
            if not windows:
                raise VoiceError(E.SPEAKER_UNVERIFIED, "No usable speech found to verify.",
                                 review=True)
            vectors = self.embed([os.fspath(reference_path)] + windows)
        scores = sorted(cosine(vectors[0], v) for v in vectors[1:])
        median = scores[len(scores) // 2]
        return {"score": round(median, 4), "windows": [round(s, 4) for s in scores],
                "consistent": scores[-1] - scores[0] <= self.max_spread,
                "threshold": self.threshold, "verifier": self.name, "revision": self.revision}

    def score(self, reference_path, candidate_path):
        return self.compare(reference_path, candidate_path)["score"]
