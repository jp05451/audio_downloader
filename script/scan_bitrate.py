#!/usr/bin/env python3
"""
scan_bitrate.py
用法：python scan_bitrate.py /path/to/folder
需求：ffprobe（隨 ffmpeg 安裝）
"""

import sys
import subprocess
import json
import unicodedata
from pathlib import Path

# 支援的音樂格式
EXTENSIONS = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".aiff", ".aif"}
WARN_THRESHOLD = 128  # kbps


def clean_unicode(text: str) -> str:
    """移除零寬字符和其他不可見的 Unicode 字符"""
    # 先做 NFD 規範化，然後移除零寬字符和其他控制字符
    normalized = unicodedata.normalize("NFD", text)
    # 移除所有零寬字符、控制字符、格式字符等不可見字符
    cleaned = "".join(
        c
        for c in normalized
        if unicodedata.category(c) not in ("Cf", "Cc", "Zl", "Zp")
        or c.isspace()  # 保留正常的空格
    )
    return cleaned


def get_audio_info(filepath: Path) -> tuple[int | None, str]:
    """回傳 (bitrate_kbps, codec)，抓不到 bitrate 回傳 None"""

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=bit_rate,codec_name",
        "-show_entries",
        "format=bit_rate",
        "-of",
        "json",
        str(filepath),
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        data = json.loads(result.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError):
        return None, "unknown"

    # 取 codec
    codec = "unknown"
    streams = data.get("streams", [])
    if streams:
        codec = streams[0].get("codec_name", "unknown")

    # 取 bitrate：先從 stream，再從 format
    bitrate_raw = None
    if streams:
        bitrate_raw = streams[0].get("bit_rate")

    if not bitrate_raw or bitrate_raw == "N/A":
        bitrate_raw = data.get("format", {}).get("bit_rate")

    if not bitrate_raw or bitrate_raw == "N/A":
        return None, codec

    return int(bitrate_raw) // 1000, codec


def scan_folder(folder: Path):
    files = sorted(
        [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in EXTENSIONS]
    )

    if not files:
        print(f"找不到音樂檔案：{folder}")
        return

    print("=" * 75)
    print(f" Bitrate Scanner｜目標資料夾：{folder}")
    print("=" * 75)
    print(f"{'檔名':<50} {'Bitrate':>10} {'格式':>10}")
    print("-" * 75)

    warn_list = []

    for f in files:
        bitrate_k, codec = get_audio_info(f)
        name = clean_unicode(f.name)[:49]  # 清理 Unicode 後截斷避免破版

        if bitrate_k is None:
            print(f"{name:<50} {'N/A':>10} {codec:>10}")
        elif bitrate_k < WARN_THRESHOLD:
            print(f"{name:<50} {f'{bitrate_k}k':>10} {codec:>10}  ⚠️")
            warn_list.append((clean_unicode(f.name), bitrate_k, codec))
        else:
            print(f"{name:<50} {f'{bitrate_k}k':>10} {codec:>10}")

    print("=" * 75)
    print(f"共掃描 {len(files)} 個檔案")

    if warn_list:
        print(f"\n⚠️  低於 {WARN_THRESHOLD}kbps 的檔案（共 {len(warn_list)} 個）：")
        for name, bitrate_k, codec in warn_list:
            print(f"  {bitrate_k}k  [{codec}]  {name}")
    else:
        print(f"✅  所有檔案 bitrate 均 ≥ {WARN_THRESHOLD}kbps")


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")

    if not folder.exists() or not folder.is_dir():
        print(f"錯誤：找不到資料夾 {folder}")
        sys.exit(1)

    scan_folder(folder)
