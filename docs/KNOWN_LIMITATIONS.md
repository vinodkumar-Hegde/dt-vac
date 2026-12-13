# Known limitations

## Blocked on inputs or decisions
- No authorized faculty recording has been supplied. No real person's voice has been enrolled. The only real-model runs used a voice bundled with the model.
- Malayalam is not usable yet with an English reference: output is unstable and one of two test sentences failed on every attempt. A Malayalam reference recording, alignment-guarded decoding, or another model needs testing.
- Hindi and Marathi produced complete sentences in a small test (two sentences each, one voice). Accent, naturalness and medical pronunciation have not been judged by anyone.
- Commercial adoption of ZONOS3-Mini still needs the licence decisions in MODEL_LICENSES.md.
- Hindi, Marathi and Malayalam text used in tests is sample text written for testing. It has not been reviewed by native medical reviewers.
- No real speaker verifier is installed. Without one, lecture routing sends every upload to review unless the override flag is used.

## Speech model limits seen so far
- `embedding` voice mode fails for Indian languages with an English reference. Only `reference` mode is usable.
- The duration guard flags audio that is too short or long for its text and retries up to three seeds. It cannot detect wrong words at a plausible length.
- Memory peaked at 17 GB on a 24 GB machine. Fitting an 8 GB GPU is unmeasured and doubtful in `reference` mode.
- The model's text normaliser does not cover Indian languages, so numbers, units and abbreviations are passed through as written.
- One request is limited to about 133 s of audio.
- Generated audio is 44.1 kHz. Nothing yet aligns it to teaching events.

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
