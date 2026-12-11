"""8. 書き出し: 最終的な mp4 と clips.json、transcript.json を output/<動画名>/ に保存する。"""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from . import cut, highlight, refine, reframe, subtitle, transcribe
from captions import subsfile
from captions.ass import plain_lines

from .common import Context, StepError, log, read_json, up_to_date, write_json
from .schemas import Clip, ClipsFile

NAME = "export"


def _final_video(ctx: Context, index: int):
    """一番後ろまで進んだ工程の動画を使う（字幕 → 縦型 → 切り出し の順に探す）。"""
    for stage, mod in (("subtitle", subtitle), ("reframe", reframe), ("cut", cut)):
        p = mod.clip_path(ctx, index)
        if p.exists() and getattr(mod, "IMPLEMENTED", True):
            return stage, p
    raise StepError(f"clip_{index:02d} の動画がありません。先に cut を実行してください")


def is_fresh(ctx: Context) -> bool:
    if not refine.output(ctx).exists():
        return False
    clips = refine.load_clips(ctx)
    inputs = [refine.output(ctx), transcribe.output(ctx)]
    for i in range(1, len(clips) + 1):
        try:
            inputs.append(_final_video(ctx, i)[1])
        except StepError:
            return False
    return up_to_date([ctx.out / "clips.json"], inputs)


def _clip_text(segments, start: float, end: float) -> str:
    return "".join(s.text for s in segments if s.end > start and s.start < end)


def run(ctx: Context) -> None:
    clips = refine.load_clips(ctx)
    transcript = transcribe.load(ctx)
    hmeta = read_json(highlight.output(ctx)).get("meta", {})

    ctx.out.mkdir(parents=True, exist_ok=True)
    try:
        for old in ctx.out.glob("clip_*.mp4"):
            old.unlink()
    except PermissionError as e:
        raise StepError(f"{Path(e.filename).name} を別のアプリ（動画プレーヤーなど）が開いているため、上書きできません。"
                        f"閉じてから、もう一度実行してください（字幕までの結果は残っているので、書き出しだけやり直します）") from e

    stages = set()
    result = []
    for i, c in enumerate(clips, 1):
        stage, src = _final_video(ctx, i)
        stages.add(stage)
        shutil.copy2(src, ctx.out / f"clip_{i:02d}.mp4")
        lay = reframe.load_layout(ctx, i) or {}
        sp = subtitle.subs_path(ctx, i)
        screen_title = ""
        if stage == "subtitle" and sp.exists():  # 【】と / を除いた、画面に見えているとおりの文字
            screen_title = " ".join(plain_lines(subsfile.load(sp).title)).strip()
        result.append(Clip(index=i, start=c["start"], end=c["end"], duration=round(c["end"] - c["start"], 2),
                           score=c["score"], reason=c["reason"], title=c["title"], hashtags=c["hashtags"],
                           topic=c.get("topic", ""), hook=c.get("hook", ""), payoff=c.get("payoff", ""),
                           layout=lay.get("layout", "") if stage != "cut" else "", screen_title=screen_title,
                           chunk=c.get("chunk"), text=_clip_text(transcript.segments, c["start"], c["end"])))

    models = sorted({m for call in hmeta.get("calls", []) for m in call.get("models", [])})
    data = ClipsFile(
        meta={
            "source": str(ctx.source),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "requested": {"clips": ctx.clips, "min_sec": ctx.min_sec, "max_sec": ctx.max_sec,
                          "subtitle": ctx.subtitle},
            "video_stage": sorted(stages),   # cut = 横長のまま / reframe = 縦型 / subtitle = 字幕付き
            "highlight_backend": ctx.cfg["highlight"]["backend"],
            "highlight_models": models,
            "transcribe_model": ctx.cfg["transcribe"]["model"],
        },
        clips=result,
    )
    write_json(ctx.out / "clips.json", data.model_dump())
    shutil.copy2(transcribe.output(ctx), ctx.out / "transcript.json")
    log.info(f"{len(result)} 本と clips.json、transcript.json を保存しました → {ctx.out}")
