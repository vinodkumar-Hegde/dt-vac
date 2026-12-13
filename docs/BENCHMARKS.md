# Benchmarks

Measured results only. Targets are in PLAN.md. Anything not measured is listed as such.

## Environment
Apple M4 Pro, macOS arm64, 24 GB memory as reported by `sysctl hw.memsize` (the plan assumed 32 GB), Python 3.12.11 and 3.13.12, FFmpeg 9.0.2. No GPU model run. CUDA not available on this machine. MPS not exercised because no model is installed.

## 2026-12-13 — workflow with test doubles
| Check | Result |
|---|---|
| Full suite in the project environment | 88 tests pass, 12.3 to 13.2 s |
| Full suite without `cryptography` | 58 pass, 30 voice tests skipped, 3.5 s |
| Reference preparation, 6 s source | 0.13 s |
| Reference preparation, 60 s source | 0.34 s |
| Reference preparation, 300 s source | 1.19 s |
| Enroll once, then 3 languages in 3 new processes | Same stored version and reference each time, audit log shows 1 enrollment |
| Revocation after restart | New synthesis, queued job, finished job delivery and lecture routing all refused |

Source audio for these runs is generated tones with pauses and faint noise. The speech adapter writes tones and the speaker verifier compares zero-crossing rates. Both are test doubles.

## Not measured
- Speaker similarity, naturalness, medical pronunciation, WER or CER in Hindi, Marathi or Malayalam.
- English-reference transfer into any Indian language.
- Synthesis latency, peak memory and runtime per audio minute for any speech model.
- Timing error of synthesized speech against teaching events.
- Any behaviour on real speech, real lectures, or on WSL2 with the RTX 4060.
