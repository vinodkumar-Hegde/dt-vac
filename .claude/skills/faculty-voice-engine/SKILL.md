---
name: faculty-voice-engine
description: Build and test reusable, consented faculty voice profiles for local DT-VOX lecture dubbing. Use for enrollment, automatic profile selection, multilingual synthesis, revocation, and timing validation.
---

# Faculty voice engine

Read AGENTS.md, PLAN.md, HANDOFF.md and the existing media pipeline. Inspect status, branches and recent commits. Preserve local work. Use development for this project and isolate concurrent tasks in neutral feature branches. Prioritize the reusable profile proof of concept before full transcription, UI, lip generation or deployment. Keep the existing media clock and extraction tests intact.

## First working experiment

1. Inspect Python, FFmpeg, available memory, disk, MPS and CUDA. Target a 32 GB Apple Silicon Mac locally and Windows WSL2 with an RTX 4060 later. Detect capabilities at runtime. Benchmark CPU fallback if needed. Do not assume accelerator support.
2. Compare IndicF5, F5-TTS, OpenVoice, Seed-VC and relevant alternatives. Distinguish TTS from voice conversion. Check official code, weights, dependency licenses, gated access, English-reference transfer, code mixing, prosody, voice identity, medical pronunciation, memory, latency and commercial constraints. Cite sources and record unknowns in docs/VOICE_MODEL_RESEARCH.md and docs/MODEL_LICENSES.md. Pin versions and model revisions. Respect existing approval requirements for downloads. Use isolated environments and local inference without paid APIs.
3. Reuse existing audio extraction. Build a small CLI and replaceable model adapter first. Accept reference audio or video. Select clean single-speaker segments, trim silence, measure clipping and noise, and compare optional denoising with untreated speech. Keep accurate reference transcripts where required. Do not assume embeddings are portable across models.
4. Persist a versioned profile keyed by stable faculty ID with name, subject, approved languages, usage scope, consent evidence reference, expiry, status, private reference pointers, model revision, preprocessing settings, pronunciation preferences and optional embeddings. Use encrypted storage outside Git with restricted access. Keep keys separately. Provide preview, approval, suspension and revocation. Permit a private preview only within explicit enrollment consent. Require approval for lecture use.
5. On upload, resolve the exact approved profile version from trusted metadata. Check scope, language, status, expiration and speaker match. Route missing, ambiguous, mismatched or multiple speakers to review. Never guess the closest voice. Bind jobs to the approved version and recheck authorization before synthesis and delivery. Block suspended or revoked profiles including cached results and queued jobs. Test revocation after restart.
6. With one authorized English reference, synthesize reviewed Hindi, Malayalam and Marathi text. Restart the process, reload the same profile and generate different text in each language without reenrollment or retraining. Demonstrate automatic selection on a second lecture. Add Telugu next, then Tamil, Kannada, Bengali and Gujarati after separate validation. Compare supported reference lengths, male and female speakers and three different lectures per speaker as the pilot expands.
7. Without private samples, complete independent implementation, synthetic tests and documentation. Label test doubles clearly. Report missing inputs and blocked real evaluations. Never claim a successful voice match based on fixtures.

## Teaching and timing constraints

Keep English writing, slides, drawings, pointer motion and original timestamps unchanged. Preserve the measured lead or delay between a spoken concept and its mark. Keep silent writing silent. Use existing origin_ms conventions. Define interfaces for VAD, word alignment, event links, prosody, duration prediction and later face-region synchronization. Measure actual synthesized speech timing. Retry equivalent shorter phrases before adjusting pace. Flag uncertainty. Preserve technical terms, abbreviations, drugs, values, units, laterality and negation. Maintain a configurable medical pronunciation dictionary and require native medical review. Defer mouth edits until audio validation and separate authorization.

## Service integration after CLI success

Use Python, FastAPI and versioned /api/v1 routes. Add PostgreSQL, SQLAlchemy, Alembic and Redis/Celery workers with Docker Compose when needed. Include authenticated access, role and faculty scope checks, structured errors, redacted audit logs, lazy loading, memory release, idempotent jobs, checkpoint recovery and version-aware caching.

- POST and GET /faculty
- POST /voice/enroll, /voice/preview, /voice/approve, /voice/suspend, /voice/revoke, /voice/synthesize and /voice/verify
- GET /voice/{faculty_id}
- POST /lectures/upload
- GET /jobs/{job_id} and /health

## Evidence and handoff

Run python3 -m unittest discover -s tests -v and all new integration tests. Include unknown IDs, cross-faculty access, wrong language, expired consent, speaker mismatch, restart persistence, revoked queued jobs and unchanged media timing. Record per-language speaker similarity, human naturalness, medical pronunciation, WER/CER, timing errors, latency, peak memory and runtime per audio minute. Separate measured results from targets. Use the existing pilot thresholds in PLAN.md.

Maintain docs/VOICE_ARCHITECTURE.md, docs/LOCAL_SETUP.md, docs/BENCHMARKS.md, docs/API_REFERENCE.md and docs/KNOWN_LIMITATIONS.md as applicable. Update PLAN.md, its reference copy and HANDOFF.md with milestone progress, test commands, results, limitations and next task. Never commit private media, identifiers, transcripts, consent records, embeddings, checkpoints, secrets or private outputs. Stage explicit paths and review the staged diff. Use neutral technical names and commit subjects without assistant attribution. Push completed work to development, never force push or write directly to main. Report SHA and URL.
