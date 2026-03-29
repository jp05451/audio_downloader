# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Output

all output should use tradition chinese

## Editing

everytime you editiing or answering question are using planning-with-files and superpower skills discuss with me untill i confirm the plan and allow you to edit

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). System tools via Homebrew:

```bash
brew install yt-dlp jq ffmpeg       # required
brew install chromaprint             # optional, for audio fingerprinting
uv sync
```

For audio fingerprint lookups, set `ACOUSTID_API_KEY` environment variable (get a free key at acoustid.org).

## Common Commands

```bash
# Download a YouTube Music playlist
uv run python script/download_music.py "<YouTube Music playlist URL>"
uv run python script/download_music.py "<URL>" 140   # specify format ID

# Validate MusicBrainz module / environment check
uv run python script/musicbrainz.py
uv run python script/musicbrainz.py /path/to/song.flac   # test fingerprint lookup

# Convert opus files to FLAC
./script/opus2flac.sh /path/to/music

# Rename files — remove bracketed suffixes like [abc123] (dry-run by default)
./script/rename.sh /path/to/folder
./script/rename.sh /path/to/folder --apply   # actually rename
```

## Architecture

The project automates downloading YouTube Music playlists and enriching metadata for files where the artist is unknown.

**`script/download_music.py`** — entry point. Downloads audio via `yt-dlp`, names files `Artist - Title.ext`. When YouTube lacks artist info, names files `NA - Title.ext`, then automatically calls `MusicBrainz.fix_missing_artists()` after download.

**`script/musicbrainz.py`** — `MusicBrainz` class wrapping two APIs:
- MusicBrainz text search (`/ws/2/recording/`) — first attempt, by title + optional artist hint
- AcoustID fingerprint lookup (`fpcalc` → AcoustID API → MusicBrainz by UUID) — fallback when text search fails
- Rate limits: 1 req/s for MusicBrainz, 3 req/s for AcoustID
- `fix_missing_artists(directory)` scans for `NA - *.ext` files and renames them to `Artist - Title (Year).ext`

**`script/opus2flac.sh`** — batch converts `.opus` → `.flac` using ffmpeg, outputs to `flac_output/` subdirectory.

**`script/rename.sh`** — strips bracketed YouTube IDs (e.g. `Song Title [dQw4w9WgXcQ].opus` → `Song Title.opus`). Dry-run by default.

## Configuration

Edit constants at the top of `script/download_music.py`:

| Variable | Default | Description |
|----------|---------|-------------|
| `OUTPUT_FOLDER` | `download_music` | Download directory |
| `DEFAULT_FORMAT` | `bestaudio` | Audio format |
| `PARALLEL_DOWNLOADS` | `4` | Concurrent downloads |
| `BROWSER_COOKIES` | `safari` | Browser for cookie extraction |
| `COOKIES_FILE` | `cookies.txt` | Path to manually exported cookies |

If Safari cookies fail from Python (macOS TCC restriction), export manually:
```bash
yt-dlp --cookies-from-browser safari --cookies ~/yt-cookies.txt --flat-playlist -j "anyURL" > /dev/null
```
Then set `COOKIES_FILE` to `~/yt-cookies.txt`.
