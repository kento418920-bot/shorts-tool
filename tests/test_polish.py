import pytest

from captions import polish
from captions.subsfile import SubLine, SubsFile
from captions.words import Word

WORDS = [Word(0.0, 1.0, "ギュラレルって"), Word(1.0, 2.0, "言葉知ってますか。"),
         Word(3.0, 4.0, "面白いね"), Word(4.0, 4.5, "そうなの"), Word(5.0, 6.0, "チャットGPDとか")]
DRAFT = SubsFile("pop", "center", [SubLine(0.0, 2.0, "ギュラレルって/言葉知ってますか"),
                                   SubLine(3.0, 4.5, "面白いねそうなの"), SubLine(5.0, 6.0, "チャットGPDとか")])


def test_align_follows_corrected_text():
    texts = ["【ギュられる】って/言葉知ってますか？", "面白いね", "そうなの", "【ChatGPT】とか"]
    spans, sim = polish.align(WORDS, texts)
    assert sim > 0.7
    assert spans[0][0] == pytest.approx(0.0) and spans[0][1] == pytest.approx(2.0, abs=0.15)
    assert spans[1][0] == pytest.approx(3.0) and spans[1][1] == pytest.approx(4.0, abs=0.1)
    assert spans[2][0] == pytest.approx(4.0, abs=0.1)
    assert spans[3][0] == pytest.approx(5.0, abs=0.1) and spans[3][1] == pytest.approx(6.0, abs=0.1)
    assert all(a[1] <= b[0] + 1e-9 for a, b in zip(spans, spans[1:]))  # 重ならない


def test_problems_detects_long_lines_and_low_similarity():
    resp = polish.PolishResponse(title="", captions=[polish.PolishedCaption(text="あいうえおかきくけこさしすせそ", big=False),
                                           polish.PolishedCaption(text="【強調", big=False)], fixes=[])
    issues = polish.problems(resp, line_chars=9, max_lines=2, similarity=0.4)
    assert any("15 文字" in x for x in issues)
    assert any("【】" in x for x in issues)
    assert any("一致度" in x for x in issues)


def test_prompt_contains_rules_and_draft():
    text = polish.build_prompt(DRAFT, line_chars=9, max_lines=2, context="ゆる言語学ラジオ")
    assert "ゆる言語学ラジオ" in text and "[0.00-2.00] ギュラレルって/言葉知ってますか" in text
    assert "{{" not in text and "9 文字まで" in text


def test_polish_retries_until_rules_are_met(monkeypatch):
    answers = [
        {"title": "", "captions": [{"text": "ギュられるって言葉知ってますか面白いね", "big": False}], "fixes": []},  # 長すぎ・削りすぎ
        {"title": "【ギュられる】って何？", "captions": [{"text": "【ギュられる】って/言葉知ってますか？", "big": False},
                      {"text": "面白いね", "big": True}, {"text": "そうなの", "big": False},
                      {"text": "【ChatGPT】とか", "big": False}],
         "fixes": ["ギュラレル → ギュられる", "チャットGPD → ChatGPT"]},
    ]
    prompts = []

    def fake_call(prompt, schema, **kw):
        prompts.append(prompt)
        return answers[len(prompts) - 1], {"duration_sec": 1.0}

    monkeypatch.setattr(polish.claude_cli, "call", fake_call)
    result = polish.polish(WORDS, DRAFT, line_chars=9, max_lines=2)
    assert len(prompts) == 2 and "前回の回答の問題" in prompts[1]
    assert [ln.text for ln in result.subs.lines][1] == "面白いね" and result.subs.lines[1].big
    assert result.fixes == ["ギュラレル → ギュられる", "チャットGPD → ChatGPT"]
    assert result.subs.style == "pop" and result.subs.position == "center"
    assert result.subs.title == "【ギュられる】って何？"  # タイトルがなければ Claude の案を使う
    assert all(a.end <= b.start for a, b in zip(result.subs.lines, result.subs.lines[1:]))


def test_polish_gives_up_when_answer_drifts_too_far(monkeypatch):
    bad = {"title": "", "captions": [{"text": "全然違う話", "big": False}], "fixes": []}
    monkeypatch.setattr(polish.claude_cli, "call", lambda *a, **k: (bad, {}))
    with pytest.raises(RuntimeError, match="離れすぎ"):
        polish.polish(WORDS, DRAFT, line_chars=9, max_lines=2, max_attempts=2)


def test_slightly_long_line_does_not_trigger_retry():
    resp = polish.PolishResponse(title="", captions=[polish.PolishedCaption(text="言うとしたら/ChatGPTとかだもんな", big=False)],
                                 fixes=[])
    assert polish.problems(resp, line_chars=9, max_lines=2, similarity=0.9) == []


def test_dropped_words_reports_real_words_but_not_fillers():
    ws = [Word(0, 1, "えーと"), Word(1, 2, "というのもね"), Word(2, 3, "これ受け身形に"), Word(3, 4, "なってるの")]
    # 「というのもね」を消すと知らせる（隣の言いよどみごと 1 か所として出る）
    assert polish.dropped_words(ws, ["これ受け身形に/なってるの"]) == ["えーとというのもね"]
    # 言いよどみ「えーと」だけを消したときは知らせない
    assert polish.dropped_words(ws, ["というのもね", "これ受け身形に/なってるの"]) == []


def test_usage_limit_stops_retrying(monkeypatch):
    calls = []

    def fake_call(*a, **k):
        calls.append(1)
        raise polish.claude_cli.LLMError("claude がエラーを返しました: You've hit your session limit")

    monkeypatch.setattr(polish.claude_cli, "call", fake_call)
    with pytest.raises(RuntimeError, match="使える回答"):
        polish.polish(WORDS, DRAFT, line_chars=9, max_lines=2, max_attempts=3)
    assert len(calls) == 1


def test_json_is_read_from_plain_answer_text():
    from pipeline.claude_cli import _json_from_text
    assert _json_from_text('はい\n```json\n{"a": 1}\n```') == {"a": 1}
    assert _json_from_text('説明です {"b": [2]} 以上') == {"b": [2]}


def test_user_title_is_kept(monkeypatch):
    from dataclasses import replace
    answer = {"title": "Claude の案", "captions": [{"text": "ギュラレルって/言葉知ってますか", "big": False},
                                                   {"text": "面白いねそうなの", "big": False},
                                                   {"text": "チャットGPDとか", "big": False}], "fixes": []}
    prompts = []
    monkeypatch.setattr(polish.claude_cli, "call", lambda p, *a, **k: (prompts.append(p), (answer, {}))[1])
    result = polish.polish(WORDS, replace(DRAFT, title="自分で決めた題"), line_chars=9, max_lines=2)
    assert result.subs.title == "自分で決めた題"
    assert "「自分で決めた題」に決まっている" in prompts[0]
