"""1. 音声抽出: 動画から 16kHz・モノラルの wav を取り出す。"""
from __future__ import annotations

from .common import Context, log, run_ffmpeg, up_to_date

NAME = "audio"


def output(ctx: Context):
    return ctx.work / "audio.wav"


def is_fresh(ctx: Context) -> bool:
    return up_to_date([output(ctx)], [ctx.source])


def run(ctx: Context) -> None:
    out = output(ctx)
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(ctx, ["-i", str(ctx.source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)])
    log.info(f"音声を書き出しました: {out.name}（{out.stat().st_size / 1e6:.1f} MB）")
