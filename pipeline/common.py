"""各工程で共通に使うもの: 設定、実行の状態、ログ、FFmpeg、キャッシュの判定。"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import yaml

TOOL_ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("shorts")


class StepError(RuntimeError):
    """工程の失敗（ユーザーに見せるメッセージ付き）。"""


# ---------- 設定 ----------

def load_config(path: Path | None = None) -> dict:
    path = path or TOOL_ROOT / "config.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def expand(p: str) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(p)))


def find_tool(name: str, configured: str = "") -> str:
    if configured:
        return configured
    found = shutil.which(name)
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe",
        Path.home() / ".local" / "bin" / f"{name}.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    raise StepError(f"{name} が見つかりません")


# ---------- 実行の状態 ----------

@dataclass
class Context:
    cfg: dict
    source: Path
    name: str
    work: Path
    out: Path
    clips: int
    min_sec: float
    max_sec: float
    subtitle: bool
    extra: dict = field(default_factory=dict)

    @property
    def ffmpeg(self) -> str:
        return find_tool("ffmpeg", self.cfg.get("paths", {}).get("ffmpeg", ""))

    @property
    def ffprobe(self) -> str:
        return find_tool("ffprobe", self.cfg.get("paths", {}).get("ffprobe", ""))


def safe_name(stem: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "_", stem).strip(" .")
    return name or "video"


def fingerprint(path: Path, chunk: int = 4 * 1024 * 1024) -> str:
    """ファイルの大きさと先頭・末尾から作る識別子（巨大な動画でも速い）。"""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(size - chunk, chunk))
            h.update(f.read(chunk))
    return f"{size}-{h.hexdigest()[:16]}"


def up_to_date(outputs: list[Path], inputs: list[Path]) -> bool:
    """出力が全部あり、入力より新しければ True。"""
    if not outputs or not all(p.exists() for p in outputs):
        return False
    newest_input = max((p.stat().st_mtime for p in inputs if p.exists()), default=0)
    return min(p.stat().st_mtime for p in outputs) >= newest_input


def read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


# ---------- FFmpeg ----------

def run_ffmpeg(ctx: Context, args: list[str], cwd: Path | None = None) -> None:
    cmd = [ctx.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise StepError(f"FFmpeg が失敗しました（終了コード {r.returncode}）: {r.stderr.strip()[-2000:]}")


def media_duration(ctx: Context, path: Path) -> float:
    r = subprocess.run([ctx.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise StepError(f"動画を読めませんでした: {path}: {r.stderr.strip()}")
    return float(r.stdout.strip())


def video_encoder_args(ctx: Context, encoder: str) -> list[str]:
    if encoder == "qsv":
        return ["-c:v", "h264_qsv", "-preset", "slow", "-global_quality", "20", "-pix_fmt", "nv12"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]


def encode_with_fallback(ctx: Context, build_args) -> str:
    """Intel QSV で書き出し、使えなければ x264 に切り替える。使った方式を返す。"""
    setting = ctx.cfg.get("cut", {}).get("encoder", "auto")
    encoders = ["qsv", "x264"] if setting == "auto" else [setting]
    last: Exception | None = None
    for enc in encoders:
        try:
            run_ffmpeg(ctx, build_args(video_encoder_args(ctx, enc)))
            return enc
        except StepError as e:
            last = e
    raise last  # type: ignore[misc]


# ---------- ログ ----------

class _StepFilter(logging.Filter):
    step = "-"

    def filter(self, record: logging.LogRecord) -> bool:
        record.step = _StepFilter.step
        return True


def set_current_step(name: str) -> None:
    _StepFilter.step = name


def setup_logging(log_file: Path | None = None) -> None:
    root = logging.getLogger("shorts")
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s [%(step)s] %(message)s", "%H:%M:%S")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(_StepFilter())
    root.addHandler(console)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(step)s] %(message)s"))
        fh.addFilter(_StepFilter())
        root.addHandler(fh)
