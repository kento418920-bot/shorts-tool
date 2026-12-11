"""2. 文字起こし: faster-whisper で単語ごとの時刻付きで文字起こしし、transcript.json に保存する。

動画の識別子と設定が同じなら、保存済みの結果をそのまま使う（キャッシュ）。
"""
from __future__ import annotations

import os
import time
from datetime import datetime

from . import audio
from .common import Context, StepError, fingerprint, log, read_json, write_json
from .schemas import Segment, Transcript, Word

NAME = "transcribe"


def output(ctx: Context):
    return ctx.work / "transcript.json"


def _params(ctx: Context) -> dict:
    t = ctx.cfg["transcribe"]
    return {
        "source": fingerprint(ctx.source),
        "model": t["model"],
        "language": t["language"],
        "beam_size": t["beam_size"],
        "vad_filter": t["vad_filter"],
        "compute_type": t["compute_type"],
    }


def is_fresh(ctx: Context) -> bool:
    path = output(ctx)
    if not path.exists():
        return False
    try:
        return read_json(path).get("meta", {}).get("params") == _params(ctx)
    except (OSError, ValueError):
        return False


def load(ctx: Context) -> Transcript:
    path = output(ctx)
    if not path.exists():
        raise StepError("transcript.json がありません。先に transcribe を実行してください")
    return Transcript.model_validate(read_json(path))


def run(ctx: Context) -> None:
    from faster_whisper import WhisperModel  # 読み込みが重いので必要なときだけ

    wav = audio.output(ctx)
    if not wav.exists():
        raise StepError("audio.wav がありません。先に audio を実行してください")

    t = ctx.cfg["transcribe"]
    threads = t.get("cpu_threads") or max(4, (os.cpu_count() or 8) // 2)
    log.info(f"モデル {t['model']} を読み込み中（初回はダウンロードあり）… device={t['device']} "
             f"compute_type={t['compute_type']} threads={threads}")
    t0 = time.time()
    model = WhisperModel(t["model"], device=t["device"], compute_type=t["compute_type"], cpu_threads=threads)
    log.info(f"モデル読み込み完了（{time.time() - t0:.0f} 秒）")

    t1 = time.time()
    segments, info = model.transcribe(
        str(wav),
        language=t["language"],
        beam_size=t["beam_size"],
        word_timestamps=True,
        vad_filter=t["vad_filter"],
        vad_parameters={"min_silence_duration_ms": t.get("min_silence_ms", 500)},
        condition_on_previous_text=False,  # 同じ文の繰り返し（誤認識の連鎖）を防ぐ
    )

    result: list[Segment] = []
    next_report = 60.0
    for seg in segments:
        words = [Word(start=round(w.start, 3), end=round(w.end, 3), word=w.word, prob=round(w.probability, 3))
                 for w in (seg.words or [])]
        result.append(Segment(id=len(result), start=round(seg.start, 3), end=round(seg.end, 3),
                              text=seg.text.strip(), words=words))
        if seg.end >= next_report:
            elapsed = time.time() - t1
            rate = seg.end / elapsed if elapsed else 0
            remain = (info.duration - seg.end) / rate if rate else 0
            log.info(f"{seg.end / 60:5.1f} / {info.duration / 60:.1f} 分まで完了"
                     f"（経過 {elapsed / 60:.1f} 分、残り約 {remain / 60:.1f} 分、速度 {rate:.2f} 倍速）")
            next_report = seg.end + 60

    elapsed = time.time() - t1
    transcript = Transcript(
        meta={
            "source": str(ctx.source),
            "params": _params(ctx),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "elapsed_sec": round(elapsed, 1),
            "realtime_factor": round(info.duration / elapsed, 3) if elapsed else None,
            "threads": threads,
        },
        language=info.language,
        duration=round(info.duration, 3),
        segments=result,
    )
    write_json(output(ctx), transcript.model_dump())
    chars = sum(len(s.text) for s in result)
    log.info(f"文字起こし完了: {len(result)} 区切り・{chars} 文字、{elapsed / 60:.1f} 分"
             f"（音声 {info.duration / 60:.1f} 分、{info.duration / elapsed:.2f} 倍速）")
