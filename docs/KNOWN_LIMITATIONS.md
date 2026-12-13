# Known limitations

## Blocked on inputs or decisions
- No authorized faculty recording has been supplied. No real person's voice has been enrolled. The only real-model runs used a voice bundled with the model.
- Malayalam from an English reference is improved but not solved. With alignment-guarded decoding and retries, 11 of 12 test sentences produced a take the model accepted, and the failure was flagged. Nobody has listened to them. A reference clip in an Indian language works better (10 of 10 with a bundled Hindi voice), so a short Hindi or Malayalam clip from each faculty member is worth collecting. Profiles now accept one clip per language.
- An added clip is checked against the enrollment clip only when a verifier is named (`--verifier` or `DTVOX_SPEAKER_VERIFIER`). Otherwise it is stored as `not_checked`. The check compares clips in two different languages, which the calibration did not cover, so a genuine clip may be refused. `--allow-speaker-mismatch` stores it anyway and records the override.
- The speaker threshold (0.60) comes from read English and read Malayalam speech, not from lectures. See BENCHMARKS.md for what it does not cover. It is not a defence against deliberate imitation or synthetic speech.
- Lecture checks score up to five ten-second windows. A second speaker who talks only briefly can be missed.
- The fallback order between Indian languages (Hindi first) rests on one small measurement and should be revisited with real voices.
- Hindi and Marathi produced complete sentences in a small test (two sentences each, one voice). Accent, naturalness and medical pronunciation have not been judged by anyone.
- Commercial adoption of ZONOS3-Mini still needs the licence decisions in MODEL_LICENSES.md.
- Hindi, Marathi and Malayalam text used in tests is sample text written for testing. It has not been reviewed by native medical reviewers.

## Speech model limits seen so far
- `embedding` voice mode fails for Indian languages with an English reference. Only `reference` mode is usable.
- Acceptance relies on the model's own alignment record plus a duration check. Both can pass with wrong or mispronounced words. `alignment_failed`, `alignment_unchecked` and `implausible_duration` in `review_flags` mark takes that must be heard before use.
- The alignment record is read through `scripts/zonos3_mlx_launch.py`, which wraps internals of the pinned model commit. A model update can break it, in which case takes are flagged `alignment_unchecked`.
- Guarded takes that need repairs are slower: up to 7.8 s for an 11 s sentence.
- Memory peaked at 17 GB on a 24 GB machine. Fitting an 8 GB GPU is unmeasured and doubtful in `reference` mode.
- The model's text normaliser does not cover Indian languages, so numbers, units and abbreviations are passed through as written.
- One request is limited to about 133 s of audio.
- Generated audio is 44.1 kHz. Nothing yet aligns it to teaching events.

## Studio page limits
- Single user, no login, loopback only. It is a demonstration tool, not the product frontend.
- One heavy step runs at a time, in the page's own process. Closing the studio stops a running step, and it is not resumed.
- No translation. Languages other than English need text typed per segment.
- Transcripts and translations cannot be marked reviewed in the page.
- Each upload is copied in full, so large lectures use that much extra disk until deleted.
- Tested in headless Chromium only.

## Transcription limits
- Measured only on clean read English. Accuracy on lectures, Indian-accented English and medical terms is unknown, and a glossary or prompt for terminology is not implemented.
- Numerals and some symbols cannot be timed by the aligner. Their times are interpolated between neighbours and flagged.
- Segment boundaries follow pauses and punctuation from the recogniser. A lecturer who never pauses gets segments cut at the widest gap, which may fall mid-phrase.
- Quiet sounds before a word, such as breaths, are not part of the word's timing.
- Speaker changes are not detected. Everything is treated as one speaker.
- English only for alignment. Other source languages need a different alignment model.
- CPU only on the Mac, about 3.6 times real time with the small model, so a two hour lecture takes about half an hour.
- Output is unreviewed machine text. Nothing downstream should treat it as approved.

## Timeline placement limits
- Only the start of each segment is aligned. Timing of words inside a segment is not measured or corrected.
- English segments now come from `dtvox.transcribe`, but their translation is still manual, so the `dub` input is hand-edited.
- A segment that does not fit is left silent and reported. Nothing rewrites the text.
- The speed-up uses ffmpeg `atempo`. Its effect on naturalness at 1.12 times has not been judged.
- The dubbed file's audio is AAC at 128 kb/s, mono. The original audio track is dropped, including any non-speech sound.
- Onset is found by signal level, which can be off by a few tens of milliseconds for soft consonants.
- The service has no route for this yet. It is a command line step.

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
- On the command line, actor names are free text. Identity, roles and separation of duties exist only through the HTTP service.
- The service is single process with one in-process worker. Running two service processes on one store would process recovered jobs twice. There is no retry policy: a failed job stays failed.
- The service speaks plain HTTP and has no rate limiting, token expiry, or login. It is built for the loopback address or a trusted proxy.
- A job interrupted by a restart starts again from the beginning. Finished takes are reused from the cache, partial ones are not.
- Uploaded lecture media is checked and deleted. Nothing links a job's audio back onto the lecture timeline yet.
- The API schema page is readable without a token.
- Pronunciation preferences are stored but not yet applied by any adapter.
