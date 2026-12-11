"""3. 見どころ選定: 文字起こしを Claude に渡し、ショートになる区間を選ばせる。

- 長い動画は chunk_minutes ごと（overlap_minutes ずつ重ねて）に分けて送る
- 応答は pydantic（HighlightResponse）で検証し、形や条件が合わなければ理由を添えて再要求する
- 最後に、重なりの大きい候補は点数の高い方を残し、点数順に指定本数を選ぶ
"""
from __future__ import annotations

import difflib
import hashlib
import math
import re
import time
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import claude_cli, transcribe
from .common import TOOL_ROOT, Context, StepError, fingerprint, log, read_json, write_json
from .schemas import HighlightCandidate, HighlightResponse, Segment

NAME = "highlight"
SYSTEM_PROMPT = ("あなたはショート動画の編集者です。ユーザーの指示に従い、"
                 "指定された JSON スキーマの形で答えだけを返してください。")


LLMError = claude_cli.LLMError


def output(ctx: Context):
    return ctx.work / "highlights.json"


# ---------- キャッシュの判定 ----------

def _prompt_path(ctx: Context):
    return TOOL_ROOT / ctx.cfg["highlight"].get("prompt_file", "prompts/highlight_ja.txt")


def _params(ctx: Context) -> dict:
    h = ctx.cfg["highlight"]
    prompt_path = _prompt_path(ctx)
    return {
        "transcript": fingerprint(transcribe.output(ctx)) if transcribe.output(ctx).exists() else None,
        "clips": ctx.clips, "min_sec": ctx.min_sec, "max_sec": ctx.max_sec,
        "backend": h["backend"], "model": h.get("model", ""), "thinking": h.get("thinking", False),
        "chunk_minutes": h["chunk_minutes"], "overlap_minutes": h["overlap_minutes"],
        "prompt": hashlib.sha1(prompt_path.read_bytes()).hexdigest()[:12],
    }


def is_fresh(ctx: Context) -> bool:
    path = output(ctx)
    if not path.exists():
        return False
    try:
        return read_json(path).get("meta", {}).get("params") == _params(ctx)
    except (OSError, ValueError):
        return False


# ---------- 文字起こしの分割と整形 ----------

def make_chunks(segments: list[Segment], duration: float, chunk_sec: float, overlap_sec: float):
    """[(開始秒, 終了秒, そこに始まる区切りの一覧), ...] を返す。"""
    if duration <= chunk_sec * 1.2:  # 少しだけ超える程度なら分けない
        return [(0.0, duration, segments)]
    step = max(chunk_sec - overlap_sec, 60.0)
    chunks = []
    start = 0.0
    while start < duration:
        end = min(start + chunk_sec, duration)
        if duration - end < step * 0.3:  # 最後に短い切れ端が残るなら、今のかたまりに含める
            end = duration
        segs = [s for s in segments if start <= s.start < end]
        if segs:
            chunks.append((start, end, segs))
        if end >= duration:
            break
        start += step
    return chunks


def format_lines(segments: list[Segment]) -> str:
    return "\n".join(f"[{s.start:.1f}-{s.end:.1f}] {s.text}" for s in segments)


def per_chunk_count(n_clips: int, n_chunks: int) -> int:
    if n_chunks <= 1:
        return n_clips + 2
    return min(n_clips + 2, max(3, math.ceil(n_clips * 1.5 / n_chunks) + 1))


def render_prompt(template: str, **values) -> str:
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", str(value))
    return template


# ---------- 条件の確認と統合 ----------

def check_candidate(c: HighlightCandidate, chunk_start: float, chunk_end: float, min_sec: float,
                    max_sec: float, tolerance: float) -> list[str]:
    problems = []
    if c.end <= c.start:
        problems.append("終了が開始より前になっている")
        return problems
    d = c.end - c.start
    if d < min_sec - tolerance or d > max_sec + tolerance:
        problems.append(f"長さが {d:.1f} 秒で、{min_sec:g}〜{max_sec:g} 秒の範囲外")
    if c.start < chunk_start - 2 or c.end > chunk_end + 2:
        problems.append(f"区間が文字起こしの範囲（{chunk_start:.0f}〜{chunk_end:.0f} 秒）の外")
    return problems


def overlap_ratio(a, b) -> float:
    inter = min(a.end, b.end) - max(a.start, b.start)
    if inter <= 0:
        return 0.0
    return inter / min(a.end - a.start, b.end - b.start)


def _topic_key(topic: str) -> str:
    return re.sub(r"[\s、。・「」『』（）()!！?？,.]", "", topic or "").lower()


def same_topic(a: str, b: str, threshold: float = 0.6, shared: float = 0.45) -> bool:
    """話題の名前が同じとみなせるか。

    - 片方がもう片方を含む
    - 文字全体の一致度が threshold 以上
    - 共通する 2 文字以上の語（「ポケカ」「5万6千円」など）が、短い方の名前の shared 以上を占める
      （「ポケカ5万6千円の男気じゃんけん」と「ポケカ5万6千円をイカれた世界と一蹴」を同じ話題とみなす）
    """
    ka, kb = _topic_key(a), _topic_key(b)
    if not ka or not kb:
        return False
    if len(ka) >= 3 and len(kb) >= 3 and (ka in kb or kb in ka):
        return True
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    common = sum(m.size for m in sm.get_matching_blocks() if m.size >= 2)
    if common / min(len(ka), len(kb)) >= shared:
        return True
    return difflib.SequenceMatcher(None, ka, kb).ratio() >= threshold


def _same(a: dict, b: dict) -> bool:
    """同じ話題か。Claude がまとめたグループ（group）があればそれを使い、なければ話題の名前で比べる。"""
    if a.get("group") is not None and b.get("group") is not None:
        return a["group"] == b["group"]
    return same_topic(a.get("topic", ""), b.get("topic", ""))


def merge(candidates: list[dict], n: int, threshold: float = 0.5) -> list[dict]:
    """重なり（短い方の半分以上）と、同じ話題の区間を除き、点数の高い順に n 本選ぶ。"""
    class _C:
        def __init__(self, d):
            self.d, self.start, self.end = d, d["start"], d["end"]

    picked: list[_C] = []
    for c in sorted((_C(d) for d in candidates), key=lambda x: -x.d["score"]):
        if any(overlap_ratio(c, p) >= threshold for p in picked):
            continue
        dup = next((p for p in picked if _same(c.d, p.d)), None)
        if dup is not None:
            log.info(f"  同じ話題のため外しました: {c.d.get('topic')}（{c.d['start']:.0f} 秒〜、点数 {c.d['score']}）"
                     f" ← {dup.d.get('topic')}")
            continue
        picked.append(c)
        if len(picked) >= n:
            break
    return [p.d for p in picked]


def _normalize(c: HighlightCandidate) -> dict:
    d = c.model_dump()
    d["start"], d["end"] = round(c.start, 2), round(c.end, 2)
    d["hashtags"] = [t if t.startswith("#") else f"#{t}" for t in (x.strip() for x in c.hashtags) if t]
    return d


# ---------- LLM の呼び出し ----------

def _call_claude_code(ctx: Context, prompt: str, schema: dict) -> tuple[dict, dict]:
    """サブスク契約の Claude Code をヘッドレスモード（claude -p）で呼ぶ。"""
    h = ctx.cfg["highlight"]
    return claude_cli.call(prompt, schema, system_prompt=SYSTEM_PROMPT, model=h.get("model", ""),
                           timeout=h.get("timeout_sec", 600), claude_path=h.get("claude_path", ""), cwd=ctx.work,
                           thinking=h.get("thinking", False), strict=False)


def _call_api(ctx: Context, prompt: str, schema: dict) -> tuple[dict, dict]:
    raise LLMError("backend: api はまだ実装していません（API キーを用意したら実装）。config.yaml で claude_code を使ってください")


BACKENDS = {"claude_code": _call_claude_code, "api": _call_api}


def ask(ctx: Context, prompt: str, chunk_start: float, chunk_end: float) -> tuple[list[dict], list[dict]]:
    """1 つのかたまりについて候補を得る。形や条件が合わなければ再要求する。"""
    h = ctx.cfg["highlight"]
    backend = BACKENDS.get(h["backend"])
    if backend is None:
        raise StepError(f"highlight.backend は {', '.join(BACKENDS)} のどれかです: {h['backend']}")
    schema = HighlightResponse.model_json_schema()
    tolerance = h.get("duration_tolerance_sec", 3)
    feedback = ""
    best: list[dict] = []
    calls: list[dict] = []
    for attempt in range(1, h.get("max_attempts", 3) + 1):
        try:
            raw, info = backend(ctx, prompt + feedback, schema)
        except LLMError as e:
            log.warning(f"{attempt} 回目の呼び出しに失敗: {e}")
            calls.append({"attempt": attempt, "error": str(e)})
            time.sleep(5 * attempt)
            continue
        info["attempt"] = attempt
        calls.append(info)
        try:
            resp = HighlightResponse.model_validate(raw)
        except ValidationError as e:
            log.warning(f"{attempt} 回目の応答が形式に合いません: {e.error_count()} 件")
            feedback = ("\n\n【前回の回答の問題】JSON が指定の形に合っていませんでした:\n"
                        f"{e}\n形式を守って全件を出し直してください。")
            continue
        valid, problems = [], []
        for i, c in enumerate(resp.clips, 1):
            p = check_candidate(c, chunk_start, chunk_end, ctx.min_sec, ctx.max_sec, tolerance)
            if p:
                problems.append(f"{i} 件目（{c.start:.1f}〜{c.end:.1f} 秒）: " + "、".join(p))
            else:
                valid.append(_normalize(c))
        log.info(f"{attempt} 回目: 候補 {len(resp.clips)} 件、条件を満たすもの {len(valid)} 件"
                 f"（{info['duration_sec']} 秒、モデル {', '.join(info['models']) or '-'}）")
        if len(valid) > len(best):
            best = valid
        if not problems:
            return valid, calls
        feedback = ("\n\n【前回の回答の問題】次の候補が条件を満たしていませんでした:\n" + "\n".join(problems)
                    + "\n条件を満たすように、全件を出し直してください。")
    if not best and all("error" in c for c in calls):
        raise StepError("Claude の呼び出しがすべて失敗しました: " + calls[-1]["error"])
    log.warning(f"条件を満たさない候補を除いて続行します（{len(best)} 件）")
    return best, calls


# ---------- 同じ話題の候補をまとめる ----------

class TopicGroups(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[list[int]] = Field(description="同じ出来事・同じ話題の候補番号のまとまり。どの番号も 1 回だけ入れる")


GROUP_PROMPT = """以下はショート動画の候補区間です（同じ長尺動画から選んだもの）。
同じ出来事・同じ品物・同じ話題を扱っている候補を 1 つのグループにまとめてください。
別の話題なら別のグループにします。すべての番号を、どれか 1 つのグループに 1 回だけ入れてください。

{items}
"""


def group_topics(ctx: Context, candidates: list[dict]) -> list[dict] | None:
    """Claude に同じ話題の候補をまとめさせ、各候補に group 番号を付ける。失敗したら None。"""
    items = "\n".join(f"{i}. [{c['start']:.0f}-{c['end']:.0f}秒] 話題: {c.get('topic', '')} / "
                      f"冒頭: {c.get('hook', '')[:40]} / オチ: {c.get('payoff', '')[:40]}"
                      for i, c in enumerate(candidates))
    try:
        raw, info = _call_claude_code(ctx, GROUP_PROMPT.format(items=items), TopicGroups.model_json_schema())
        groups = TopicGroups.model_validate(raw).groups
    except (LLMError, ValidationError) as e:
        log.warning(f"話題のまとめに失敗したため、話題の名前で比べます: {e}")
        return None
    out = [dict(c) for c in candidates]
    for g, ids in enumerate(groups):
        for i in ids:
            if 0 <= i < len(out) and out[i].get("group") is None:
                out[i]["group"] = g
    for i, c in enumerate(out):  # 入れ忘れた候補は、それだけのグループにする
        if c.get("group") is None:
            c["group"] = len(groups) + i
    merged = [ids for ids in groups if len(ids) > 1]
    if merged:
        log.info("同じ話題とみなした候補: " + " / ".join(
            "＝".join(candidates[i].get("topic", "") for i in ids if 0 <= i < len(candidates)) for ids in merged))
    return out


# ---------- 工程の本体 ----------

def run(ctx: Context) -> None:
    transcript = transcribe.load(ctx)
    h = ctx.cfg["highlight"]
    template = _prompt_path(ctx).read_text(encoding="utf-8")
    chunks = make_chunks(transcript.segments, transcript.duration,
                         h["chunk_minutes"] * 60, h["overlap_minutes"] * 60)
    n_per = per_chunk_count(ctx.clips, len(chunks))
    log.info(f"文字起こしを {len(chunks)} かたまりに分けて送ります（各 最大 {n_per} 件）")

    raw_dir = ctx.work / "highlights_raw"
    candidates: list[dict] = []
    all_calls: list[dict] = []
    for i, (cs, ce, segs) in enumerate(chunks, 1):
        prompt = render_prompt(template, chunk_start=f"{cs:.0f}", chunk_end=f"{ce:.0f}", n=n_per,
                               min_sec=f"{ctx.min_sec:g}", max_sec=f"{ctx.max_sec:g}",
                               transcript=format_lines(segs))
        log.info(f"かたまり {i}/{len(chunks)}（{cs / 60:.1f}〜{ce / 60:.1f} 分、{len(segs)} 行）を送信")
        found, calls = ask(ctx, prompt, cs, ce)
        for c in found:
            c["chunk"] = i
        write_json(raw_dir / f"chunk_{i:02d}.json",
                   {"chunk": i, "start": cs, "end": ce, "calls": calls, "candidates": found})
        candidates += found
        all_calls += calls

    if len(candidates) > ctx.clips:
        candidates = group_topics(ctx, candidates) or candidates
    selected = merge(candidates, ctx.clips)
    if not selected:
        raise StepError("ショートにできる区間が見つかりませんでした")
    cost = sum((c.get("cost_usd_api_equivalent") or 0) for c in all_calls)
    write_json(output(ctx), {
        "meta": {"params": _params(ctx), "created_at": datetime.now().isoformat(timespec="seconds"),
                 "calls": all_calls, "cost_usd_api_equivalent": round(cost, 4)},
        "candidates": candidates,
        "selected": selected,
    })
    log.info(f"候補 {len(candidates)} 件から {len(selected)} 本を選びました"
             f"（API 換算 {cost:.3f} ドル。サブスクの場合は請求なし・利用枠を消費）")
    for k, c in enumerate(selected, 1):
        log.info(f"  {k}. {c['start']:.1f}〜{c['end']:.1f} 秒（{c['end'] - c['start']:.0f} 秒）"
                 f" 点数 {c['score']}  {c['title']}")
