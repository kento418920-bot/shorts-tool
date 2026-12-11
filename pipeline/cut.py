"""5. 切り出し: FFmpeg で各区間を切り出す（切り口を正確にするため再エンコード）。"""
from __future__ import annotations

from . import refine
from .common import Context, encode_with_fallback, log, up_to_date

NAME = "cut"


def clip_path(ctx: Context, index: int):
    return ctx.work / "cut" / f"clip_{index:02d}.mp4"


def is_fresh(ctx: Context) -> bool:
    if not refine.output(ctx).exists():
        return False
    clips = refine.load_clips(ctx)
    outs = [clip_path(ctx, i) for i in range(1, len(clips) + 1)]
    return up_to_date(outs, [refine.output(ctx), ctx.source])


def run(ctx: Context) -> None:
    clips = refine.load_clips(ctx)
    out_dir = ctx.work / "cut"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("clip_*.mp4"):
        old.unlink()
    for i, c in enumerate(clips, 1):
        out = clip_path(ctx, i)
        enc = encode_with_fallback(ctx, lambda venc: [
            "-ss", f"{c['start']:.3f}", "-to", f"{c['end']:.3f}", "-i", str(ctx.source),
            "-map", "0:v:0", "-map", "0:a:0?", *venc,
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)])
        log.info(f"clip_{i:02d}: {c['start']:.1f}〜{c['end']:.1f} 秒 → {out.name}（{enc}）")
