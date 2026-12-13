# DT-VOX local implementation plan

Use the Mac for orchestration and tests, Windows WSL2 for GPU evaluation. No deployment in this phase. Record exact GPU memory with nvidia-smi before choosing model sizes. Run one GPU stage at a time. Pin model revisions and check each license before adoption.

## M0 — Establish the benchmark
Run the synthetic timing tests. Select two authorized five-minute English clips with male and female faculty. Annotate at least 20 meaningful events per clip including silent writing, pointing, erasing, zooming and delayed explanations. Keep a separate held-out clip for each speaker. Store private inputs outside the checkout.

## M1 — Extract one reusable timeline
Use ffprobe to inventory streams and presentation timestamps. Preserve offsets and variable frame timing. Extract mono audio for faster-whisper and align English words with WhisperX. Mask the faculty inset before detecting persistent ink changes with OpenCV. Detect scrolling and slide transitions separately. Group adjacent strokes by region and time, retaining erasure and transient pointers as separate events. Export a local overlay preview and JSONL. Each event has a stable id, start_ms, end_ms, kind, normalized bounding box, concept, source_ms for the spoken concept, confidence and review status. Allow null speech for silent marks. Compare predicted events with manual labels by kind, temporal overlap and region. Report precision, recall, missed events and timestamp errors. Review associations before translation.

## M2 — Translate around teaching events
Compare ordinary sentence translation with duration-controlled and visual-event-constrained variants on identical clips. Start with IndicTrans2 and a reviewed English terminology glossary. Generate natural code-mixed Hindi, Marathi and Malayalam. Protect values, units, laterality and negation. Preserve intentional pauses. Reject semantic omissions. Require native medical review of each candidate chosen for the pilot.

## M3 — Generate and verify speech
Benchmark IndicF5 with authorized reference speech and its transcript. Test English-only reference transfer separately per language. Measure actual spoken concept times in synthesized audio using target-language alignment and manual checks. Preserve the original offset between speech and writing. Retry shorter equivalent phrasings before adjusting pace. Send unresolved conflicts to review. Keep the video clock fixed. Compare per-language errors and naturalness against both baselines.

## M4 — Lip sync and video integrity
Benchmark LatentSync or MuseTalk on visible speaking crops only after VRAM and license checks. Skip uncertain faces. Composite into original frames. Verify unchanged pixels outside the allowed mask before encoding, then compare decoded output with an encode-only control. Check timestamps, slide boundaries and audio drift. Keep the original video track for audio-only output.

## M5 — Scale locally
Progress from 30 seconds to 5, 15, 60 and 120 minutes. Cache stage results by input hash, model revision and configuration. Test interruption and restart. Report runtime per video minute, peak memory, reviewer time and failure counts per language. Pilot targets are at least 95% of reviewed priority concepts within 500 ms of original speech timing, no unreviewed critical errors, no teaching-surface edits and duration within one frame. Require separate speaker and native reviewer assessment of naturalness, voice identity and lip quality. Decide on deployment only after reviewing results.

## Voice profiles — reusable faculty voice (runs ahead of M3)
Prove that one authorized enrollment can be reused for every later lecture. Follow .claude/skills/faculty-voice-engine/SKILL.md. Model choice is open: IndicF5 has an unresolved licence question, see docs/MODEL_LICENSES.md, so M3 should benchmark whichever model is approved there.

- V1 — Profile store and workflow. Done 2026-12-13 with test doubles. Encrypted versioned profiles keyed by faculty id, consent scope and expiry, preview, approval, suspension, revocation, job binding, lecture routing, command line, restart and revocation tests.
- V2 — Model survey and licence record. Done 2026-12-13 as desk research. Nothing run. Owner decisions pending.
- V3 — First real speech adapter. Done 2026-12-13 on the Mac with ZONOS3-Mini through a local MLX server, with alignment-guarded decoding and retry. From an English reference: Hindi and Marathi accepted on every take tested, Malayalam on 11 of 12 sentences, all by the model's own alignment check and unheard by reviewers. See docs/BENCHMARKS.md. Profiles accept one reference clip per language: with a Hindi clip added, all test sentences in the three languages were accepted first take. Open: an independent content check for Malayalam, listening review, WSL2 and RTX 4060 memory.
- V4 — Real speaker verifier. Done 2026-12-13 with the model's speaker encoder. Threshold 0.60 from English and Malayalam read speech: no false accepts and 3.3% false rejects on English across sessions. Used for lecture routing and added reference clips. Open: calibration on real lectures and on one person speaking two languages.
- V5 — First authorized voice. Blocked on an authorized English recording with consent evidence, ideally with a short Hindi or other Indian language clip from the same person, and reviewed Hindi, Marathi and Malayalam text. Enroll once, restart, synthesize different text per language, route a second lecture automatically. Measure speaker similarity, naturalness, medical pronunciation, WER or CER and timing per language. Test whether an English-only reference is sufficient.
- V6 — Service layer. Done 2026-12-13 as a single-process FastAPI service under /api/v1 with token roles, faculty scope, structured errors, idempotent jobs and restart recovery. See docs/API_REFERENCE.md. PostgreSQL, Redis and Celery are deferred until more than one process or machine is needed. Open: TLS, token expiry, retries, linking audio to the lecture timeline.
- Later languages: Telugu, then Tamil, Kannada, Bengali and Gujarati, each after separate validation.
- Timeline placement (part of M3). Done 2026-12-13: `dub` places synthesized segments at their original start times, keeps gaps silent, bounds overrun and speed-up, leaves unfittable segments for review, and verifies the video stream and frame times are identical. Segment onsets measured within 40 ms on a synthetic lecture. Open: segments from transcription, slot-aware translation, word-level timing against teaching events.
