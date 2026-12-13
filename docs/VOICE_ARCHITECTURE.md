# Voice profile architecture

Status: local command line proof of concept. No real voice has been enrolled and no speech model is installed. The only speech adapter and speaker verifier in the repository are test doubles.

## What a voice profile is
A profile is stored reference speech plus the consent that covers it. Nothing is trained. Zero-shot speech models take the reference clip (and for some models its transcript) on every call, so "enroll once, reuse forever" means storing that clip durably and gating every use of it.

Profiles do not store model internals as their source of truth. Embeddings or latents derived by one model are not portable to another, so they are optional per-adapter caches. Changing the model does not require re-enrollment.

## Modules
| Module | Role |
|---|---|
| `dtvox/voice/store.py` | Encrypted files, atomic writes, cross-process lock, redacted audit log |
| `dtvox/voice/crypto.py` | AES-256-GCM, key file handling |
| `dtvox/voice/registry.py` | Faculty records, versions, lifecycle, and `authorize()`, the single gate |
| `dtvox/voice/quality.py` | Reference selection, silence trimming, clipping and noise measurement |
| `dtvox/voice/enroll.py` | Audio or video to stored reference, reusing `dtvox.audio` |
| `dtvox/voice/adapters.py` | Replaceable speech model interface and the tone test double |
| `dtvox/voice/jobs.py` | Synthesis jobs bound to one version, cache, delivery |
| `dtvox/voice/lecture.py` | Profile selection for an uploaded lecture, speaker check interface |
| `dtvox/voice/cli.py` | `python3 -m dtvox.voice` |

## Profile record
One encrypted JSON record per faculty id: name, subject, and a list of versions. Each version holds status, approved languages, usage scope, consent (evidence reference, expiry), the reference (file, SHA-256, sample rate, language, transcript, quality metrics, selection window), preprocessing settings, pronunciation preferences, per-adapter model data, optional embeddings and a history of who did what.

A version has one enrollment clip (`reference`) and optional clips in other languages (`references`, keyed by language). `select_reference` picks the clip for a target language. Extra clips can be added only while a version is pending. `derive_version` starts a new pending version from an approved one so a clip can be added later without re-recording, and the approved version stays in force until the new one is approved.

Faculty ids are opaque (for example `FAC-0001`). They appear as directory names and in the audit log, so they must never be personal names.

## Lifecycle
```
enroll -> pending -> approve -> approved <-> suspended
                                   |
                     newer version approved -> superseded
any state -> revoke -> revoked (reference speech and outputs deleted)
```
- A pending version can be previewed only if the consent scope includes `preview`. Lecture use needs `approved`.
- Exactly one version is approved at a time.
- Revocation covers every version of the faculty, deletes reference audio, transcripts and all generated audio, and leaves a tombstone so the id answers "revoked" and not "unknown". A revoked faculty id cannot be re-enrolled.

## Authorization
`Registry.authorize(faculty_id, language, purpose, version)` checks, in order: the id exists, version status, consent expiry against the current clock, usage scope, approved language. It returns the exact version or raises a `VoiceError` with a stable code. It is called:
1. when a lecture is routed,
2. when a job is submitted,
3. immediately before synthesis,
4. immediately before audio leaves the store.

Generated audio is cached inside the version directory, so a revoked profile has no cached output left to deliver. Refusals are written to the audit log.

## Lecture routing
`route_upload` takes the faculty id from trusted upload metadata. Audio is used only to confirm the speaker. The result is `bound` to one version, or `review` with a reason: missing id, more than one id, unknown id, not approved, suspended, revoked, expired, language not covered, speaker mismatch, or speaker not verified. There is no nearest-voice fallback. Skipping the speaker check needs an explicit flag and is recorded.

## Speaker verification
`dtvox/voice/speaker.py` scores a recording against the enrollment clip with the model's speaker encoder, run in the model's environment through `scripts/zonos3_embed.py`. A long recording is cut into up to five speech-dense windows spread across it. The decision uses the median window score against the threshold, and windows that disagree strongly are treated as more than one speaker. It is used in three places: lecture routing, adding a reference clip, and the read-only `verify` command. Any verifier with `score` or `compare` can be substituted.

## Storage and keys
- Store default `~/.dtvox/voice-store`, key default `~/.dtvox-keys/voice-store.key`. Override with `DTVOX_VOICE_STORE` and `DTVOX_VOICE_KEY_FILE`.
- Initialisation refuses a store or key inside a Git checkout and refuses a key inside the store.
- Directories are 0700, files 0600. A key readable by group or others is refused.
- Every blob is sealed with its store path as associated data. A file copied to another faculty or version fails to open.
- `audit.jsonl` is plaintext by design and holds only ids, action names, codes and times.

## Timing interfaces (defined, not yet implemented)
The job result reports the measured duration of generated audio. Voice activity detection, word alignment, event links, prosody and duration prediction will attach at the job level and use the existing `origin_ms` convention from `dtvox.audio`. The video clock is never changed by this package.

## Transcription (M1)
`dtvox/transcribe.py` extracts audio with `dtvox.audio`, runs `scripts/asr_transcribe.py` in a separate local environment (faster-whisper for the words, WhisperX with a wav2vec2 model for word timing), and maps every time onto the lecture clock with `origin_ms`. Whisper's own segments are VAD chunks of up to 30 s and too coarse for dubbing, so words are regrouped: a segment ends at a pause of 450 ms, or 200 ms after sentence punctuation, and runs longer than 12 s are cut at their widest internal gap. A segment starts at its first word and ends at its last, so the gaps between segments are the lecturer's real pauses. Words the aligner cannot place (typically numerals) get interpolated times and a flag. Everything is marked unreviewed.

## Timeline placement
`dtvox/dub.py` builds one audio track on the lecture clock (origin 0, the same convention as `dtvox.audio`). Each segment is synthesized through the normal job path, trimmed to its speech, and written so that speech starts at the segment's `start_ms`. Fitting order: as is, then running into the following pause up to a limit, then a small speed-up, then left out for review. Speech is never cut and never overlaps the next segment. Gaps are digital silence. `mux` copies the video stream and `verify_video_unchanged` compares compressed packets and every frame time against the source before the output is allowed to exist.

Not yet connected: segment times from transcription (M1), translations written to slot length (M2), alignment of words inside a segment to teaching events (M3).

## Service layer
`dtvox/service` is a FastAPI application over the same functions and the same encrypted store: `app.py` (routes, structured errors, redacted request log), `auth.py` (hashed bearer tokens, roles, faculty scope), `worker.py` (one background job at a time, lazy adapter, restart recovery), `tokens.py` (token administration). It adds identity: the token subject is the recorded actor, the enroller cannot approve their own work, and lecture synthesis requires a lecture that upload has bound to a profile version.

Not adopted yet, by design: PostgreSQL, Redis and Celery. The file store with a cross-process lock and a single in-process worker is enough for one machine and one GPU stage at a time. They become necessary with more than one service process or machine.
