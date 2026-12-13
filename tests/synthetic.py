"""Generate small synthetic media with ffmpeg. No real recordings.

Files are written to a temporary directory supplied by the caller and are
never committed. Test patterns and sine tones only.
"""
import shutil
import subprocess

FPS = 30
TOTAL_FRAMES = 90  # three seconds of source frames


def available():
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def kept_frames():
    """Source frame numbers kept by the variable-timing fixture.

    Half a second at full rate, then one frame in five (long holds such as a
    static slide), with a full-rate burst from 2.0 s (such as fast writing).
    """
    return [n for n in range(TOTAL_FRAMES) if n < 15 or n % 5 == 0 or 60 <= n <= 70]


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, capture_output=True)


def _inputs(audio_offset):
    return ["-f", "lavfi", "-i", "testsrc2=size=160x120:rate=%d:duration=3" % FPS,
            "-itsoffset", str(audio_offset),
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=2",
            "-map", "0:v", "-map", "1:a"]


def make_vfr(path, audio_codec="aac", audio_offset=0.5):
    """Variable frame timing, B-frames and late-starting audio."""
    _ffmpeg(*_inputs(audio_offset),
            "-vf", "select='lt(n,15)+not(mod(n,5))+between(n,60,70)'",
            "-fps_mode", "vfr", "-c:v", "libx264", "-bf", "2", "-pix_fmt", "yuv420p",
            "-c:a", audio_codec, str(path))


def make_cfr(path):
    _ffmpeg(*_inputs(0), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path))


def remux(source, target):
    """Copy streams into another container without re-encoding."""
    _ffmpeg("-i", str(source), "-c", "copy", str(target))


# Audio fixtures: silence with one millisecond clicks at known times.
CLICKS_MS = (250, 1250, 2000)
_VIDEO = "testsrc2=size=160x120:rate=%d:duration=3" % FPS


def _clicks(sample_rate=48000, stereo=False):
    expr = "0.9*(%s)" % "+".join(
        "between(t,%.3f,%.3f)" % (ms / 1000, ms / 1000 + 0.001) for ms in CLICKS_MS)
    if stereo:
        expr = expr + "|" + expr
    return "aevalsrc='%s':s=%d:d=2.5" % (expr, sample_rate)


def make_click_video(path, audio_offset=0.0, video_offset=0.0, audio_codec="aac",
                     extra=()):
    """Test pattern plus clicks. Offsets delay a stream on the container clock."""
    _ffmpeg("-itsoffset", str(video_offset), "-f", "lavfi", "-i", _VIDEO,
            "-itsoffset", str(audio_offset), "-f", "lavfi", "-i", _clicks(),
            "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", audio_codec, *extra, str(path))


def make_click_audio(path, audio_filter=None, stereo=False, sample_rate=48000, extra=(),
                     audio_codec="pcm_s16le"):
    """Audio-only clicks, optionally filtered, for gap and negative-start cases."""
    args = ["-f", "lavfi", "-i", _clicks(sample_rate, stereo)]
    if audio_filter:
        args += ["-af", audio_filter]
    _ffmpeg(*args, "-c:a", audio_codec, *extra, str(path))


def click_onsets_ms(wav_path):
    """Times in ms where the signal first crosses half of its peak."""
    import array
    import wave
    with wave.open(str(wav_path), "rb") as handle:
        rate = handle.getframerate()
        data = array.array("h", handle.readframes(handle.getnframes()))
    threshold = max(abs(x) for x in data) / 2
    onsets, index = [], 0
    while index < len(data):
        if abs(data[index]) > threshold:
            onsets.append(index * 1000 / rate)
            index += rate // 4
        else:
            index += 1
    return onsets
