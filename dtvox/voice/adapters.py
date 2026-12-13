"""Replaceable speech model adapters.

An adapter turns (text, language, reference speech) into a WAV. Profiles store
reference speech, not model internals, so adapters can be swapped. Anything an
adapter derives from the reference (embeddings, latents) is specific to that
adapter and revision and must not be reused by another.
"""
import hashlib
import math

from . import errors as E
from . import quality
from .errors import VoiceError


class Adapter:
    name = "abstract"
    revision = "0"
    languages = ()
    requires_transcript = False
    is_test_double = False

    def check(self, language, reference):
        if language not in self.languages:
            raise VoiceError(E.LANGUAGE_UNSUPPORTED, "Adapter %s does not support '%s'."
                             % (self.name, language))
        if self.requires_transcript and not reference.get("transcript"):
            raise VoiceError(E.TRANSCRIPT_REQUIRED, "This model needs the reference transcript. "
                             "Set it on the profile first.")

    def synthesize(self, text, language, reference_path, reference_text, output_path):
        """Write a mono 16-bit WAV to output_path. Return extra metadata."""
        raise NotImplementedError

    def release(self):
        """Free model memory."""


class ToneTestAdapter(Adapter):
    """TEST DOUBLE. Produces tones, not speech.

    It exists to exercise storage, authorization, caching and restart behaviour
    without model weights. The tone pitch is derived from the reference file so
    tests can tell two profiles apart. It says nothing about voice similarity.
    """

    name = "test-tone"
    revision = "1"
    languages = ("hi", "mr", "ml", "te", "ta", "kn", "bn", "gu", "en")
    is_test_double = True
    sample_rate = 24000

    def synthesize(self, text, language, reference_path, reference_text, output_path):
        import array
        with open(reference_path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).digest()
        base = 180 + digest[0]  # 180 to 435 Hz, fixed per reference
        samples = array.array("h")
        per_character = self.sample_rate * 60 // 1000
        for position, character in enumerate(text):
            frequency = 0 if character.isspace() else base * (1 + (ord(character) % 5) / 10)
            for n in range(per_character):
                fade = min(1.0, n / 120, (per_character - n) / 120)
                samples.append(int(9000 * fade * math.sin(
                    2 * math.pi * frequency * n / self.sample_rate)))
        quality.write_wav(output_path, self.sample_rate, samples)
        return {"test_double": True, "base_hz": base}


_FACTORIES = {"test-tone": ToneTestAdapter}


def register(name, factory):
    _FACTORIES[name] = factory


def available():
    return sorted(_FACTORIES)


def get_adapter(name):
    try:
        factory = _FACTORIES[name]
    except KeyError:
        raise VoiceError(E.INVALID_INPUT, "Unknown adapter '%s'. Available: %s"
                         % (name, ", ".join(available()))) from None
    return factory()
