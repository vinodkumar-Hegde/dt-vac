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

This table is the first run, before alignment-guarded decoding. See the update below.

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

### Update: alignment-guarded decoding (LACI), same day
The model can watch its own text-to-audio alignment while generating, repair skips, loops and early stops, and report whether it ran out of repairs (`capped`). `scripts/serve_zonos3_mlx.sh` now enables this for the target languages and returns the record in an `X-Laci` header. The adapter accepts a take only when the record is not capped and the duration is plausible, and otherwise tries the next seed, up to six takes.

Same six sentences through the command line, English reference:

| Language | Sentence | Audio | Time | Takes | Internal repairs | Accepted |
|---|---|---|---|---|---|---|
| Hindi | 1 | 11.6 s | 7.8 s | 1 | 5 | Yes |
| Hindi | 2 | 11.6 s | 2.2 s | 1 | 0 | Yes |
| Marathi | 1 | 11.1 s | 2.1 s | 1 | 0 | Yes |
| Marathi | 2 | 12.3 s | 2.4 s | 1 | 0 | Yes |
| Malayalam | 1 | 13.8 s | 3.0 s | 1 | 1 | Yes |
| Malayalam | 2 | 15.7 s | 6.0 s | 2 | 7 | Yes |

Ten further Malayalam sentences (code-mixed, unreviewed) through the adapter:

| Reference voice | Accepted | Accepted on first take | Time for all ten |
|---|---|---|---|
| Bundled English female | 9 of 10 | 9 of 10 | 33 s for 80 s of audio |
| Bundled Hindi female | 10 of 10 | 9 of 10 | 20 s for 62 s of audio |

The one English-reference failure used all six takes and was flagged `alignment_failed`.

Single takes without retry, 8 seeds each, share the model marked clean:

| Text | Reference voice | Clean takes |
|---|---|---|
| Hindi 1, Hindi 2, Marathi 1, Marathi 2 | English female | 32 of 32 |
| Malayalam 1 and 2 | none | 16 of 16 |
| Malayalam 1 and 2 | Hindi female, Hindi male | 15 of 16, 14 of 16 |
| Malayalam 1 and 2 | Telugu male, Telugu female | 13 of 16, 8 of 16 |
| Malayalam 1 (5 seeds) and 2 (8 seeds) | English female | 5 of 13 |
| Malayalam 1 and 2 with English terms written in Malayalam script | English female | 0 of 16 |

What this shows:
- The English reference voice is the main cause of the Malayalam failures. The text and the model's Malayalam are fine without it.
- Guarded decoding does not remove the problem. It repairs many takes and, more usefully, says which takes to reject, so retrying works.
- A reference in an Indian language is the stronger fix. It varies by voice.
- Transliterating English terms into Malayalam script made things worse, not better.

"Accepted" and "clean" are the model's own judgment of its alignment. No listener and no independent recogniser has confirmed the Malayalam words. Whisper large-v3 was tried as a check and is not usable for Malayalam here: it looped or changed script on every clip, accepted or not.

### Update: a second reference clip in Hindi
Profiles can now hold one clip per language. The benchmark profile was given a Hindi clip (a bundled Hindi female voice, 10.2 s selected) as a new version carrying the English clip forward, then approved. This tests the mechanism only: the two bundled voices are different speakers, which a real profile must never mix.

Clip choice per target language: a clip in that language, else for an Indian language a clip in another Indian language (Hindi first), else the enrollment clip.

| Language | Sentence | Clip used | Audio | Time | Takes | Internal repairs | Accepted |
|---|---|---|---|---|---|---|---|
| Hindi | 1 | Hindi | 10.4 s | 29.0 s (first use of the new clip) | 1 | 0 | Yes |
| Hindi | 2 | Hindi | 9.5 s | 1.8 s | 1 | 0 | Yes |
| Marathi | 1 | Hindi | 11.3 s | 2.3 s | 1 | 0 | Yes |
| Marathi | 2 | Hindi | 11.5 s | 2.2 s | 1 | 0 | Yes |
| Malayalam | 1 | Hindi | 11.8 s | 2.3 s | 1 | 0 | Yes |
| Malayalam | 2 | Hindi | 11.3 s | 2.1 s | 1 | 0 | Yes |
| English | 1 | English | 3.9 s | 3.6 s | 1 | 0 | Yes |

With the English clip alone, Malayalam sentence 2 needed two takes and seven repairs. With the Hindi clip every sentence was accepted first time with none. Same caveat as above: accepted by the model's own alignment check, unheard by reviewers. How much of a real person's voice identity a Hindi clip carries into Malayalam is not measured.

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

## 2026-12-13 — speaker verifier calibration
Verifier: the speaker encoder shipped with ZONOS3-Mini (`ownmect_s2`, 192-d, trained by its authors for speaker verification on VoxCeleb2 and VoxBlink2), cosine similarity between about ten-second clips. Run with `scripts/calibrate_speaker_verifier.py`. About 1.2 s per comparison on the Mac.

| Set | Speakers | Clips | Same-speaker pairs | Different-speaker pairs |
|---|---|---|---|---|
| English read speech, LibriSpeech dev-clean, clips from different chapters where possible | 40 | 160 | 240 (150 from different sessions) | 12,480 |
| Malayalam read speech, OpenSLR 63 female subset, one recording setup | 24 | 95 | 141 | 4,324 |

Score distributions:

| Set | Pair type | 1st percentile | 5th | Median | 95th | 99th |
|---|---|---|---|---|---|---|
| English | Same speaker, different session | 0.30 | 0.69 | 0.83 | 0.91 | 0.92 |
| English | Different speakers | -0.13 | -0.06 | 0.11 | 0.29 | 0.36 |
| Malayalam | Same speaker | 0.82 | 0.86 | 0.91 | 0.95 | 0.96 |
| Malayalam | Different speakers | 0.10 | 0.17 | 0.35 | 0.52 | 0.85 |

Error rates by threshold (false accept / false reject):

| Threshold | English, different sessions | Malayalam |
|---|---|---|
| 0.40 | 0.3% / 2.0% | 33.3% / 0% |
| 0.50 | 0.0% / 2.0% | 7.1% / 0% |
| 0.60 | 0.0% / 3.3% | 2.7% / 0% |
| 0.70 | 0.0% / 5.3% | 2.6% / 0% |
| 0.80 | 0.0% / 27.3% | 2.3% / 0.7% |

- English equal error rate is 2.0% at a threshold of 0.33.
- Malayalam speakers of one gender on one recording setup score far closer to each other than the English speakers do. A threshold tuned on the English set alone would accept a third of them as each other.
- The Malayalam false accepts stop falling at about 2.6% from 0.60 upward, with scores of 0.85 and above. That pattern suggests the same person appearing under two speaker ids in the dataset. This was not confirmed.
- Chosen threshold: 0.60. A rejection sends the lecture to a person, so the cost of a false reject is review time.

Checks with voices bundled with the model, through the command line: same voice 0.99 (bound), a different voice 0.13 (review, speaker mismatch), a recording alternating two voices gave window scores from 0.11 to 0.99 (review).

Not covered by this calibration: the same person speaking English at enrollment and an Indian language later, lecture-hall audio, microphones that differ between enrollment and lecture, male Malayalam speakers, Hindi and Marathi speakers, and anyone deliberately imitating a voice. Recalibrate on the institution's own recordings before relying on the threshold.

## 2026-12-13 — speech placed on the lecture timeline
`python3 -m dtvox.voice dub` with the real model. Lecture: a 40 s synthetic test-pattern video with variable frame timing and B-frames (720 frames). Voice: bundled English female. Three segments per language from the unreviewed sample sentences. Slots s1 (1.0 to 12.0 s) and s2 (14.5 to 26.0 s) were sized by hand, and s3 (30.0 to 33.0 s) was made far too short on purpose. Limits: speech may run at most 1000 ms past the original end and be sped up at most 1.12 times.

| Language | Segment | Slot | Speech | Outcome | Tempo | Onset error | Overrun |
|---|---|---|---|---|---|---|---|
| Hindi | s1 | 11.0 s | 10.9 s | Fits | 1.00 | 30 ms | 0 |
| Hindi | s2 | 11.5 s | 11.0 s | Fits | 1.00 | 33 ms | 0 |
| Hindi | s3 | 3.0 s | 10.9 s | Left out for review | | | |
| Marathi | s1 | 11.0 s | 10.6 s | Fits | 1.00 | 38 ms | 0 |
| Marathi | s2 | 11.5 s | 11.8 s | Runs into the pause | 1.00 | 24 ms | 280 ms |
| Marathi | s3 | 3.0 s | 10.6 s | Left out for review | | | |
| Malayalam | s1 | 11.0 s | 12.8 s | Sped up | 1.06 | 22 ms | 1000 ms |
| Malayalam | s2 | 11.5 s | 14.7 s | Left out for review | | | |
| Malayalam | s3 | 3.0 s | 10.6 to 12.8 s | Left out for review | | | |

For all three dubbed files: compressed video packets identical to the source, all 720 frame times identical, source file hash unchanged, track length equal to the lecture length. Onset error is measured in the finished track, where speech first rises above a tenth of the local peak, against the segment's start.

Time: 33 s for Hindi including model warm-up, 6 s and 10 s for Marathi and Malayalam, about 1 s each when repeated from the cache.

What this does and does not show:
- Placement, silence between segments and video integrity work on synthetic video.
- Segment start is aligned. Word-level timing inside a segment is not measured, so a concept late in a long segment can still drift from its mark by up to the overrun.
- Malayalam output ran 16 to 28% longer than slots sized for Hindi. Translations need to be written to the slot length, which is M2 work.
- No real lecture, no transcript-derived segments and no teaching events were involved.

## 2026-12-13 — M1 transcription and word timing
faster-whisper 1.2.1 and WhisperX 3.8.6 on the Mac CPU (int8), English, wav2vec2 base alignment model. Speech: LibriSpeech dev-clean, read audiobook English from 40 speakers. This is clean read speech, not lectures, and has no medical vocabulary.

The larger model made 95 errors against 127 for `small` on the same 4,554 words. On clean speech that gain is modest for roughly three times the compute. Whether it matters more on lecture audio and medical terms is untested, and that is the comparison that should decide the default.

Word accuracy, 200 utterances (5 per speaker, 27.6 minutes, 4,554 words), simple text normalisation:

| Model | Word error rate | Speed |
|---|---|---|
| `small` | 2.79% | 3.8 times real time |
| `large-v3-turbo` | 2.09% | 1.1 times real time, measured while other benchmarks and tests shared the CPU, so the true figure is higher |

Timing, through `python3 -m dtvox.transcribe` with `small`. A 259 s test lecture was assembled from 30 utterances at known positions with 1.5 s gaps, with the audio track starting 500 ms late in the container. Reference onsets come from signal level in each clean utterance, so they depend on the threshold used:

| Reference onset: first frame within | Median error | 90th percentile | Maximum | Within 100 ms |
|---|---|---|---|---|
| 35 dB of the loudest frame | 72 ms | 517 ms | 543 ms | 21 of 30 |
| 25 dB | 24 ms | 94 ms | 543 ms | 28 of 30 |
| 18 dB | 20 ms | 74 ms | 123 ms | 29 of 30 |

- The large errors at the loose threshold are quiet sounds before the first word, such as breaths, which the reference counted as speech and the aligner did not. Every first word was present in the transcript. This reading was not confirmed by listening.
- Last-word end against the reference end: median 51 to 96 ms depending on threshold, maximum 287 to 528 ms.
- The 500 ms container offset was applied correctly: all times landed on the lecture clock.
- 30 utterances became 52 segments, none spanning two utterances. 1 of 594 words was flagged for a low alignment score. Word error rate on this lecture was 2.53%.
- Whole run: 72 s for 259 s of audio, 3.6 times real time including model loading.

A separate check with synthetic speech placed at 2.0 s and 9.0 s in a video returned segments starting at 1.99 s and 9.06 s.

Not measured for M1: real lecture audio, Indian-accented English, medical terms and drug names, numbers and units (the aligner cannot time numerals, they are interpolated and flagged), overlapping speech, music or noise, long files, GPU speed.

## Not measured
- Human judgment of naturalness, accent, voice identity or medical pronunciation in any language.
- WER or CER against reviewed text. Any Malayalam content accuracy.
- Any real faculty voice, male voices, other reference lengths, or a same-language reference.
- Long passages, numbers, units and drug names.
- Timing error of synthesized speech against teaching events.
- Any behaviour on real speech, real lectures, or on WSL2 with the RTX 4060.
