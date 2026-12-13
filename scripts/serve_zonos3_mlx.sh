#!/bin/bash
# Start ZONOS3-Mini on 127.0.0.1:1919 with MLX (Apple Silicon).
# ZONOS3_HOME is the model checkout, kept outside this repository.
# Unlike the upstream serve.sh this does not enable the optional phonemize
# group, which would add GPL-3.0 espeak-ng.
set -euo pipefail
home="${ZONOS3_HOME:-$HOME/.dtvox/models/ZONOS3-Mini}"
models="${MODELS_DIR:-$home/servers/ggml/gguf}"
if [[ ! -f "$models/backbone-ptq.gguf" ]]; then
    echo "missing $models/backbone-ptq.gguf, see docs/LOCAL_SETUP.md" >&2
    exit 1
fi
cd "$home"
exec uv run --locked --package zonos3-mlx python -m zonos3_mlx "$models/backbone-ptq.gguf" \
    --host 127.0.0.1 --port "${ZONOS3_PORT:-1919}" \
    --tts-default-voices-dir "$home/assets/default_voices" "$@"
