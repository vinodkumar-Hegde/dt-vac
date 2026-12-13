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
