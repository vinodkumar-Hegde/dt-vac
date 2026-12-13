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
    $V show --id FAC-0001
    $V approve --id FAC-0001 --actor reviewer1
    $V synthesize --id FAC-0001 --language hi --text-file hi.txt --adapter test-tone --out hi.wav
    $V upload --metadata lecture.json --media /private/path/lecture2.mp4
    $V suspend --id FAC-0001 --actor admin1 --reason "..."
    $V revoke --id FAC-0001 --actor admin1 --reason "consent withdrawn"
    $V audit

Each command is a new process, so every `synthesize` after `enroll` is a reuse of the stored profile. `test-tone` produces tones, not speech. It exists to exercise the workflow until a speech model adapter is approved.

Use `--text-file` for real text so it does not enter shell history. Exit codes: 0 success, 2 bad input, 3 refused, 4 sent to review.

`lecture.json`:

    {"lecture_id": "LECTURE-2", "faculty_id": "FAC-0001", "languages": ["hi", "mr", "ml"]}

## Windows WSL2 with an RTX 4060
Not yet tested. The code detects nothing GPU-specific yet because no model is installed. The store uses POSIX permissions and `fcntl`, so keep it on the Linux filesystem, not under `/mnt/c`.
