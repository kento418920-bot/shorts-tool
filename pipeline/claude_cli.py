"""サブスク契約の Claude Code をヘッドレスモード（claude -p）で呼ぶ共通処理。

答えの形（JSON スキーマ）の伝え方は 2 通り:
- strict=True : --json-schema で指定し、structured_output を受け取る（Claude Code 側で形を保証）
- strict=False: 指示文の末尾にスキーマを書き、本文の JSON を読む（形の確認は呼び出し側の pydantic）。
  --json-schema は内部で何度もやり直すことがあり、短い作業でも数分かかるため、速さが要る所で使う
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .common import find_tool


class LLMError(RuntimeError):
    pass


JSON_INSTRUCTION = ("\n\n# 答え方\n次の JSON スキーマに合う JSON だけを返してください。"
                    "前後に説明や ``` は付けないでください。\n{schema}\n")


def _json_from_text(text: str) -> dict:
    """本文から JSON を取り出す（``` で囲まれていても、前後に文があっても読む）。"""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            text = text[a:b + 1]
    return json.loads(text)


def call(prompt: str, schema: dict, *, system_prompt: str, model: str = "", timeout: int = 600,
         claude_path: str = "", cwd: Path | None = None, thinking: bool = True,
         strict: bool = True) -> tuple[dict, dict]:
    """(構造化された答え, 呼び出しの記録) を返す。

    thinking=False にすると、答える前の「考える」工程を止める（MAX_THINKING_TOKENS=0）。
    字幕の校正のような軽い作業では、考える工程に数万トークン・数分かかってしまうため。
    """
    exe = find_tool("claude", claude_path)
    args = [exe, "-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
            "--system-prompt", system_prompt]
    if strict:
        args += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
    else:
        prompt += JSON_INSTRUCTION.format(schema=json.dumps(schema, ensure_ascii=False))
    if model:
        args += ["--model", model]
    try:
        env = None if thinking else {**os.environ, "MAX_THINKING_TOKENS": "0"}
        r = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, cwd=cwd, env=env)
    except subprocess.TimeoutExpired:
        raise LLMError(f"{timeout} 秒以内に応答がありませんでした")
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise LLMError(f"claude の出力を読めませんでした（終了コード {r.returncode}）: "
                       f"{(r.stderr or r.stdout).strip()[:500]}")
    if r.returncode != 0 or data.get("is_error"):
        raise LLMError(f"claude がエラーを返しました: {str(data.get('result'))[:500]}")
    out = data.get("structured_output")
    if out is None:  # strict=False のとき、または念のため本文の JSON を読む
        try:
            out = _json_from_text(data.get("result") or "")
        except json.JSONDecodeError:
            raise LLMError(f"JSON の応答がありませんでした: {str(data.get('result'))[:300]}")
    info = {
        "backend": "claude_code",
        "models": list((data.get("modelUsage") or {}).keys()),
        "duration_sec": round((data.get("duration_ms") or 0) / 1000, 1),
        "turns": data.get("num_turns"),
        "cost_usd_api_equivalent": data.get("total_cost_usd"),  # サブスクでは請求されない（利用枠を消費）
        "usage": {k: (data.get("usage") or {}).get(k) for k in
                  ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")},
    }
    return out, info
