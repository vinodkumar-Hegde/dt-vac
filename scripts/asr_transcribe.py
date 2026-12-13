"""Transcribe a WAV with faster-whisper and align words with WhisperX.

Run with the ASR environment's interpreter (dtvox.transcribe does this):
    python asr_transcribe.py audio.wav --model small --language en
Prints one JSON object. Times are seconds from the start of the WAV.
Everything runs on this machine.
"""
import argparse
import contextlib
import importlib.metadata
import json
import os
import sys
import warnings


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("audio")
    parser.add_argument("--model", default="small")
    parser.add_argument("--language", default="en")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--batch-size", type=int, default=8)
    args = parser.parse_args(argv)
    warnings.filterwarnings("ignore")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    with contextlib.redirect_stdout(sys.stderr):  # libraries print progress to stdout
        import whisperx
        audio = whisperx.load_audio(args.audio)
        model = whisperx.load_model(args.model, device=args.device,
                                    compute_type=args.compute_type, language=args.language)
        result = model.transcribe(audio, batch_size=args.batch_size, language=args.language)
        del model
        aligner, metadata = whisperx.load_align_model(language_code=args.language,
                                                      device=args.device)
        aligned = whisperx.align(result["segments"], aligner, metadata, audio, args.device,
                                 return_char_alignments=False)
    logprobs = [s.get("avg_logprob") for s in result["segments"]]
    segments = []
    for index, segment in enumerate(aligned["segments"]):
        words = [{"word": w["word"],
                  "start": float(w["start"]) if "start" in w else None,
                  "end": float(w["end"]) if "end" in w else None,
                  "score": float(w["score"]) if "score" in w else None}
                 for w in segment.get("words", [])]
        segments.append({"start": float(segment["start"]), "end": float(segment["end"]),
                         "text": segment["text"].strip(), "words": words,
                         "avg_logprob": logprobs[index] if index < len(logprobs) else None})
    versions = {name: importlib.metadata.version(name)
                for name in ("faster-whisper", "whisperx", "ctranslate2", "torch")}
    json.dump({"language": args.language, "model": args.model, "align_model": metadata.get("type"),
               "device": args.device, "compute_type": args.compute_type,
               "duration_s": len(audio) / 16000.0, "segments": segments, "versions": versions},
              sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
