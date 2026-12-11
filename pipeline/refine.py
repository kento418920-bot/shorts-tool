"""4. 境界調整: 区間の始まりと終わりを、言葉の切れ目（間・文末）に合わせる。

Claude は「行」の単位で区間を選ぶが、行の時刻は少しずれていたり、行の途中に話の切れ目があったりする。
ここでは単語の時刻を使って、
- 開始: 近く（±window 秒）の単語の頭のうち、直前に間がある・前の文が終わっている所に寄せる
- 終了: 近くの単語の終わりのうち、直後に間がある・文が終わる所に寄せる
- 前後に少し余白（pad）を足す。ただし前後の単語の音は入れない
長さが指定の範囲から外れてしまうときは、位置は動かさず余白だけ足す。
"""
from __future__ import annotations

from dataclasses import dataclass

from . import highlight, transcribe
from .common import Context, StepError, log, read_json, up_to_date, write_json

NAME = "refine"
SENTENCE_END = "。！？!?…"


@dataclass
class W:
    start: float
    end: float
    text: str


def output(ctx: Context):
    return ctx.work / "refined.json"


def is_fresh(ctx: Context) -> bool:
    return up_to_date([output(ctx)], [highlight.output(ctx), transcribe.output(ctx)])


def load_clips(ctx: Context) -> list[dict]:
    path = output(ctx)
    if not path.exists():
        raise StepError("refined.json がありません。先に refine を実行してください")
    return read_json(path)["clips"]


# ---------- 計算（テストしやすいように Context に依存しない） ----------

def _gap_before(words: list[W], i: int) -> float:
    return 99.0 if i == 0 else words[i].start - words[i - 1].end


def _gap_after(words: list[W], j: int) -> float:
    return 99.0 if j == len(words) - 1 else words[j + 1].start - words[j].end


def _ends_sentence(text: str) -> bool:
    return bool(text) and text.strip()[-1:] in SENTENCE_END


def _pick(cands: list[tuple[float, float]], target: float, window: float) -> float | None:
    """(時刻, 切れ目の強さ) の候補から、target に近く・切れ目が強いものを選ぶ。"""
    near = [(t, strength) for t, strength in cands if abs(t - target) <= window]
    if not near:
        return None
    # 1 秒近いことと、0.5 秒の間（または文末）を同じくらいの価値とみなす
    return min(near, key=lambda c: abs(c[0] - target) - min(c[1], 1.0))[0]


def adjust(start: float, end: float, words: list[W], *, min_sec: float, max_sec: float, tolerance: float = 3.0,
           window: float = 3.0, pause: float = 0.3, pad_start: float = 0.15, pad_end: float = 0.35,
           total: float | None = None) -> tuple[float, float, str]:
    """調整後の (開始, 終了, 説明)。"""
    if not words:
        return start, end, "単語の時刻がないため調整なし"
    total = total if total is not None else words[-1].end + 1.0

    start_cands, end_cands = [], []
    for i, w in enumerate(words):
        g = _gap_before(words, i)
        if g >= pause or (i > 0 and _ends_sentence(words[i - 1].text)):
            start_cands.append((w.start, max(g, 0.5 if i > 0 and _ends_sentence(words[i - 1].text) else 0) * 2))
        g = _gap_after(words, i)
        if g >= pause or _ends_sentence(w.text):
            end_cands.append((w.end, max(g, 0.5 if _ends_sentence(w.text) else 0) * 2))

    s = _pick(start_cands, start, window)
    e = _pick(end_cands, end, window)
    note = []
    if s is None:  # 近くに切れ目がなければ、区間の頭にいちばん近い単語の頭
        s = min((w.start for w in words), key=lambda t: abs(t - start))
        note.append("開始の近くに間がない")
    if e is None:
        e = min((w.end for w in words), key=lambda t: abs(t - end))
        note.append("終了の近くに間がない")
    if not (min_sec - tolerance <= e - s <= max_sec + tolerance) or e <= s:
        s = min((w.start for w in words), key=lambda t: abs(t - start))
        e = min((w.end for w in words), key=lambda t: abs(t - end))
        note.append("寄せると長さが範囲外になるため位置はそのまま")

    # 余白: 前後の単語の音が入らない範囲で足す
    prev_end = max((w.end for w in words if w.end <= s + 1e-6), default=0.0)
    next_start = min((w.start for w in words if w.start >= e - 1e-6), default=total)
    s2 = max(0.0, s - pad_start, prev_end + 0.05 if prev_end > 0 else 0.0)
    e2 = min(total, e + pad_end, next_start - 0.05 if next_start < total else total)
    s2, e2 = round(min(s2, s), 2), round(max(e2, e), 2)
    note.insert(0, f"開始 {s2 - start:+.2f} 秒、終了 {e2 - end:+.2f} 秒")
    return s2, e2, "、".join(note)


# ---------- 工程の本体 ----------

def run(ctx: Context) -> None:
    src = highlight.output(ctx)
    if not src.exists():
        raise StepError("highlights.json がありません。先に highlight を実行してください")
    clips = read_json(src)["selected"]
    tr = transcribe.load(ctx)
    words = [W(w.start, w.end, w.word.strip()) for seg in tr.segments for w in seg.words if w.word.strip()]
    tol = ctx.cfg["highlight"].get("duration_tolerance_sec", 3)
    out = []
    for k, c in enumerate(clips, 1):
        s, e, note = adjust(c["start"], c["end"], words, min_sec=ctx.min_sec, max_sec=ctx.max_sec,
                            tolerance=tol, total=tr.duration)
        out.append({**c, "start": s, "end": e, "original": {"start": c["start"], "end": c["end"]}, "adjust": note})
        log.info(f"  {k}. {c['start']:.2f}〜{c['end']:.2f} → {s:.2f}〜{e:.2f}（{note}）")
    write_json(output(ctx), {"meta": {"adjusted": True}, "clips": out})
    log.info(f"{len(out)} 本の始まりと終わりを、言葉の切れ目に合わせました")
