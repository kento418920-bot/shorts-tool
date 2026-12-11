"""単語の時刻から、画面に出す字幕のかたまり（1〜2 行）を作る。

- 間（ポーズ）や文末で区切る
- BudouX で「意味の切れ目」を探し、そこでしか改行・分割しない
- 1 行の文字数・1 枚の表示時間に上限を置く
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .words import Word

SENTENCE_END = "。！？!?"
DROP_CHARS = "、。,."  # 字幕では句読点を出さない（ショート動画の慣習）


@dataclass
class Caption:
    start: float
    end: float
    lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(self.lines)


@dataclass
class _Piece:
    text: str
    start: float
    end: float


def _char_times(words: list[Word]) -> list[tuple[str, float, float]]:
    """単語の時間を文字に均等に割り振る。"""
    out = []
    for w in words:
        n = len(w.text)
        span = max(w.end - w.start, 0.01)
        for i, ch in enumerate(w.text):
            out.append((ch, w.start + span * i / n, w.start + span * (i + 1) / n))
    return out


def _runs(words: list[Word], pause: float) -> list[list[Word]]:
    """間が空いたところ・文末で区切る。"""
    runs: list[list[Word]] = []
    cur: list[Word] = []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or nxt.start - w.end > pause or w.text[-1] in SENTENCE_END:
            runs.append(cur)
            cur = []
    return runs


def _clean(text: str) -> str:
    text = re.sub(f"[{re.escape(DROP_CHARS)}]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    # 和文同士のあいだの空白は詰める（英単語の間だけ残す）
    return re.sub(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", "", text)


def _units(run: list[Word], parser, line_chars: int, soft_pause: float) -> list[_Piece]:
    """字幕を組み立てる最小単位。基本は BudouX の文節。

    - 単語のあいだに soft_pause 秒以上の間があれば、文節の途中でもそこで分ける
      （BudouX は「面白いねそうなの」のような話者の替わり目を 1 文節にしてしまうため）
    - 1 文節が 1 行に収まらないときは、Whisper の単語の切れ目で分ける（「対応す/る」のような
      単語の途中での分割を避ける）。1 単語でも収まらないときだけ文字数で割る。
    """
    chars = _char_times(run)
    word_end = set()  # 単語が終わる文字位置（その位置の後ろで切ってよい）
    forced = set()    # 間があるので必ず切る位置
    pos = 0
    for i, w in enumerate(run):
        pos += len(w.text)
        word_end.add(pos)
        if i + 1 < len(run) and run[i + 1].start - w.end >= soft_pause:
            forced.add(pos)
    text = "".join(c for c, _, _ in chars)

    spans = []
    pos = 0
    for ph in parser.parse(text):
        cuts = sorted(b for b in forced if pos < b < pos + len(ph))
        edges = [pos, *cuts, pos + len(ph)]
        spans += list(zip(edges, edges[1:]))
        pos += len(ph)

    units: list[_Piece] = []
    for start, stop in spans:
        while start < stop:
            cut = stop
            if len(_clean(text[start:stop])) > line_chars:
                ok = [b for b in word_end if start < b < stop and len(_clean(text[start:b])) <= line_chars]
                cut = max(ok) if ok else start + line_chars
            piece = _clean(text[start:cut])
            if piece:
                units.append(_Piece(piece, chars[start][1], chars[cut - 1][2]))
            start = cut
    return units


def build_captions(words: list[Word], *, line_chars: int = 9, max_lines: int = 2,
                   max_duration: float = 3.2, pause: float = 0.35, soft_pause: float = 0.2,
                   min_chars_before_soft_break: int = 4,
                   min_duration: float = 0.5, linger: float = 0.25) -> list[Caption]:
    """1 行は line_chars 文字まで、1 枚は max_lines 行まで。文節の切れ目でだけ改行する。

    pause 秒以上の間で必ず区切り、soft_pause 秒以上の間でも、すでに数文字あれば区切る
    （話し手が替わる所で区切れることが多い）。
    """
    import budoux

    parser = budoux.load_default_japanese_parser()
    captions: list[Caption] = []

    for run in _runs(words, pause):
        lines: list[list[_Piece]] = [[]]
        prev: _Piece | None = None

        def flush():
            nonlocal lines
            used = [ln for ln in lines if ln]
            if used:
                captions.append(Caption(used[0][0].start, used[-1][-1].end,
                                        ["".join(p.text for p in ln) for ln in used]))
            lines = [[]]

        for u in _units(run, parser, line_chars, soft_pause):
            chars_so_far = sum(len(p.text) for ln in lines for p in ln)
            first = next((ln[0] for ln in lines if ln), None)
            if first is not None:
                gap = u.start - prev.end if prev else 0
                if (gap >= soft_pause and chars_so_far >= min_chars_before_soft_break) \
                        or u.end - first.start > max_duration:
                    flush()
            cur = lines[-1]
            if sum(len(p.text) for p in cur) + len(u.text) <= line_chars:
                cur.append(u)
            elif len(lines) < max_lines:
                lines.append([u])
            else:
                flush()
                lines[-1].append(u)
            prev = u
        flush()

    return finalize_timing(captions, min_duration=min_duration, linger=linger)


def finalize_timing(captions: list[Caption], *, min_duration: float = 0.5, linger: float = 0.25) -> list[Caption]:
    """時間の調整: 短すぎるものは延ばし、少し余韻を残し、重ならないようにする。"""
    for i, c in enumerate(captions):
        nxt = captions[i + 1].start if i + 1 < len(captions) else None
        end = max(c.end + linger, c.start + min_duration)
        if nxt is not None:
            end = min(end, nxt)
        c.end = round(max(end, c.start + 0.05), 2)
        c.start = round(c.start, 2)
    return captions
