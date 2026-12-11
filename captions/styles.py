"""字幕の見た目（スタイル）。captions/styles/*.yaml に 1 つずつ置く。"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

STYLE_DIR = Path(__file__).resolve().parent / "styles"


class Style(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    font_file: str = Field(description="assets/fonts からの相対パス")
    size: int = Field(100, description="文字の高さ（px、1080x1920 の画面で）")
    big_scale: float = Field(1.35, description="big: true の字幕の倍率")
    color: str = "#FFFFFF"            # 文字の色
    emphasis_color: str = "#FFE600"   # 【】の中の色
    outline_color: str = "#000000"    # 内側のふち
    outline: float = 8                # 内側のふちの太さ（px）
    outer_color: str | None = None    # 外側のふち（None なら一重）
    outer: float = 0                  # 外側のふちの太さ（内側を含めた合計 px）
    shadow: float = 0                 # 影の距離（px）
    shadow_color: str = "#000000A0"   # 影の色（末尾 2 桁は不透明度）
    line_chars: int = 9               # 1 行の最大文字数（下書き作成時）
    max_lines: int = 2
    # タイトル（動画の上に出し続ける帯）
    title_font_file: str | None = None      # 空なら字幕と同じフォント
    title_size: int = 76
    title_color: str = "#FFFFFF"
    title_emphasis_color: str = "#FFE600"
    title_box_color: str | None = "#000000C8"  # 帯の色（None なら帯なし・黒ふち）
    title_box_padding: float = 16              # 帯の余白（px）
    title_outline: float = 6                   # 帯なしのときの黒ふちの太さ
    pop: bool = True                # 出るときにポンと拡大する
    fade_out_ms: int = 60


def list_styles() -> list[Style]:
    return [load_style(p.stem) for p in sorted(STYLE_DIR.glob("*.yaml"))]


def load_style(name: str) -> Style:
    path = STYLE_DIR / f"{name}.yaml"
    if not path.exists():
        names = ", ".join(p.stem for p in sorted(STYLE_DIR.glob("*.yaml")))
        raise ValueError(f"スタイル {name!r} がありません（あるもの: {names}）")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Style(name=name, **data)
