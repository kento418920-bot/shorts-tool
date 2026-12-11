"""人が編集する字幕ファイル（<動画名>.subs.yaml）の読み書き。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .phrases import Caption

HEADER = """\
# 字幕ファイル。自由に書き換えてから render すると、その内容で焼き込みます。
#   text : 表示する文字。/ で改行、【 】で囲んだ部分は強調色になります
#   time : 表示する時間（開始-終了、秒）
#   big  : true にするとその字幕だけ大きく出ます（オチ・決め台詞向け）
#   行を消せばその字幕は出ません。行を足すこともできます。
#
# style          : 字幕の見た目（python subs.py styles で一覧）
# position       : 字幕の高さ。auto（縦型化の判定に合わせる） / center（画面中央） / lower（下寄り）
#                  / upper（上寄り） / 数字（上からの px）
# title          : 動画の上に出し続けるタイトル。/ で改行、【 】で強調。空なら出さない
# title_position : タイトルの高さ。auto / 数字（上からの px）
"""

_TIME = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*$")


@dataclass
class SubLine:
    start: float
    end: float
    text: str          # / で改行、【】で強調
    big: bool = False


@dataclass
class SubsFile:
    style: str
    position: str
    lines: list[SubLine]
    title: str = ""
    title_position: str = "auto"


def from_captions(captions: list[Caption], style: str, position: str, title: str = "") -> SubsFile:
    return SubsFile(style, position, [SubLine(c.start, c.end, "/".join(c.lines)) for c in captions], title)


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def dump(sf: SubsFile) -> str:
    out = [HEADER, f"style: {sf.style}", f"position: {sf.position}",
           f"title: {_quote(sf.title)}", f"title_position: {sf.title_position}", "lines:"]
    for ln in sf.lines:
        out.append(f"- time: {ln.start:.2f}-{ln.end:.2f}")
        out.append(f"  text: {_quote(ln.text)}")
        if ln.big:
            out.append("  big: true")
    return "\n".join(out) + "\n"


def save(sf: SubsFile, path: Path) -> None:
    path.write_text(dump(sf), encoding="utf-8")


def load(path: Path) -> SubsFile:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"{path.name} の書き方に誤りがあります: {e}") from e
    lines = []
    for i, item in enumerate(data.get("lines") or [], 1):
        m = _TIME.match(str(item.get("time", "")))
        if not m:
            raise ValueError(f"{path.name} の {i} 番目の time が読めません（例: 1.20-3.40）: {item.get('time')!r}")
        start, end = float(m.group(1)), float(m.group(2))
        if end <= start:
            raise ValueError(f"{path.name} の {i} 番目: 終了 {end} が開始 {start} より前です")
        text = str(item.get("text", "")).strip()
        if text:
            lines.append(SubLine(start, end, text, bool(item.get("big", False))))
    lines.sort(key=lambda x: x.start)
    return SubsFile(str(data.get("style", "pop")), str(data.get("position", "auto")), lines,
                    str(data.get("title") or "").strip(), str(data.get("title_position", "auto")))
