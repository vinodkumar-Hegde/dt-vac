# DT-VOX handoff
Bootstrap includes the plan and synthetic timing checks only. No real recordings processed or models installed.
Next Claude task on claude/m1-probe — implement local ffprobe stream inventory and timestamp normalization with synthetic variable frame rate fixtures. No uploads.
Next Codex task on codex/m1-events — add JSONL event validation and tests for silent writing, delayed explanations, and overlapping events. Coordinate field names through PLAN.md.
M0 private annotations are pending. Use synthetic fixtures until available.
After each change log branch, files, test command, result, limitations and next task here. Share commit SHA in the PR.

## 2026-12-13 — Claude — claude/m1-probe — ffprobe inventory and timestamp normalization
Status: complete, awaiting review. Synthetic data only. No real recordings, models, uploads or network use.

Files
- dtvox/timeline.py — exact tick and Fraction arithmetic, FrameTimeline, time to frame lookup, audio offset helper.
- dtvox/probe.py — ffprobe calls, inventory builder (schema dtvox.probe/1), warnings, CLI `python3 -m dtvox.probe`.
- dtvox/log.py — JSON lines logging on stderr.
- tests/synthetic.py, tests/test_timeline.py, tests/test_probe.py, tests/__init__.py.
- README.md — setup and usage. PLAN.md and timing.py unchanged.

Test command and measured result
- `python3 -m unittest discover -s tests -v` — 30 tests, all pass, about 1.5 s. macOS arm64, Python 3.13.12, FFmpeg 9.0.2. 8 of them need ffmpeg and skip without it.
- Synthetic variable frame rate H.264 clip with B-frames (38 frames, spacing 33.3 to 166.7 ms): every frame time recovered exactly from MP4, within 1 ms after remux to MKV. Source file hash unchanged after probing.

Decisions
- Clock: the timeline is the container presentation clock, pts x time_base, not rebased to zero. Event start_ms, end_ms and source_ms should use this clock. No field names in PLAN.md were changed.
- Exactness: integer ticks and Fraction time bases internally. Integer ms only at output. frame_start_ms rounds up so that frame_at_ms(frame_start_ms(i)) == i.
- Packets, not decoded frames: packet timestamps are read without decoding and sorted by pts, because decode order differs with B-frames. This keeps a two hour lecture fast.
- Variable timing: flagged when frame spacing differs by more than one tick. One tick of jitter is treated as constant because Matroska's 1 ms time base quantises 29.97 fps into 33 and 34 ms steps.
- Offsets: each stream reports start_ms and offset_from_video_ms. Nothing is shifted.
- Dependencies: none beyond the standard library and the ffprobe CLI. PyAV and ffmpeg-python were considered from prior knowledge and not adopted: ffprobe JSON already gives what is needed, avoids compiled wheels on Mac and WSL2, and ffmpeg-python is unmaintained. No web survey of alternatives was done for this step.
- Privacy: container tags are not copied into the inventory or logs. Logs carry the base file name only. outputs/ is gitignored.

Limitations
- Tested only on synthetic H.264 with AAC or PCM in MP4 and MKV. Not yet run on a real lecture, screen recording, iPad export, MPEG-TS, or files with edit lists, rotation or multiple video tracks. Those cases raise warnings but are unverified.
- AAC encoder priming moves the reported audio start. The synthetic clip asked for 500 ms and the container reports 436 ms. Audio extraction must confirm how its first sample maps to start_ms before word alignment is trusted. PCM gave exactly 500 ms.
- Container stream duration can disagree with packet timing (2600 ms against a measured end of 2867 ms on the variable clip). Use video_timing.end_ms.
- Packet pts is trusted as presentation time. Open-GOP or damaged streams where decoded frames differ from packets are not detected. A decoded-frame cross-check can be added when OpenCV reading arrives.
- --frames output for a two hour file is a single JSON document of roughly 200k integers. Not measured yet.
- No input hash is recorded yet. M5 caching will need one.

Next
- Claude, proposed branch claude/m1-audio: extract mono 16 kHz audio with ffmpeg and prove with synthetic clicks that extracted time plus start_ms lands on the timeline within 1 ms, including the AAC priming case.
- Codex on codex/m1-events: the JSONL validator can assume ms on the clock above. Suggest rejecting end_ms < start_ms and allowing source_ms outside the start_ms to end_ms range for delayed explanations.
- M0 private annotations are still pending.
