"""判定結果に合わせて、ffmpeg のフィルターで縦型（1080x1920）に書き出す。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from pipeline.common import find_tool

from .classify import Decision, Part, Person, Segment

OUT_W, OUT_H = 1080, 1920
SPLIT_TIGHTNESS = 0.8   # 上下分割で、1 人分の切り取りの高さ（元の高さに対する割合）
FACE_LEVEL = 0.42       # 切り取った枠の中で、顔の中心を上から何割の高さに置くか


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _even(v: float) -> int:
    return int(round(v / 2)) * 2


# ---------- フィルター ----------
# どれも「入力のラベル src から出力のラベル out へ」の部分グラフを返す。k は中で使うラベルを区別する番号

def single_filter(track: list[Segment], w: int, h: int, src: str = "[0:v]", out: str = "[v]", k: int = 0) -> str:
    cw = min(w, _even(h * OUT_W / OUT_H))
    xs = [_even(_clamp(s.cx * w - cw / 2, 0, w - cw)) for s in track] or [_even((w - cw) / 2)]
    # 時刻ごとに切り取り位置を切り替える: if(lt(t,終わり1),x1,if(lt(t,終わり2),x2,...))
    # （' ' で囲むので、式の中のカンマはエスケープしない）
    expr = str(xs[-1])
    for s, x in reversed(list(zip(track[:-1], xs[:-1]))):
        expr = f"if(lt(t,{s.end:.3f}),{x},{expr})"
    return f"{src}crop=w={cw}:h={h}:x='{expr}':y=0,scale={OUT_W}:{OUT_H},setsar=1{out}"


def _person_crop(p: Person, w: int, h: int) -> tuple[int, int, int, int]:
    ch = _even(min(h, h * SPLIT_TIGHTNESS))
    cw = _even(min(w, ch * OUT_W / (OUT_H / 2)))
    x = _even(_clamp(p.cx * w - cw / 2, 0, w - cw))
    y = _even(_clamp(p.cy * h - ch * FACE_LEVEL, 0, h - ch))
    return cw, ch, x, y


def split_filter(pair: tuple[Person, Person], w: int, h: int, src: str = "[0:v]", out: str = "[v]",
                 k: int = 0) -> str:
    (cw1, ch1, x1, y1), (cw2, ch2, x2, y2) = (_person_crop(p, w, h) for p in pair)
    half = OUT_H // 2
    return (f"{src}split=2[sa{k}][sb{k}];"
            f"[sa{k}]crop={cw1}:{ch1}:{x1}:{y1},scale={OUT_W}:{half}[top{k}];"
            f"[sb{k}]crop={cw2}:{ch2}:{x2}:{y2},scale={OUT_W}:{half}[bot{k}];"
            f"[top{k}][bot{k}]vstack=inputs=2,setsar=1{out}")


def blur_filter(w: int, h: int, src: str = "[0:v]", out: str = "[v]", k: int = 0) -> str:
    fg_h = _even(OUT_W * h / w)
    # 背景は小さくしてからぼかして拡大する（速い）。少し暗くして前の映像を目立たせる
    return (f"{src}split=2[ba{k}][bb{k}];"
            f"[ba{k}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=10,"
            f"scale={OUT_W}:{OUT_H},eq=brightness=-0.12[bg{k}];"
            f"[bb{k}]scale={OUT_W}:{fg_h}[fg{k}];"
            f"[bg{k}][fg{k}]overlay=0:(H-h)/2,setsar=1{out}")


def part_filter(part: Part, w: int, h: int, src: str, out: str, k: int) -> str:
    if part.layout == "single":
        return single_filter(part.track, w, h, src, out, k)
    if part.layout == "split":
        return split_filter(part.pair, w, h, src, out, k)
    return blur_filter(w, h, src, out, k)


def build_filter(d: Decision, w: int, h: int) -> str:
    """方式が 1 つならそのまま。区間ごとに違うときは、区間を切り出して別々に縦型にし、つなげる。"""
    if len(d.parts) == 1:
        return part_filter(d.parts[0], w, h, "[0:v]", "[v]", 0)
    n = len(d.parts)
    graph = ["[0:v]split=" + str(n) + "".join(f"[in{k}]" for k in range(n))]
    for k, p in enumerate(d.parts):
        last = k == n - 1  # 最後の区間は終わりを指定しない（端数のコマを落とさない）
        trim = f"trim=start={p.start:.3f}" + ("" if last else f":end={p.end:.3f}")
        graph.append(f"[in{k}]{trim},setpts=PTS-STARTPTS[cut{k}]")
        graph.append(part_filter(p, w, h, f"[cut{k}]", f"[p{k}]", k))
    graph.append("".join(f"[p{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[v]")
    return ";".join(graph)


# ---------- 字幕・タイトルの置き場所 ----------

def placements(layout: str, w: int, h: int) -> dict:
    """字幕とタイトルの中心の高さ（px、1080x1920 の画面で）。"""
    if layout == "split":
        return {"subtitle_y": OUT_H // 2, "title_y": 150}      # 字幕は上下の境目、タイトルは一番上
    if layout == "blur":
        fg_h = OUT_W * h / w
        top = (OUT_H - fg_h) / 2
        bottom = top + fg_h
        # 字幕は映像のすぐ下のぼかしの所、タイトルは映像の上のぼかしの所の真ん中
        return {"subtitle_y": int(bottom + (OUT_H - bottom) * 0.3), "title_y": int(top / 2)}
    return {"subtitle_y": int(OUT_H * 0.72), "title_y": 210}


def placements_for(d: Decision, w: int, h: int) -> dict:
    """区間ごとに方式が違うときは、どの方式でも邪魔になりにくい位置にそろえる。

    上下分割を含む → 字幕は境目・タイトルは一番上（下の人の顔に字幕がかからないように）
    それ以外（1 人とぼかし背景） → 1 人のときの位置（ぼかし背景でも映像の外側に収まる）
    """
    kinds = {p.layout for p in d.parts}
    if len(kinds) == 1:
        return placements(kinds.pop(), w, h)
    return placements("split" if "split" in kinds else "single", w, h)


# ---------- 書き出し ----------

ENCODERS = {
    "qsv": ["-c:v", "h264_qsv", "-preset", "slow", "-global_quality", "20"],
    "x264": ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"],
}


def write(video: Path, d: Decision, w: int, h: int, out: Path) -> str:
    graph = build_filter(d, w, h)
    tmp = out.with_name(out.stem + ".tmp" + out.suffix)
    last = ""
    for name, args in ENCODERS.items():
        g = graph.replace("[v]", ",format=nv12[v]") if name == "qsv" else graph
        cmd = [find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-nostdin", "-i", str(video),
               "-filter_complex", g, "-map", "[v]", "-map", "0:a?", *args, "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", str(tmp)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            tmp.replace(out)
            return name
        last = r.stderr.strip()[-1500:]
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"縦型の書き出しに失敗しました: {last}")
