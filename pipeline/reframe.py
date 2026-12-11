"""6. 縦型化: 切り出したクリップごとに、映っている人数から方式を選んで 1080x1920 にする。

  1 人 → single（顔を大きく切り取る） / 2 人並び → split（上下分割） / 大人数・人なし → blur（ぼかし背景）
処理の中身は layout パッケージ（vertical.py と同じ）。判定結果は clip_XX.layout.json に残し、
字幕の工程が字幕・タイトルの置き場所に使う。
"""
from __future__ import annotations

from layout import classify, detect
from layout import render as lrender

from . import cut, refine
from .common import Context, StepError, log, read_json, up_to_date, write_json

NAME = "reframe"
LAYOUT_VERSION = 3  # 判定の中身が変わったら上げる（古い判定結果をやり直させる）。2: カットごとに切り替え、3: カットの基準 0.2
NAMES = {"single": "1 人を大きく切り取り", "split": "上下に分割", "blur": "ぼかし背景", "mixed": "カットごとに切り替え"}


def clip_path(ctx: Context, index: int):
    return ctx.work / "reframe" / f"clip_{index:02d}.mp4"


def layout_path(ctx: Context, index: int):
    return ctx.work / "reframe" / f"clip_{index:02d}.layout.json"


def load_layout(ctx: Context, index: int) -> dict | None:
    p = layout_path(ctx, index)
    return read_json(p) if p.exists() else None


def _setting(ctx: Context) -> str:
    return ctx.cfg.get("reframe", {}).get("layout", "auto")


def is_fresh(ctx: Context) -> bool:
    if not refine.output(ctx).exists():
        return False
    n = len(refine.load_clips(ctx))
    outs = [clip_path(ctx, i) for i in range(1, n + 1)] + [layout_path(ctx, i) for i in range(1, n + 1)]
    if not up_to_date(outs, [cut.clip_path(ctx, i) for i in range(1, n + 1)]):
        return False
    return all((load_layout(ctx, i) or {}).get("setting") == _setting(ctx)
               and (load_layout(ctx, i) or {}).get("version") == LAYOUT_VERSION for i in range(1, n + 1))


def run(ctx: Context) -> None:
    n = len(refine.load_clips(ctx))
    out_dir = ctx.work / "reframe"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("clip_*"):
        old.unlink()
    setting = _setting(ctx)
    for i in range(1, n + 1):
        src = cut.clip_path(ctx, i)
        if not src.exists():
            raise StepError(f"{src.name} がありません。先に cut を実行してください")
        an = detect.analyze(src)
        d = classify.classify(an, setting)
        enc = lrender.write(src, d, an.width, an.height, clip_path(ctx, i))
        write_json(layout_path(ctx, i), {
            "version": LAYOUT_VERSION, "setting": setting, "layout": d.layout, "reason": d.reason, "stats": d.stats,
            "source_size": [an.width, an.height], "cuts": an.cuts,
            **lrender.placements_for(d, an.width, an.height),
            "parts": classify.parts_info(d),
        })
        log.info(f"clip_{i:02d}: {NAMES[d.layout]} → {clip_path(ctx, i).name}（{enc}）")
        for part in d.parts:
            log.info(f"    {part.start:.1f}〜{part.end:.1f} 秒: {NAMES[part.layout]}（{part.reason}）")
