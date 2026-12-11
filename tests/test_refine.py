import pytest

from pipeline.refine import W, adjust


def words():
    # 0.0〜2.0 1 文目 / 間 0.6 秒 / 2.6〜6.0 2 文目（途中に小さな間）/ 間 0.8 秒 / 6.8〜9.0 3 文目
    return [W(0.0, 0.8, "えっと"), W(0.8, 2.0, "前の話です。"),
            W(2.6, 3.5, "ギュられるって"), W(3.55, 4.4, "言葉"), W(4.45, 6.0, "知ってますか？"),
            W(6.8, 7.6, "なんか"), W(7.6, 9.0, "聞いたことある")]


def test_snaps_to_pause_and_adds_padding_without_touching_neighbours():
    s, e, note = adjust(2.9, 5.6, words(), min_sec=1, max_sec=10)
    assert s == pytest.approx(2.45)   # 「ギュられるって」の頭 2.6 の 0.15 秒前（前の語の終わり 2.0 より後）
    assert e == pytest.approx(6.35)   # 「知ってますか？」の終わり 6.0 の 0.35 秒後（次の語 6.8 より前）
    assert "開始" in note


def test_padding_never_reaches_the_next_word():
    ws = [W(0.0, 1.0, "あ。"), W(1.1, 2.0, "い。"), W(2.1, 3.0, "う")]
    s, e, _ = adjust(1.1, 2.0, ws, min_sec=0.5, max_sec=5, pause=0.05)
    assert s >= 1.0 + 0.05 - 1e-9 and e <= 2.1 - 0.05 + 1e-9


def test_keeps_nearest_words_when_snapping_breaks_length_limits():
    # 3.55〜4.4（「言葉」だけ）を選んだが、間のある所まで広げると 3.4 秒になり上限 1 秒を超える
    s, e, note = adjust(3.55, 4.4, words(), min_sec=0.5, max_sec=1.0, tolerance=0, window=3)
    assert "範囲外" in note
    assert 3.4 <= s <= 3.55 and 4.4 <= e <= 4.45   # 「言葉」の前後の語の音は入れない


def test_no_words_means_no_change():
    assert adjust(1.0, 2.0, [], min_sec=0, max_sec=10)[:2] == (1.0, 2.0)
