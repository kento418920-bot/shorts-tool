"""クリップの音声を文字起こしして、単語ごとの時刻を得る（結果は JSON にキャッシュ）。"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from pipeline.common import fingerprint, find_tool

log = logging.getLogger("shorts")


@dataclass
class Word:
    start: float
    end: float
    text: str


def _extract_audio(video: Path, wav: Path) -> None:
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
           "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"音声を取り出せませんでした: {r.stderr.strip()[-800:]}")


def transcribe(video: Path, cache: Path, *, model: str = "large-v3", language: str = "ja",
               compute_type: str = "int8", force: bool = False) -> list[Word]:
    """単語単位の文字起こし。動画とモデルが同じならキャッシュを返す。"""
    key = {"video": fingerprint(video), "model": model, "language": language}
    if cache.exists() and not force:
        data = json.loads(cache.read_text(encoding="utf-8"))
        if data.get("key") == key:
            log.info("文字起こしは前回の結果を使います: %s", cache.name)
            return [Word(**w) for w in data["words"]]

    from faster_whisper import WhisperModel

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "audio.wav"
        _extract_audio(video, wav)
        threads = max(1, (os.cpu_count() or 2) // 2)
        log.info("文字起こし中（%s, CPU %d スレッド）…", model, threads)
        t0 = time.time()
        wm = WhisperModel(model, device="cpu", compute_type=compute_type, cpu_threads=threads)
        segments, _info = wm.transcribe(
            str(wav), language=language, beam_size=5, word_timestamps=True,
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
        )
        words: list[Word] = []
        for seg in segments:
            for w in seg.words or []:
                text = w.word.strip()
                if text:
                    words.append(Word(round(w.start, 3), round(w.end, 3), text))
        log.info("文字起こし完了: %d 語（%.0f 秒）", len(words), time.time() - t0)

    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"key": key, "words": [asdict(w) for w in words]},
                                ensure_ascii=False, indent=1), encoding="utf-8")
    return words
