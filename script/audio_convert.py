#!/usr/bin/env python3
"""
通用音訊轉檔工具（跨平台）

特點：
- 預設行為等同 opus -> flac
- 可自訂輸入/輸出資料夾
- 支援常見格式互轉
- 兩階段並行：
  1) multiprocessing：建立轉檔工作清單
  2) multithreading：平行執行 ffmpeg 轉檔
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import errno
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_FORMATS = {"flac", "mp3", "m4a", "aac", "opus", "ogg", "wav"}
AUTO_FORMAT = "auto"


TARGET_CODEC = {
    "flac": "flac",
    "mp3": "mp3",
    "m4a": "aac",
    "aac": "aac",
    "opus": "opus",
    "ogg": "vorbis",
    "wav": "pcm_s16le",
}


@dataclass(frozen=True)
class ConvertJob:
    src: Path
    dst: Path


@dataclass(frozen=True)
class ConvertResult:
    ok: bool
    src: Path
    dst: Path
    attempts: int
    mode: str  # encoded | copied | failed
    message: str
    reason: str | None = None


def _normalize_bitrate(value: str) -> str:
    value = value.strip().lower()
    if value.isdigit():
        return f"{value}k"
    if value.endswith("k") and value[:-1].isdigit():
        return value
    raise ValueError("bitrate 格式錯誤，請使用如 320k、512k、640k")


def _collect_sources(
    input_dir: Path,
    src_format: str,
    recursive: bool,
    dst_format: str,
) -> list[Path]:
    if src_format == AUTO_FORMAT:
        candidates = SUPPORTED_FORMATS - {dst_format}
        patterns = [f"*.{ext}" for ext in sorted(candidates)]
    else:
        patterns = [f"*.{src_format}"]

    files: list[Path] = []
    for pattern in patterns:
        if recursive:
            files.extend([p for p in input_dir.rglob(pattern) if p.is_file()])
        else:
            files.extend([p for p in input_dir.glob(pattern) if p.is_file()])

    # 去重並穩定排序
    return sorted(set(files))


def _build_job(task: tuple[str, str, str, str, bool]) -> ConvertJob | None:
    src_str, input_dir_str, output_dir_str, dst_format, overwrite = task
    src = Path(src_str)
    input_dir = Path(input_dir_str)
    output_dir = Path(output_dir_str)

    rel = src.relative_to(input_dir)
    dst = (output_dir / rel).with_suffix(f".{dst_format}")

    if dst.exists() and not overwrite:
        return None
    return ConvertJob(src=src, dst=dst)


def _codec_args(dst_format: str, bitrate: str, flac_compression: int) -> list[str]:
    if dst_format == "flac":
        return ["-c:a", "flac", "-compression_level", str(flac_compression)]
    if dst_format == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", bitrate]
    if dst_format in {"m4a", "aac"}:
        return ["-c:a", "aac", "-b:a", bitrate]
    if dst_format == "opus":
        return ["-c:a", "libopus", "-b:a", bitrate]
    if dst_format == "ogg":
        return ["-c:a", "libvorbis", "-b:a", bitrate]
    if dst_format == "wav":
        return ["-c:a", "pcm_s16le"]
    raise ValueError(f"不支援的目標格式：{dst_format}")


def _bitrate_to_int(value: str) -> int | None:
    value = value.strip().lower()
    if value.endswith("k") and value[:-1].isdigit():
        return int(value[:-1]) * 1000
    if value.isdigit():
        return int(value) * 1000
    return None


def _probe_audio(file_path: Path) -> dict[str, int | str] | None:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_name,bit_rate",
        "-of",
        "json",
        str(file_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)
        streams = data.get("streams", [])
        if not streams:
            return None
        stream = streams[0]
        out: dict[str, int | str] = {}
        codec_name = stream.get("codec_name")
        if isinstance(codec_name, str):
            out["codec_name"] = codec_name
        bit_rate = stream.get("bit_rate")
        if isinstance(bit_rate, str) and bit_rate.isdigit():
            out["bit_rate"] = int(bit_rate)
        return out
    except Exception:
        return None


def _should_stream_copy(
    src_info: dict[str, int | str] | None, dst_format: str, bitrate: str
) -> bool:
    if not src_info:
        return False

    src_codec = src_info.get("codec_name")
    target_codec = TARGET_CODEC.get(dst_format)
    if (
        not isinstance(src_codec, str)
        or target_codec is None
        or src_codec != target_codec
    ):
        return False

    if dst_format in {"flac", "wav"}:
        return True

    target_bitrate = _bitrate_to_int(bitrate)
    src_bitrate = src_info.get("bit_rate")
    if not isinstance(src_bitrate, int) or target_bitrate is None:
        return False

    # 來源位元率已達目標時，避免重編碼造成品質再下降
    return src_bitrate >= target_bitrate


def _run_convert(
    job: ConvertJob,
    dst_format: str,
    bitrate: str,
    flac_compression: int,
    overwrite: bool,
    retries: int,
    skip_reencode: bool,
) -> ConvertResult:
    dst = job.dst
    dst.parent.mkdir(parents=True, exist_ok=True)

    src_info = _probe_audio(job.src) if skip_reencode else None
    do_copy = _should_stream_copy(src_info, dst_format, bitrate)

    codec_args = (
        ["-c:a", "copy"]
        if do_copy
        else _codec_args(dst_format, bitrate, flac_compression)
    )
    mode = "copied" if do_copy else "encoded"

    max_attempts = max(1, retries + 1)
    last_reason = "unknown ffmpeg error"

    for attempt in range(1, max_attempts + 1):
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-y" if overwrite else "-n",
            "-i",
            str(job.src),
            "-vn",
            "-map_metadata",
            "0",
            *codec_args,
            str(dst),
        ]

        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            tag = "COPY" if do_copy else "OK"
            return ConvertResult(
                ok=True,
                src=job.src,
                dst=dst,
                attempts=attempt,
                mode=mode,
                message=f"{tag} {job.src.name} -> {dst.name} (attempt {attempt})",
            )

        err = (result.stderr or "").strip().splitlines()
        last_reason = err[-1] if err else "unknown ffmpeg error"

    return ConvertResult(
        ok=False,
        src=job.src,
        dst=dst,
        attempts=max_attempts,
        mode="failed",
        reason=last_reason,
        message=f"FAIL {job.src.name} -> {dst.name} after {max_attempts} attempts: {last_reason}",
    )


def _default_output_dir(input_dir: Path, src_format: str, dst_format: str) -> Path:
    if src_format == "opus" and dst_format == "flac":
        return input_dir / "flac_output"
    return input_dir / f"{dst_format}_output"


def _write_error_report(csv_path: Path, results: list[ConvertResult]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "source", "target", "attempts", "reason"])
        timestamp = dt.datetime.now().isoformat(timespec="seconds")
        for r in results:
            if r.ok:
                continue
            writer.writerow(
                [timestamp, str(r.src), str(r.dst), r.attempts, r.reason or ""]
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="通用音訊轉檔工具（支援 multiprocessing + multithreading）"
    )
    parser.add_argument("--input-dir", default=".", help="輸入資料夾，預設為目前資料夾")
    parser.add_argument(
        "--output-dir", default=None, help="輸出資料夾，預設依目標格式自動決定"
    )

    parser.add_argument(
        "--from-format",
        default=AUTO_FORMAT,
        choices=[AUTO_FORMAT, *sorted(SUPPORTED_FORMATS)],
        help="來源格式，預設 auto（自動偵測）",
    )
    parser.add_argument(
        "--to-format",
        default="opus",
        choices=sorted(SUPPORTED_FORMATS),
        help="目標格式，預設 opus",
    )
    parser.add_argument(
        "--bitrate",
        default="320k",
        help="有損格式目標 bitrate，預設 320k，可設 512k/640k",
    )
    parser.add_argument(
        "--flac-compression",
        type=int,
        default=8,
        choices=range(0, 13),
        metavar="0-12",
        help="FLAC 壓縮等級，預設 8",
    )

    parser.add_argument("--recursive", action="store_true", help="遞迴掃描子資料夾")
    parser.add_argument("--overwrite", action="store_true", help="覆寫已存在輸出檔")
    parser.add_argument(
        "--dry-run", action="store_true", help="只顯示將執行的轉檔，不實際執行"
    )

    cpu = os.cpu_count() or 4
    parser.add_argument(
        "--processes",
        type=int,
        default=max(1, cpu // 2),
        help="multiprocessing worker 數，預設 CPU 一半",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=min(8, cpu * 2),
        help="thread worker 數，預設 min(8, CPU*2)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="每個檔案失敗重試次數，預設 2（總嘗試 3 次）",
    )
    parser.add_argument(
        "--error-report",
        default=None,
        help="失敗報表 CSV 路徑，預設為輸出資料夾convert_errors.csv",
    )
    parser.add_argument(
        "--skip-reencode",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="先用 ffprobe 比對，若可避免重編碼則改用 stream copy（預設開啟）",
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if shutil.which("ffmpeg") is None:
        print("[錯誤] 找不到 ffmpeg，請先安裝 ffmpeg。")
        return 2

    if args.skip_reencode and shutil.which("ffprobe") is None:
        print("[警告] 找不到 ffprobe，將停用 skip-reencode 功能")
        args.skip_reencode = False

    if args.from_format != AUTO_FORMAT and args.from_format == args.to_format:
        print("[錯誤] 來源與目標格式不可相同。")
        return 2

    input_dir = Path(args.input_dir).expanduser().resolve()
    if not input_dir.exists() or not input_dir.is_dir():
        print(f"[錯誤] 輸入資料夾不存在：{input_dir}")
        return 2

    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else _default_output_dir(input_dir, args.from_format, args.to_format)
    )

    try:
        bitrate = _normalize_bitrate(args.bitrate)
    except ValueError as e:
        print(f"[錯誤] {e}")
        return 2

    sources = _collect_sources(
        input_dir, args.from_format, args.recursive, args.to_format
    )
    if not sources:
        if args.from_format == AUTO_FORMAT:
            print(f"沒有找到可轉成 .{args.to_format} 的來源檔案：{input_dir}")
        else:
            print(f"沒有找到 .{args.from_format} 檔案：{input_dir}")
        return 0

    if args.from_format == AUTO_FORMAT:
        print(f"找到 {len(sources)} 個可轉檔案（auto -> {args.to_format}）")
    else:
        print(f"找到 {len(sources)} 個 .{args.from_format} 檔案")
    print(f"輸入資料夾: {input_dir}")
    print(f"輸出資料夾: {output_dir}")
    print(f"轉檔格式: {args.from_format} -> {args.to_format}")
    if args.to_format != "flac":
        print(f"bitrate: {bitrate}")
    print(f"並行設定: processes={args.processes}, threads={args.threads}")
    print(f"重試次數: {args.retries}")
    print(f"skip re-encode: {'on' if args.skip_reencode else 'off'}")

    raw_tasks = [
        (str(src), str(input_dir), str(output_dir), args.to_format, args.overwrite)
        for src in sources
    ]

    # 第一階段：使用 multiprocessing 建立工作（適合大量檔案時的前處理切分）
    jobs: list[ConvertJob] = []
    with ProcessPoolExecutor(
        max_workers=max(1, args.processes),
        mp_context=multiprocessing.get_context("spawn"),
    ) as pool:
        for job in pool.map(_build_job, raw_tasks, chunksize=32):
            if job is None:
                continue
            jobs.append(job)

    if not jobs:
        print("沒有需要轉換的檔案（可能都已存在且未開啟 --overwrite）")
        return 0

    print(f"準備轉換 {len(jobs)} 個檔案")

    if args.dry_run:
        for job in jobs:
            try:
                print(f"DRY-RUN: {job.src} -> {job.dst}")
            except BrokenPipeError:
                return 0
        return 0

    ok_count = 0
    copied_count = 0
    fail_count = 0
    failed_results: list[ConvertResult] = []

    # 第二階段：使用 multithreading 平行啟動 ffmpeg subprocess
    with ThreadPoolExecutor(max_workers=max(1, args.threads)) as pool:
        futures = [
            pool.submit(
                _run_convert,
                job,
                args.to_format,
                bitrate,
                args.flac_compression,
                args.overwrite,
                args.retries,
                args.skip_reencode,
            )
            for job in jobs
        ]

        for fut in as_completed(futures):
            result = fut.result()
            try:
                print(result.message)
            except BrokenPipeError:
                return 0
            if result.ok:
                ok_count += 1
                if result.mode == "copied":
                    copied_count += 1
            else:
                fail_count += 1
                failed_results.append(result)

    print(
        f"完成：成功 {ok_count}（copy {copied_count}）"
        f"，失敗 {fail_count}，輸出目錄 {output_dir}"
    )

    if failed_results:
        report_path = (
            Path(args.error_report).expanduser().resolve()
            if args.error_report
            else output_dir / "convert_errors.csv"
        )
        _write_error_report(report_path, failed_results)
        print(f"失敗報表已輸出：{report_path}")

    return 1 if fail_count else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        # 支援輸出被管線提前中止（例如 | head）
        try:
            sys.stderr.close()
        except OSError as e:
            if e.errno != errno.EBADF:
                raise
        sys.exit(0)
