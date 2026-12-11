"""動画からコマを取り出し、顔とカットの位置を調べる（重い処理はここだけ）。"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from pipeline.common import TOOL_ROOT, find_tool

MODEL = TOOL_ROOT / "models" / "face_detection_yunet_2023mar.onnx"
ANALYSIS_WIDTH = 640     # 解析用に縮める幅
SAMPLE_FPS = 2           # 1 秒に何コマ見るか
SCORE = 0.6              # 顔とみなす確からしさ
CUT_THRESHOLD = 0.2      # ffmpeg のシーン変化の値がこれ以上ならカット（暗い背景どうしの切り替わりは 0.2 台になる）


@dataclass
class Face:
    cx: float   # 顔の中心（画面幅に対する割合 0〜1）
    cy: float   # 顔の中心（画面の高さに対する割合 0〜1）
    w: float    # 顔の幅（画面幅に対する割合）
    h: float
    score: float


@dataclass
class Sample:
    t: float
    faces: list[Face] = field(default_factory=list)


@dataclass
class Analysis:
    width: int
    height: int
    duration: float
    fps: float
    cuts: list[float]
    samples: list[Sample]


def probe(video: Path) -> tuple[int, int, float, float]:
    r = subprocess.run([find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(video)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"動画を読めませんでした: {video}: {r.stderr.strip()}")
    d = json.loads(r.stdout)
    s = d["streams"][0]
    num, den = (s.get("r_frame_rate") or "30/1").split("/")
    return int(s["width"]), int(s["height"]), float(d["format"]["duration"]), float(num) / float(den or 1)


def detect_cuts(video: Path) -> list[float]:
    """カット（場面の切り替わり）の時刻。"""
    r = subprocess.run([find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-i", str(video), "-an",
                        "-vf", f"scale=320:-2,select='gt(scene,{CUT_THRESHOLD})',showinfo", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return [round(float(m), 2) for m in re.findall(r"pts_time:([\d.]+)", r.stderr)]


def _frames(video: Path, width: int, height: int):
    """SAMPLE_FPS で縮小したコマを順に返す（パスに日本語があっても読めるよう ffmpeg から受け取る）。"""
    h = int(round(height * ANALYSIS_WIDTH / width / 2)) * 2
    proc = subprocess.Popen([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(video),
                             "-an", "-vf", f"fps={SAMPLE_FPS},scale={ANALYSIS_WIDTH}:{h}",
                             "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    size = ANALYSIS_WIDTH * h * 3
    i = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield i / SAMPLE_FPS, np.frombuffer(buf, np.uint8).reshape(h, ANALYSIS_WIDTH, 3)
            i += 1
    finally:
        proc.stdout.close()
        proc.wait()


def _detector(w: int, h: int):
    import cv2

    buf = np.frombuffer(MODEL.read_bytes(), np.uint8)
    return cv2.FaceDetectorYN.create("onnx", buf, np.array([], np.uint8), (w, h), SCORE, 0.3, 50)


def analyze(video: Path) -> Analysis:
    width, height, duration, fps = probe(video)
    det = None
    samples = []
    for t, frame in _frames(video, width, height):
        fh, fw = frame.shape[:2]
        if det is None:
            det = _detector(fw, fh)
        _, found = det.detect(frame)
        faces = []
        for f in (found if found is not None else []):
            x, y, w, h, score = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
            faces.append(Face((x + w / 2) / fw, (y + h / 2) / fh, w / fw, h / fh, score))
        samples.append(Sample(round(t, 2), faces))
    return Analysis(width, height, duration, fps, detect_cuts(video), samples)
