"""Print speaker embeddings for audio files as JSON, one list per file.

Run with the ZONOS3-Mini environment's interpreter:
    python zonos3_embed.py spk-encoder.gguf a.wav b.wav ...
dtvox.voice.speaker calls this in a subprocess, so the DT-VOX environment
needs no model packages. The encoder is loaded once per call.
"""
import json
import sys
from pathlib import Path


def main(argv):
    from zonos3_mlx.audio_io import decode_pcm
    from zonos3_mlx.models.speaker_encoder import SpeakerEncoder

    encoder = SpeakerEncoder.load(argv[0])
    vectors = []
    for path in argv[1:]:
        embedding = encoder.embed(decode_pcm(Path(path).read_bytes()))
        vectors.append([float(x) for x in embedding.reshape(-1)])
    json.dump(vectors, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
