"""JSON ファイルと LLM の応答の形（pydantic）。"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


# ---------- transcript.json ----------

class Word(BaseModel):
    start: float
    end: float
    word: str
    prob: float | None = None


class Segment(BaseModel):
    id: int
    start: float
    end: float
    text: str
    words: list[Word] = []


class Transcript(BaseModel):
    meta: dict
    language: str
    duration: float
    segments: list[Segment]


# ---------- LLM の応答（見どころ選定） ----------

class HighlightCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: float = Field(description="開始秒（文字起こしの行頭の秒数）")
    end: float = Field(description="終了秒（文字起こしの行末の秒数）")
    score: int = Field(ge=0, le=100, description="ショートとしての面白さ 0-100")
    topic: str = Field(description="話題を短く表す名前（同じ話題の区間を重ねて選ばないために使う）")
    hook: str = Field(description="冒頭 3 秒の発言（そのまま抜き出す）")
    payoff: str = Field(description="山場・オチ・結論の発言（そのまま抜き出す）")
    reason: str = Field(description="選んだ理由（冒頭で引きつける点・オチなど）")
    title: str = Field(description="ショートのタイトル案（30 文字以内）")
    hashtags: list[str] = Field(description="ハッシュタグ案（# 付き、3〜5 個）")


class HighlightResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clips: list[HighlightCandidate]


# ---------- clips.json ----------

class Clip(BaseModel):
    index: int
    start: float
    end: float
    duration: float
    score: int
    reason: str
    title: str
    hashtags: list[str]
    topic: str = ""
    hook: str = ""
    payoff: str = ""
    layout: str = ""        # 縦型化の方式（single / split / blur）
    screen_title: str = ""  # 動画の上に出したタイトル
    description: str | None = None
    chunk: int | None = None
    text: str = ""


class ClipsFile(BaseModel):
    meta: dict
    clips: list[Clip]
