"""Adapter for ZONOS3-Mini served on this machine.

The model runs in its own environment as a local HTTP server (MLX on Apple
Silicon, CUDA or ggml elsewhere; all expose the same v2 API). This adapter is a
small standard-library client, so the DT-VOX environment gains no model
dependencies. See docs/LOCAL_SETUP.md for starting the server.

Only loopback addresses are accepted. Reference speech is never sent to
another machine.
"""
import base64
import hashlib
import ipaddress
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import errors as E
from . import quality
from .adapters import Adapter, register
from .errors import VoiceError

MODEL_UNAVAILABLE = "model_unavailable"
MODEL_ERROR = "model_error"
# Pinned and recorded on every job. Update together with docs/MODEL_LICENSES.md.
WEIGHTS_REVISION = "Zyphra/ZONOS3-Mini@2921b8821772b0bd10a04456863d21abf9d2f283"
CODE_REVISION = "Zyphra/ZONOS3-Mini@77a3bafdeb2eb2b99d1c15d2bf3339b6062bfc74"
DEFAULT_URL = "http://127.0.0.1:1919"
LANGUAGE_CODES = {"hi": "hi", "mr": "mr", "ml": "ml", "te": "te", "ta": "ta",
                  "kn": "kn", "bn": "bn", "gu": "gu", "en": "en_us"}
SPEAKER_MODES = ("embedding", "reference")


def _require_loopback(url):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if parts.scheme != "http" or not local:
        raise VoiceError(E.INVALID_INPUT, "The speech model must be served on this machine "
                         "(http://127.0.0.1:<port>). Remote servers are not allowed.")
    return url.rstrip("/")


class Zonos3Adapter(Adapter):
    """Zero-shot speech in the reference voice. No transcript needed.

    speaker_mode 'reference' (default) continues from the encoded clip itself.
    'embedding' conditions on a speaker embedding of the clip. Measured on
    2026-12-13 with an English reference: 'embedding' mode dropped most Hindi,
    Marathi and Malayalam text, 'reference' mode kept it. See
    docs/BENCHMARKS.md. The mode is part of the revision and the cache key.
    """

    name = "zonos3-mini"
    languages = tuple(LANGUAGE_CODES)
    requires_transcript = False
    max_attempts = 3

    def __init__(self, url=None, speaker_mode=None, timeout=900):
        self.url = _require_loopback(url or os.environ.get("DTVOX_ZONOS3_URL") or DEFAULT_URL)
        self.speaker_mode = speaker_mode or os.environ.get("DTVOX_ZONOS3_SPEAKER_MODE") or "reference"
        if self.speaker_mode not in SPEAKER_MODES:
            raise VoiceError(E.INVALID_INPUT, "speaker mode must be one of: "
                             + ", ".join(SPEAKER_MODES))
        self.timeout = timeout
        self.revision = "%s;mode=%s" % (WEIGHTS_REVISION.split("@")[1][:12], self.speaker_mode)

    def _request(self, path, payload=None, timeout=None):
        request = urllib.request.Request(self.url + path)
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, data, timeout=timeout or self.timeout) as response:
                return response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            detail = error.read()[:300].decode("utf-8", "replace")
            raise VoiceError(MODEL_ERROR, "The speech model refused the request (HTTP %d): %s"
                             % (error.code, detail)) from None
        except (urllib.error.URLError, OSError) as error:
            raise VoiceError(MODEL_UNAVAILABLE, "The local speech model server is not reachable "
                             "at %s (%s). Start it first, see docs/LOCAL_SETUP.md."
                             % (self.url, getattr(error, "reason", error))) from None

    def capabilities(self):
        body, _ = self._request("/v2/capabilities", timeout=30)
        return json.loads(body)

    def health(self):
        body, _ = self._request("/v2/health", timeout=10)
        return json.loads(body).get("status") == "ok"

    @staticmethod
    def seed_for(text, language):
        """Stable seed so a repeated request reproduces the same audio."""
        digest = hashlib.sha256(("%s\x1f%s" % (language, text)).encode()).digest()
        return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF

    def _generate(self, text, language, reference, seed):
        body, headers = self._request("/v2/generate", {
            "text": text, "language": LANGUAGE_CODES[language], "stream": False,
            "format": "wav", "seed": seed, "speaker_audio_base64": reference,
            "speaker_mode": self.speaker_mode})
        if body[:4] != b"RIFF":
            raise VoiceError(MODEL_ERROR, "The speech model did not return WAV audio.")
        return body, {k.lower(): v for k, v in headers.items()}

    def synthesize(self, text, language, reference_path, reference_text, output_path):
        """Generate, retrying with the next seed when the audio is too short or
        too long to hold the text. The last attempt is kept either way and the
        job flags it for review."""
        with open(reference_path, "rb") as handle:
            reference = base64.b64encode(handle.read()).decode()
        first = self.seed_for(text, language)
        attempts = []
        for offset in range(self.max_attempts):
            seed = (first + offset) & 0x7FFFFFFF
            body, headers = self._generate(text, language, reference, seed)
            with open(output_path, "wb") as handle:
                handle.write(body)
            rate, samples = quality.read_wav(output_path)  # mono 16-bit, or refuse
            duration_ms = len(samples) * 1000 // rate
            ok = quality.plausible_duration(text, duration_ms)
            attempts.append({"seed": seed, "duration_ms": duration_ms, "plausible": ok})
            if ok:
                break
        return {"seed": attempts[-1]["seed"], "decoder": headers.get("x-decoder"),
                "speaker_mode": self.speaker_mode, "attempts": attempts,
                "weights": WEIGHTS_REVISION, "code": CODE_REVISION}


register(Zonos3Adapter.name, Zonos3Adapter)
