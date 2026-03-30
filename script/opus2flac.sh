#!/usr/bin/env bash
set -euo pipefail

# 相容舊用法：
#   ./script/opus2flac.sh /path/in
#   ./script/opus2flac.sh /path/in /path/out
INPUT_DIR="${1:-.}"
OUTPUT_DIR="${2:-$INPUT_DIR/flac_output}"
EXTRA_ARGS=("${@:3}")

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

python3 "$SCRIPT_DIR/audio_convert.py" \
    --input-dir "$INPUT_DIR" \
    --output-dir "$OUTPUT_DIR" \
    --from-format opus \
    --to-format flac \
    "${EXTRA_ARGS[@]}"
