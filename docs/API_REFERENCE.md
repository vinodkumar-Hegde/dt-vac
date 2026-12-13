# API reference

Local HTTP service over the voice profile workflow. Base path `/api/v1`. Start it with:

    .venv/bin/python -m dtvox.service            # 127.0.0.1:8600

Interactive schema: `/api/v1/docs` (no token needed, shows routes only).

## Authentication
Every route except `/health` needs `Authorization: Bearer <token>`. Create tokens with:

    .venv/bin/python -m dtvox.service.tokens add --subject reviewer1 --roles reviewer --faculty '*'
    .venv/bin/python -m dtvox.service.tokens list
    .venv/bin/python -m dtvox.service.tokens disable --id 1a2b3c4d

A token is printed once. Only its hash is stored, in `~/.dtvox-keys/api-tokens.json` (override with `DTVOX_API_TOKENS_FILE`). Disabling takes effect on the next request. The token's subject is recorded as the actor on every action.

| Role | May |
|---|---|
| `admin` | Register faculty, enroll, add clips, suspend, revoke, read audit, read jobs |
| `reviewer` | Approve, suspend, reinstate, preview |
| `operator` | Upload lectures, synthesize, verify, read lecture jobs and audio |
| `faculty` | See, preview and revoke their own profile |

Each token also lists the faculty ids it may act on, or `*`. A faculty token must name its own id. Rules enforced on top of roles:
- The person who enrolled a version, or added a clip to it, cannot approve it.
- Skipping the speaker check on upload needs a token holding both `operator` and `admin`.
- An id outside a token's scope answers `forbidden_faculty` whether or not it exists.

## Errors
Every failure has the same shape:

    {"error": {"code": "profile_revoked", "message": "This voice profile was revoked.", "review": false}}

`review: true` means a person must decide. Validation errors name the fields, never the submitted values.

| HTTP | Codes |
|---|---|
| 401 | `unauthenticated` |
| 403 | `forbidden_role`, `forbidden_faculty`, `self_approval`, `no_approved_profile`, `profile_suspended`, `profile_revoked`, `consent_expired`, `language_not_approved`, `scope_not_permitted` |
| 404 | `unknown_faculty`, `unknown_job`, `unknown_lecture` |
| 409 | `invalid_transition`, `version_superseded`, `lecture_exists`, `lecture_not_bound`, `idempotency_conflict`, `speaker_mismatch`, `speaker_unverified`, `multiple_speakers` |
| 413 | `upload_too_large` |
| 422 | `invalid_input`, `reference_quality`, `transcript_required`, `language_unsupported_by_model` |
| 502, 503 | `model_error`, `model_unavailable`, `verifier_unavailable` |
| 500 | `store_error`, `internal_error` |

Every response carries `X-Request-Id`.

## Routes
| Method and path | Role | Body | Result |
|---|---|---|---|
| `GET /health` | none | | Status, adapter name, whether it is loaded, pending jobs, verifier name |
| `POST /faculty` | admin | JSON `faculty_id`, `name`, `subject` | 201 |
| `GET /faculty` | admin, reviewer, operator | | Ids and version states within the token's scope |
| `GET /voice/{faculty_id}` | any, in scope | | Profile without transcripts or embeddings |
| `POST /voice/enroll` | admin | multipart `media`, `faculty_id`, `languages`, `consent_ref`, `consent_expires`, optional `scope`, `consent_granted`, `reference_language`, `transcript`, `denoise` | 201, pending version with quality metrics |
| `POST /voice/reference` | admin | multipart `media`, `faculty_id`, `language`, optional `version`, `new_version`, `transcript`, `denoise`, `allow_speaker_mismatch` | 201. Checked against the enrolled voice when a verifier is configured |
| `POST /voice/approve` | reviewer | JSON `faculty_id`, optional `version`, `reason` | Approved version |
| `POST /voice/suspend` | admin, reviewer | same | |
| `POST /voice/reinstate` | reviewer | same | |
| `POST /voice/revoke` | admin, faculty | JSON `faculty_id`, optional `reason` | Deletes reference speech and all generated audio |
| `POST /voice/preview` | admin, reviewer, faculty | JSON `faculty_id`, `language`, `text` | 202, job |
| `POST /voice/synthesize` | operator | JSON `faculty_id`, `language`, `text`, `lecture_id` | 202, job bound to the lecture's profile version |
| `POST /voice/verify` | admin, reviewer, operator | multipart `media`, `faculty_id`, optional `version` | Score, windows, match. Changes nothing |
| `POST /lectures/upload` | operator | multipart `media`, `lecture_id`, `faculty_id`, `languages`, optional `allow_unverified_speaker` | `decision` `bound` with a version, or `review` with a `reason` |
| `GET /lectures/{lecture_id}` | admin, reviewer, operator | | The stored decision |
| `GET /jobs/{job_id}` | per job purpose | | Status, version, duration, `review_flags`, `reference_used`, `authorized_now`. Never the text |
| `GET /jobs/{job_id}/audio` | per job purpose | | WAV, `X-Review-Flags`, `Cache-Control: no-store` |
| `GET /audit` | admin | query `faculty_id`, `limit` | Redacted action log |

Lecture jobs are readable by `operator` and `admin`, preview jobs by `admin`, `reviewer` and `faculty`.

## Lecture flow
1. `POST /lectures/upload` with the faculty id from trusted metadata. The service checks the profile is approved for every requested language and, when a verifier is configured, that the lecture's speech matches the enrolled voice. Anything uncertain is stored as `review`.
2. `POST /voice/synthesize` per text segment with that `lecture_id`. A lecture that is not `bound` is refused. Jobs use the profile version the lecture was bound to.
3. Poll `GET /jobs/{id}` until `done`, `failed` or `blocked`, then `GET /jobs/{id}/audio`.

A lecture in `review` can be uploaded again after the cause is fixed. A bound lecture cannot be replaced. The uploaded media is used for the check and then deleted. The service does not keep lecture files.

## Jobs
- States: `queued`, `running`, `done`, `failed`, `blocked`.
- One job runs at a time. Jobs are written to the encrypted store before they are queued, and a restarted service picks up every job that was queued or running.
- Send `Idempotency-Key` on `preview` and `synthesize`. Repeating a request with the same key returns the same job with `idempotent_replay: true`. The same key with a different body is `idempotency_conflict`. Keys are per token subject.
- Authorization is rechecked before synthesis and before audio is returned. After suspension, expiry or revocation the audio request fails even for a finished job.
- An empty `review_flags` means the model accepted its own alignment, not that a person approved the audio.

## Configuration
| Variable | Default | Meaning |
|---|---|---|
| `DTVOX_VOICE_STORE`, `DTVOX_VOICE_KEY_FILE` | `~/.dtvox/voice-store`, `~/.dtvox-keys/voice-store.key` | Encrypted store and its key |
| `DTVOX_API_TOKENS_FILE` | `~/.dtvox-keys/api-tokens.json` | Token hashes |
| `DTVOX_VOICE_ADAPTER` | `zonos3-mini` | Speech adapter |
| `DTVOX_SPEAKER_VERIFIER` | none | `zonos3-ownmect-s2` to check speakers |
| `DTVOX_MAX_UPLOAD_BYTES` | 4 GiB | Upload cap |
| `DTVOX_MAX_TEXT_CHARS` | 2000 | Text cap per job |
| `DTVOX_ADAPTER_IDLE_SECONDS` | 300 | Release the adapter after this idle time |
| `DTVOX_LOG_LEVEL` | `INFO` | JSON log on stderr: route, status, subject, duration. No bodies, no tokens |

## Example
    A=http://127.0.0.1:8600/api/v1
    curl -X POST $A/faculty -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' \
         -d '{"faculty_id":"FAC-0001","name":"Full Name","subject":"Anatomy"}'
    curl -X POST $A/voice/enroll -H "Authorization: Bearer $ADMIN" -F media=@reference.mp4 \
         -F faculty_id=FAC-0001 -F languages=hi,mr,ml -F consent_ref=CONSENT-2026-014 -F consent_expires=2027-12-31
    curl -X POST $A/voice/approve -H "Authorization: Bearer $REVIEWER" -H 'Content-Type: application/json' \
         -d '{"faculty_id":"FAC-0001"}'
    curl -X POST $A/lectures/upload -H "Authorization: Bearer $OPERATOR" -F media=@lecture2.mp4 \
         -F lecture_id=LECTURE-2 -F faculty_id=FAC-0001 -F languages=hi,mr,ml
    curl -X POST $A/voice/synthesize -H "Authorization: Bearer $OPERATOR" -H 'Content-Type: application/json' \
         -H 'Idempotency-Key: lecture-2-seg-1-hi' --data-binary @segment.json
    curl $A/jobs/$JOB/audio -H "Authorization: Bearer $OPERATOR" -o segment_hi.wav
