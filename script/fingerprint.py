"""
acoustid.py
AcoustID 聲波指紋客戶端 — 用 fpcalc 生成指紋，查詢 AcoustID API 取得 MusicBrainz UUID。

依賴：
  brew install chromaprint   # 提供 fpcalc 指令
  export ACOUSTID_API_KEY=your_key_here

  申請免費 key：https://acoustid.org/new-application
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import urllib.error


class AcoustIDClient:
    """
    AcoustID 指紋查詢客戶端。

    用法：
        client = AcoustIDClient(api_key="your_key")
        mb_id = client.get_mb_id("/path/to/song.flac")
        # mb_id 為 MusicBrainz recording UUID，可傳給 MusicBrainz._mb_recording_by_id
    """

    API_BASE = "https://api.acoustid.org/v2"
    RATE_LIMIT = 0.4  # 秒，AcoustID 規定每秒最多 3 次

    def __init__(
        self,
        api_key: str,
        user_agent: str = "my-locking-music/1.0 (github.com/local)",
    ):
        self._api_key = api_key
        self._user_agent = user_agent
        self._last_request: float = 0.0

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_mb_id(self, file_path: str) -> str | None:
        """
        對音訊檔案執行指紋查詢，回傳 MusicBrainz recording UUID。
        找不到或工具缺失時回傳 None。
        """
        mb_ids = self.get_mb_ids(file_path)
        return mb_ids[0] if mb_ids else None

    def get_mb_ids(self, file_path: str) -> list[str]:
        """
        對音訊檔案執行指紋查詢，回傳候選 MusicBrainz recording UUID 清單（依分數排序）。
        找不到或工具缺失時回傳空清單。
        """
        if not shutil.which("fpcalc"):
            print("[AcoustID] 找不到 fpcalc，請執行：brew install chromaprint")
            return []

        fp_data = self._run_fpcalc(file_path)
        if fp_data is None:
            return []

        return self._lookup(fp_data["duration"], fp_data["fingerprint"])

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _run_fpcalc(file_path: str) -> dict | None:
        """執行 fpcalc，回傳 {'duration': int, 'fingerprint': str}"""
        try:
            result = subprocess.run(
                ["fpcalc", "-json", file_path],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode != 0:
                print(f"[fpcalc] 錯誤：{result.stderr.strip()}")
                return None
            data = json.loads(result.stdout)
            return {
                "duration": int(data["duration"]),
                "fingerprint": data["fingerprint"],
            }
        except Exception as e:
            print(f"[fpcalc] 例外：{e}")
            return None

    def _lookup(self, duration: int, fingerprint: str) -> list[str]:
        """呼叫 AcoustID API，回傳候選 MB recording UUID 清單（由高分到低分）。"""
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.RATE_LIMIT:
            time.sleep(self.RATE_LIMIT - elapsed)

        url = f"{self.API_BASE}/lookup"
        body = urllib.parse.urlencode(
            {
                "client": self._api_key,
                "duration": str(duration),
                "fingerprint": fingerprint,
                "meta": "recordingids",
                "format": "json",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "User-Agent": self._user_agent,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read())
            self._last_request = time.monotonic()

            if data.get("status") != "ok":
                return []
            results = data.get("results", [])
            if not results:
                return []

            candidates: list[str] = []
            seen: set[str] = set()
            for result in sorted(
                results, key=lambda r: r.get("score", 0), reverse=True
            ):
                for recording in result.get("recordings", []):
                    rec_id = recording.get("id")
                    if rec_id and rec_id not in seen:
                        seen.add(rec_id)
                        candidates.append(rec_id)
            return candidates
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            if detail:
                print(f"[AcoustID] HTTP {e.code}：{detail[:300]}")
            else:
                print(f"[AcoustID] HTTP {e.code}：{e.reason}")
            self._last_request = time.monotonic()
            return []
        except Exception as e:
            print(f"[AcoustID] 請求失敗：{e}")
            self._last_request = time.monotonic()
            return []
