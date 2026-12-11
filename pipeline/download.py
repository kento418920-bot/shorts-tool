"""URL（YouTube など）が渡されたとき、yt-dlp で動画を取ってくる。

保存先は <work_dir>/_downloads/<動画ID>.mp4。2 回目以降は取り直さない。
権利を持っている動画、または許諾を得た動画だけに使うこと。
"""
from __future__ import annotations

import re
from pathlib import Path

from .common import StepError, find_tool, log, safe_name

FORMAT = "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"


def is_url(text: str) -> bool:
    return bool(re.match(r"^https?://", text.strip()))


def work_name(title: str, video_id: str) -> str:
    """作業フォルダの名前（タイトルの頭 + 動画 ID。同じタイトルの別動画と混ざらないように）。"""
    head = safe_name(title)[:40].strip() if title else ""
    return f"{head}_{video_id}" if head else video_id


def fetch(url: str, dest_dir: Path) -> tuple[Path, str]:
    """(動画ファイル, 作業フォルダの名前) を返す。"""
    import yt_dlp

    dest_dir.mkdir(parents=True, exist_ok=True)
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # yt-dlp の例外は種類が多いので、まとめて分かる言葉にする
        raise StepError(f"URL から動画の情報を取れませんでした: {e}") from e
    vid, title = info.get("id") or "video", info.get("title") or ""
    path = dest_dir / f"{vid}.mp4"
    if path.exists():
        log.info(f"ダウンロード済みの動画を使います: {path}")
        return path, work_name(title, vid)
    log.info(f"ダウンロード中: {title}（{info.get('duration_string', '?')}）")
    opts.update({"format": FORMAT, "merge_output_format": "mp4", "outtmpl": str(dest_dir / "%(id)s.%(ext)s"),
                 "ffmpeg_location": str(Path(find_tool("ffmpeg")).parent)})
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as e:
        raise StepError(f"ダウンロードに失敗しました: {e}") from e
    if not path.exists():
        raise StepError(f"ダウンロードしたはずの動画が見つかりません: {path}")
    log.info(f"ダウンロード完了: {path}（{path.stat().st_size / 1e6:.0f} MB）")
    return path, work_name(title, vid)
