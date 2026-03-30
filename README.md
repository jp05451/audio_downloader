# my-locking-music

從 YouTube Music 下載歌單，並自動補全缺少歌手資訊的音訊檔案。

---

## 依賴

### 系統工具（必要）

macOS

```bash
brew install yt-dlp jq ffmpeg
```

Linux（若 apt 版本過舊，建議改用官方最新單檔）：

```bash
sudo apt remove yt-dlp

sudo wget https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -O /usr/local/bin/yt-dlp
sudo chmod a+rx /usr/local/bin/yt-dlp

# 確保 PATH 含 /usr/local/bin
echo 'export PATH="/usr/local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

| 工具 | 用途 |
|------|------|
| `yt-dlp` | 下載 YouTube / YouTube Music 音訊 |
| `jq` | 解析歌單 JSON |
| `ffmpeg` | 音訊格式轉換 |

### 系統工具（指紋查詢用，選用）

macOS

```bash
brew install chromaprint
```

Ubuntu

```bash
sudo apt update
sudo apt install -y libchromaprint-tools

# 驗證
which fpcalc
fpcalc -version
```

| 工具 | 用途 |
|------|------|
| `fpcalc` | 生成聲波指紋（Chromaprint 提供） |

### Python 套件

需要 Python 3.12+，使用 [uv](https://docs.astral.sh/uv/) 管理：

```bash
uv sync
```

| 套件 | 用途 |
|------|------|
| `pyacoustid` | AcoustID 聲波指紋查詢 |
| `beets` | 音樂管理工具 |

### AcoustID API Key（指紋查詢用，選用）

前往 [acoustid.org/new-application](https://acoustid.org/new-application) 免費申請，申請後設定環境變數：

```bash
export ACOUSTID_API_KEY=your_key_here
```

---

## 工作流程

### 1. 下載歌單

```bash
uv run python script/download_music.py "<YouTube Music 歌單 URL>"
uv run python script/download_music.py "<URL>" 140   # 指定格式
uv run python script/download_music.py --metadata-only   # 略過下載，只補全 metadata
uv run python script/download_music.py -h               # 查看所有參數
```

下載完成後，音訊檔會存放在 `download_music/` 目錄，命名格式為：

```
藝術家 - 歌名.副檔名
```

若 YouTube 沒有歌手資訊，檔名前綴會是 `NA`，例如 `NA - Some Song.opus`。

### 2. 補全缺少歌手的檔案

下載結束後會自動執行，也可以單獨用 `--metadata-only` 觸發：

```bash
uv run python script/download_music.py --metadata-only
```

**補全策略（兩段式 fallback）：**

```
文字搜尋（歌名 → MusicBrainz）
  → 成功：寫入 tag + 重新命名
  → 失敗：聲波指紋（fpcalc + AcoustID → MusicBrainz）
             → 成功：寫入 tag + 重新命名
             → 失敗：略過，保留 NA 前綴
```

成功補全後，檔名格式為：

```
藝術家 - 歌名 (發行年份).副檔名
藝術家 A & 藝術家 B - 歌名.副檔名   # 合作曲
```

同時會將 `title`、`artist`、`date` 寫入音訊檔案的 tag（FLAC/Opus/OGG → Vorbis comments；MP3/WAV → ID3；M4A/AAC → iTunes atoms）。

若補全後與已存在的同內容舊檔重複（例如 `藝術家 - 歌名.opus` vs `藝術家 - 歌名 (2020).opus`），會自動以 SHA-256 比對並刪除舊檔。

### 3. 驗證 MusicBrainz 模組

```bash
uv run python script/musicbrainz.py                         # 環境檢查 + 文字搜尋測試
uv run python script/musicbrainz.py /path/to/song.flac      # 額外測試指紋查詢
```

---

## 設定

在 `script/download_music.py` 頂部修改：

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `OUTPUT_FOLDER` | `download_music` | 下載目錄 |
| `DEFAULT_FORMAT` | `bestaudio` | 預設音訊格式 |
| `PARALLEL_DOWNLOADS` | `4` | 同時下載數量 |
| `BROWSER_COOKIES` | `safari` | 讀取 cookies 的瀏覽器 |
| `COOKIES_FILE` | `cookies.txt` | 手動匯出的 cookies 檔案路徑 |

### Cookies 說明

若從 Python subprocess 無法讀取 Safari cookies（macOS TCC 限制），先在 Terminal 手動匯出：

```bash
yt-dlp --cookies-from-browser safari --cookies ~/yt-cookies.txt \
  --flat-playlist -j "anyURL" > /dev/null
```

然後將 `COOKIES_FILE` 設為該路徑（`~/yt-cookies.txt`）。

---

## 專案結構

```
my-locking-music/
├── script/
│   ├── download_music.py   # 下載入口（argparse，支援 --metadata-only）
│   ├── musicbrainz.py      # MusicBrainz API client（文字搜尋 + tag 寫入 + 去重）
│   ├── fingerprint.py      # AcoustIDClient（fpcalc + AcoustID API，獨立模組）
│   ├── opus2flac.sh        # opus 轉 flac 工具腳本
│   └── rename.sh           # 移除檔名中的 YouTube ID 括號
├── pyproject.toml
└── download_music/         # 下載結果（git 忽略）
```
