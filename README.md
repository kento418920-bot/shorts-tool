# shorts_tool — 長尺動画からショート動画を自動で作る

長い動画（トーク・対談・講演・ゲーム実況など、10 分〜2 時間）から、見どころを選んで
**縦型（1080x1920）・字幕とタイトル付き**のショート動画を複数本、自動で作るツールです。

```
動画ファイル or YouTube の URL
  → 文字起こし（faster-whisper）→ 見どころ選び（Claude）→ 切れ目の調整 → 切り出し
  → 人数に合わせて縦型化 → 字幕・タイトルの焼き込み → output/<動画名>/clip_01.mp4 …
```

- 縦型化は映っている人数で自動判定（カットごとに切り替え）
  - 1 人 → 顔を大きく切り取る / 2 人が並んで話す → 上下に分割 / 大人数・スライドなど → ぼかし背景
- 字幕は Claude が聞き間違いを直し、強調する言葉とタイトルも決める。字幕ファイルを手で直して焼き直せる
- 縦型化（`vertical.py`）と字幕（`subs.py`）は、手元のクリップに単独でも使える

> 使ってよいのは、自分が権利を持っている動画、または権利者の許諾を得た動画だけです。

## 動作環境

- Windows 11 で動作確認（GPU なしの CPU だけで動く。Intel のグラフィックスがあれば書き出しが速くなる）
- Python 3.11、FFmpeg
- 見どころ選び・字幕の校正には **Claude Code**（Claude の Pro / Max プラン）が必要。API キーは不要で、プランの利用枠を使う
- 時間の目安: 文字起こしは CPU で音声の 1〜2 倍の時間（30 分の動画なら 30〜60 分）。それ以外は 1 本あたり 1〜2 分

## はじめての準備（1 回だけ）

### 1. FFmpeg と Python 3.11 を入れる

```powershell
winget install Gyan.FFmpeg
```

```powershell
winget install Python.Python.3.11
```

### 2. このリポジトリを取ってくる

```powershell
git clone https://github.com/kento418920-bot/shorts-tool.git
```

動画や途中のファイルは `~/Videos/shorts_tool/` に置かれます（`config.yaml` で変えられる）。

### 3. Python の環境を作ってライブラリを入れる

`shorts.cmd` などは `%USERPROFILE%\.venvs\shorts_tool` の環境を使う決まりなので、その場所に作ります。

```powershell
py -3.11 -m venv $HOME\.venvs\shorts_tool
```

```powershell
& $HOME\.venvs\shorts_tool\Scripts\python.exe -m pip install -r requirements.txt
```

初めて文字起こしをするとき、Whisper のモデル（large-v3、約 3GB）が自動でダウンロードされます。

### 4. Claude Code を入れてログインする

見どころ選びと字幕の校正で使います（縦型化だけなら不要）。
[Claude Code のページ](https://docs.claude.com/en/docs/claude-code/setup) の手順で入れ、ログインしておきます。

```powershell
claude auth status
```

ログイン済みと表示されれば準備完了です。

## 使い方

このフォルダ（リポジトリの中）で実行します。

```powershell
.\shorts.cmd run "動画.mp4" --clips 5 --min 20 --max 60 --context "番組名・出演者・話題"
```

```powershell
.\shorts.cmd run "https://www.youtube.com/watch?v=..." --clips 5
```

できあがりは `~/Videos/shorts_tool/output/<動画名>/` に入ります（`clip_01.mp4` …、`clips.json`）。

- `--context` は字幕の校正のヒント（番組名・人名など）。固有名詞の直りがよくなる
- URL を渡すと yt-dlp で取ってくる（`work/_downloads/` に保存）
- `--layout single|split|blur` で縦型化の方式を固定、`--no-subtitle` で字幕なし
- 字幕を直したいとき: `~/Videos/shorts_tool/work/<動画名>/subs/clip_XX.subs.yaml` を書き換えて、
  もう一度同じ `run` を実行すると、字幕の工程だけやり直して焼き込み直す（下書きは作り直さない）
- `clips.json` には、区間・点数・選んだ理由・話題・冒頭・オチ・縦型化の方式・画面のタイトルが入る

| コマンド | 内容 |
|---|---|
| `run 動画 [--clips N] [--min 秒] [--max 秒]` | 全工程を実行。前回の結果が使える工程は飛ばす |
| `run 動画 --from highlight` | 指定した工程から先を必ずやり直す |
| `step 工程名 動画` | 工程を 1 つだけやり直す（`audio` `transcribe` `highlight` `refine` `cut` `reframe` `subtitle` `export`） |

### 工程の中身

- 見どころ選び: 冒頭の引き（hook）・オチ（payoff）・話題名（topic）も答えさせる。候補が多いときは、
  Claude に「同じ出来事・同じ話題」の候補をまとめさせ、1 つの話題から 1 本だけ選ぶ
- 切れ目の調整: 単語の時刻を使い、始まりと終わりを近くの間・文末に寄せ、前後の単語の音が入らない範囲で余白を足す
- 縦型化: カットごとに顔の数と並びを見て方式を決め、区間ごとに縦型にしてつなげる
- 字幕: 動画全体の文字起こしからクリップの分を切り出し、Claude で校正。タイトルも作る

## ファイルの置き場所

| 場所 | 中身 |
|---|---|
| `~/Videos/shorts_tool/work/<動画名>/` | 途中のファイル: `audio.wav`、`transcript.json`、`highlights_raw/`（かたまりごとの Claude の回答）、`highlights.json`、`refined.json`、`cut/`、`run.log` |
| `~/Videos/shorts_tool/output/<動画名>/` | `clip_01.mp4` …、`clips.json`、`transcript.json` |

置き場所・モデル・本数の既定値などは `config.yaml` で変える。見どころ選定の指示文は `prompts/highlight_ja.txt`。

## キャッシュ

- 文字起こしは、動画の中身とモデルなどの設定が同じなら、2 回目以降は `transcript.json` をそのまま使う
- 見どころ選定は、文字起こし・本数・長さ・指示文が同じなら前回の結果を使う。選び直したいときは `--from highlight`

## 人数に合わせて縦型にする（vertical.py）

横長のクリップを渡すと、映っている顔の数と並びから方式を自動で選んで 1080x1920 にする（Claude は使わない）。

```powershell
.\vertical.cmd "クリップ.mp4" ["クリップ2.mp4" ...] [--layout auto]
```

| 判定 | 条件（おおよそ） | 仕上がり |
|---|---|---|
| single | 1 人が映っている | 顔を大きく切り取る。カットごとに位置を合わせ、小さな揺れでは動かさない |
| split | 2 人が離れて並んで映っている | 2 人を上下に並べる（左の人が上） |
| blur | 3 人以上・顔がほとんど映っていない | 横長のまま中央に置き、上下をぼかす |

- 出力: `<名前>_vertical.mp4`、`<名前>_vertical.png`（確認用）、`<名前>_vertical.layout.json`（判定の理由と、字幕・タイトルの置き場所）
- `--layout single|split|blur` で判定を上書きできる
- カットごとに判定し、方式が違う区間はそれぞれ縦型にしてつなげる（1 秒未満の短いカットは前に合わせる）
- 顔の検出は OpenCV の YuNet（`models/`、MIT ライセンス）

## 派手な字幕を付ける（subs.py）

パイプラインとは別に、縦型にした動画へ字幕を付けるツール。

```powershell
.\subs.cmd make "動画.mp4" --style pop --position center
```

1. `make` で文字起こしし、**字幕ファイル** `<動画名>.subs.yaml` を作り、Claude で校正してから焼き込む
   - 出力: `<動画名>_sub.mp4`（字幕入り）、`<動画名>_sub.png`（確認用の一覧）
   - 校正: 聞き間違いの修正、話し手の替わり目・意味の切れ目での区切り直し、強調【】と big の付与、
     Whisper が作る幻の文（「ご視聴ありがとうございました」など）の削除。1 回 10〜20 秒
   - `--context "番組名・話題・人名"` を付けると固有名詞の直りがよくなる
   - 直した言葉はログに出る。言いよどみ以外の言葉が消えたときは警告が出るので、必要なら字幕ファイルに戻す
   - 自動で作ったままの下書きは `.subs.draft.yaml`、校正前のものは `.subs.before_polish.yaml` に残る
2. 字幕ファイルを書き換える
   - `text` の文字を直す。`/` で改行、`【 】` で囲むと強調色、`big: true` で大きく
   - `time` は表示する時間（開始-終了、秒）。行を消せば出さない
3. `.\subs.cmd render "動画.mp4"` で焼き込み直す（文字起こしはやり直さない）

| コマンド | 内容 |
|---|---|
| `make 動画 [--context ...] [--no-polish]` | 字幕ファイルがなければ作って校正し、焼き込む |
| `draft 動画 [--force] [--polish]` | 字幕ファイルだけ作る（`--force` で作り直し） |
| `polish 動画 [--context ...]` | 今の字幕ファイルを Claude で校正し直す |
| `render 動画 [--style 名前] [--position 位置]` | 字幕ファイルの内容で焼き込む |
| `styles` | スタイルの一覧 |

- スタイルは `captions/styles/*.yaml`（pop / variety / mincho / clean）。色・ふち・大きさ・1 行の文字数を変えられる
- 位置: `auto`（既定。vertical.py の判定に合わせる）、`center`（上下分割の境目）、`lower`（下寄り）、`upper`、または上からの px
  - auto のとき: 上下分割 → 字幕は境目・タイトルは一番上 / ぼかし背景 → 字幕は映像の下・タイトルは映像の上 / 1 人 → 字幕は下寄り・タイトルは上
- タイトル: 字幕ファイルの `title:`（`/` で改行、`【】` で強調）。最初から最後まで帯付きで出し続ける。
  `--title "..."` で指定。省略すると校正のときに Claude が作る（`title_position` で高さも変えられる）
- 文字起こしは `<動画名>.words.json` にキャッシュする
- 校正の設定は `config.yaml` の `subs:`。`model` は空にしない（空だと Pro では使えない 1M コンテキスト版が選ばれて失敗する）。
  `thinking: false` のままにする（true だと考える工程に数分かかる）

## テスト

```powershell
& $HOME\.venvs\shorts_tool\Scripts\python.exe -m pytest
```

## 使っているもの・ライセンス

- 顔の検出: OpenCV YuNet（`models/face_detection_yunet-LICENSE.txt`、MIT）
- フォント: M PLUS 1p、Zen Old Mincho（`assets/fonts/OFL_*.txt`、SIL Open Font License）
- 上下分割の切り取り方とぼかし背景の作り方は [openshorts](https://github.com/mutonby/openshorts)（MIT）の考え方を参考にした
- 文字起こし: faster-whisper / 動画の取得: yt-dlp / 改行位置: BudouX
