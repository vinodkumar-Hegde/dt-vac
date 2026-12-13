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

## 2026-12-13 — Claude — claude/m1-audio — timeline-aligned audio extraction
Status: complete, awaiting review. Branched from claude/m1-probe (PR #1, still open), so merge that first. Synthetic data only. No models installed, no uploads.

Files
- dtvox/audio.py — `extract_audio`, CLI `python3 -m dtvox.audio`, sidecar schema dtvox.audio/1.
- tests/test_audio.py, additions to tests/synthetic.py (click fixtures and onset detector).
- README.md usage, .gitignore adds *.wav.json. PLAN.md, timing.py, dtvox/probe.py and dtvox/timeline.py unchanged.

Test command and measured result
- `python3 -m unittest discover -s tests -v` — 43 tests, all pass, about 3 s. macOS arm64, Python 3.13.12, FFmpeg 9.0.2. 18 need ffmpeg and skip without it.
- Clicks placed at known times, extracted, then located in the WAV. Error against the timeline: 0.0 ms for AAC in MP4 with and without a 500 ms late start, PCM in MKV, and stereo 44.1 kHz AAC. 0.4 ms after a 500 ms gap in the audio. Test tolerance is 1 ms.

Decisions
- Mapping: timeline_ms = origin_ms + wav_ms. origin_ms is 0 unless the audio starts more than 30 s into the container, then it is a whole second. For MP4 lectures WAV time is timeline time.
- Method: ffmpeg -copyts with aresample async=1:first_pts=0. Late starts become leading silence, audio before zero is trimmed, timestamp gaps become silence. async=1 pads and trims only. It does not stretch or squeeze speech.
- Why not plain extraction plus start_ms: measured on the fixtures, a plain extract keeps 21 ms of AAC priming when the audio starts late, and it closes a 500 ms gap so every later click arrives 491 ms early. `stream_local_to_timeline_ms` remains for audio produced elsewhere but is not the recommended path.
- Output is 16 kHz mono 16-bit PCM for faster-whisper and WhisperX, with metadata stripped. Still standard library plus FFmpeg only.

Limitations
- Synthetic clicks only. Not run on a real lecture MP4 or on speech.
- Gap handling relies on ffmpeg's default threshold of 0.1 s. Shorter timestamp jumps are not corrected. Only one gap size (500 ms, PCM in MKV) was tested, and no MP4 with an audio gap was tested.
- Mono downmix sums channels. Out-of-phase stereo would cancel. Not tested.
- The onset test measures the rising edge of a click. It does not measure sub-millisecond resampler phase or long-run drift on a two hour file. A long-file drift check belongs in M5.
- A late-starting source writes leading silence, up to 30 s. Whisper may hallucinate text in silence, so alignment should use voice activity detection.
- The first default audio stream is used. Lectures with several audio tracks need `--stream`.

Next
- Claude, proposed branch claude/m1-transcribe: faster-whisper transcription and WhisperX word alignment on the extracted WAV, written as word JSONL on the timeline. This is the first step needing pip packages and model downloads, so pin versions and model revisions, check licences, and confirm with the owner before installing.
- Codex on codex/m1-events: unchanged from the previous entry. source_ms can be taken directly from word times when origin_ms is 0.
- M0 private annotations are still pending.

## 2026-12-13 — development — review fixes for output safety and event ids
Status: complete. Three defects from independent review fixed, each with regression tests.

- dtvox/probe.py: `--out` is checked before probing and refused when it reaches the source by any route (same path, equivalent path, symlink, chained symlink, hard link). Output is written to a temporary file and moved into place.
- dtvox/audio.py: the WAV and its JSON sidecar are both validated before any processing. An existing sidecar is no longer replaced without `--overwrite`. Both are staged as temporary files and appear only when the whole extraction succeeds. A failed run removes its temporary files and leaves earlier outputs untouched.
- timing.py: event ids must be unique across all events. Duplicate silent events, and a silent event sharing an id with a spoken one, are now rejected.
- New dtvox/safeio.py holds the shared path checks and staged writes. New tests/test_regressions.py.

Test command and measured result
- `python3 -m unittest discover -s tests -v` — 58 tests, all pass, about 3.6 s (43 earlier tests unchanged, 15 new). macOS arm64, Python 3.13.12 and 3.12.11, FFmpeg 9.0.2.

Limitations
- The checks run before work starts. A path swapped for a link to the source while ffmpeg is running is not detected, though the final move replaces a link and does not write through it.
- `python3 -m dtvox.probe --out` replaces an earlier probe output without asking, as before. Only the source is protected there.

## 2026-12-13 — development — voice profiles V1 and V2
Status: workflow complete with test doubles. No real voice enrolled, no speech model installed, no speech generated. Claims below are about storage, authorization and reuse only.

Files
- dtvox/voice/: store.py, crypto.py, errors.py, quality.py, registry.py, enroll.py, adapters.py, jobs.py, lecture.py, cli.py, __main__.py.
- tests/test_voice.py. requirements-voice.txt (cryptography==51.0.1).
- docs/: VOICE_ARCHITECTURE.md, LOCAL_SETUP.md, BENCHMARKS.md, KNOWN_LIMITATIONS.md, VOICE_MODEL_RESEARCH.md, MODEL_LICENSES.md.
- PLAN.md and its reference copy gain a voice profile section. README.md links the docs.
- Note: commit 07d9e5f on development holds the first five voice files. It was created while this work was in progress, with a subject that describes more than it contained. Its files are unchanged here.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 88 tests, all pass, about 12.5 s. Python 3.12.11, cryptography 51.0.1, FFmpeg 9.0.2, macOS arm64.
- `python3 -m unittest discover -s tests -v` without cryptography — 58 pass, 30 voice tests skipped.
- Restart test: enroll once, then preview, three languages, lecture routing and revocation each in a new process. Audit log shows one enrollment and four completed jobs. All three languages used the same stored version and reference. After revocation every use is refused.
- Covered refusals: unknown id, cross-faculty use, wrong language, expired consent, scope, suspended, superseded, revoked queued and finished jobs, speaker mismatch, unverified speaker, wrong key, files moved between faculties, path escape.
- Reference preparation on synthetic audio: 0.13 s for 6 s, 0.34 s for 60 s, 1.19 s for 300 s.

Decisions
- A profile is stored reference speech plus consent, not a trained model. Derived embeddings are per-adapter caches.
- One gate, `Registry.authorize`, called at routing, submission, before synthesis and before delivery.
- Outputs are cached inside the profile version, so revocation removes them.
- Faculty id comes from upload metadata. Audio only confirms the speaker. No nearest-voice fallback.
- AES-256-GCM through the `cryptography` package, first pip dependency in the project, isolated in `.venv`.
- Model survey proposes ZONOS3-Mini first, IndicF5 as a research baseline only. Desk research, not verified by running anything.

Limitations
- See docs/KNOWN_LIMITATIONS.md. Most important: test doubles only, energy-based reference selection cannot detect a second speaker, single key file, no authentication on actors, sample Indian language text is unreviewed.
- The machine reports 24 GB of memory, not the 32 GB assumed in the plan.

Blocked
- V3 and V4: owner decision on model licences in docs/MODEL_LICENSES.md, and approval to download weights (about 9 GB for ZONOS3-Mini).
- V5: an authorized English faculty recording with a consent reference, and reviewed Hindi, Marathi and Malayalam text.

Next
- After the licence decision: add the real adapter and speaker verifier behind the existing interfaces and record latency and memory in docs/BENCHMARKS.md.
- Independent of that: JSONL event validation (still open from M1), and applying pronunciation preferences in the adapter interface.

## 2026-12-13 — development — voice profiles V3, first real speech
Status: real speech generated on the Mac through the profile workflow. Works for Hindi and Marathi in a small test. Malayalam is not reliable. No faculty voice involved: the reference was a voice bundled with the model.

Files
- dtvox/voice/zonos3.py — adapter `zonos3-mini`, a loopback-only HTTP client for a locally served ZONOS3-Mini. Stable seed per text, retry on implausible duration.
- dtvox/voice/quality.py, jobs.py — speaking-rate guard. Jobs report `chars_per_second` and `review_flags`.
- scripts/serve_zonos3_mlx.sh — starts the model server without the optional GPL component.
- tests/test_zonos3_adapter.py (fake local server, no model needed), additions to tests/test_voice.py.
- docs updated: BENCHMARKS, LOCAL_SETUP, MODEL_LICENSES, KNOWN_LIMITATIONS, VOICE_MODEL_RESEARCH. PLAN.md and its reference copy.
- Model and weights live in ~/.dtvox/models/ZONOS3-Mini, outside the repository. Nothing from them is committed.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 96 tests pass, about 14 s. Without cryptography: 65 pass, 31 skipped.
- Real run, each synthesis a new process after one enrollment: Hindi and Marathi, two sentences each, complete on the first attempt, 11 to 12 s of audio generated in 1.7 to 2.0 s. Malayalam sentence 1 needed a retry, sentence 2 failed three attempts and was flagged.
- Memory 5.1 GB steady, 17 GB peak. Full tables in docs/BENCHMARKS.md.

Decisions
- Model runs as a separate local server in its own environment. The adapter uses only the standard library, and the same HTTP API exists for CUDA, so WSL2 should need no adapter change.
- Default voice mode is `reference`. `embedding` mode dropped most Indian language text with an English reference.
- Output that is too short or long for its text is retried with the next seed, then flagged. It is still delivered, with the flag, so a reviewer can listen.

Limitations
- Two sentences per language, one reference voice, unreviewed text. Content checked only by Whisper back-transcription, which could not read the Malayalam output at all.
- No human has listened for accent, naturalness, identity or pronunciation.
- The speaker similarity figures use the model's own encoder.

Blocked
- V5: an authorized English faculty recording with a consent reference, reviewed text, and native listeners.
- Commercial adoption: the licence decisions in docs/MODEL_LICENSES.md.

Next
- Malayalam: test a Malayalam reference clip, the model's alignment-guarded decoding (needs its per-language heads), and Maya 2 Native or IndicF5 as comparisons if approved.
- Add a recognition-based content check so wrong words at a plausible length are caught.
- Calibrate a speaker verifier (V4) and measure memory on the RTX 4060.

## 2026-12-13 — development — alignment-guarded decoding for Malayalam
Status: improved, not solved. Malayalam from an English reference now yields an accepted take for 11 of 12 test sentences, by the model's own alignment check. No listener has confirmed any of it.

Files
- scripts/zonos3_mlx_launch.py — starts the model server and returns its LACI alignment record in an `X-Laci` header. Wraps upstream internals at the pinned commit without editing upstream files.
- scripts/serve_zonos3_mlx.sh — enables LACI heads for the target languages and uses the launcher.
- dtvox/voice/zonos3.py — requests guarded decoding where the server supports the language, accepts a take only if the record is not capped and the duration is plausible, up to six takes, else flags `alignment_failed`. Flags `alignment_unchecked` when no record is available.
- dtvox/voice/jobs.py — take metadata is stored with the cached audio so flags survive a cache hit.
- tests and docs updated. PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 100 tests pass, about 15 s. Without cryptography: 68 pass, 32 skipped.
- Six benchmark sentences through the command line: all accepted. Malayalam sentence 2 needed a second take.
- Ten more Malayalam sentences: 9 of 10 accepted with the English reference, 10 of 10 with a bundled Hindi voice.
- Cause isolated: Malayalam takes were clean 16 of 16 with no reference voice, about 90% with Hindi voices, 5 of 13 with the English voice. Transliterating English terms to Malayalam script gave 0 of 16.

Limitations
- Acceptance is the model judging itself. Whisper large-v3 could not transcribe Malayalam usefully, so there is no independent check.
- Small samples, one English and one Hindi reference voice, unreviewed text.
- The launcher depends on upstream internals.

Next
- Allow a profile to hold a reference clip per target language, and ask faculty for a short Hindi or Malayalam clip alongside the English one.
- Find an independent Malayalam recogniser for a content check, subject to licence review.
- Native listeners for the accepted Malayalam takes.

## 2026-12-13 — development — reference clips per language
Status: complete as a mechanism. No Malayalam reference is available yet and no words have been checked by a listener. Both are deferred by the project owner.

Files
- dtvox/voice/registry.py — `references` per version, `select_reference`, `add_reference` (pending versions only), `derive_version` (carry an approved version forward).
- dtvox/voice/enroll.py — `add_reference`. dtvox/voice/jobs.py — picks the clip per target language and reports `reference_used`. dtvox/voice/cli.py — `add-reference`, `set-transcript --language`.
- tests/test_voice.py, docs, PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 105 tests pass, about 18 s. Without cryptography: 68 pass, 37 skipped.
- Real model: after adding a bundled Hindi clip to the benchmark profile as version 2, Hindi, Marathi and Malayalam (two sentences each) were all accepted on the first take with no repairs. With the English clip alone, Malayalam sentence 2 had needed two takes and seven repairs.

Decisions
- Clip order: same language, then another Indian language with Hindi first, then the enrollment clip.
- An approved version is never changed in place. Adding a clip after approval makes a new pending version that needs approval.
- Existing stores need no migration. A version without extra clips behaves as before.

Limitations
- The added clip is not verified to be the same speaker. The benchmark deliberately used two different bundled voices to exercise the mechanism, which a real profile must not do.
- Voice identity carried from a Hindi clip into Malayalam is unmeasured.

Next
- When available: a Hindi or Malayalam clip from the authorized faculty member, then listening review of Malayalam words.
- A real speaker verifier to check added clips against the enrollment clip.

## 2026-12-13 — development — real speaker verifier
Status: complete and calibrated on public read speech. Not yet calibrated on lectures or on one person speaking two languages.

Files
- dtvox/voice/speaker.py — `Zonos3SpeakerVerifier`: windows across a recording, median score, consistency check.
- scripts/zonos3_embed.py — embedding helper run in the model environment. scripts/calibrate_speaker_verifier.py — calibration on any folder of clips.
- dtvox/voice/lecture.py — verifier registry, `multiple_speakers` review reason, verifier failures go to review.
- dtvox/voice/enroll.py, registry.py — added clips are checked against the enrollment clip when a verifier is given. dtvox/voice/cli.py — `verify`, `--verifier` on `upload` and `add-reference`, `DTVOX_SPEAKER_VERIFIER`.
- tests/test_speaker.py, docs, PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 115 tests pass, about 27 s, including one test on the installed encoder. Without cryptography: 72 pass, 43 skipped.
- Calibration: English (40 speakers, different sessions) equal error rate 2.0%. At the chosen threshold of 0.60: 0.0% false accepts, 3.3% false rejects. Malayalam (24 female speakers, one setup): 2.7% false accepts, 0% false rejects, and a threshold of 0.40 would have given 33% false accepts.
- Command line on the benchmark profile: same bundled voice 0.995 bound, other voice 0.13 sent to review, no verifier sent to review.

Decisions
- Reuse the encoder already installed with the speech model. No new model download.
- Threshold set above the English equal-error point because same-gender speakers on one setup score much closer. False rejects cost review time only.
- Without a named verifier behaviour is unchanged: lectures go to review as unverified, clips are stored as not checked.

Limitations
- Calibration data is read speech from public datasets, stored outside the repository. See docs/BENCHMARKS.md for the uncovered cases.
- A genuine clip in another language may be refused. The override is explicit and recorded.

Next
- Calibrate on authorized institutional recordings when available, including English and Hindi clips from the same person.
- Still open: independent Malayalam content check, listening review, JSONL event validation from M1, service layer.

## 2026-12-13 — development — HTTP service layer
Status: complete for one machine. Not deployed, no frontend.

Files
- dtvox/service/: app.py, auth.py, worker.py, tokens.py, config.py, __main__.py.
- dtvox/voice/jobs.py — `read_output`, `mark`, `fail`, job states `running` and `failed`.
- tests/test_service.py. requirements-service.txt. docs/API_REFERENCE.md and updates to setup, architecture, limitations, licences. PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 140 tests pass, about 35 s. Without the optional packages: 72 pass, 68 skipped.
- Service tests cover: missing, wrong and disabled tokens, roles, faculty scope, cross-faculty access, self-approval, structured errors without submitted values, upload cap, full lecture flow, review routing, idempotency, queued jobs after restart, revocation of queued and finished jobs after restart, suspension, expired consent, added clips, verification.
- Live run with the real model and verifier on the Mac, bundled voice: approval refused for admin and accepted for reviewer, other-voice lecture sent to review, same-voice lecture bound, three jobs queued, service restarted, all three finished and returned WAV (11.6 s Hindi, 11.1 s Marathi, 13.8 s Malayalam, no review flags), audio refused after revocation. First job took 34 s including model warm-up, the others 2.5 and 3.0 s.

Decisions
- Token roles admin, reviewer, operator, faculty, each with a faculty scope. Tokens stored as hashes outside Git.
- Enroller cannot approve. Operators cannot skip the speaker check alone.
- Lecture synthesis requires a bound lecture, and uses the version the lecture was bound to.
- One in-process worker, jobs persisted before queueing. No database or message broker yet.

Limitations
- Single process, plain HTTP, no token expiry, no rate limiting, no retries. See docs/KNOWN_LIMITATIONS.md.

Next
- Link synthesized audio to lecture timeline events (M3) and add the JSONL event validator (M1).
- Independent Malayalam content check and listening review.
- Calibrate the speaker threshold on institutional recordings.

## 2026-12-13 — development — speech on the lecture timeline
Status: complete for hand-written segments. Tested on synthetic video with the real speech model. No real lecture yet.

Files
- dtvox/dub.py — segment validation, speech trimming, fitting rules, track assembly, measured onsets, mux with video integrity check.
- dtvox/voice/cli.py — `dub` command. tests/test_dub.py. Docs, PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 154 tests pass, about 39 s. Without the optional packages: 85 pass, 69 skipped.
- Real model on a 40 s synthetic variable-frame-rate lecture, three languages: every placed segment started within 40 ms of its target. Video packets and all 720 frame times identical, source hash unchanged. Hindi and Marathi fitted their two normal slots. Malayalam speech ran 16 to 28% longer, so one segment was sped up 1.06 times and one was left for review. The deliberately short slot was left for review in all three.

Decisions
- Align segment starts to the original speech starts. Never cut speech, never overlap the next segment, keep gaps as digital silence.
- Overrun past the original end is capped at 1000 ms and speed-up at 1.12 times by default. An earlier draft allowed a 7 s overrun when nothing followed, which would have drifted speech away from its teaching, so the cap was added.
- A dubbed file is rejected unless its video packets and frame times match the source exactly.
- Reports hold timing and job ids, not text.

Limitations
- See docs/KNOWN_LIMITATIONS.md, timeline placement. Most important: only segment starts are aligned, and segments are hand-written.

Next
- M1: transcription and word alignment to produce segment times, and the JSONL event validator.
- M2: translation written to slot length, since Malayalam ran long.
- Word-level timing of synthesized speech against teaching events.
- A service route for dubbing, and keeping non-speech sound from the original track.

## 2026-12-13 — development — M1 transcription and word timing
Status: complete for the speech half of M1, measured on public read English. Not run on a real lecture.

Files
- dtvox/transcribe.py — audio extraction, ASR helper call, timeline mapping, word list, pause-based segments, review flags, CLI.
- scripts/asr_transcribe.py — runs in `~/.dtvox/envs/asr` (faster-whisper 1.2.1, WhisperX 3.8.6). Nothing is added to the project environment.
- tests/test_transcribe.py. Docs, PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 163 tests pass, about 65 s, including one real transcription. Plain `python3`: 94 pass, 69 skipped.
- Word error rate 2.79% with the small model on 200 LibriSpeech utterances, 3.8 times real time on CPU.
- Timing on an assembled 259 s lecture with a 500 ms audio offset: first-word onset median error 20 to 72 ms depending on how the reference onset is defined, 29 of 30 within 100 ms at the strictest reference. Details and caveats in docs/BENCHMARKS.md.
- `large-v3-turbo` on the same set: 2.09% word error rate, 1.1 times real time while sharing the CPU with other runs. Its speed needs a clean re-measurement.

Decisions
- ASR runs in its own environment and is called as a subprocess, like the speech model and speaker encoder.
- Whisper's own segments are too coarse for dubbing, so segments are rebuilt from word times: cut at 450 ms pauses, at 200 ms after sentence punctuation, and at the widest gap when longer than 12 s.
- Segment files use the same fields as `dub` input, so translated text can be dropped into the same ids and times.
- Unalignable words get interpolated times and a flag. Nothing is silently dropped.

Limitations
- See docs/KNOWN_LIMITATIONS.md, transcription. Most important: no lecture audio, no medical vocabulary, no review step yet.

Next
- Run on an authorized lecture clip when available and review the segments.
- M2: translate segments to slot length with a reviewed glossary (IndicTrans2 needs a licence and gating check first).
- M1 remainder: OpenCV ink and slide events, the event JSONL validator, linking words to events.

## 2026-12-13 — development — studio page
Status: working locally. Built because the project owner asked to see the pipeline on an uploaded video. This lifts the earlier "no frontend" constraint for a local demonstration page only.

Files
- dtvox/studio/: app.py (FastAPI backend), index.html (one static page, no build step), __main__.py.
- dtvox/voice/dubbing.py — dubbing orchestration shared by the command line and the studio.
- tests/test_studio.py. Docs, PLAN.md and its reference copy.

Test command and measured result
- `.venv/bin/python -m unittest discover -s tests -v` — 170 tests pass. Plain `python3`: 94 pass, 76 skipped.
- Live check with the real models on a 16 s synthetic lecture with operating-system speech: upload, transcription (3 segments, 12 s), English dub with the sample voice (3 of 3 placed, onsets within 39 ms, picture verified identical), playback of both files. Page loaded in headless Chromium with no script errors.
- In that check the small model wrote "otter" for "aorta" and "casts" for "cusps", on synthetic speech. A reminder that medical terms need the larger model, a glossary, or review.

Decisions
- No login and loopback only, the same trust as the command line. Voice use still goes through the registry.
- A sample-voice button enrolls the model's bundled voice so the steps can be tried without cloning a person.

Limitations
- See docs/KNOWN_LIMITATIONS.md, studio page.
