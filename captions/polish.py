"""字幕の下書きを Claude に直させる（聞き間違い・区切り・強調・big）。

Claude が返すのは「直した字幕の文字」だけ。時刻は、元の文字起こし（文字ごとの時刻）と
直した文字を difflib で対応づけて付け直す。言葉が置き換わった所は、元の範囲に比例配分する。
"""
from __future__ import annotations

import difflib
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pipeline import claude_cli
from pipeline.common import TOOL_ROOT

from .ass import plain_lines
from .phrases import DROP_CHARS, Caption, _char_times, finalize_timing
from .subsfile import SubLine, SubsFile
from .words import Word

log = logging.getLogger("shorts")
PROMPT_FILE = TOOL_ROOT / "prompts" / "subs_polish_ja.txt"
SYSTEM_PROMPT = ("あなたは日本語のショート動画の字幕編集者です。ユーザーの指示に従い、"
                 "指定された JSON スキーマの形で答えだけを返してください。")
MIN_SIMILARITY = 0.7  # 直した文字と元の文字の一致度がこれ未満なら「変えすぎ」とみなす
LINE_TOLERANCE = 4    # 1 行の文字数の超過をここまでは出し直しを頼まない（焼き込み時に自動で縮める）
# 消してよい言いよどみ（消えても「消えた言葉」として知らせない）
FILLER = re.compile(r"(えー+と?|えっと|あー+|あの+ー*|うー+ん|んー+|まあ|ま|え|あ|その)")


class PolishedCaption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(description="字幕の文字。/ で改行、【 】で強調")
    big: bool = Field(description="大きく見せる短い字幕なら true")


class PolishResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(description="動画の上に出し続けるタイトル。/ で改行、【 】で強調")
    captions: list[PolishedCaption] = Field(description="話した順の字幕")
    fixes: list[str] = Field(description="直した聞き間違い（例: ギュラレル → ギュられる）")


@dataclass
class PolishResult:
    subs: SubsFile
    fixes: list[str]
    calls: list[dict]
    similarity: float
    dropped: list[str]  # 校正で消えた言葉（言いよどみ以外）。必要なら手で戻す


# ---------- 文字と時刻の対応 ----------

_SKIP = set(DROP_CHARS) | {" ", "　"}


def _normalize(ch: str) -> str:
    """比べるときだけ使う正規化（全角半角・大文字小文字・？！の揺れを吸収）。"""
    import unicodedata
    return unicodedata.normalize("NFKC", ch).lower()


def source_chars(words: list[Word]) -> list[tuple[str, float, float]]:
    return [(c, s, e) for c, s, e in _char_times(words) if c not in _SKIP and not c.isspace()]


def caption_plain(text: str) -> str:
    return "".join(ch for ch in "".join(plain_lines(text)) if ch not in _SKIP and not ch.isspace())


def align(words: list[Word], texts: list[str]) -> tuple[list[tuple[float, float]], float]:
    """直した字幕それぞれの (開始, 終了) 秒と、全体の一致度を返す。"""
    src = source_chars(words)
    if not src:
        raise ValueError("文字起こしが空です")
    a = "".join(_normalize(c) for c, _, _ in src)
    plains = [caption_plain(t) for t in texts]
    b = "".join(_normalize(c) for p in plains for c in p)

    # 直した文字の各位置 → 元の文字の位置（小数）。新しく足された文字（「？」など）は
    # 時間の範囲を広げないよう別に持ち、ほかに文字がない字幕の置き場所にだけ使う。
    mapped: list[float | None] = [None] * len(b)
    inserted: list[float | None] = [None] * len(b)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(j2 - j1):
                mapped[j1 + k] = i1 + k
        elif tag == "replace":
            for k in range(j2 - j1):
                mapped[j1 + k] = i1 + (k + 0.5) * (i2 - i1) / (j2 - j1) - 0.5
        elif tag == "insert":
            for k in range(j2 - j1):
                inserted[j1 + k] = i1 - 1  # 直前の文字の終わりに置く

    def t_start(x: float) -> float:
        i = min(max(int(x + 0.5), 0), len(src) - 1)
        return src[i][1]

    def t_end(x: float) -> float:
        i = min(max(int(x + 0.5), 0), len(src) - 1)
        return src[i][2]

    spans = []
    pos = 0
    prev_end = src[0][1]
    for p in plains:
        idx = [m for m in mapped[pos:pos + len(p)] if m is not None]
        extra = [m for m in inserted[pos:pos + len(p)] if m is not None]
        pos += len(p)
        if idx:
            s, e = t_start(min(idx)), t_end(max(idx))
        elif extra:  # 全部が新しく足された文字の字幕は、その位置に置く
            s = e = t_end(min(extra))
        else:  # 文字のない字幕（記号だけなど）は直前の直後に置く
            s = e = prev_end
        s = max(s, prev_end)
        e = max(e, s)
        spans.append((s, e))
        prev_end = e
    return spans, sm.ratio()


# ---------- 確認 ----------

def dropped_words(words: list[Word], texts: list[str], min_len: int = 2) -> list[str]:
    """校正で消えた言葉（言いよどみを除く）を、話した順に返す。"""
    src = source_chars(words)
    a_raw = "".join(c for c, _, _ in src)
    a = "".join(_normalize(c) for c in a_raw)
    b = "".join(_normalize(c) for t in texts for c in caption_plain(t))
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        gone = ""
        if tag == "delete":
            gone = a_raw[i1:i2]
        elif tag == "replace" and (i2 - i1) - (j2 - j1) >= 3:  # 置き換えで大きく縮んだ所
            gone = a_raw[i1:i2]
        if gone and len(FILLER.sub("", gone)) >= min_len:
            out.append(gone)
    return out


def problems(resp: PolishResponse, line_chars: int, max_lines: int, similarity: float) -> list[str]:
    out = []
    if not resp.captions:
        out.append("captions が空です")
    for i, c in enumerate(resp.captions, 1):
        lines = plain_lines(c.text)
        if len(lines) > max_lines:
            out.append(f"{i} 枚目が {len(lines)} 行あります（{max_lines} 行まで）: {c.text}")
        for ln in lines:
            if len(ln) > line_chars + LINE_TOLERANCE:
                out.append(f"{i} 枚目の行が {len(ln)} 文字です（{line_chars} 文字まで）: {ln}")
        if c.text.count("【") != c.text.count("】"):
            out.append(f"{i} 枚目の【】が対応していません: {c.text}")
    if similarity < MIN_SIMILARITY:
        out.append(f"元の発言との一致度が {similarity:.2f} しかありません。要約したり削ったりせず、"
                   f"話した内容をすべて残してください")
    return out


# ---------- 実行 ----------

def _draft_text(sf: SubsFile) -> str:
    return "\n".join(f"[{ln.start:.2f}-{ln.end:.2f}] {ln.text}" for ln in sf.lines)


def build_prompt(draft: SubsFile, *, line_chars: int, max_lines: int, context: str) -> str:
    tpl = PROMPT_FILE.read_text(encoding="utf-8")
    if draft.title.strip():
        title_note = f"タイトルは「{draft.title.strip()}」に決まっているので、title にはこの文字をそのまま返す。"
    else:
        title_note = "タイトルはまだないので、新しく作る。"
    values = {"context": context.strip() or "（特になし）", "draft": _draft_text(draft),
              "line_chars": str(line_chars), "max_lines": str(max_lines), "title_note": title_note}
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], tpl)


def polish(words: list[Word], draft: SubsFile, *, line_chars: int, max_lines: int, context: str = "",
           model: str = "", timeout: int = 600, max_attempts: int = 2, claude_path: str = "",
           thinking: bool = False, cwd: Path | None = None) -> PolishResult:
    schema = PolishResponse.model_json_schema()
    base_prompt = build_prompt(draft, line_chars=line_chars, max_lines=max_lines, context=context)
    prompt = base_prompt
    calls: list[dict] = []
    best: tuple[int, PolishResponse, list, float] | None = None

    for attempt in range(1, max_attempts + 1):
        log.info("Claude に字幕の校正を依頼しています（%d 回目）…", attempt)
        t0 = time.time()
        try:
            out, info = claude_cli.call(prompt, schema, system_prompt=SYSTEM_PROMPT, model=model,
                                        timeout=timeout, claude_path=claude_path, cwd=cwd,
                                        thinking=thinking, strict=False)
        except claude_cli.LLMError as e:
            log.warning("Claude の呼び出しに失敗: %s", e)
            calls.append({"attempt": attempt, "error": str(e)})
            if "limit" in str(e).lower():  # 利用上限に達したときは、出し直しても同じなのでやめる
                break
            time.sleep(5 * attempt)
            continue
        calls.append({"attempt": attempt, **info})
        try:
            resp = PolishResponse.model_validate(out)
        except ValidationError as e:
            log.warning("応答の形が違います: %s", e.errors()[:3])
            prompt = base_prompt + f"\n\n# 前回の回答の問題\n- 指定の JSON の形になっていませんでした: {e.errors()[:3]}\n"
            continue
        spans, sim = align(words, [c.text for c in resp.captions])
        issues = problems(resp, line_chars, max_lines, sim)
        log.info("応答: 字幕 %d 枚、一致度 %.2f、問題 %d 件（%.0f 秒）", len(resp.captions), sim, len(issues),
                 time.time() - t0)
        if best is None or len(issues) < best[0]:
            best = (len(issues), resp, spans, sim)
        if not issues:
            break
        prompt = base_prompt + "\n\n# 前回の回答の問題（直して全体を答え直してください）\n" + \
            "\n".join(f"- {x}" for x in issues[:15]) + "\n"

    if best is None:
        raise RuntimeError("Claude から使える回答を得られませんでした")
    _, resp, spans, sim = best
    if sim < MIN_SIMILARITY:
        raise RuntimeError(f"校正結果が元の発言と離れすぎています（一致度 {sim:.2f}）。下書きのままにします")

    caps = [Caption(s, e, [c.text]) for c, (s, e) in zip(resp.captions, spans)]
    caps = finalize_timing(caps)
    lines = [SubLine(cap.start, cap.end, c.text.strip(), c.big) for cap, c in zip(caps, resp.captions)]
    # 幻の文として意図して消したもの（fixes に「（消去）」で書かれる）は、消えた言葉として知らせない
    erased = [f for f in resp.fixes if f.startswith("（消去）")]
    gone = [g for g in dropped_words(words, [c.text for c in resp.captions]) if not any(g in f for f in erased)]
    # 人が決めたタイトルは変えない。ないときだけ Claude の案を使う
    title = draft.title.strip() or resp.title.strip()
    subs = SubsFile(draft.style, draft.position, lines, title, draft.title_position)
    return PolishResult(subs, resp.fixes, calls, sim, gone)
