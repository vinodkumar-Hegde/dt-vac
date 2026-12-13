# Benchmarks

Measured results only. Targets are in PLAN.md. Anything not measured is listed as such.

## Environment
Apple M4 Pro, macOS arm64, 24 GB memory as reported by `sysctl hw.memsize` (the plan assumed 32 GB), Python 3.12.11 and 3.13.12, FFmpeg 9.0.2. CUDA not available on this machine. The speech model runs through MLX on the Apple GPU.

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

## 2026-12-13 — ZONOS3-Mini on the Mac (first real speech)
Setup: MLX server on 127.0.0.1, weights `Zyphra/ZONOS3-Mini@2921b88` (GGUF, quantised backbone, `keep2_plain` decoder), code `77a3baf`. Reference voice: the English female voice bundled with the model (15.5 s, 10.2 s selected at enrollment). This is not a faculty member and no person's consent was involved. Text: code-mixed sample sentences written for testing, not reviewed by native medical reviewers. One reference voice, two sentences per language.

What was run: enroll once, approve, then each synthesis as a new process through `python3 -m dtvox.voice synthesize`. Audit log for the run shows one enrollment.

| Language | Sentence | Audio | Time to generate | Ratio to real time | Attempts | Result |
|---|---|---|---|---|---|---|
| Hindi | 1 | 11.3 s | 1.95 s | 0.17 | 1 | Complete per back-transcription |
| Hindi | 2 | 11.6 s | 1.66 s | 0.14 | 1 | Complete per back-transcription |
| Marathi | 1 | 11.1 s | 1.87 s | 0.17 | 1 | Complete per back-transcription |
| Marathi | 2 | 12.3 s | 1.79 s | 0.15 | 1 | Complete per back-transcription |
| Malayalam | 1 | 13.8 s | 2.70 s | 0.20 | 2 | First attempt truncated at 3.8 s, retry plausible, content not verified |
| Malayalam | 2 | 3.6 s | 1.34 s | n/a | 3 | Failed: all three attempts truncated, flagged for review |

- Repeating an identical request returned the cached audio in 0.002 s.
- Server memory (`footprint`): 2.2 GB with the embedding path only, 5.1 GB steady with the reference encoder loaded, peak 17 GB during the first reference encoding, which also took 22 s. The machine has 24 GB.
- Disk: 6.3 GB of weights, 1.2 GB environment.

### Voice mode matters
With the same English reference and Hindi text:
- `embedding` mode: output was 2.9 to 5.7 s for an 11 s sentence and back-transcribed as unrelated English-like fragments. Marathi and Malayalam failed the same way. Transliterating English terms to Devanagari did not help.
- `reference` mode: Hindi and Marathi complete, including English terms written in Latin script.
- No voice at all: Hindi complete.
The adapter therefore defaults to `reference` mode.

### Malayalam is unstable with an English reference
The same Malayalam sentence with different seeds produced 5.7, 9.1, 15.0 and 21.3 s of audio, some cut off and some looping. Without a reference voice the same text produced plausible audio. The duration guard catches the short failures only.

### Speaker similarity (weak evidence)
Cosine similarity of 192-d embeddings from the model's own speaker encoder, against the enrolled reference:

| Audio | Similarity |
|---|---|
| Generated Hindi and Marathi (5 clips) | 0.44 to 0.53 |
| Generated Malayalam (retry that passed the guard) | 0.35 |
| Generated English, same reference | 0.53 to 0.57 |
| Two other bundled voices | 0.12 to 0.14 |
| Hindi generated with no reference voice | 0.15 |

By this measure Hindi and Marathi keep about as much of the voice as English generation does. The encoder is part of the same model family, so this is not independent, it is not a human judgment, and it covers one synthetic-style reference voice.

### How content was checked
Back-transcription with Whisper large-v3 (MLX, local). It is good enough to see that Hindi and Marathi sentences are complete. It is not a pronunciation or accuracy measurement, and for Malayalam it returned text in the wrong script, so Malayalam content is unverified.

## Not measured
- Human judgment of naturalness, accent, voice identity or medical pronunciation in any language.
- WER or CER against reviewed text. Any Malayalam content accuracy.
- Any real faculty voice, male voices, other reference lengths, or a same-language reference.
- Long passages, numbers, units and drug names.
- Timing error of synthesized speech against teaching events.
- Any behaviour on real speech, real lectures, or on WSL2 with the RTX 4060.
