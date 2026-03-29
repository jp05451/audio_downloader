#!/bin/bash
# opus_to_flac.sh
# 用法：./opus_to_flac.sh /path/to/your/music

INPUT_DIR="${1:-.}"
OUTPUT_DIR="${INPUT_DIR}/flac_output"

mkdir -p "$OUTPUT_DIR"

# 直接用 find -exec 避免 shell 檔名解析問題
find "$INPUT_DIR" -maxdepth 1 -name "*.opus" -type f -exec bash -c '
    for file; do
        filename=$(basename "$file" .opus)
        echo "Converting: $filename"
        ffmpeg -i "$file" \
               -c:a flac \
               -compression_level 8 \
               -map_metadata 0 \
               "'"$OUTPUT_DIR"'/${filename}.flac" \
               -loglevel warning
    done
' bash {} +

echo "Done. Output: $OUTPUT_DIR"
