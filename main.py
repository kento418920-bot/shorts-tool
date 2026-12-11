"""長尺動画 → ショート動画 自動生成ツールのコマンド入口。

  python main.py run input.mp4 --clips 5 --min 20 --max 60 --subtitle
  python main.py run "https://www.youtube.com/watch?v=..."   # URL なら yt-dlp で取ってくる
  python main.py run input.mp4 --context "番組名・人名"   # 字幕の校正に使うヒント
  python main.py run input.mp4 --layout split        # 縦型化の方式を固定する（既定は自動判定）
  python main.py run input.mp4 --from highlight      # 途中の工程からやり直す
  python main.py step transcribe input.mp4           # 工程を 1 つだけ実行する
"""
from __future__ import annotations

import importlib
import logging
import sys
import time
from pathlib import Path
from typing import Optional

import typer

from pipeline import download
from pipeline.common import (Context, StepError, expand, load_config, safe_name, set_current_step,
                             setup_logging)

STEPS = ["audio", "transcribe", "highlight", "refine", "cut", "reframe", "subtitle", "export"]

app = typer.Typer(add_completion=False, help="長尺動画からショート動画を自動で作る")
log = logging.getLogger("shorts")


def _module(step: str):
    return importlib.import_module(f"pipeline.{step}")


def _make_context(input_: str, clips: Optional[int], min_sec: Optional[float], max_sec: Optional[float],
                  subtitle: Optional[bool], config: Optional[Path], context: str = "",
                  layout: Optional[str] = None) -> Context:
    cfg = load_config(config)
    if layout:
        cfg.setdefault("reframe", {})["layout"] = layout
    if download.is_url(input_):
        setup_logging()
        set_current_step("download")
        source, name = download.fetch(input_, expand(cfg["paths"]["work_dir"]) / "_downloads")
    else:
        source = Path(input_).expanduser().resolve()
        if not source.exists():
            raise StepError(f"動画ファイルがありません: {source}")
        name = safe_name(source.stem)
    c = cfg.get("clips", {})
    ctx = Context(
        cfg=cfg,
        source=source,
        name=name,
        work=expand(cfg["paths"]["work_dir"]) / name,
        out=expand(cfg["paths"]["output_dir"]) / name,
        clips=clips if clips is not None else c.get("count", 5),
        min_sec=min_sec if min_sec is not None else c.get("min_sec", 20),
        max_sec=max_sec if max_sec is not None else c.get("max_sec", 60),
        subtitle=subtitle if subtitle is not None else c.get("subtitle", True),
        extra={"context": context, "input": input_},
    )
    if ctx.min_sec >= ctx.max_sec:
        raise StepError(f"--min（{ctx.min_sec}）は --max（{ctx.max_sec}）より小さくしてください")
    ctx.work.mkdir(parents=True, exist_ok=True)
    setup_logging(ctx.work / "run.log")
    return ctx


def _run_step(ctx: Context, step: str, force: bool) -> None:
    set_current_step(step)
    mod = _module(step)
    if not getattr(mod, "IMPLEMENTED", True):
        log.info("未実装のためスキップ（" + getattr(mod, "PLANNED", "後のステップ") + "で実装）")
        return
    if not force and mod.is_fresh(ctx):
        log.info("前回の結果を使用（スキップ）")
        return
    t0 = time.time()
    log.info("開始")
    try:
        mod.run(ctx)
    except StepError as e:
        log.error(f"[{step}] で失敗: {e}")
        raise
    except Exception as e:  # 想定外のエラーも、どの工程かが分かるように記録する
        log.exception(f"[{step}] で想定外のエラー: {e}")
        raise
    log.info(f"完了（{time.time() - t0:.1f} 秒）")


def _guard(fn):
    try:
        fn()
    except StepError:
        raise typer.Exit(1)
    except Exception:
        raise typer.Exit(1)


@app.command()
def run(
    input_: str = typer.Argument(..., metavar="INPUT", help="動画ファイル（mp4 / mov / mkv）または URL"),
    clips: Optional[int] = typer.Option(None, "--clips", help="生成本数"),
    min_sec: Optional[float] = typer.Option(None, "--min", help="1 本の最短秒数"),
    max_sec: Optional[float] = typer.Option(None, "--max", help="1 本の最長秒数"),
    subtitle: Optional[bool] = typer.Option(None, "--subtitle/--no-subtitle", help="字幕のオン／オフ"),
    context: str = typer.Option("", "--context", help="動画のヒント（番組名・人名など）。字幕の校正に使う"),
    layout: Optional[str] = typer.Option(None, "--layout", help="縦型化の方式: auto / single / split / blur"),
    from_step: Optional[str] = typer.Option(None, "--from", help="この工程から先を必ずやり直す"),
    config: Optional[Path] = typer.Option(None, "--config", help="設定ファイル（既定: config.yaml）"),
):
    """全工程を順に実行する。前回の結果が使える工程は飛ばす。"""
    if from_step and from_step not in STEPS:
        typer.echo(f"--from には次のどれかを指定してください: {', '.join(STEPS)}", err=True)
        raise typer.Exit(2)

    def go():
        try:
            ctx = _make_context(input_, clips, min_sec, max_sec, subtitle, config, context, layout)
        except StepError as e:
            typer.echo(f"エラー: {e}", err=True)
            raise
        set_current_step("run")
        log.info(f"入力: {ctx.source}（本数 {ctx.clips}、{ctx.min_sec:g}〜{ctx.max_sec:g} 秒）")
        start_index = STEPS.index(from_step) if from_step else len(STEPS)
        t0 = time.time()
        for i, step in enumerate(STEPS):
            _run_step(ctx, step, force=i >= start_index)
        set_current_step("run")
        log.info(f"すべて完了（{(time.time() - t0) / 60:.1f} 分）→ {ctx.out}")

    _guard(go)


@app.command()
def step(
    name: str = typer.Argument(..., help="工程の名前: " + " / ".join(STEPS)),
    input_: str = typer.Argument(..., metavar="INPUT"),
    clips: Optional[int] = typer.Option(None, "--clips"),
    min_sec: Optional[float] = typer.Option(None, "--min"),
    max_sec: Optional[float] = typer.Option(None, "--max"),
    subtitle: Optional[bool] = typer.Option(None, "--subtitle/--no-subtitle"),
    context: str = typer.Option("", "--context"),
    layout: Optional[str] = typer.Option(None, "--layout"),
    config: Optional[Path] = typer.Option(None, "--config"),
):
    """工程を 1 つだけ実行する（前回の結果があってもやり直す）。"""
    if name not in STEPS:
        typer.echo(f"工程の名前は次のどれかです: {', '.join(STEPS)}", err=True)
        raise typer.Exit(2)

    def go():
        try:
            ctx = _make_context(input_, clips, min_sec, max_sec, subtitle, config, context, layout)
        except StepError as e:
            typer.echo(f"エラー: {e}", err=True)
            raise
        _run_step(ctx, name, force=True)

    _guard(go)


if __name__ == "__main__":
    sys.exit(app())
