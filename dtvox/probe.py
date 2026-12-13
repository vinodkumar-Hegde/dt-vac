"""Local ffprobe stream inventory and timestamp normalisation.

    python3 -m dtvox.probe lecture.mp4 --out outputs/lecture.probe.json

Reads container metadata and packet timestamps only. Nothing is decoded,
re-encoded, uploaded or modified. See dtvox/timeline.py for the clock definition.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from fractions import Fraction

from . import log, safeio
from .timeline import (
    FrameTimeline,
    build_frame_timeline,
    parse_fraction,
    seconds_to_ms,
)

SCHEMA = "dtvox.probe/1"
logger = log.get_logger("probe")


class ProbeError(RuntimeError):
    pass


def _run(command, timeout):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise ProbeError("ffprobe not found. Install FFmpeg and retry.") from None
    except subprocess.TimeoutExpired:
        raise ProbeError("ffprobe timed out after %s s" % timeout) from None
    if done.returncode != 0:
        raise ProbeError("ffprobe failed: " + done.stderr.strip()[-500:])
    return done.stdout


def _run_json(command, timeout):
    try:
        return json.loads(_run(command, timeout))
    except json.JSONDecodeError as error:
        raise ProbeError("ffprobe returned invalid JSON: %s" % error) from None


def ffprobe_version(ffprobe="ffprobe"):
    words = _run([ffprobe, "-version"], 30).split()
    return words[2] if len(words) > 2 else "unknown"


def probe_container(path, ffprobe="ffprobe", timeout=300):
    """Return ffprobe's format and stream metadata for every stream."""
    return _run_json(
        [ffprobe, "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", os.fspath(path)],
        timeout,
    )


def probe_packets(path, stream_index, ffprobe="ffprobe", timeout=3600):
    """Return packet timestamps of one stream without decoding it."""
    data = _run_json(
        [ffprobe, "-v", "error", "-print_format", "json",
         "-select_streams", str(stream_index),
         "-show_entries", "packet=stream_index,pts,dts,duration,flags",
         os.fspath(path)],
        timeout,
    )
    return data.get("packets", [])


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _stream_start(stream, time_base):
    """Exact stream start in seconds. Prefer integer ticks to decimal text."""
    start_pts = stream.get("start_pts")
    if isinstance(start_pts, int) and time_base is not None:
        return start_pts * time_base
    return parse_fraction(stream.get("start_time"))


def describe_stream(stream):
    """Reduce one ffprobe stream to the fields DT-VOX relies on.

    Tags are deliberately left out. They can carry titles and names.
    """
    time_base = parse_fraction(stream.get("time_base"))
    start = _stream_start(stream, time_base)
    duration = parse_fraction(stream.get("duration"))
    disposition = stream.get("disposition") or {}
    info = {
        "index": stream.get("index"),
        "kind": stream.get("codec_type"),
        "codec": stream.get("codec_name"),
        "time_base": stream.get("time_base"),
        "start_pts": stream.get("start_pts") if isinstance(stream.get("start_pts"), int) else None,
        "start_ms": seconds_to_ms(start),
        "duration_ms": seconds_to_ms(duration),
        "default": bool(disposition.get("default")),
        "attached_pic": bool(disposition.get("attached_pic")),
    }
    if info["kind"] == "video":
        info.update(
            width=stream.get("width"),
            height=stream.get("height"),
            pix_fmt=stream.get("pix_fmt"),
            r_frame_rate=stream.get("r_frame_rate"),
            avg_frame_rate=stream.get("avg_frame_rate"),
            nb_frames=_int(stream.get("nb_frames")),
            has_b_frames=bool(stream.get("has_b_frames")),
            rotation=_rotation(stream),
        )
    elif info["kind"] == "audio":
        info.update(
            sample_rate=_int(stream.get("sample_rate")),
            channels=stream.get("channels"),
            channel_layout=stream.get("channel_layout"),
        )
    return info


def _rotation(stream):
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            return side["rotation"]
    return 0


def pick_reference_video(streams):
    """The lecture picture: first default video stream that is not cover art."""
    videos = [s for s in streams
              if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")]
    if not videos:
        return None
    defaults = [s for s in videos if (s.get("disposition") or {}).get("default")]
    return (defaults or videos)[0]


def build_inventory(container, packets=None, name=None, size_bytes=None,
                    tool_version=None, include_frames=False):
    """Combine ffprobe output into the DT-VOX inventory. Pure function.

    container is the result of probe_container. packets is the result of
    probe_packets for the reference video stream, or None to skip frame timing.
    """
    raw_streams = container.get("streams") or []
    fmt = container.get("format") or {}
    warnings = []

    def warn(code, message, **fields):
        warnings.append(dict(code=code, message=message, **fields))

    streams = [describe_stream(s) for s in raw_streams]
    reference = pick_reference_video(raw_streams)
    reference_index = reference.get("index") if reference else None
    reference_start = None
    if reference is not None:
        reference_start = _stream_start(reference, parse_fraction(reference.get("time_base")))

    for raw, info in zip(raw_streams, streams):
        start = _stream_start(raw, parse_fraction(raw.get("time_base")))
        if start is None:
            info["offset_from_video_ms"] = None
            if info["kind"] in ("video", "audio") and not info["attached_pic"]:
                warn("missing_start_time", "Stream has no start time", stream_index=info["index"])
            continue
        if start < 0:
            warn("negative_start", "Stream starts before container zero",
                 stream_index=info["index"], start_ms=info["start_ms"])
        info["offset_from_video_ms"] = (
            None if reference_start is None else seconds_to_ms(start - reference_start))
        if (info["kind"] == "audio" and info["offset_from_video_ms"]):
            warn("audio_video_offset",
                 "Audio does not start with the video. Add start_ms to times "
                 "measured in extracted audio.",
                 stream_index=info["index"], offset_ms=info["offset_from_video_ms"])

    inventory = {
        "schema": SCHEMA,
        "clock": {
            "unit": "ms",
            "definition": "container presentation time, pts * time_base, not rebased",
        },
        "file": {
            "name": name,
            "size_bytes": size_bytes,
            "format": fmt.get("format_name"),
            "start_ms": seconds_to_ms(parse_fraction(fmt.get("start_time"))),
            "duration_ms": seconds_to_ms(parse_fraction(fmt.get("duration"))),
        },
        "tool": {"ffprobe": tool_version},
        "reference_video_index": reference_index,
        "streams": streams,
        "video_timing": None,
        "warnings": warnings,
    }

    if reference is None:
        warn("no_video", "No video stream found")
        return inventory
    if sum(1 for s in streams if s["kind"] == "video" and not s["attached_pic"]) > 1:
        warn("multiple_video_streams", "More than one video stream. Check the reference.",
             reference_video_index=reference_index)
    if not any(s["kind"] == "audio" for s in streams):
        warn("no_audio", "No audio stream found")
    if _rotation(reference):
        warn("rotated_video", "Display rotation metadata present. Stored pixels are "
             "not in display orientation.", rotation=_rotation(reference))
    if packets is None:
        return inventory

    time_base = parse_fraction(reference.get("time_base"))
    if time_base is None:
        warn("missing_time_base", "Reference video has no time base")
        return inventory
    frame_rate = parse_fraction(reference.get("avg_frame_rate"))
    fallback = int(1 / (frame_rate * time_base)) if frame_rate else 0
    timeline = build_frame_timeline(packets, reference_index, time_base, fallback)
    timing = timeline.stats()
    timing["stream_index"] = reference_index
    timing["time_base"] = reference.get("time_base")
    inventory["video_timing"] = timing

    if not len(timeline):
        warn("no_frame_timestamps", "No usable video packet timestamps")
    if timeline.dropped_missing_pts:
        warn("missing_pts", "Video packets without a presentation timestamp were ignored",
             count=timeline.dropped_missing_pts)
    if timeline.dropped_duplicate_pts:
        warn("duplicate_pts", "Video packets sharing a presentation timestamp were merged",
             count=timeline.dropped_duplicate_pts)
    if timeline.dropped_discard:
        warn("discarded_packets", "Video packets trimmed by the container were ignored",
             count=timeline.dropped_discard)
    if timing["timing"] == "variable":
        warn("variable_frame_timing",
             "Frame spacing varies. Use frame timestamps, never frame index / fps.",
             min_delta_ms=timing["min_delta_ms"], max_delta_ms=timing["max_delta_ms"])
    declared = _int(reference.get("nb_frames"))
    if declared is not None and declared != len(timeline):
        warn("frame_count_mismatch", "Container frame count differs from timestamped packets",
             declared=declared, measured=len(timeline))
    if include_frames:
        inventory["frames"] = {
            "stream_index": reference_index,
            "time_base": reference.get("time_base"),
            "pts": list(timeline.pts),
            "last_duration": timeline.last_duration,
        }
    return inventory


def frame_timeline_from_inventory(inventory):
    """Rebuild the FrameTimeline saved by --frames."""
    frames = inventory["frames"]
    return FrameTimeline(
        stream_index=frames["stream_index"],
        time_base=Fraction(frames["time_base"]),
        pts=tuple(frames["pts"]),
        last_duration=frames["last_duration"],
    )


def probe(path, ffprobe="ffprobe", include_frames=False):
    """Probe a local media file and return its inventory."""
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise ProbeError("Input is not a file: " + os.path.basename(path))
    if shutil.which(ffprobe) is None:
        raise ProbeError("ffprobe not found. Install FFmpeg and retry.")
    name = os.path.basename(path)
    logger.info("probe_started", extra={"file": name})
    container = probe_container(path, ffprobe)
    reference = pick_reference_video(container.get("streams") or [])
    packets = None
    if reference is not None:
        packets = probe_packets(path, reference["index"], ffprobe)
    inventory = build_inventory(
        container, packets, name=name, size_bytes=os.path.getsize(path),
        tool_version=ffprobe_version(ffprobe), include_frames=include_frames,
    )
    for warning in inventory["warnings"]:
        logger.warning(warning["code"], extra={"file": name, **{
            k: v for k, v in warning.items() if k not in ("code", "message")}})
    timing = inventory["video_timing"] or {}
    logger.info("probe_finished", extra={
        "file": name, "streams": len(inventory["streams"]),
        "frames": timing.get("frame_count"), "timing": timing.get("timing"),
        "warnings": len(inventory["warnings"])})
    return inventory


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m dtvox.probe",
        description="Inventory streams and presentation timestamps of a local media file.")
    parser.add_argument("input")
    parser.add_argument("--out", help="write JSON here instead of stdout")
    parser.add_argument("--frames", action="store_true",
                        help="include every video frame timestamp")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe executable")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    log.configure(args.log_level.upper())
    try:
        if args.out:
            # Checked before probing: --out must never replace the recording.
            safeio.check_outputs(args.input, [args.out], overwrite=True)
        inventory = probe(args.input, args.ffprobe, args.frames)
        text = json.dumps(inventory, indent=None if args.frames else 2)
        if args.out:
            with safeio.staged([args.out]) as (temporary,):
                with open(temporary, "w", encoding="utf-8") as handle:
                    handle.write(text + "\n")
        else:
            sys.stdout.write(text + "\n")
    except (ProbeError, safeio.OutputPathError, OSError) as error:
        logger.error("probe_failed", extra={"reason": str(error)})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
