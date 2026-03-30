#!/usr/bin/env python3
"""
yt_download.py
用法：python yt_download.py <URL> [format]
範例：python yt_download.py "https://music.youtube.com/playlist?..." bestaudio
      python yt_download.py "https://music.youtube.com/playlist?..." 140
需求：yt-dlp, jq, ffmpeg
"""

import argparse
import subprocess
import shutil
from multiprocessing import cpu_count
import os
from platform import system
import sys
from musicbrainz import MusicBrainz

# ========== 設定區 ==========
OUTPUT_FOLDER = "download_music"  # 下載的音樂會放在這個資料夾裡
DEFAULT_FORMAT = "bestaudio"
PARALLEL_DOWNLOADS = 4  # 同時下載幾首
OUTPUT_TEMPLATE = os.path.join(
    OUTPUT_FOLDER, "%(artist)s - %(title)s.%(ext)s"
)  # yt-dlp 的輸出模板
OS_TYPE = system()  # "Darwin" (macOS), "Linux", "Windows"
if OS_TYPE == "Windows":
    BROWSER_COOKIES = "edge"  # Windows 只能用 chrome cookies
elif OS_TYPE == "Darwin":
    BROWSER_COOKIES = (
        "safari"  # macOS 預設用 Safari cookies，若有問題可改成 chrome / firefox
    )
elif OS_TYPE == "Linux":
    BROWSER_COOKIES = "firefox"
else:
    BROWSER_COOKIES = "chrome"  # 其他系統預設用 Chrome cookies

# 若從 Python subprocess 無法讀 Safari cookies（macOS TCC 限制），
# 先在 Terminal 跑：yt-dlp --cookies-from-browser safari --cookies ~/yt-cookies.txt --flat-playlist -j "anyURL" > /dev/null
# 然後把 COOKIES_FILE 設成該路徑，BROWSER_COOKIES 就不會被使用。
COOKIES_FILE: str | None = "cookies.txt"  # 例如 os.path.expanduser("~/yt-cookies.txt")
# ============================


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="download_music",
        description="從 YouTube Music 下載播放清單並補全 metadata",
    )
    parser.add_argument(
        "url",
        nargs="?",
        help="YouTube Music 播放清單 URL（使用 --metadata-only 時可省略）",
    )
    parser.add_argument(
        "format",
        nargs="?",
        default=DEFAULT_FORMAT,
        help=f"yt-dlp 音訊格式 ID，預設 {DEFAULT_FORMAT}（例如 140）",
    )
    parser.add_argument(
        "--metadata-only",
        "-m",
        action="store_true",
        help=f"略過下載，只對 {OUTPUT_FOLDER} 中的 'NA - *' 檔案執行 MusicBrainz/AcoustID 查詢",
    )
    parser.add_argument(
        "-d",
        "--directory",
        default=OUTPUT_FOLDER,
        help=f"下載資料夾，預設 {OUTPUT_FOLDER}",
    )
    return parser.parse_args()


def check_dependencies():
    missing = []
    for tool in ["yt-dlp", "jq", "ffmpeg"]:
        if not shutil.which(tool):
            missing.append(tool)
    if missing:
        print(f"❌ 缺少必要工具：{', '.join(missing)}")
        print("   macOS 安裝：brew install yt-dlp jq ffmpeg")
        sys.exit(1)


def cookies_args() -> list[str]:
    """根據設定回傳 yt-dlp 的 cookies 參數"""
    if COOKIES_FILE:
        return ["--cookies", COOKIES_FILE]
    return ["--cookies-from-browser", BROWSER_COOKIES]


def fetch_urls(playlist_url: str) -> list[str]:
    """用 yt-dlp --flat-playlist 抓所有影片 URL"""
    print("📋 正在抓取歌單 URL 清單...")

    cmd = ["yt-dlp", "--flat-playlist", "-j", *cookies_args(), playlist_url]

    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        print(f"❌ 抓取歌單失敗：{result.stderr}")
        sys.exit(1)

    # 用 jq 解析每行 JSON 取出 url
    jq_cmd = ["jq", "-r", ".url"]
    jq_result = subprocess.run(
        jq_cmd, input=result.stdout, capture_output=True, text=True
    )

    urls = [u.strip() for u in jq_result.stdout.splitlines() if u.strip()]
    print(f"✅ 找到 {len(urls)} 首歌曲")
    return urls


def download_one(url: str, fmt: str):
    """下載單一 URL"""
    cmd = [
        "yt-dlp",
        "-f",
        fmt,
        "-x",
        "--concurrent-fragments",
        str(cpu_count()),
        *cookies_args(),
        "--output",
        OUTPUT_TEMPLATE,
        url,
    ]
    subprocess.run(cmd)


def download_all(urls: list[str], fmt: str):
    """用 xargs 並行下載所有 URL"""
    print(f"\n🎵 開始下載，格式：{fmt}，並行數：{PARALLEL_DOWNLOADS}\n")

    # 把 URL 清單 pipe 進 xargs 並行跑
    url_input = "\n".join(urls)

    xargs_cmd = [
        "xargs",
        "-P",
        str(PARALLEL_DOWNLOADS),
        "-I",
        "{}",
        "yt-dlp",
        "-f",
        fmt,
        "-x",
        "--concurrent-fragments",
        str(cpu_count()),
        *cookies_args(),
        "--output",
        OUTPUT_TEMPLATE,
        "{}",
    ]

    subprocess.run(xargs_cmd, input=url_input, text=True)
    print("\n✅ 全部下載完成")


if __name__ == "__main__":
    args = parse_args()

    if args.metadata_only:
        MusicBrainz().fix_missing_artists(args.directory)
    else:
        if not args.url:
            print("錯誤：缺少 URL。若只補全 metadata 請加上 --metadata-only")
            sys.exit(1)
        check_dependencies()
        urls = fetch_urls(args.url)
        download_all(urls, args.format)
        MusicBrainz().fix_missing_artists(OUTPUT_FOLDER)
