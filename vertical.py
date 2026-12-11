"""横長の動画を、映っている人数に合わせて自動で縦型にする。

  python vertical.py 動画.mp4 [動画2.mp4 ...] [--layout auto|single|split|blur]

  1 人で話している   → single（顔を大きく切り取る）
  2 人が並んで話す   → split （上下に分割）
  大人数・引きの画   → blur  （横長のまま中央に置き、周りをぼかす）

出力（元の動画と同じ場所）:
  <動画名>_vertical.mp4          縦型の動画
  <動画名>_vertical.layout.json  判定結果と、字幕・タイトルの置き場所（subs.py が読む）
  <動画名>_vertical.png          確認用の一覧
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import typer

from layout import classify, detect
from layout import render as lrender
from pipeline.common import find_tool, setup_logging

app = typer.Typer(add_completion=False, help="横長の動画を、人数に合わせて自動で縦型にする")
log = logging.getLogger("shorts")
NAMES = {"single": "1 人を大きく切り取り", "split": "上下に分割", "blur": "ぼかし背景", "mixed": "カットごとに切り替え"}


def outputs(video: Path) -> dict[str, Path]:
    base = video.with_suffix("")
    return {"video": base.with_name(base.name + "_vertical.mp4"),
            "layout": base.with_name(base.name + "_vertical.layout.json"),
            "sheet": base.with_name(base.name + "_vertical.png")}


def preview(video: Path, duration: float, out: Path, n: int = 6) -> None:
    with tempfile.TemporaryDirectory(prefix="vert_") as tmp:
        for i in range(n):
            t = duration * (i + 0.5) / n
            subprocess.run([find_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video),
                            "-frames:v", "1", "-vf", "scale=240:-2", str(Path(tmp) / f"f_{i:02d}.png")])
        subprocess.run([find_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(Path(tmp) / "f_%02d.png"),
                        "-vf", f"tile={n}x1:padding=6:color=white", "-frames:v", "1", str(out)])


def convert(video: Path, layout: str) -> dict:
    p = outputs(video)
    t0 = time.time()
    log.info("解析中: %s", video.name)
    an = detect.analyze(video)
    d = classify.classify(an, layout)
    log.info("  判定: %s", NAMES[d.layout])
    for part in d.parts:
        log.info("    %.1f〜%.1f 秒: %s（%s）", part.start, part.end, NAMES[part.layout], part.reason)
    enc = lrender.write(video, d, an.width, an.height, p["video"])
    preview(p["video"], an.duration, p["sheet"])
    info = {
        "source": str(video), "layout": d.layout, "reason": d.reason, "stats": d.stats,
        "source_size": [an.width, an.height], "cuts": an.cuts,
        **lrender.placements_for(d, an.width, an.height),
        "parts": classify.parts_info(d),
    }
    p["layout"].write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("  書き出し完了（%s、%.0f 秒）: %s", enc, time.time() - t0, p["video"])
    return info


@app.command()
def main(videos: list[Path], layout: str = typer.Option("auto", help="auto / single / split / blur")):
    """動画を縦型にする（複数まとめて渡せる）。"""
    results = []
    for v in videos:
        if not v.exists():
            log.error("動画が見つかりません: %s", v)
            continue
        try:
            results.append((v.name, convert(v.resolve(), layout)["layout"]))
        except (RuntimeError, ValueError) as e:
            log.error("%s: %s", v.name, e)
            results.append((v.name, "失敗"))
    if len(results) > 1:
        log.info("まとめ: %s", " / ".join(f"{n} → {NAMES.get(l, l)}" for n, l in results))


if __name__ == "__main__":
    setup_logging()
    try:
        app()
    except (ValueError, RuntimeError) as e:
        log.error("%s", e)
        sys.exit(1)
