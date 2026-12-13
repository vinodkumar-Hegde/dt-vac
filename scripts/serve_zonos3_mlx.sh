#!/bin/bash
# Start ZONOS3-Mini on 127.0.0.1:1919 with MLX (Apple Silicon).
# ZONOS3_HOME is the model checkout, kept outside this repository.
# Unlike the upstream serve.sh this does not enable the optional phonemize
# group, which would add GPL-3.0 espeak-ng.
# Alignment-guarded decoding (LACI) is enabled for LACI_LANGUAGES, and the
# launcher returns the model's alignment record in an X-Laci header.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
home="${ZONOS3_HOME:-$HOME/.dtvox/models/ZONOS3-Mini}"
models="${MODELS_DIR:-$home/servers/ggml/gguf}"
if [[ ! -f "$models/backbone-ptq.gguf" ]]; then
    echo "missing $models/backbone-ptq.gguf, see docs/LOCAL_SETUP.md" >&2
    exit 1
fi
heads=()
for language in ${LACI_LANGUAGES:-hi mr ml te ta kn bn gu}; do
    file="$home/assets/laci_heads/zonos3_mini_heads_$language.json"
    [[ -f "$file" ]] && heads+=("$language=$file")
done
heads+=("en_us=$home/assets/laci_heads/zonos3_mini_heads.json")
cd "$home"
exec uv run --locked --package zonos3-mlx python "$here/zonos3_mlx_launch.py" \
    "$models/backbone-ptq.gguf" --host 127.0.0.1 --port "${ZONOS3_PORT:-1919}" \
    --tts-default-voices-dir "$home/assets/default_voices" \
    --reference-idle-unload "${ZONOS3_REFERENCE_IDLE:-0}" \
    --laci-heads "${heads[@]}" "$@"
