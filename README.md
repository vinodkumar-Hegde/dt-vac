# DT-VOX
Local Indian-language lecture dubbing research. Start with PLAN.md and HANDOFF.md.
Run from the project root with Python 3.10 or newer.

    python3 -m unittest discover -s tests -v

## Setup
The code uses the Python standard library only. No pip packages, accounts or network access are needed.

1. Python 3.10 or newer. Check with `python3 --version`.
2. FFmpeg, which provides `ffmpeg` and `ffprobe`. macOS: `brew install ffmpeg`. Ubuntu on WSL2: `sudo apt install ffmpeg`. Check with `ffprobe -version`. Tested with FFmpeg 9.0.2 and Python 3.13 on macOS arm64.
3. Run the tests from the project root. Tests that need FFmpeg generate their own test-pattern clips in a temporary folder and are skipped when FFmpeg is missing.

## Probe a file (M1)
Inventory the streams and presentation timestamps of a local file. The input is only read.

    mkdir -p outputs
    python3 -m dtvox.probe /path/outside/checkout/lecture.mp4 --out outputs/lecture.probe.json

Add `--frames` to include every video frame timestamp. Structured JSON logs go to stderr. All times are integer milliseconds on the container's own presentation clock (pts x time_base), never rebased, so `start_ms` and `source_ms` in event JSONL can use the same clock. Use `FrameTimeline.frame_at_ms` in [dtvox/timeline.py](dtvox/timeline.py) to convert between time and frame. Never use frame index divided by frame rate. A time measured inside extracted audio needs the audio stream's `start_ms` added, see `stream_local_to_timeline_ms`.

Open the checkout in Claude Desktop Code. Ask it to read CLAUDE.md and implement the next Claude task. Give Codex a separate checkout or worktree. Fetch and review each other's commits before merging. Git does not sync chat history or uncommitted edits.
