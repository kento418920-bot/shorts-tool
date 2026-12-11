"""派手な字幕を付けるツール。

  python subs.py make   動画.mp4 [--style pop] [--position center] [--context "..."]
                         下書きを作り（なければ）、Claude で校正し、焼き込む
  python subs.py draft  動画.mp4 [--force] [--polish]   下書きの字幕ファイルだけ作る
  python subs.py polish 動画.mp4 [--context "..."]       今の字幕ファイルを Claude で校正し直す
  python subs.py render 動画.mp4 [--style ...] [--position ...]   字幕ファイルの内容で焼き込む
  python subs.py styles                                  スタイルの一覧

字幕ファイルは 動画と同じ場所の <動画名>.subs.yaml。書き換えて render し直せば反映される。
出力は <動画名>_sub.mp4 と、確認用の <動画名>_sub.png。
"""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

import typer

from captions import phrases, render, styles, subsfile, words
from pipeline.common import load_config, setup_logging

app = typer.Typer(add_completion=False, help="ショート動画に派手な字幕を付ける")
log = logging.getLogger("shorts")


def _paths(video: Path) -> dict[str, Path]:
    base = video.with_suffix("")
    return {
        "subs": base.with_name(base.name + ".subs.yaml"),
        "draft": base.with_name(base.name + ".subs.draft.yaml"),
        "before_polish": base.with_name(base.name + ".subs.before_polish.yaml"),
        "polish_log": base.with_name(base.name + ".polish.json"),
        "words": base.with_name(base.name + ".words.json"),
        "out": base.with_name(base.name + "_sub.mp4"),
        "sheet": base.with_name(base.name + "_sub.png"),
        "ass": base.with_name(base.name + "_sub.ass"),
        "layout": base.with_name(base.name + ".layout.json"),  # vertical.py が書く判定結果
    }


def _cfg() -> dict:
    return load_config().get("subs", {})


def _check_video(video: Path) -> Path:
    if not video.exists():
        log.error("動画が見つかりません: %s", video)
        raise typer.Exit(1)
    return video.resolve()


def _placement(video: Path) -> dict | None:
    """vertical.py の判定結果（字幕・タイトルの置き場所）。なければ None。"""
    path = _paths(video)["layout"]
    if not path.exists():
        return None
    info = json.loads(path.read_text(encoding="utf-8"))
    log.info("縦型化の判定（%s）に合わせて字幕・タイトルを置きます", info.get("layout"))
    return info


def _draft(video: Path, style_name: str, position: str, model: str, force: bool, title: str = "") -> bool:
    """下書きを作る。作ったら True（既存の字幕ファイルを使うなら False）。"""
    p = _paths(video)
    if p["subs"].exists() and not force:
        log.info("字幕ファイルはすでにあります（作り直すなら --force）: %s", p["subs"])
        return False
    st = styles.load_style(style_name)
    ws = words.transcribe(video, p["words"], model=model, force=False)
    caps = phrases.build_captions(ws, line_chars=st.line_chars, max_lines=st.max_lines)
    sf = subsfile.from_captions(caps, style_name, position, title)
    subsfile.save(sf, p["subs"])
    subsfile.save(sf, p["draft"])  # 自動で作ったままの下書きを残しておく（比べる用）
    log.info("字幕の下書きを作りました（%d 枚）: %s", len(caps), p["subs"])
    return True


def _polish(video: Path, context: str) -> None:
    from captions import polish

    p = _paths(video)
    if not p["subs"].exists():
        log.error("字幕ファイルがありません。先に draft か make を実行してください: %s", p["subs"])
        raise typer.Exit(1)
    if not p["words"].exists():
        log.error("文字起こしのキャッシュがありません: %s", p["words"])
        raise typer.Exit(1)
    cfg = _cfg()
    current = subsfile.load(p["subs"])
    st = styles.load_style(current.style)
    ws = [words.Word(**w) for w in json.loads(p["words"].read_text(encoding="utf-8"))["words"]]
    try:
        result = polish.polish(ws, current, line_chars=st.line_chars, max_lines=st.max_lines, context=context,
                               model=cfg.get("model", ""), timeout=cfg.get("timeout_sec", 600),
                               max_attempts=cfg.get("max_attempts", 2), claude_path=cfg.get("claude_path", ""),
                               thinking=cfg.get("thinking", False),
                               cwd=video.parent)
    except RuntimeError as e:
        log.warning("校正できませんでした（字幕ファイルはそのまま）: %s", e)
        return
    subsfile.save(current, p["before_polish"])
    subsfile.save(result.subs, p["subs"])
    p["polish_log"].write_text(json.dumps({"fixes": result.fixes, "dropped": result.dropped,
                                           "similarity": round(result.similarity, 3),
                                           "calls": result.calls}, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("校正しました: 字幕 %d 枚 → %d 枚、元の発言との一致度 %.2f",
             len(current.lines), len(result.subs.lines), result.similarity)
    if result.subs.title:
        log.info("  タイトル: %s", result.subs.title)
    for f in result.fixes:
        log.info("  直した言葉: %s", f)
    if result.dropped:
        log.warning("  校正で消えた言葉（必要なら字幕ファイルに戻してください）: %s", " / ".join(result.dropped))
    log.info("  校正前の字幕ファイル: %s", p["before_polish"])


def _render(video: Path, style_name: str | None, position: str | None) -> None:
    p = _paths(video)
    if not p["subs"].exists():
        log.error("字幕ファイルがありません。先に draft か make を実行してください: %s", p["subs"])
        raise typer.Exit(1)
    sf = subsfile.load(p["subs"])
    if style_name:
        sf.style = style_name
    if position:
        sf.position = position
    st = styles.load_style(sf.style)
    t0 = time.time()
    enc = render.burn(video, sf, st, p["out"], keep_ass=p["ass"], placement=_placement(video))
    render.contact_sheet(p["out"], sf, p["sheet"])
    log.info("焼き込み完了（%s、%.0f 秒、字幕 %d 枚、スタイル %s）", enc, time.time() - t0, len(sf.lines), sf.style)
    log.info("  動画: %s", p["out"])
    log.info("  確認用の一覧: %s", p["sheet"])


CONTEXT_HELP = "動画の内容のヒント（番組名・話題・人名など）。聞き間違いの修正に使う"
POSITION_HELP = "auto（縦型化の判定に合わせる） / center / lower / upper / 数字(px)"
TITLE_HELP = "上に出し続けるタイトル（/ で改行、【】で強調）。省略すると校正のときに Claude が作る"


@app.command()
def make(video: Path, style: str = typer.Option("pop", help="スタイル名"),
         position: str = typer.Option("auto", help=POSITION_HELP),
         title: str = typer.Option("", help=TITLE_HELP),
         context: str = typer.Option("", help=CONTEXT_HELP),
         polish: bool = typer.Option(None, "--polish/--no-polish", help="下書きを Claude で校正する（既定は config.yaml）"),
         model: str = typer.Option("large-v3", help="文字起こしのモデル")):
    """下書きを作り（なければ）、校正して、焼き込む。"""
    video = _check_video(video)
    created = _draft(video, style, position, model, force=False, title=title)
    do_polish = _cfg().get("polish", True) if polish is None else polish
    if created and do_polish:
        _polish(video, context)
    # 既存の字幕ファイルを使ったときは、そこに書かれた style / position を優先する
    _render(video, style if created else None, position if created else None)


@app.command()
def draft(video: Path, style: str = typer.Option("pop"), position: str = typer.Option("auto", help=POSITION_HELP),
          title: str = typer.Option("", help=TITLE_HELP),
          context: str = typer.Option("", help=CONTEXT_HELP),
          polish: bool = typer.Option(False, "--polish/--no-polish", help="作った下書きを Claude で校正する"),
          model: str = typer.Option("large-v3"), force: bool = typer.Option(False, help="既存の字幕ファイルを上書きする")):
    """文字起こしして、編集用の字幕ファイル（.subs.yaml）を作る。"""
    video = _check_video(video)
    if _draft(video, style, position, model, force, title) and polish:
        _polish(video, context)


@app.command("polish")
def polish_cmd(video: Path, context: str = typer.Option("", help=CONTEXT_HELP)):
    """今の字幕ファイルを Claude で校正し直す（校正前のものは .subs.before_polish.yaml に残す）。"""
    _polish(_check_video(video), context)


@app.command("render")
def render_cmd(video: Path, style: str = typer.Option(None, help="字幕ファイルの style を上書き"),
               position: str = typer.Option(None, help="字幕ファイルの position を上書き")):
    """字幕ファイルの内容で焼き込む。"""
    _render(_check_video(video), style, position)


@app.command("styles")
def styles_cmd():
    """使えるスタイルの一覧。"""
    for st in styles.list_styles():
        print(f"{st.name:10s} {st.description}")


def main() -> None:
    setup_logging()
    try:
        app()
    except (ValueError, RuntimeError) as e:
        log.error("%s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
