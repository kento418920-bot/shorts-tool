"""字幕ファイル + スタイル → ASS（libass で焼き込む字幕形式）。

二重ふちは「外ふち用の行（layer 0）」と「本体の行（layer 1）」を重ねて表現する。
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from pipeline.common import TOOL_ROOT

from .styles import Style
from .subsfile import SubLine, SubsFile

FONT_DIR = TOOL_ROOT / "assets" / "fonts"
POSITIONS = {"center": 0.5, "lower": 0.74, "upper": 0.25}
SIDE_MARGIN = 40  # 画面の左右に残す余白（px）

_EMPH = re.compile(r"【(.*?)】")


# ---------- 色・フォント ----------

def ass_color(hex_color: str) -> str:
    """#RRGGBB / #RRGGBBAA（AA は不透明度）→ ASS の &HAABBGGRR（AA は透明度）。"""
    h = hex_color.lstrip("#")
    if len(h) not in (6, 8):
        raise ValueError(f"色の書き方が違います（#RRGGBB）: {hex_color}")
    r, g, b = h[0:2], h[2:4], h[4:6]
    alpha = 255 - int(h[6:8], 16) if len(h) == 8 else 0
    return f"&H{alpha:02X}{b}{g}{r}".upper()


@lru_cache
def font_info(font_file: str) -> tuple[str, float]:
    """(ASS で指定するフォント名, 大きさの補正倍率)。

    libass は usWinAscent + usWinDescent を「フォントサイズ」とみなすため、和文フォントは
    指定より 3 割ほど小さく描かれる。文字の高さ（1em）が指定 px になるよう倍率を返す。
    """
    from fontTools.ttLib import TTFont

    path = FONT_DIR / font_file
    if not path.exists():
        raise ValueError(f"フォントがありません: {path}")
    font = TTFont(path, lazy=True)
    family = font["name"].getDebugName(1)
    os2 = font["OS/2"]
    ratio = (os2.usWinAscent + os2.usWinDescent) / font["head"].unitsPerEm
    return family, ratio


# ---------- 文字列 ----------

def _escape(text: str) -> str:
    # ASS の制御文字は全角に置き換えて、そのまま表示されるようにする
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def split_lines(text: str) -> list[str]:
    """/ で行に分ける。【】が改行をまたぐとき（【データと/全く関係】）は、行ごとに【】を閉じ直す。"""
    text = re.sub(r"【([^】]*)】", lambda m: "/".join(f"【{p}】" if p else "" for p in m.group(1).split("/")), text)
    return text.split("/")


def plain_lines(text: str) -> list[str]:
    """表示される文字だけ（【】と / を除いた行のリスト）。"""
    return [_EMPH.sub(r"\1", ln) for ln in split_lines(text)]


def text_width(line: str, size: float) -> float:
    """1 行のおおよその幅（px）。全角は 1em、半角は 0.55em として見積もる。"""
    w = 0.0
    for ch in line:
        w += size if unicodedata.east_asian_width(ch) in ("W", "F", "A") else size * 0.55
    return w


def body_text(text: str, style: Style, with_emphasis: bool, *, base: str | None = None,
              emphasis: str | None = None) -> str:
    base_c, emph_c = ass_color(base or style.color), ass_color(emphasis or style.emphasis_color)
    out = []
    for ln in split_lines(text):
        if with_emphasis:
            ln = _EMPH.sub(lambda m: "{\\c" + emph_c + "}" + _escape(m.group(1)) + "{\\c" + base_c + "}",
                           _escape_outside(ln))
        else:
            ln = _escape(_EMPH.sub(r"\1", ln))
        out.append(ln)
    return "\\N".join(out)


def _escape_outside(line: str) -> str:
    """【】の外側だけ先にエスケープする（内側は置換時にエスケープ）。"""
    parts = re.split(r"(【.*?】)", line)
    return "".join(p if p.startswith("【") and p.endswith("】") else _escape(p) for p in parts)


# ---------- ASS ----------

def _ts(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def position_y(position: str, height: int, auto: int | None = None, fallback: str = "lower") -> int:
    """位置の指定（auto / center / lower / upper / 数字）を、上からの px に直す。

    auto は縦型化の判定結果（auto に渡された値）に従い、なければ fallback を使う。
    """
    if position == "auto":
        return int(auto) if auto is not None else position_y(fallback, height)
    if position in POSITIONS:
        return int(height * POSITIONS[position])
    try:
        return int(float(position))
    except ValueError as e:
        raise ValueError(f"position は auto / center / lower / upper か数字です: {position!r}") from e


def fit_scale(line: SubLine, style: Style, width: int) -> float:
    """big と、はみ出し防止の縮小を合わせた倍率。"""
    scale = style.big_scale if line.big else 1.0
    widest = max(text_width(ln, style.size * scale) for ln in plain_lines(line.text))
    avail = width - 2 * SIDE_MARGIN - 2 * max(style.outer, style.outline)
    if widest > avail:
        scale *= avail / widest
    return scale


def _effects(style: Style, scale: float) -> str:
    s = round(scale * 100)
    tags = f"\\fscx{s}\\fscy{s}"
    if style.pop:
        s0, s1 = round(s * 0.55), round(s * 1.12)
        tags = f"\\fscx{s0}\\fscy{s0}\\t(0,90,\\fscx{s1}\\fscy{s1})\\t(90,170,\\fscx{s}\\fscy{s})"
    if style.fade_out_ms:
        tags += f"\\fad(0,{style.fade_out_ms})"
    return tags


TITLE_DEFAULT_Y = 210  # 縦型化の判定結果がないときのタイトルの高さ


def title_scale(title: str, style: Style, width: int) -> float:
    """タイトルが画面からはみ出さないための縮小率。"""
    widest = max(text_width(ln, style.title_size) for ln in plain_lines(title))
    pad = style.title_box_padding if style.title_box_color else style.title_outline
    avail = width - 2 * SIDE_MARGIN - 2 * pad
    return min(1.0, avail / widest) if widest else 1.0


def _title_parts(sf: SubsFile, style: Style, width: int, height: int, duration: float | None,
                 placement: dict | None) -> tuple[str, str]:
    """タイトル用の (Style 行, Dialogue 行)。動画の最初から最後まで出し続ける。"""
    family, ratio = font_info(style.title_font_file or style.font_file)
    size = round(style.title_size * ratio)
    color = ass_color(style.title_color)
    if style.title_box_color:  # 帯（BorderStyle 3 は OutlineColour の箱を文字の後ろに敷く）
        box = ass_color(style.title_box_color)
        line = (f"Style: Title,{family},{size},{color},{color},{box},{box},0,0,0,0,100,100,0,0,3,"
                f"{style.title_box_padding},0,5,0,0,0,1")
    else:
        black = ass_color("#000000")
        line = (f"Style: Title,{family},{size},{color},{color},{black},{black},0,0,0,0,100,100,0,0,1,"
                f"{style.title_outline},0,5,0,0,0,1")
    y = position_y(sf.title_position, height, (placement or {}).get("title_y"), fallback=str(TITLE_DEFAULT_Y))
    s = round(title_scale(sf.title, style, width) * 100)
    fx = f"\\fscx{s}\\fscy{s}"
    if style.pop:
        s0, s1 = round(s * 0.55), round(s * 1.08)
        fx = f"\\fscx{s0}\\fscy{s0}\\t(0,110,\\fscx{s1}\\fscy{s1})\\t(110,200,\\fscx{s}\\fscy{s})"
    end = duration if duration else max((ln.end for ln in sf.lines), default=1.0) + 1.0
    text = body_text(sf.title, style, True, base=style.title_color, emphasis=style.title_emphasis_color)
    event = f"Dialogue: 2,{_ts(0)},{_ts(end)},Title,,0,0,0,,{{\\an5\\pos({width // 2},{y}){fx}}}{text}"
    return line, event


def build_ass(sf: SubsFile, style: Style, width: int = 1080, height: int = 1920, *,
              duration: float | None = None, placement: dict | None = None) -> str:
    """placement: 縦型化の判定結果（subtitle_y / title_y）。position が auto のときに使う。"""
    family, ratio = font_info(style.font_file)
    font_size = round(style.size * ratio)
    has_outer = bool(style.outer_color) and style.outer > style.outline
    main_shadow = 0 if has_outer else style.shadow

    def style_line(name, primary, outline_color, outline, shadow):
        return (f"Style: {name},{family},{font_size},{ass_color(primary)},{ass_color(primary)},"
                f"{ass_color(outline_color)},{ass_color(style.shadow_color)},0,0,0,0,100,100,0,0,1,"
                f"{outline},{shadow},5,0,0,0,1")

    styles = [style_line("Main", style.color, style.outline_color, style.outline, main_shadow)]
    if has_outer:
        styles.append(style_line("Outer", style.outer_color, style.outer_color, style.outer, style.shadow))

    y = position_y(sf.position, height, (placement or {}).get("subtitle_y"))
    events = []
    if sf.title.strip():
        title_style, title_event = _title_parts(sf, style, width, height, duration, placement)
        styles.append(title_style)
        events.append(title_event)
    for ln in sf.lines:
        fx = _effects(style, fit_scale(ln, style, width))
        head = f"{{\\an5\\pos({width // 2},{y}){fx}}}"
        if has_outer:
            events.append(f"Dialogue: 0,{_ts(ln.start)},{_ts(ln.end)},Outer,,0,0,0,,{head}{body_text(ln.text, style, False)}")
        events.append(f"Dialogue: 1,{_ts(ln.start)},{_ts(ln.end)},Main,,0,0,0,,{head}{body_text(ln.text, style, True)}")

    return "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        *styles,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events,
        "",
    ])


def font_paths(style: Style) -> list[Path]:
    """焼き込みに必要なフォント（字幕とタイトル）。"""
    names = {style.font_file, style.title_font_file or style.font_file}
    return [FONT_DIR / n for n in sorted(names)]
