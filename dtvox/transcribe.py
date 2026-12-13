"""M1: English words and speech segments on the lecture timeline.

    python3 -m dtvox.transcribe lecture.mp4 --out-dir outputs/lecture

Audio is extracted with dtvox.audio, transcribed with faster-whisper and
word-aligned with WhisperX in a separate local environment, then every time is
mapped onto the lecture clock (timeline_ms = origin_ms + wav_ms). Two files
are written:

    words.jsonl     one word per line with start_ms, end_ms and alignment score
    segments.jsonl  speech units cut at pauses, the input for translation and
                    for `dtvox.voice dub`: id, start_ms, end_ms, text

Transcripts are private. Write them outside the repository or under outputs/.
Everything is machine output until a person has reviewed it.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import log, safeio
from .audio import AudioError, extract_audio

SCHEMA = "dtvox.transcript/1"
DEFAULTS = {
    "pause_ms": 450,          # a silence this long ends a segment
    "sentence_pause_ms": 200,  # after . ? ! a shorter silence is enough
    "max_segment_ms": 12000,  # longer runs are cut at their widest internal gap
    "min_score": 0.35,        # words aligned below this are flagged
}
logger = log.get_logger("transcribe")


class TranscribeError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def asr_python(environ=os.environ):
    return environ.get("DTVOX_ASR_PYTHON") or os.path.join(
        os.path.expanduser("~"), ".dtvox", "envs", "asr", "bin", "python")


def run_asr(wav, model="small", language="en", device="cpu", compute_type="int8",
            python=None, timeout=6 * 3600):
    """Run the helper in the ASR environment and return its JSON."""
    python = python or asr_python()
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "scripts", "asr_transcribe.py")
    if not os.path.isfile(python):
        raise TranscribeError("asr_unavailable", "The transcription environment is not "
                              "installed. See docs/LOCAL_SETUP.md.")
    try:
        done = subprocess.run([python, script, os.fspath(wav), "--model", model, "--language",
                               language, "--device", device, "--compute-type", compute_type],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise TranscribeError("asr_failed", "Transcription timed out.") from None
    if done.returncode != 0:
        raise TranscribeError("asr_failed", "Transcription failed: " + done.stderr.strip()[-300:])
    try:
        return json.loads(done.stdout[done.stdout.index("{"):])
    except ValueError:
        raise TranscribeError("asr_failed", "Transcription returned no result.") from None


# -- words ----------------------------------------------------------------------
def flatten_words(asr, origin_ms=0, min_score=DEFAULTS["min_score"]):
    """Words in order on the timeline. Words the aligner could not place get
    times interpolated between their neighbours and are flagged."""
    words = []
    for segment in asr.get("segments", []):
        seg_start, seg_end = segment["start"], segment["end"]
        items = segment.get("words") or []
        for position, item in enumerate(items):
            text = (item.get("word") or "").strip()
            if not text:
                continue
            words.append({"word": text, "start": item.get("start"), "end": item.get("end"),
                          "score": item.get("score"), "_bounds": (seg_start, seg_end)})
    # Fill missing times from the nearest timed neighbours inside the same ASR segment.
    for index, word in enumerate(words):
        if word["start"] is not None and word["end"] is not None:
            word["flags"] = []
            continue
        before = next((w["end"] for w in reversed(words[:index])
                       if w["end"] is not None and w["_bounds"] == word["_bounds"]),
                      word["_bounds"][0])
        after = next((w["start"] for w in words[index + 1:]
                      if w["start"] is not None and w["_bounds"] == word["_bounds"]),
                     word["_bounds"][1])
        missing = 1
        for later in words[index + 1:]:
            if later["start"] is None and later["_bounds"] == word["_bounds"]:
                missing += 1
            else:
                break
        step = max(after - before, 0.0) / missing
        word["start"], word["end"] = before, before + step
        word["flags"] = ["time_interpolated"]
    result = []
    for index, word in enumerate(words):
        flags = list(word["flags"])
        if word["score"] is not None and word["score"] < min_score:
            flags.append("low_alignment_score")
        start = origin_ms + int(round(word["start"] * 1000))
        end = max(start + 1, origin_ms + int(round(word["end"] * 1000)))
        result.append({"id": "w%05d" % (index + 1), "start_ms": start, "end_ms": end,
                       "word": word["word"],
                       "score": None if word["score"] is None else round(word["score"], 3),
                       "flags": flags})
    # Alignment can leave tiny overlaps. Keep times non-decreasing.
    for previous, current in zip(result, result[1:]):
        if current["start_ms"] < previous["start_ms"]:
            current["start_ms"] = previous["start_ms"]
            current["end_ms"] = max(current["end_ms"], current["start_ms"] + 1)
    return result


# -- segments -------------------------------------------------------------------
def _split_long(run, max_ms):
    """Cut a run at its widest internal gap until every piece is short enough."""
    if run[-1]["end_ms"] - run[0]["start_ms"] <= max_ms or len(run) < 2:
        return [run]
    gaps = [(run[i + 1]["start_ms"] - run[i]["end_ms"], i) for i in range(len(run) - 1)]
    # Prefer a real gap near the middle over the very first or last word.
    middle = (len(run) - 1) / 2
    _, cut = max(gaps, key=lambda g: (g[0], -abs(g[1] - middle)))
    return _split_long(run[:cut + 1], max_ms) + _split_long(run[cut + 1:], max_ms)


def build_segments(words, settings=None):
    """Group words into speech units bounded by pauses.

    A segment starts at its first word and ends at its last, so the gaps
    between segments are the lecturer's real pauses, which dubbing keeps
    silent.
    """
    cfg = dict(DEFAULTS, **(settings or {}))
    runs, current = [], []
    for word in words:
        if current:
            gap = word["start_ms"] - current[-1]["end_ms"]
            sentence_end = current[-1]["word"].rstrip('"\')')[-1:] in ".?!"
            if gap >= cfg["pause_ms"] or (sentence_end and gap >= cfg["sentence_pause_ms"]):
                runs.append(current)
                current = []
        current.append(word)
    if current:
        runs.append(current)
    segments = []
    for run in runs:
        for piece in _split_long(run, cfg["max_segment_ms"]):
            flags = sorted({f for w in piece for f in w["flags"]})
            scores = [w["score"] for w in piece if w["score"] is not None]
            segments.append({
                "id": "s%04d" % (len(segments) + 1),
                "start_ms": piece[0]["start_ms"], "end_ms": piece[-1]["end_ms"],
                "text": " ".join(w["word"] for w in piece),
                "words": [piece[0]["id"], piece[-1]["id"]],
                "min_score": round(min(scores), 3) if scores else None,
                "flags": flags, "review": "unreviewed"})
    for previous, current in zip(segments, segments[1:]):
        if current["start_ms"] < previous["end_ms"]:  # keep dub input valid
            previous["end_ms"] = current["start_ms"]
    return segments


# -- whole lecture ----------------------------------------------------------------
def transcribe(source, out_dir, model="small", language="en", settings=None, overwrite=False,
               device="cpu", compute_type="int8", asr=None):
    """Write words.jsonl, segments.jsonl and transcript.json into out_dir.

    asr may supply a ready ASR result (used by tests) to skip the model run.
    """
    source, out_dir = os.fspath(source), os.fspath(out_dir)
    if not os.path.isdir(out_dir):
        raise TranscribeError("invalid_output", "The output folder does not exist.")
    targets = [os.path.join(out_dir, name)
               for name in ("words.jsonl", "segments.jsonl", "transcript.json")]
    try:
        safeio.check_outputs(source, targets, overwrite)
    except safeio.OutputPathError as error:
        raise TranscribeError("invalid_output", str(error)) from None
    work = tempfile.mkdtemp(prefix="dtvox-asr-")
    try:
        wav = os.path.join(work, "audio.wav")
        try:
            audio = extract_audio(source, wav)
        except AudioError as error:
            raise TranscribeError("invalid_input", str(error)) from None
        started = time.perf_counter()
        logger.info("transcribe_started", extra={"file": os.path.basename(source),
                                                 "model": model})
        result = asr if asr is not None else run_asr(wav, model, language, device, compute_type)
        elapsed = time.perf_counter() - started
    finally:
        shutil.rmtree(work, ignore_errors=True)
    cfg = dict(DEFAULTS, **(settings or {}))
    words = flatten_words(result, audio["origin_ms"], cfg["min_score"])
    segments = build_segments(words, cfg)
    summary = {
        "schema": SCHEMA, "source": {"name": os.path.basename(source)},
        "origin_ms": audio["origin_ms"], "audio_duration_ms": audio["wav"]["duration_ms"],
        "language": language, "model": result.get("model", model),
        "align_model": result.get("align_model"), "versions": result.get("versions"),
        "device": result.get("device", device), "settings": cfg,
        "words": len(words), "segments": len(segments),
        "flagged_words": sum(1 for w in words if w["flags"]),
        "flagged_segments": sum(1 for s in segments if s["flags"]),
        "elapsed_s": round(elapsed, 2),
        "speed": (round(audio["wav"]["duration_ms"] / 1000 / elapsed, 1)
                  if asr is None and elapsed > 0 else None),
        "review": "unreviewed",
    }
    with safeio.staged(targets) as temporaries:
        for path, rows in zip(temporaries[:2], (words, segments)):
            with open(path, "w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        with open(temporaries[2], "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2)
    logger.info("transcribe_finished", extra={
        "file": os.path.basename(source), "words": len(words), "segments": len(segments),
        "flagged_segments": summary["flagged_segments"], "elapsed_s": summary["elapsed_s"]})
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m dtvox.transcribe",
        description="Transcribe a lecture into timed words and speech segments.")
    parser.add_argument("input")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--model", default="small", help="faster-whisper model name or path")
    parser.add_argument("--language", default="en")
    parser.add_argument("--pause-ms", type=int, help="silence that ends a segment, default 450")
    parser.add_argument("--max-segment-ms", type=int, help="longest segment, default 12000")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    log.configure(args.log_level.upper())
    settings = {k: v for k, v in (("pause_ms", args.pause_ms),
                                  ("max_segment_ms", args.max_segment_ms)) if v is not None}
    try:
        summary = transcribe(args.input, args.out_dir, args.model, args.language, settings,
                             args.overwrite)
    except TranscribeError as error:
        logger.error("transcribe_failed", extra={"code": error.code, "reason": str(error)})
        return 2
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
