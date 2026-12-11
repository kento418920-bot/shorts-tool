"""ASS 字幕を動画に焼き込む。確認用の静止画（一覧）も作る。

ffmpeg の subtitles フィルターはパスの書き方が厄介なので、一時フォルダに
subs.ass と fonts/ を置き、そこを作業フォルダにして相対パスで渡す。
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from pipeline.common import find_tool

from .ass import build_ass, font_paths
from .styles import Style
from .subsfile import SubsFile

log = logging.getLogger("shorts")


def probe_size(video: Path) -> tuple[int, int, float]:
    """(幅, 高さ, 長さ秒)。"""
    r = subprocess.run([find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height:format=duration", "-of", "json", str(video)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"動画を読めませんでした: {video}: {r.stderr.strip()}")
    d = json.loads(r.stdout)
    s = d["streams"][0]
    return int(s["width"]), int(s["height"]), float(d["format"]["duration"])


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def burn(video: Path, sf: SubsFile, style: Style, out: Path, *, keep_ass: Path | None = None,
         placement: dict | None = None) -> str:
    """字幕を焼き込んだ動画を書き出す。使ったエンコーダー名を返す。"""
    width, height, duration = probe_size(video)
    ass_text = build_ass(sf, style, width, height, duration=duration, placement=placement)
    if keep_ass:
        keep_ass.write_text(ass_text, encoding="utf-8")
    ffmpeg = find_tool("ffmpeg")
    with tempfile.TemporaryDirectory(prefix="subs_") as tmp:
        tmpdir = Path(tmp)
        (tmpdir / "subs.ass").write_text(ass_text, encoding="utf-8")
        (tmpdir / "fonts").mkdir()
        for f in font_paths(style):
            shutil.copy2(f, tmpdir / "fonts")
        vf = "subtitles=subs.ass:fontsdir=fonts"
        encoders = {
            "qsv": ["-c:v", "h264_qsv", "-preset", "slow", "-global_quality", "20", "-pix_fmt", "nv12"],
            "x264": ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"],
        }
        tmp_out = out.with_name(out.stem + ".tmp" + out.suffix)
        last = ""
        for name, args in encoders.items():
            # qsv は nv12 に変換してから渡す
            filt = vf + (",format=nv12" if name == "qsv" else "")
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video.resolve()),
                   "-vf", filt, *args, "-c:a", "copy", "-movflags", "+faststart", str(tmp_out.resolve())]
            r = _run(cmd, tmpdir)
            if r.returncode == 0:
                tmp_out.replace(out)
                return name
            last = r.stderr.strip()[-1500:]
            log.info("%s での書き出しに失敗、次の方法を試します", name)
        tmp_out.unlink(missing_ok=True)
        raise RuntimeError(f"字幕の焼き込みに失敗しました: {last}")


def contact_sheet(video: Path, sf: SubsFile, out: Path, *, columns: int = 6, max_frames: int = 12) -> None:
    """字幕ごとに 1 コマ取り出して一覧画像にする（確認用）。"""
    lines = sf.lines
    if not lines:
        return
    step = max(1, len(lines) // max_frames + (len(lines) % max_frames > 0))
    picks = lines[::step][:max_frames]
    ffmpeg = find_tool("ffmpeg")
    with tempfile.TemporaryDirectory(prefix="sheet_") as tmp:
        tmpdir = Path(tmp)
        for i, ln in enumerate(picks):
            t = ln.start + min(0.35, (ln.end - ln.start) / 2)  # ポンと出る動きが落ち着いた頃
            _run([ffmpeg, "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video.resolve()),
                  "-frames:v", "1", "-vf", "scale=270:-2", f"f_{i:03d}.png"], tmpdir)
        cols = min(columns, len(picks))
        rows = (len(picks) + cols - 1) // cols
        r = _run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", "f_%03d.png",
                  "-vf", f"tile={cols}x{rows}:padding=6:color=white", "-frames:v", "1", str(out.resolve())], tmpdir)
        if r.returncode != 0:
            raise RuntimeError(f"確認用の画像を作れませんでした: {r.stderr.strip()[-500:]}")
