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
