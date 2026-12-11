"""映っている顔の数と並びから、縦型化の方法（single / split / blur）を決める（計算だけ。テストしやすい）。"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from .detect import Analysis, Face, Sample

LAYOUTS = ("single", "split", "blur")

MIN_FACE = 0.035        # これより小さい顔（画面幅に対する割合）は背景の人・写真とみなして数えない
SPLIT_SEPARATION = 0.2  # 2 人の顔の中心がこれ以上離れていれば「並んでいる」
GROUP_SHARE = 0.3       # 3 人以上が映っている時間がこれ以上なら大人数
EMPTY_SHARE = 0.6       # 顔が映っていない時間がこれ以上なら blur（風景・画面・資料など）
SPLIT_SHARE = 0.35      # 顔が映っている時間のうち、2 人並びの割合がこれ以上なら split
                        # （横を向いた人は検出されにくいので、半分より低めにしている）
MIN_JUMP = 0.12         # 1 人の切り取り位置を動かす最小のずれ（画面幅に対する割合）
MIN_HOLD = 3            # そのずれが何コマ続いたら位置を動かすか（小さな揺れで画面が動かないように）
MIN_PART = 1.0          # これより短いカットは方式を切り替えず、前（なければ次）のカットに合わせる（ちらつき防止）
MIN_PART_SAMPLES = 2    # 判定に使えるコマがこれ未満のカットも、前後に合わせる


@dataclass
class Segment:
    start: float
    end: float
    cx: float  # 切り取りの中心（画面幅に対する割合）


@dataclass
class Person:
    cx: float
    cy: float
    w: float


@dataclass
class Part:
    """クリップの中の 1 区間と、その区間の縦型化の方式。"""
    start: float
    end: float
    layout: str
    reason: str
    track: list[Segment] = field(default_factory=list)   # single のとき（区間の頭を 0 秒とした時刻）
    pair: tuple[Person, Person] | None = None             # split のとき（左の人, 右の人）


@dataclass
class Decision:
    layout: str          # single / split / blur、区間ごとに違うときは mixed
    reason: str
    stats: dict = field(default_factory=dict)
    parts: list[Part] = field(default_factory=list)


def faces_of(s: Sample) -> list[Face]:
    return [f for f in s.faces if f.w >= MIN_FACE]


def _is_pair(faces: list[Face]) -> bool:
    if len(faces) != 2:
        return False
    a, b = sorted(faces, key=lambda f: f.cx)
    return b.cx - a.cx >= SPLIT_SEPARATION


def stats(samples: list[Sample]) -> dict:
    n = max(len(samples), 1)
    counts = [len(faces_of(s)) for s in samples]
    return {
        "samples": len(samples),
        "none": round(sum(c == 0 for c in counts) / n, 2),
        "one": round(sum(c == 1 for c in counts) / n, 2),
        "pair": round(sum(_is_pair(faces_of(s)) for s in samples) / n, 2),
        "two": round(sum(c == 2 for c in counts) / n, 2),
        "group": round(sum(c >= 3 for c in counts) / n, 2),
    }


def decide_layout(samples: list[Sample]) -> tuple[str, str, dict]:
    st = stats(samples)
    if st["group"] >= GROUP_SHARE:
        return "blur", f"3 人以上が映っている時間が {st['group']:.0%}", st
    if st["none"] >= EMPTY_SHARE:
        return "blur", f"顔が映っていない時間が {st['none']:.0%}", st
    with_face = st["one"] + st["two"]
    if with_face > 0 and st["pair"] / with_face >= SPLIT_SHARE:
        return "split", f"2 人が並んで映っている時間が {st['pair']:.0%}（顔が映っている時間の {st['pair'] / with_face:.0%}）", st
    return "single", f"1 人が映っている時間が {st['one']:.0%}", st


def _shots(cuts: list[float], duration: float) -> list[tuple[float, float]]:
    edges = [0.0] + [c for c in sorted(cuts) if 0.3 < c < duration - 0.3] + [duration]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b > a]


def _main_face(faces: list[Face], prev: float | None) -> Face:
    """いちばん大きい顔。大きさが近ければ、直前の位置に近い方（話している人を追い続ける）。"""
    big = max(f.w for f in faces)
    near = [f for f in faces if f.w >= big * 0.8]
    if prev is not None and len(near) > 1:
        return min(near, key=lambda f: abs(f.cx - prev))
    return max(near, key=lambda f: f.w)


def single_track(an: Analysis, start: float = 0.0, end: float | None = None) -> list[Segment]:
    """start〜end の間で、カットごとに顔の位置を追い、少しの揺れでは動かさない切り取り位置の並びを作る。

    時刻は start を 0 秒とした値で返す。
    """
    end = an.duration if end is None else end
    segs: list[Segment] = []
    prev = None
    shots = [(max(a, start), min(b, end)) for a, b in _shots(an.cuts, an.duration) if b > start and a < end]
    for s0, s1 in shots:
        pts = []
        for s in an.samples:
            if s0 <= s.t < s1:
                faces = faces_of(s)
                if faces:
                    f = _main_face(faces, prev)
                    pts.append((s.t, f.cx))
                    prev = f.cx
        if not pts:  # 顔のないカットは直前の位置のまま（なければ中央）
            segs.append(Segment(s0, s1, segs[-1].cx if segs else 0.5))
            continue
        cur = statistics.median(x for _, x in pts[:MIN_HOLD])
        seg_start = s0
        run: list[tuple[float, float]] = []
        for t, x in pts:
            if abs(x - cur) > MIN_JUMP:
                run.append((t, x))
                if len(run) >= MIN_HOLD:
                    segs.append(Segment(seg_start, run[0][0], cur))
                    seg_start, cur = run[0][0], statistics.median(v for _, v in run)
                    run = []
            else:
                run = []
        segs.append(Segment(seg_start, s1, cur))
    return [Segment(round(s.start - start, 2), round(s.end - start, 2), round(s.cx, 4)) for s in segs if s.end > s.start]


def pair_positions(samples: list[Sample]) -> tuple[Person, Person]:
    lefts, rights = [], []
    for s in samples:
        faces = faces_of(s)
        if len(faces) > 2:
            faces = sorted(faces, key=lambda f: f.w, reverse=True)[:2]
        if _is_pair(faces):
            a, b = sorted(faces, key=lambda f: f.cx)
            lefts.append(a)
            rights.append(b)

    def med(fs: list[Face]) -> Person:
        return Person(statistics.median(f.cx for f in fs), statistics.median(f.cy for f in fs),
                      statistics.median(f.w for f in fs))
    return med(lefts), med(rights)


def _shot_layouts(an: Analysis) -> list[tuple[float, float, str, str]]:
    """カットごとの (開始, 終了, 方式, 理由)。短いカット・判定材料の少ないカットは前後に合わせ、同じ方式は 1 つにまとめる。"""
    raw = []
    for a, b in _shots(an.cuts, an.duration):
        samples = [s for s in an.samples if a <= s.t < b]
        if b - a < MIN_PART or len(samples) < MIN_PART_SAMPLES:
            raw.append([a, b, None, ""])
        else:
            layout, reason, _ = decide_layout(samples)
            raw.append([a, b, layout, reason])
    known = [r for r in raw if r[2]]
    if not known:  # どのカットも短い・材料がない → クリップ全体で判定
        layout, reason, _ = decide_layout(an.samples)
        return [(0.0, an.duration, layout, reason)]
    for i, r in enumerate(raw):  # 前（なければ次）のカットに合わせる
        if r[2] is None:
            src = next((raw[j] for j in range(i - 1, -1, -1) if raw[j][2]), None) or \
                next(raw[j] for j in range(i + 1, len(raw)) if raw[j][2])
            r[2], r[3] = src[2], src[3]
    merged: list[list] = []
    for r in raw:
        if merged and merged[-1][2] == r[2]:
            merged[-1][1] = r[1]
        else:
            merged.append(list(r))
    return [tuple(m) for m in merged]


def _make_part(an: Analysis, start: float, end: float, layout: str, reason: str) -> Part:
    part = Part(round(start, 2), round(end, 2), layout, reason)
    if layout == "single":
        part.track = single_track(an, start, end)
    elif layout == "split":
        samples = [s for s in an.samples if start <= s.t < end]
        if not any(_is_pair(faces_of(s)) for s in samples):
            raise ValueError("2 人が並んで映っている場面が見つからないため、上下分割にできません")
        part.pair = pair_positions(samples)
    return part


def classify(an: Analysis, force: str | None = None) -> Decision:
    """縦型化の方式を決める。force（auto 以外）を渡すとクリップ全体をその方式にする。"""
    layout, reason, st = decide_layout(an.samples)
    if force and force != "auto":
        if force not in LAYOUTS:
            raise ValueError(f"layout は auto / {' / '.join(LAYOUTS)} のどれかです: {force}")
        reason = f"指定どおり {force}（自動判定なら {layout}: {reason}）"
        return Decision(force, reason, st, [_make_part(an, 0.0, an.duration, force, reason)])
    plan = _shot_layouts(an)
    parts = [_make_part(an, a, b, lay, why) for a, b, lay, why in plan]
    if len(parts) == 1:
        return Decision(parts[0].layout, parts[0].reason, st, parts)
    summary = "、".join(f"{p.start:.1f}〜{p.end:.1f} 秒 {p.layout}" for p in parts)
    return Decision("mixed", f"カットごとに切り替え（{summary}）", st, parts)


def parts_info(d: Decision) -> list[dict]:
    """判定結果を JSON に書ける形にする。"""
    from dataclasses import asdict
    return [{"start": p.start, "end": p.end, "layout": p.layout, "reason": p.reason,
             "track": [asdict(s) for s in p.track], "pair": [asdict(x) for x in p.pair] if p.pair else None}
            for p in d.parts]
