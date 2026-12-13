"""Place synthesized speech on the lecture timeline and attach it to the video.

The video is never re-encoded or re-timed. Speech segments are positioned on
the lecture's own clock (the dtvox.probe timeline, origin 0 as in dtvox.audio):
each segment starts where the original speech started. Between segments the
track is digital silence, so silent writing stays silent.

A segment that is longer than its slot may run a limited time into the pause
that follows, then may be sped up slightly, and beyond that it is left out and
flagged for a shorter translation. Speech is never cut mid-sentence and never
overlaps the next segment.
"""
import array
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import wave

from . import log, safeio
from .probe import ProbeError, frame_timeline_from_inventory, probe
from .voice import quality

SCHEMA = "dtvox.dub/1"
TRACK_RATE = 44100
DEFAULTS = {
    "min_gap_ms": 150,     # silence kept before the next segment
    # Furthest speech may run past the end of the original speech. Words at
    # the end of a segment are late by about this much, so it bounds drift
    # from the teaching they belong to. PLAN.md targets 500 ms for priority
    # concepts. Raise it only for lectures with long pauses and no marks.
    "max_overflow_ms": 1000,
    "max_tempo": 1.12,     # largest speed-up applied without review
    "lead_ms": 20,         # audio kept before the detected speech onset
    "slot_tolerance_ms": 100,
}
logger = log.get_logger("dub")


class DubError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# -- segments ------------------------------------------------------------------
def load_segments(path):
    segments = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if line.strip():
                try:
                    segments.append(json.loads(line))
                except ValueError:
                    raise DubError("invalid_segments", "Line %d is not JSON." % number) from None
    return segments


def validate_segments(segments, media_end_ms=None):
    """Segments need id, start_ms, end_ms and text, in order, without overlap."""
    if not segments:
        raise DubError("invalid_segments", "No segments given.")
    seen, previous_end = set(), None
    for position, segment in enumerate(segments):
        label = "Segment %d" % (position + 1)
        for key in ("id", "start_ms", "end_ms", "text"):
            if key not in segment:
                raise DubError("invalid_segments", "%s has no %s." % (label, key))
        if segment["id"] in seen:
            raise DubError("invalid_segments", "Duplicate segment id.")
        seen.add(segment["id"])
        start, end = segment["start_ms"], segment["end_ms"]
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (start, end)):
            raise DubError("invalid_segments", "%s times must be whole milliseconds." % label)
        if start < 0 or end <= start:
            raise DubError("invalid_segments", "%s has an empty or negative time range." % label)
        if previous_end is not None and start < previous_end:
            raise DubError("invalid_segments", "%s overlaps or precedes the one before." % label)
        if media_end_ms is not None and start >= media_end_ms:
            raise DubError("invalid_segments", "%s starts after the lecture ends." % label)
        if not isinstance(segment["text"], str) or not segment["text"].strip():
            raise DubError("invalid_segments", "%s has no text." % label)
        previous_end = end


# -- one segment ---------------------------------------------------------------
def trim_speech(source, target, lead_ms=20):
    """Cut leading and trailing silence. Returns the speech duration in ms."""
    rate, samples = quality.read_wav(source)
    levels = quality.frame_levels(rate, samples)
    # Relative to the loudest frame, so a clip with no pauses still has edges.
    loudest = max(levels, default=-96.0)
    mask = [level > max(loudest - 35.0, -50.0) for level in levels]
    if not any(mask):
        raise DubError("silent_segment", "A synthesized segment contains no speech.")
    size = rate * quality.FRAME_MS // 1000
    first = mask.index(True) * size
    last = (len(mask) - mask[::-1].index(True)) * size
    start = max(0, first - rate * lead_ms // 1000)
    clip = samples[start:min(len(samples), last + rate * lead_ms // 1000)]
    quality.write_wav(target, rate, clip)
    return len(clip) * 1000 // rate


def fit(duration_ms, start_ms, end_ms, limit_ms, settings):
    """Decide how a clip of duration_ms sits in its slot.

    limit_ms is the latest moment speech may end: the next segment's start less
    the minimum gap, or the end of the lecture. Returns (status, tempo).
    """
    limit_ms = min(limit_ms, end_ms + settings["max_overflow_ms"])
    slot, available = end_ms - start_ms, limit_ms - start_ms
    if available <= 0:
        return "review_no_room", 1.0
    if duration_ms <= slot + settings["slot_tolerance_ms"]:
        return "fits", 1.0
    if duration_ms <= available:
        return "runs_into_pause", 1.0
    tempo = duration_ms / available
    if tempo <= settings["max_tempo"]:
        return "pace_adjusted", tempo
    return "review_too_long", tempo


def _render(source, target, tempo, rate=TRACK_RATE):
    filters = "aresample=%d" % rate
    if tempo != 1.0:
        filters = "atempo=%.5f,%s" % (tempo, filters)
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", source, "-ac", "1",
                           "-af", filters, "-c:a", "pcm_s16le", target],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise DubError("render_failed", "Could not prepare a segment: " + done.stderr[-200:])
    with wave.open(target, "rb") as handle:
        return array.array("h", handle.readframes(handle.getnframes()))


# -- the track -----------------------------------------------------------------
def build_track(segments, synthesize, target, media_end_ms, settings=None, rate=TRACK_RATE):
    """Write the dub track and return its report.

    synthesize(segment, wav_path) writes speech for one segment and returns a
    dict of extra facts (job id, review flags). Raising skips nothing: errors
    propagate so a refusal such as a revoked profile stops the whole track.
    """
    settings = dict(DEFAULTS, **(settings or {}))
    validate_segments(segments, media_end_ms)
    if not os.path.isdir(os.path.dirname(os.path.abspath(target))):
        raise DubError("invalid_output", "The output folder does not exist.")
    work = tempfile.mkdtemp(prefix="dtvox-dub-")
    report, position = [], 0  # position: samples written so far
    total = media_end_ms * rate // 1000
    try:
        target = os.fspath(target)
        with safeio.staged([target]) as (temporary,), wave.open(temporary, "wb") as track:
            track.setnchannels(1)
            track.setsampwidth(2)
            track.setframerate(rate)

            def silence_until(sample):
                nonlocal position
                while position < sample:
                    count = min(sample - position, rate * 10)
                    track.writeframes(bytes(2 * count))
                    position += count

            for index, segment in enumerate(segments):
                raw = os.path.join(work, "raw.wav")
                trimmed = os.path.join(work, "trimmed.wav")
                facts = synthesize(segment, raw) or {}
                speech_ms = trim_speech(raw, trimmed, settings["lead_ms"])
                following = segments[index + 1]["start_ms"] if index + 1 < len(segments) else None
                limit = media_end_ms if following is None else following - settings["min_gap_ms"]
                status, tempo = fit(speech_ms, segment["start_ms"], segment["end_ms"], limit,
                                    settings)
                entry = {"id": segment["id"], "start_ms": segment["start_ms"],
                         "end_ms": segment["end_ms"], "speech_ms": speech_ms,
                         "status": status, "tempo": round(tempo, 4), "placed": False}
                entry.update(facts)
                if not status.startswith("review"):
                    samples = _render(trimmed, os.path.join(work, "placed.wav"), tempo, rate)
                    start = segment["start_ms"] * rate // 1000
                    cap = min(limit, segment["end_ms"] + settings["max_overflow_ms"])
                    end = min(start + len(samples), cap * rate // 1000, total)
                    silence_until(start)
                    track.writeframes(samples[:end - start].tobytes())
                    position = end
                    entry.update(placed=True, placed_start_ms=segment["start_ms"],
                                 placed_end_ms=end * 1000 // rate,
                                 overflow_ms=max(0, end * 1000 // rate - segment["end_ms"]))
                report.append(entry)
            silence_until(total)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _measure_onsets(target, report, rate)
    return summarise(report, media_end_ms, rate, settings)


def _measure_onsets(track_path, report, rate):
    """Find where speech really starts in the finished track, per segment."""
    with wave.open(os.fspath(track_path), "rb") as handle:
        for entry in report:
            if not entry["placed"]:
                continue
            window_start = max(0, entry["start_ms"] - 200)
            handle.setpos(min(handle.getnframes(), window_start * rate // 1000))
            data = array.array("h", handle.readframes(rate * 700 // 1000))
            peak = max((abs(x) for x in data), default=0)
            onset = next((i for i, x in enumerate(data) if abs(x) > max(peak * 0.1, 200)), None)
            if onset is not None:
                entry["onset_ms"] = window_start + onset * 1000 // rate
                entry["onset_error_ms"] = entry["onset_ms"] - entry["start_ms"]


def summarise(report, media_end_ms, rate, settings):
    placed = [e for e in report if e["placed"]]
    review = [e["id"] for e in report if not e["placed"]]
    flagged = [e["id"] for e in report if e.get("review_flags")]
    errors = [abs(e["onset_error_ms"]) for e in placed if "onset_error_ms" in e]
    return {
        "schema": SCHEMA,
        "track": {"sample_rate": rate, "duration_ms": media_end_ms, "origin_ms": 0},
        "settings": settings,
        "segments": report,
        "summary": {
            "segments": len(report), "placed": len(placed),
            "pace_adjusted": sum(1 for e in placed if e["status"] == "pace_adjusted"),
            "runs_into_pause": sum(1 for e in placed if e["status"] == "runs_into_pause"),
            "not_placed": review, "flagged_by_model": flagged,
            "max_onset_error_ms": max(errors) if errors else None,
            "within_500_ms": (sum(1 for e in errors if e <= 500) / len(report)) if report else 0,
            "complete": not review,
        },
    }


# -- video ---------------------------------------------------------------------
def _video_digest(path):
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", os.fspath(path),
                           "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise DubError("verify_failed", "Could not read the video stream.")
    return done.stdout.strip()


def verify_video_unchanged(source, output):
    """Compare compressed video packets and every frame time. Raise on any difference."""
    try:
        before = frame_timeline_from_inventory(probe(source, include_frames=True))
        after_inventory = probe(output, include_frames=True)
        after = frame_timeline_from_inventory(after_inventory)
    except (ProbeError, KeyError) as error:
        raise DubError("verify_failed", "Could not probe the result: %s" % error) from None
    times_before = [before.frame_time(i) for i in range(len(before))]
    times_after = [after.frame_time(i) for i in range(len(after))]
    result = {
        "video_packets_identical": _video_digest(source) == _video_digest(output),
        "frame_times_identical": times_before == times_after,
        "frames": len(before),
        "end_difference_ms": float(abs(before.end_time - after.end_time) * 1000),
        "audio_start_ms": next((s["start_ms"] for s in after_inventory["streams"]
                                if s["kind"] == "audio"), None),
    }
    if not (result["video_packets_identical"] and result["frame_times_identical"]):
        raise DubError("video_changed", "The video stream or its timing changed. Output rejected.")
    return result


def mux(video, track, target, overwrite=False):
    """Copy the video stream untouched and attach the dub track as its audio."""
    try:
        safeio.check_outputs(video, [target], overwrite)
        if safeio.same_file(track, target):
            raise safeio.OutputPathError("Output would overwrite the dub track.")
        with safeio.staged([target]) as (temporary,):
            done = subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-y", "-copyts", "-i", os.fspath(video),
                 "-i", os.fspath(track), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                 "-c:a", "aac", "-b:a", "128k", "-map_metadata", "-1",
                 "-f", "mp4" if os.fspath(target).lower().endswith((".mp4", ".m4v", ".mov"))
                 else "matroska", temporary], capture_output=True, text=True)
            if done.returncode != 0:
                raise DubError("mux_failed", "Could not write the dubbed file: "
                               + done.stderr.strip()[-200:])
            result = verify_video_unchanged(video, temporary)
    except safeio.OutputPathError as error:
        raise DubError("invalid_output", str(error)) from None
    logger.info("dub_muxed", extra={"frames": result["frames"]})
    return result


def media_end_ms(video):
    """End of the last video frame on the timeline, in whole ms."""
    try:
        timeline = frame_timeline_from_inventory(probe(video, include_frames=True))
    except (ProbeError, KeyError) as error:
        raise DubError("invalid_video", "Could not read the lecture video: %s" % error) from None
    if not len(timeline):
        raise DubError("invalid_video", "The lecture has no video frames.")
    return int(timeline.end_time * 1000)


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
