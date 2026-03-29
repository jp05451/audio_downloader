#!/bin/bash
# 用法：./rename_audio.sh /path/to/folder
# 預設 dry-run，確認無誤後加 --apply 實際執行

DIR="${1:-.}"
APPLY=false
[[ "$2" == "--apply" ]] && APPLY=true

echo "=== Rename Preview ==="
[[ "$APPLY" == false ]] && echo "(Dry-run mode, add --apply to actually rename)"
echo ""

find "$DIR" -maxdepth 1 -type f \( -iname "*.opus" -o -iname "*.mp3" -o -iname "*.m4a" -o -iname "*.webm" \) | sort | while read -r file; do
    dir=$(dirname "$file")
    filename=$(basename "$file")
    # 移除 [任意內容] 的部分，並清理多餘空白
    newname=$(echo "$filename" | sed 's/ \[.\{0,\}\]\(\.[^.]*\)$/\1/' | sed 's/  */ /g' | sed 's/^ //;s/ $//')

    if [[ "$filename" != "$newname" ]]; then
        echo "  $filename"
        echo "→ $newname"
        echo ""
        if [[ "$APPLY" == true ]]; then
            mv "$file" "$dir/$newname"
        fi
    fi
done
