"""
musicbrainz.py
MusicBrainz API client — 文字搜尋 + AcoustID 聲波指紋 fallback。

AcoustID API key 設定方式（任一）：
  export ACOUSTID_API_KEY=your_key_here
  或建構時傳入 MusicBrainz(acoustid_api_key="your_key")

  申請免費 key：https://acoustid.org/new-application
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

from fingerprint import AcoustIDClient

from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.id3 import ID3, TIT2, TPE1, TDRC, APIC, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus
from mutagen.wave import WAVE

load_dotenv()  # 從 .env 檔載入環境變數


@dataclass
class RecordingInfo:
    """查詢結果"""

    title: str
    artist: str  # 可能是 "A & B" 格式
    original_year: str | None  # 原始發行年份，e.g. "1984"，找不到為 None
    source: str = "text"  # "text" 或 "fingerprint"
    release_mbid: str | None = field(default=None)  # 供 Cover Art Archive 查詢


class MusicBrainz:
    """
    MusicBrainz API client，支援文字搜尋與聲波指紋 fallback。

    用法：
        mb = MusicBrainz(acoustid_api_key="your_key")
        info = mb.search_recording("Thriller", artist_hint="Michael Jackson")

        # 直接用音訊檔案指紋查詢
        info = mb.fingerprint_lookup("/path/to/song.flac")
    """

    MB_API_BASE = "https://musicbrainz.org/ws/2"
    MB_RATE_LIMIT = 1.0  # 秒，MusicBrainz 規定每秒最多 1 次

    def __init__(
        self,
        user_agent: str = "my-locking-music/1.0 (github.com/local)",
        acoustid_api_key: str | None = None,
    ):
        self._user_agent = user_agent
        self._acoustid_api_key = acoustid_api_key or os.environ.get("ACOUSTID_API_KEY")
        self._last_mb_request: float = 0.0

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def search_recording(
        self,
        title: str,
        artist_hint: str | None = None,
    ) -> RecordingInfo | None:
        """
        文字搜尋：用歌名（加上可選的 artist hint）搜尋。
        回傳 RecordingInfo，找不到回傳 None。
        """
        query_parts = [f'recording:"{title}"']
        if artist_hint:
            query_parts.append(f'artist:"{artist_hint}"')
        query = " AND ".join(query_parts)

        data = self._mb_get(
            "/recording/",
            {"query": query, "limit": "5", "fmt": "json"},
        )
        if data is None:
            return None

        recordings = data.get("recordings", [])
        if not recordings:
            return None

        recording = recordings[0]
        artist = self._extract_artist(recording)
        if not artist:
            return None

        year, release_mbid = self._extract_release_info(recording)
        return RecordingInfo(
            title=recording.get("title", title),
            artist=artist,
            original_year=year,
            source="text",
            release_mbid=release_mbid,
        )

    def fingerprint_lookup(self, file_path: str) -> RecordingInfo | None:
        """
        聲波指紋查詢（委派給 AcoustIDClient）：
        1. AcoustIDClient 執行 fpcalc + AcoustID API → MB recording UUID 候選清單
        2. 逐一查詢 MusicBrainz，取第一個可用結果

        需要：
          - fpcalc（brew install chromaprint）
          - ACOUSTID_API_KEY 環境變數或建構時傳入
        """
        if not self._acoustid_api_key:
            print("[AcoustID] 未設定 API key，請設定環境變數 ACOUSTID_API_KEY")
            return None
        mb_ids = AcoustIDClient(self._acoustid_api_key, self._user_agent).get_mb_ids(
            file_path
        )
        if not mb_ids:
            return None

        for mb_id in mb_ids:
            info = self._mb_recording_by_id(mb_id)
            if info is not None:
                return info
        return None

    def fix_missing_artists(
        self,
        directory: str = ".",
        use_fingerprint: bool = True,
    ) -> None:
        """
        掃描目錄中所有音訊檔案，查詢 MusicBrainz 補全 metadata（tag + 改名）。

        略過條件：檔名 stem 末尾已有 (YYYY) → 視為已補全，跳過。

        處理策略（依檔名格式）：
          - 'Artist - Title.ext' → 以 Artist 為 hint 文字搜尋
          - 'NA - Title.ext'     → 無 hint，僅以 title 搜尋
          - 'Title.ext'          → 無 hint，僅以 title 搜尋

        搜尋 fallback：
          1. 文字搜尋（MusicBrainz）
                    2. 若失敗，或找到但缺年份且 use_fingerprint=True → 聲波指紋（AcoustID）
        """
        audio_exts = {".mp3", ".flac", ".m4a", ".opus", ".ogg", ".wav", ".aac"}

        # 檔名末尾有 " (YYYY)" 的視為已補全，略過不處理
        year_suffix = re.compile(r"\s+\(\d{4}\)$")

        candidates = [
            p
            for p in Path(directory).iterdir()
            if p.suffix.lower() in audio_exts and not year_suffix.search(p.stem)
        ]

        if not candidates:
            print("✅ 沒有需要補全的檔案")
            return

        print(f"\n🔍 發現 {len(candidates)} 個檔案，嘗試補全 metadata...")

        for path in candidates:
            artist_hint, title = self._parse_stem(path.stem)
            hint_str = f" (hint: {artist_hint})" if artist_hint else ""
            print(f"   [{path.name}]{hint_str}", end=" ")

            # --- 第一步：文字搜尋 ---
            print("文字搜尋", end=" ... ", flush=True)
            info = self.search_recording(title, artist_hint=artist_hint)

            # --- Fallback：指紋搜尋 ---
            if use_fingerprint and (info is None or info.original_year is None):
                if info is None:
                    print("❌  →  指紋搜尋", end=" ... ", flush=True)
                else:
                    print("⚠️  缺年份 → 指紋補齊", end=" ... ", flush=True)

                fp_info = self.fingerprint_lookup(str(path))
                if fp_info:
                    if info is None:
                        info = fp_info
                    else:
                        if fp_info.original_year and not info.original_year:
                            info.original_year = fp_info.original_year
                            info.source = "text+fingerprint"
                        if fp_info.release_mbid and not info.release_mbid:
                            info.release_mbid = fp_info.release_mbid

            if info:
                cover_data = (
                    self._fetch_cover_bytes(info.release_mbid)
                    if info.release_mbid
                    else None
                )
                self.write_tags(str(path), info, cover_data)
                stem = self._build_stem(info.artist, title, info.original_year)
                new_path = path.parent / f"{stem}{path.suffix}"
                if new_path != path:
                    path.rename(new_path)
                    self._remove_if_duplicate(new_path)
                tag = f"[{info.source}]"
                year_str = f" ({info.original_year})" if info.original_year else ""
                print(f"✅ {tag} → {stem}{path.suffix}{year_str}")
            else:
                print("❌ 查無結果，略過")

    def _mb_recording_by_id(self, mb_id: str) -> RecordingInfo | None:
        """用 MB recording UUID 查完整資訊（artist + year）"""
        data = self._mb_get(
            f"/recording/{mb_id}",
            {"inc": "artist-credits releases", "fmt": "json"},
        )
        if data is None:
            return None

        artist = self._extract_artist(data)
        if not artist:
            return None

        year, release_mbid = self._extract_release_info(data)
        title = data.get("title", mb_id)
        return RecordingInfo(
            title=title,
            artist=artist,
            original_year=year,
            source="fingerprint",
            release_mbid=release_mbid,
        )

    # ------------------------------------------------------------------
    # MusicBrainz HTTP helper
    # ------------------------------------------------------------------

    def _mb_get(self, endpoint: str, params: dict[str, str]) -> dict | None:
        """發送 GET 到 MusicBrainz API，自動遵守 rate limit。"""
        self._wait(self._last_mb_request, self.MB_RATE_LIMIT)
        url = self.MB_API_BASE + endpoint + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": self._user_agent})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read())
        except Exception as e:
            print(f"[MusicBrainz] 請求失敗：{e}")
            return None
        finally:
            self._last_mb_request = time.monotonic()

    @staticmethod
    def _wait(last: float, delay: float) -> None:
        elapsed = time.monotonic() - last
        if elapsed < delay:
            time.sleep(delay - elapsed)

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_artist(recording: dict) -> str | None:
        credits = recording.get("artist-credit", [])
        if not credits:
            return None
        parts: list[str] = []
        for credit in credits:
            if isinstance(credit, dict) and "artist" in credit:
                parts.append(credit["artist"]["name"])
        return " & ".join(parts) if parts else None

    @staticmethod
    def _extract_release_info(recording: dict) -> tuple[str | None, str | None]:
        """從 recording 的 releases 中找出最早年份與對應的 release MBID。"""
        releases = recording.get("releases", [])
        if not releases:
            return None, None
        best_year: str | None = None
        best_mbid: str | None = None
        for release in releases:
            date: str = release.get("date", "")
            if date:
                year = date[:4]
                if year.isdigit():
                    if best_year is None or year < best_year:
                        best_year = year
                        best_mbid = release.get("id")
        return best_year, best_mbid

    # 保留舊方法供相容
    @staticmethod
    def _extract_original_year(recording: dict) -> str | None:
        year, _ = MusicBrainz._extract_release_info(recording)
        return year

    def _fetch_cover_bytes(self, release_mbid: str) -> bytes | None:
        """從 Cover Art Archive 取得封面圖片 bytes；找不到或失敗回傳 None。"""
        url = f"https://coverartarchive.org/release/{release_mbid}/front"
        req = urllib.request.Request(url, headers={"User-Agent": self._user_agent})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.read()
        except Exception:
            return None

    @staticmethod
    def write_tags(
        file_path: str, info: RecordingInfo, cover_data: bytes | None = None
    ) -> None:
        """
        將 RecordingInfo 的 title / artist / year 與封面圖片寫入音訊檔案。
        支援 FLAC、Opus、OGG、MP3、WAV、M4A/AAC。
        寫入失敗時只印出警告，不中斷呼叫流程。
        """
        ext = Path(file_path).suffix.lower()
        try:
            if ext == ".flac":
                audio = FLAC(file_path)
                audio["title"] = info.title
                audio["artist"] = info.artist
                if info.original_year:
                    audio["date"] = info.original_year
                if cover_data:
                    pic = Picture()
                    pic.type = 3  # Front cover
                    pic.mime = "image/jpeg"
                    pic.desc = "Cover"
                    pic.data = cover_data
                    audio.clear_pictures()
                    audio.add_picture(pic)
                audio.save()

            elif ext in {".opus", ".ogg"}:
                audio = OggOpus(file_path) if ext == ".opus" else OggVorbis(file_path)
                audio["title"] = info.title
                audio["artist"] = info.artist
                if info.original_year:
                    audio["date"] = info.original_year
                if cover_data:
                    pic = Picture()
                    pic.type = 3
                    pic.mime = "image/jpeg"
                    pic.desc = "Cover"
                    pic.data = cover_data
                    audio["metadata_block_picture"] = [
                        base64.b64encode(pic.write()).decode("ascii")
                    ]
                audio.save()

            elif ext in {".mp3"}:
                try:
                    tags = ID3(file_path)
                except ID3NoHeaderError:
                    tags = ID3()
                tags.add(TIT2(encoding=3, text=info.title))
                tags.add(TPE1(encoding=3, text=info.artist))
                if info.original_year:
                    tags.add(TDRC(encoding=3, text=info.original_year))
                if cover_data:
                    tags.add(
                        APIC(
                            encoding=3,
                            mime="image/jpeg",
                            type=3,
                            desc="Cover",
                            data=cover_data,
                        )
                    )
                tags.save(file_path)

            elif ext == ".wav":
                audio = WAVE(file_path)
                if audio.tags is None:
                    audio.add_tags()
                audio.tags.add(TIT2(encoding=3, text=info.title))  # type: ignore[union-attr]
                audio.tags.add(TPE1(encoding=3, text=info.artist))  # type: ignore[union-attr]
                if info.original_year:
                    audio.tags.add(TDRC(encoding=3, text=info.original_year))  # type: ignore[union-attr]
                if cover_data:
                    audio.tags.add(
                        APIC(
                            encoding=3,
                            mime="image/jpeg",
                            type=3,  # type: ignore[union-attr]
                            desc="Cover",
                            data=cover_data,
                        )
                    )
                audio.save()

            elif ext in {".m4a", ".aac"}:
                audio = MP4(file_path)
                audio["\xa9nam"] = info.title
                audio["\xa9ART"] = info.artist
                if info.original_year:
                    audio["\xa9day"] = info.original_year
                if cover_data:
                    audio["covr"] = [
                        MP4Cover(cover_data, imageformat=MP4Cover.FORMAT_JPEG)
                    ]
                audio.save()

            else:
                print(f"[write_tags] 不支援的格式：{ext}，略過 tag 寫入")
                return

        except Exception as e:
            print(f"[write_tags] ⚠️  寫入 tag 失敗（{Path(file_path).name}）：{e}")

    @staticmethod
    def _file_hash(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                h.update(chunk)
        return h.hexdigest()

    @staticmethod
    def _remove_if_duplicate(new_path: Path) -> None:
        """
        若新檔名包含年份（如 Artist - Title (2020).ext），
        則檢查同目錄是否有不含年份的同名舊檔（Artist - Title.ext）。
        hash 相同時刪除舊檔，不同時保留並警告。
        """
        stem = new_path.stem  # e.g. "Artist - Title (2020)"
        # 去掉尾端的 " (YYYY)" 部分
        candidate_stem = re.sub(r"\s+\(\d{4}\)$", "", stem)
        if candidate_stem == stem:
            return  # 新名沒有年份，無需處理
        candidate = new_path.parent / f"{candidate_stem}{new_path.suffix}"
        if not candidate.exists():
            return
        if MusicBrainz._file_hash(new_path) == MusicBrainz._file_hash(candidate):
            candidate.unlink()
            print(f"   🗑  已刪除重複舊檔：{candidate.name}")
        else:
            print(f"   ⚠️  同名但內容不同，保留兩份：{candidate.name}")

    @staticmethod
    def _parse_stem(stem: str) -> tuple[str | None, str]:
        """
        從檔名 stem 解析出 (artist_hint, title)。

        規則：
          'Artist - Title' → ('Artist', 'Title')
          'NA - Title'     → (None, 'Title')
          'Title'          → (None, 'Title')
        """
        if " - " in stem:
            artist_part, _, title_part = stem.partition(" - ")
            if artist_part.upper() == "NA":
                return None, title_part
            return artist_part, title_part
        return None, stem

    @staticmethod
    def _build_stem(artist: str, title: str, year: str | None) -> str:
        if year:
            return f"{artist} - {title} ({year})"
        return f"{artist} - {title}"


# ------------------------------------------------------------------
# 模組驗證：python script/musicbrainz.py
# ------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 55)
    print("  MusicBrainz 模組驗證")
    print("=" * 55)

    mb = MusicBrainz()

    # --- 1. 文字搜尋測試 ---
    print("\n[1] 文字搜尋測試（Thriller / Michael Jackson）...")
    info = mb.search_recording("Thriller", artist_hint="Michael Jackson")
    if info:
        print(f"    ✅ 找到：{info.artist} - {info.title} ({info.original_year})")
    else:
        print("    ❌ 查無結果")

    # --- 2. 環境檢查 ---
    print("\n[2] 環境檢查...")
    has_fpcalc = bool(shutil.which("fpcalc"))
    has_key = bool(mb._acoustid_api_key)
    print(
        f"    fpcalc  : {'✅ 已安裝' if has_fpcalc else '❌ 未安裝（brew install chromaprint）'}"
    )
    print(
        f"    API key : {'✅ 已設定' if has_key else '❌ 未設定（export ACOUSTID_API_KEY=...）'}"
    )

    # --- 3. 指紋查詢提示 ---
    print("\n[3] 指紋查詢...")
    if has_fpcalc and has_key:
        import sys

        if len(sys.argv) > 1:
            fp_path = sys.argv[1]
            print(f"    測試檔案：{fp_path}")
            fp_info = mb.fingerprint_lookup(fp_path)
            if fp_info:
                print(
                    f"    ✅ 找到：{fp_info.artist} - {fp_info.title} ({fp_info.original_year})"
                )
            else:
                print("    ❌ 指紋查詢失敗")
        else:
            print("    （傳入音訊檔路徑作為引數可測試指紋查詢）")
            print("    用法：python script/musicbrainz.py /path/to/song.flac")
    else:
        print("    ⚠️  環境未就緒，略過指紋測試")

    print("\n" + "=" * 55)
