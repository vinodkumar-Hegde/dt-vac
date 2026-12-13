# Local setup

Tested on macOS arm64 (Apple M4 Pro, 24 GB reported by the system) with Python 3.12.11, FFmpeg 9.0.2 and uv.

## 1. Media tools (no Python packages)
Install FFmpeg (`brew install ffmpeg`, or `sudo apt install ffmpeg` on Ubuntu under WSL2). The probe, audio extraction and timing checks need nothing else.

    python3 -m unittest discover -s tests -v

Without the next step the voice tests are skipped, not failed.

## 2. Voice profiles
The encrypted store needs one package, `cryptography`, pinned in `requirements-voice.txt`.

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python -r requirements-voice.txt
    .venv/bin/python -m unittest discover -s tests -v

Without uv: `python3.12 -m venv .venv && .venv/bin/pip install -r requirements-voice.txt`.

## 3. Create the private store
    .venv/bin/python -m dtvox.voice init

This creates `~/.dtvox/voice-store` and the key `~/.dtvox-keys/voice-store.key`. Back up the key separately. Without it the store cannot be read. Never put either inside the repository.

## 4. Enroll, approve, reuse
    V=".venv/bin/python -m dtvox.voice"
    $V faculty-add --id FAC-0001 --name "Full Name" --subject "Anatomy" --actor admin1
    $V enroll --id FAC-0001 --source /private/path/reference.mp4 --languages hi,mr,ml \
        --consent-ref CONSENT-2026-014 --consent-expires 2027-12-31 --actor admin1
    $V add-reference --id FAC-0001 --source /private/path/hindi_clip.wav --language hi --actor admin1
    $V show --id FAC-0001
    $V approve --id FAC-0001 --actor reviewer1
    $V synthesize --id FAC-0001 --language hi --text-file hi.txt --adapter test-tone --out hi.wav
    $V upload --metadata lecture.json --media /private/path/lecture2.mp4
    $V suspend --id FAC-0001 --actor admin1 --reason "..."
    $V revoke --id FAC-0001 --actor admin1 --reason "consent withdrawn"
    $V audit

`add-reference` adds a clip of the same person speaking another language, about 10 to 15 seconds of clean speech. Before approval it goes onto the pending version. After approval use `--new-version`: the approved clips and consent are carried into a new pending version, which replaces the old one when approved. Each target language uses a clip in that language if there is one, otherwise for Indian languages a clip in another Indian language, otherwise the enrollment clip. The result's `reference_used` says which.

Each command is a new process, so every `synthesize` after `enroll` is a reuse of the stored profile. `test-tone` produces tones, not speech. It exercises the workflow without a model. Section 5 sets up real speech.

Use `--text-file` for real text so it does not enter shell history. Exit codes: 0 success, 2 bad input, 3 refused, 4 sent to review.

`lecture.json`:

    {"lecture_id": "LECTURE-2", "faculty_id": "FAC-0001", "languages": ["hi", "mr", "ml"]}

## 5. Speech model (ZONOS3-Mini, Apple Silicon)
The model runs as a local server in its own environment, outside this repository. About 7.6 GB of disk. Needs uv and Python 3.12.

    mkdir -p ~/.dtvox/models && cd ~/.dtvox/models
    git clone https://github.com/Zyphra/ZONOS3-Mini.git && cd ZONOS3-Mini
    git checkout 77a3bafdeb2eb2b99d1c15d2bf3339b6062bfc74
    git submodule update --init --depth 1 third_party/fusealign-multilingual
    uv sync --locked --package zonos3-mlx
    .venv/bin/hf download Zyphra/ZONOS3-Mini --revision 2921b8821772b0bd10a04456863d21abf9d2f283 \
        --include 'gguf/backbone-ptq.gguf' 'gguf/spk-encoder.gguf' 'gguf/ssl-teacher.gguf' \
        'gguf/zac-encoder.gguf' 'gguf/zac-keep2.gguf' 'gguf/steer.gguf' --local-dir servers/ggml

Start it from this repository and leave it running in its own terminal:

    scripts/serve_zonos3_mlx.sh

Then use `--adapter zonos3-mini` in place of `test-tone`:

    $V synthesize --id FAC-0001 --language hi --text-file hi.txt --adapter zonos3-mini --out hi.wav

The adapter accepts only a loopback address (`DTVOX_ZONOS3_URL`, default `http://127.0.0.1:1919`). `DTVOX_ZONOS3_SPEAKER_MODE` selects `reference` (default) or `embedding`. Expect about 5 GB of memory in use and a peak near 17 GB on the first request. The script turns on alignment-guarded decoding for the target languages (`LACI_LANGUAGES` overrides the list). Check `review_flags` in every result: an empty list means the model accepted its own alignment, not that a person has approved the audio. See BENCHMARKS.md for what does and does not work.

## 6. Speaker verification
Uses the speaker encoder from the model checkout in section 5. The model server does not need to be running.

    export DTVOX_SPEAKER_VERIFIER=zonos3-ownmect-s2
    $V verify --id FAC-0001 --media /private/path/lecture2.mp4      # score only, changes nothing
    $V upload --metadata lecture.json --media /private/path/lecture2.mp4
    $V add-reference --id FAC-0001 --source hindi_clip.wav --language hi --new-version --actor admin1

With the variable set, `upload` binds a lecture only when its speech matches the enrolled voice, and `add-reference` refuses a clip that does not match. Mismatch, mixed voices, no speech, or an unavailable encoder all go to review. `DTVOX_SPEAKER_THRESHOLD` overrides the threshold of 0.60. To calibrate on your own recordings, arrange clips as `clips/<speaker>/<session>__<n>.wav` and run:

    .venv/bin/python scripts/calibrate_speaker_verifier.py clips/

## 10. Studio page (try one lecture in the browser)
    scripts/serve_zonos3_mlx.sh                  # terminal 1: the speech model
    .venv/bin/python -m dtvox.studio             # terminal 2, then open http://127.0.0.1:8700

Upload a lecture, see what the file contains, transcribe it, and create a dubbed copy to play beside the original. The timeline bar shows speech and pauses, and after a dub it shows which segments were placed, sped up or left silent. English can be re-voiced straight from the transcript. Other languages need text typed or pasted per segment until translation exists.

The studio is a single-user tool with the same trust as the command line: no login, and it listens on this machine only. Do not expose it to a network. Copies and results live in `~/.dtvox/studio` (`DTVOX_STUDIO_DIR`). It uses the normal voice profile store, so only approved profiles appear. "Add the sample voice" enrolls the speech model's own bundled voice as `DEMO-VOICE-1` for trying the steps without cloning anyone.

## 9. Transcribe a lecture (M1)
Transcription runs in its own environment, outside the repository, so the main environment stays small. About 1 GB for the packages plus the models.

    mkdir -p ~/.dtvox/envs && uv venv --python 3.12 ~/.dtvox/envs/asr
    uv pip install --python ~/.dtvox/envs/asr/bin/python faster-whisper==1.2.1 whisperx==3.8.6

    mkdir -p outputs/lecture
    .venv/bin/python -m dtvox.transcribe /private/path/lecture.mp4 --out-dir outputs/lecture --model small

Models download on first use into the Hugging Face and torch caches: the Whisper model you name, and a 360 MB English alignment model. `DTVOX_ASR_PYTHON` points at a different interpreter if needed. A warning about `torchcodec` at start is harmless here, audio is decoded with FFmpeg.

Outputs, all private:
- `words.jsonl`: every word with `start_ms`, `end_ms`, alignment `score` and `flags`.
- `segments.jsonl`: speech units cut at pauses, each with `id`, `start_ms`, `end_ms`, `text`, `flags` and `review: unreviewed`.
- `transcript.json`: counts, model, versions and settings. No text.

Times are on the lecture clock. After translation, the same segment ids and times with translated `text` are the input to `dub` in section 8.

## 8. Dub a lecture from timed segments
Segments are JSON lines with `id`, `start_ms`, `end_ms` (when the original speech ran, on the lecture clock) and `text` in the target language:

    {"id": "s1", "start_ms": 1000, "end_ms": 12000, "text": "..."}

    $V dub --id FAC-0001 --language hi --video /private/path/lecture.mp4 --segments hi.jsonl \
        --adapter zonos3-mini --out-audio outputs/lecture_hi.wav \
        --out-video outputs/lecture_hi.mp4 --report outputs/lecture_hi.json

The lecture file is only read. The output video is a copy of the original video stream with the new audio, and the command fails, leaving no output, if any video packet or frame time differs. The report lists each segment as `fits`, `runs_into_pause`, `pace_adjusted` or `review_...`. Segments marked for review are left silent and need a shorter translation. `--max-overflow-ms` and `--max-tempo` change the limits. The report holds timing and job ids, never the text.

## 7. HTTP service
    uv pip install --python .venv/bin/python -r requirements-service.txt
    .venv/bin/python -m dtvox.service.tokens add --subject admin1 --roles admin --faculty '*'
    .venv/bin/python -m dtvox.service.tokens add --subject reviewer1 --roles reviewer --faculty '*'
    .venv/bin/python -m dtvox.service.tokens add --subject operator1 --roles operator --faculty '*'
    scripts/serve_zonos3_mlx.sh                      # terminal 1: the speech model
    DTVOX_SPEAKER_VERIFIER=zonos3-ownmect-s2 .venv/bin/python -m dtvox.service   # terminal 2

The service listens on 127.0.0.1:8600 and uses the same store as the command line. Routes, roles and an example are in API_REFERENCE.md. It serves plain HTTP: keep it on the loopback address, or put a TLS proxy in front before any other machine connects.

## Windows WSL2 with an RTX 4060
Not yet tested. The model's CUDA server exposes the same HTTP API, so the adapter should work unchanged, but the reference encoder alone is 4 GB and the Mac peak was 17 GB, so fitting 8 GB of VRAM is doubtful and must be measured. The store uses POSIX permissions and `fcntl`, so keep it on the Linux filesystem, not under `/mnt/c`.
