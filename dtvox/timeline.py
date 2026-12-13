"""Exact timestamp arithmetic on the container presentation clock.

The DT-VOX timeline is the source container's own presentation clock: a time is
pts * time_base seconds, exactly as a player would present it. Nothing is rebased
to zero, resampled to a nominal frame rate or shifted between streams, so stream
start offsets and variable frame timing survive. Ticks and time bases stay exact
(int and Fraction). Integer milliseconds are derived only at the edges.
"""
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from statistics import median


def parse_fraction(text):
    """Parse ffprobe values such as '1/15360', '30000/1001' or '0.436000'.

    Returns None for missing or undefined values such as 'N/A' and '0/0'.
    """
    if text is None:
        return None
    if isinstance(text, (int, Fraction)):
        return Fraction(text)
    text = str(text).strip()
    if not text or text == "N/A":
        return None
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError):
        return None


def round_half_up(value):
    """Round a Fraction to the nearest integer, halves away from negative infinity."""
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def ceil_fraction(value):
    return -((-value.numerator) // value.denominator)


def seconds_to_ms(seconds):
    return None if seconds is None else round_half_up(seconds * 1000)


def ticks_to_ms(ticks, time_base):
    return round_half_up(Fraction(ticks) * time_base * 1000)


def stream_local_to_timeline_ms(local_ms, stream_start):
    """Map a time measured from a stream's first sample onto the timeline.

    Audio extracted to a headerless file loses its container start time. A word
    found at local_ms in that extract happened at stream start + local_ms.
    stream_start is the stream's exact start in seconds (Fraction).
    """
    return round_half_up(stream_start * 1000 + local_ms)


@dataclass(frozen=True)
class FrameTimeline:
    """Presentation times of one video stream, in presentation order."""

    stream_index: int
    time_base: Fraction
    pts: tuple  # ticks, strictly increasing
    last_duration: int  # ticks the final frame stays on screen, 0 if unknown
    dropped_missing_pts: int = 0
    dropped_discard: int = 0
    dropped_duplicate_pts: int = 0

    def __len__(self):
        return len(self.pts)

    def frame_time(self, index):
        """Exact presentation time of a frame in seconds."""
        return self.pts[index] * self.time_base

    def frame_start_ms(self, index):
        """First whole millisecond at which the frame is on screen.

        Rounded up so that frame_at_ms(frame_start_ms(i)) == i whenever the
        frame is displayed for at least one millisecond.
        """
        return ceil_fraction(self.frame_time(index) * 1000)

    @property
    def end_time(self):
        """Exact time at which the final frame stops being presented."""
        return (self.pts[-1] + self.last_duration) * self.time_base

    def frame_at_ms(self, ms):
        """Index of the frame on screen at a timeline millisecond, else None."""
        if not self.pts:
            return None
        ticks = Fraction(ms, 1000) / self.time_base
        if ticks < self.pts[0] or ticks >= self.pts[-1] + max(self.last_duration, 1):
            return None
        return bisect_right(self.pts, ticks) - 1

    def deltas(self):
        return [b - a for a, b in zip(self.pts, self.pts[1:])]

    def stats(self):
        """Summarise frame spacing. 'variable' means frame index cannot be
        converted to time with a single frame rate."""
        deltas = self.deltas()
        to_ms = lambda ticks: float(round(Fraction(ticks) * self.time_base * 1000, 3))
        result = {
            "frame_count": len(self.pts),
            "first_frame_ms": self.frame_start_ms(0) if self.pts else None,
            "end_ms": seconds_to_ms(self.end_time) if self.pts else None,
            "timing": "unknown",
        }
        if not deltas:
            return result
        low, high = min(deltas), max(deltas)
        # A coarse time base (Matroska uses 1 ms) quantises constant frame rates
        # into deltas that differ by one tick. That is not variable timing.
        result.update(
            timing="variable" if high - low > 1 else "constant",
            min_delta_ms=to_ms(low),
            median_delta_ms=to_ms(median(deltas)),
            max_delta_ms=to_ms(high),
            distinct_deltas=len(set(deltas)),
            longest_hold_frame=deltas.index(high),
        )
        return result


def build_frame_timeline(packets, stream_index, time_base, fallback_duration=0):
    """Build a FrameTimeline from ffprobe packet dicts.

    Packets arrive in decode order, which differs from presentation order when
    the codec uses B-frames, so they are sorted by pts. Packets without a pts
    and packets flagged for discard (trimmed by an edit list) are not presented
    and are counted, not kept. fallback_duration is used for the last frame
    when its packet carries no duration.
    """
    missing = discard = 0
    seen = {}
    for packet in packets:
        if packet.get("stream_index", stream_index) != stream_index:
            continue
        pts = packet.get("pts")
        if not isinstance(pts, int):
            missing += 1
            continue
        if "D" in str(packet.get("flags", "")):
            discard += 1
            continue
        duration = packet.get("duration")
        duration = duration if isinstance(duration, int) and duration > 0 else 0
        seen.setdefault(pts, []).append(duration)
    ordered = tuple(sorted(seen))
    duplicates = sum(len(v) - 1 for v in seen.values())
    last = 0
    if ordered:
        last = seen[ordered[-1]][0]
        if not last and len(ordered) > 1:
            last = int(median(b - a for a, b in zip(ordered, ordered[1:])))
        if not last:
            last = fallback_duration
    return FrameTimeline(
        stream_index=stream_index,
        time_base=time_base,
        pts=ordered,
        last_duration=last,
        dropped_missing_pts=missing,
        dropped_discard=discard,
        dropped_duplicate_pts=duplicates,
    )
