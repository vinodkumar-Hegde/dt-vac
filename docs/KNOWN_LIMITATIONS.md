# Known limitations

## Blocked on inputs or decisions
- No authorized faculty recording has been supplied. No real voice has been enrolled, and nothing in this repository shows that a voice can be matched.
- No speech model is installed. Model choice needs a licence decision, see MODEL_LICENSES.md.
- Hindi, Marathi and Malayalam text used in tests is sample text written for testing. It has not been reviewed by native medical reviewers.
- No real speaker verifier is installed. Without one, lecture routing sends every upload to review unless the override flag is used.

## Design limits of the current code
- Reference selection is energy based. It cannot detect a second speaker, music, or reverberation. `speaker_count` is recorded as `not_checked`.
- The SNR figure is an estimate from the quietest tenth of frames. On a recording with no pauses it understates noise.
- A transcript supplied at enrollment is accepted only when the whole recording fits the selected window. Longer recordings need the transcript set after listening.
- Key management is a single key file protected by file permissions. There is no key rotation, hardware keystore, or per-faculty key.
- The audit log is append-only by convention, not tamper-evident.
- Decrypted reference audio exists briefly in a private temporary directory during synthesis.
- The cross-process lock uses `fcntl`, so the store works on macOS and Linux (including WSL2) but not native Windows.
- Faculty ids are visible as directory names.
- Revocation deletes files with ordinary filesystem calls. It does not scrub backups, snapshots or copies already delivered outside the store.
- Actor names on approvals are free text. There is no authentication or role check until the service layer exists.
- Jobs run in the calling process. There is no queue worker, retry or checkpointing yet.
- Pronunciation preferences are stored but not yet applied by any adapter.
