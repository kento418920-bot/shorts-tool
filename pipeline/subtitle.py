"""7. 字幕: 縦型にしたクリップに、派手な字幕とタイトルを焼き込む（中身は captions パッケージ = subs.py と同じ）。

- 文字起こしはやり直さず、動画全体の単語の時刻からクリップの分を切り出して使う
- 下書きを作り、Claude で校正する（見どころ選定の話題・冒頭・オチをヒントに渡す。タイトルも作る）
- 字幕ファイル work/<動画名>/subs/clip_XX.subs.yaml は人が直せる。直したあとに run / step subtitle を
  実行すると、下書きは作り直さず、直した内容で焼き込み直す（区間が変わったときだけ作り直す）
"""
from __future__ import annotations

from captions import phrases, render, styles, subsfile
from captions.words import Word

from . import refine, reframe, transcribe
from .common import Context, StepError, fingerprint, log, read_json, up_to_date, write_json

NAME = "subtitle"


def clip_path(ctx: Context, index: int):
    return ctx.work / "subs" / f"clip_{index:02d}.mp4"


def subs_path(ctx: Context, index: int):
    return ctx.work / "subs" / f"clip_{index:02d}.subs.yaml"


def _key_path(ctx: Context, index: int):
    return ctx.work / "subs" / f"clip_{index:02d}.subs.key.json"


def _cfg(ctx: Context) -> dict:
    return ctx.cfg.get("subtitle", {})


def clip_words(segments, start: float, end: float) -> list[Word]:
    """動画全体の単語から、クリップの区間に入るものを取り出し、クリップの頭を 0 秒にする。"""
    out = []
    for seg in segments:
        for w in seg.words:
            text = w.word.strip()
            if text and w.start >= start - 0.05 and w.end <= end + 0.05:
                out.append(Word(round(max(0.0, w.start - start), 3), round(min(end, w.end) - start, 3), text))
    return out


def _key(ctx: Context, clip: dict) -> dict:
    return {"start": clip["start"], "end": clip["end"], "transcript": fingerprint(transcribe.output(ctx)),
            "style": _cfg(ctx).get("style", "pop")}


def _context(ctx: Context, clip: dict) -> str:
    parts = [ctx.extra.get("context", "") or _cfg(ctx).get("context", "")]
    for label, key in (("話題", "topic"), ("冒頭", "hook"), ("山場・オチ", "payoff"), ("見どころのタイトル案", "title")):
        if clip.get(key):
            parts.append(f"{label}: {clip[key]}")
    return "\n".join(p for p in parts if p)


def _videos(ctx: Context, n: int):
    return [reframe.clip_path(ctx, i) for i in range(1, n + 1)]


def is_fresh(ctx: Context) -> bool:
    if not refine.output(ctx).exists():
        return False
    clips = refine.load_clips(ctx)
    n = len(clips)
    if not ctx.subtitle:  # 字幕なし: 古い字幕付き動画が残っていなければ済み
        return not any(clip_path(ctx, i).exists() for i in range(1, n + 1))
    outs = [clip_path(ctx, i) for i in range(1, n + 1)]
    ins = _videos(ctx, n) + [subs_path(ctx, i) for i in range(1, n + 1)]
    if not up_to_date(outs, ins):
        return False
    return all(_key_path(ctx, i).exists() and read_json(_key_path(ctx, i)) == _key(ctx, c)
               for i, c in enumerate(clips, 1))


def _draft(ctx: Context, index: int, clip: dict, segments, st) -> subsfile.SubsFile:
    from captions import polish

    c = _cfg(ctx)
    ws = clip_words(segments, clip["start"], clip["end"])
    caps = phrases.build_captions(ws, line_chars=st.line_chars, max_lines=st.max_lines)
    sf = subsfile.from_captions(caps, st.name, c.get("position", "auto"))
    subsfile.save(sf, subs_path(ctx, index).with_suffix(".draft.yaml"))
    if not c.get("polish", True) or not ws:
        return sf
    p = ctx.cfg.get("subs", {})
    try:
        result = polish.polish(ws, sf, line_chars=st.line_chars, max_lines=st.max_lines,
                               context=_context(ctx, clip), model=p.get("model", ""),
                               timeout=p.get("timeout_sec", 300), max_attempts=p.get("max_attempts", 2),
                               claude_path=p.get("claude_path", ""), thinking=p.get("thinking", False),
                               cwd=ctx.work)
    except RuntimeError as e:
        log.warning(f"clip_{index:02d}: 校正できなかったので下書きのまま使います: {e}")
        return sf
    if result.fixes:
        log.info(f"clip_{index:02d}: 直した言葉: {' / '.join(result.fixes)}")
    if result.dropped:
        log.warning(f"clip_{index:02d}: 校正で消えた言葉（必要なら字幕ファイルに戻す）: {' / '.join(result.dropped)}")
    return result.subs


def run(ctx: Context) -> None:
    clips = refine.load_clips(ctx)
    out_dir = ctx.work / "subs"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not ctx.subtitle:
        for old in out_dir.glob("clip_*.mp4"):
            old.unlink()
        log.info("字幕なし（--no-subtitle）のため、縦型の動画をそのまま使います")
        return
    st = styles.load_style(_cfg(ctx).get("style", "pop"))
    segments = transcribe.load(ctx).segments
    for i, clip in enumerate(clips, 1):
        video = reframe.clip_path(ctx, i)
        if not video.exists():
            raise StepError(f"{video.name} がありません。先に reframe を実行してください")
        key = _key(ctx, clip)
        kp = _key_path(ctx, i)
        if subs_path(ctx, i).exists() and kp.exists() and read_json(kp) == key:
            sf = subsfile.load(subs_path(ctx, i))
            log.info(f"clip_{i:02d}: 字幕ファイルを使って焼き込みます（直した内容を反映）")
        else:
            sf = _draft(ctx, i, clip, segments, st)
            subsfile.save(sf, subs_path(ctx, i))
            write_json(kp, key)
        enc = render.burn(video, sf, styles.load_style(sf.style), clip_path(ctx, i),
                          keep_ass=clip_path(ctx, i).with_suffix(".ass"), placement=reframe.load_layout(ctx, i))
        log.info(f"clip_{i:02d}: 字幕 {len(sf.lines)} 枚、タイトル「{sf.title.replace('/', ' ')}」→ "
                 f"{clip_path(ctx, i).name}（{enc}）")
