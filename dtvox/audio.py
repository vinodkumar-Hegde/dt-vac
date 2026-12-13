"""Extract mono speech audio that stays on the DT-VOX timeline.

    python3 -m dtvox.audio lecture.mp4 --out outputs/lecture.wav

The WAV is written so that a time measured in it is a timeline time:

    timeline_ms = origin_ms + wav_ms

origin_ms is 0 unless the audio starts very late in the container. ffmpeg keeps
the source timestamps (-copyts) and the resampler pads or trims to them
(aresample async=1:first_pts=0). This means a late audio start becomes leading
silence, encoder priming is not counted as lecture time, audio before zero is
trimmed, and a gap in the audio timestamps becomes silence instead of pulling
every later word earlier. Speech is never stretched or squeezed.

The source file is only read. The WAV and its JSON sidecar are private outputs.
"""
import argparse
import json
import os
import shutil
import sys
import wave

from . import log, safeio
from .probe import ProbeError, _run, _stream_start, probe_container
from .timeline import parse_fraction, seconds_to_ms

SCHEMA = "dtvox.audio/1"
SAMPLE_RATE = 16000  # what faster-whisper and WhisperX expect
MAX_LEADING_SILENCE_MS = 30000
logger = log.get_logger("audio")


class AudioError(RuntimeError):
    pass


def pick_audio_stream(streams, stream_index=None):
    """The lecture speech: the requested stream, else the first default audio."""
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if stream_index is not None:
        for stream in audio:
            if stream.get("index") == stream_index:
                return stream
        raise AudioError("Stream %s is not an audio stream" % stream_index)
    if not audio:
        raise AudioError("No audio stream found")
    defaults = [s for s in audio if (s.get("disposition") or {}).get("default")]
    return (defaults or audio)[0]


def choose_origin_ms(start_ms, max_leading_silence_ms=MAX_LEADING_SILENCE_MS):
    """Timeline time of the first WAV sample.

    Zero keeps WAV time equal to timeline time. Only when that would write more
    leading silence than allowed is the origin moved, to a whole second.
    """
    if start_ms is None or start_ms <= max_leading_silence_ms:
        return 0
    return (start_ms // 1000) * 1000


def wav_to_timeline_ms(wav_ms, origin_ms):
    return origin_ms + wav_ms


def build_command(source, target, stream_index, origin_ms, sample_rate=SAMPLE_RATE,
                  ffmpeg="ffmpeg"):
    filters = []
    if origin_ms:
        filters.append("asetpts=PTS-%d/TB" % (origin_ms // 1000))
    filters.append("aresample=%d:async=1:first_pts=0" % sample_rate)
    return [ffmpeg, "-v", "error", "-nostdin", "-y", "-copyts", "-i", os.fspath(source),
            "-map", "0:%d" % stream_index, "-vn", "-sn", "-dn", "-ac", "1",
            "-af", ",".join(filters), "-c:a", "pcm_s16le",
            "-map_metadata", "-1", "-fflags", "+bitexact", "-f", "wav", os.fspath(target)]


def extract_audio(source, target, stream_index=None, sample_rate=SAMPLE_RATE,
                  max_leading_silence_ms=MAX_LEADING_SILENCE_MS, overwrite=False,
                  ffmpeg="ffmpeg", ffprobe="ffprobe", sidecar=None):
    """Write a mono 16-bit WAV on the timeline and return its description.

    sidecar, when given, receives the description as JSON. Both output paths
    are validated before any processing, and both appear only if the whole
    extraction succeeds.
    """
    source, target = os.fspath(source), os.fspath(target)
    name = os.path.basename(source)
    if not os.path.isfile(source):
        raise AudioError("Input is not a file: " + name)
    outputs = [target] + ([os.fspath(sidecar)] if sidecar else [])
    try:
        safeio.check_outputs(source, outputs, overwrite)
    except safeio.OutputPathError as error:
        raise AudioError(str(error)) from None
    if shutil.which(ffmpeg) is None or shutil.which(ffprobe) is None:
        raise AudioError("ffmpeg and ffprobe are required. Install FFmpeg and retry.")

    logger.info("audio_extract_started", extra={"file": name})
    try:
        with safeio.staged(outputs) as temporaries:
            container = probe_container(source, ffprobe)
            stream = pick_audio_stream(container.get("streams") or [], stream_index)
            start = _stream_start(stream, parse_fraction(stream.get("time_base")))
            start_ms = seconds_to_ms(start)
            origin_ms = choose_origin_ms(start_ms, max_leading_silence_ms)
            _run(build_command(source, temporaries[0], stream["index"], origin_ms,
                               sample_rate, ffmpeg), timeout=7200)
            with wave.open(temporaries[0], "rb") as handle:
                samples, rate, channels = (handle.getnframes(), handle.getframerate(),
                                           handle.getnchannels())
            if rate != sample_rate or channels != 1 or samples == 0:
                raise AudioError("Unexpected WAV written: %d Hz, %d channels, %d samples"
                                 % (rate, channels, samples))
            result = {
                "schema": SCHEMA,
                "source": {"name": name, "stream_index": stream["index"],
                           "codec": stream.get("codec_name"),
                           "sample_rate": (int(stream["sample_rate"])
                                           if stream.get("sample_rate") else None),
                           "channels": stream.get("channels"), "start_ms": start_ms},
                "wav": {"name": os.path.basename(target), "sample_rate": rate,
                        "channels": channels, "samples": samples,
                        "duration_ms": samples * 1000 // rate},
                "origin_ms": origin_ms,
                "mapping": "timeline_ms = origin_ms + wav_ms",
                "end_ms": origin_ms + samples * 1000 // rate,
            }
            if sidecar:
                with open(temporaries[1], "w", encoding="utf-8") as handle:
                    json.dump(result, handle, indent=2)
                    handle.write("\n")
    except (ProbeError, safeio.OutputPathError, wave.Error, OSError) as error:
        raise AudioError(str(error)) from None
    logger.info("audio_extract_finished", extra={
        "file": name, "stream_index": stream["index"], "source_start_ms": start_ms,
        "origin_ms": origin_ms, "duration_ms": result["wav"]["duration_ms"]})
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m dtvox.audio",
        description="Extract mono 16 kHz audio aligned to the source timeline.")
    parser.add_argument("input")
    parser.add_argument("--out", required=True, help="WAV to write. A .json sidecar is added.")
    parser.add_argument("--stream", type=int, help="audio stream index, default first default")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    log.configure(args.log_level.upper())
    try:
        extract_audio(args.input, args.out, args.stream, overwrite=args.overwrite,
                      sidecar=args.out + ".json")
    except AudioError as error:
        logger.error("audio_extract_failed", extra={"reason": str(error)})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
