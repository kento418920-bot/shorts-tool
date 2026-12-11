from types import SimpleNamespace

import pytest

from pipeline import download, subtitle
from pipeline.schemas import Segment, Word


def test_clip_words_are_cut_out_and_shifted_to_zero():
    segs = [Segment(id=0, start=9.0, end=14.0, text="", words=[
        Word(start=9.0, end=9.9, word="前の"), Word(start=10.0, end=10.8, word=" ギュられる"),
        Word(start=10.8, end=11.5, word="って"), Word(start=13.0, end=14.0, word="後の")])]
    ws = subtitle.clip_words(segs, 10.0, 12.0)
    assert [w.text for w in ws] == ["ギュられる", "って"]
    assert ws[0].start == pytest.approx(0.0) and ws[1].end == pytest.approx(1.5)


def test_context_combines_user_hint_and_highlight_info():
    ctx = SimpleNamespace(extra={"context": "ゆる言語学ラジオ"}, cfg={"subtitle": {}})
    text = subtitle._context(ctx, {"topic": "福井駅駅", "hook": "福井県にある", "payoff": "駅員さん", "title": "t"})
    assert "ゆる言語学ラジオ" in text and "話題: 福井駅駅" in text and "山場・オチ: 駅員さん" in text


def test_url_detection_and_work_folder_name():
    assert download.is_url("https://www.youtube.com/watch?v=abc")
    assert not download.is_url(r"C:\videos\a.mp4")
    assert download.work_name("新語「ギュられる」を徹底考察します。", "kQ99dv_0UH0") == \
        "新語「ギュられる」を徹底考察します。_kQ99dv_0UH0"
    assert download.work_name('a/b:c*?', "id1") == "a_b_c___id1"
    assert download.work_name("", "id1") == "id1"
