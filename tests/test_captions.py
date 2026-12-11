from pathlib import Path

import pytest

from captions import ass, phrases, styles, subsfile
from captions.words import Word


def _words(text_times):
    return [Word(s, e, t) for t, s, e in text_times]


def test_captions_break_on_pause_and_drop_punctuation():
    ws = _words([("ギュられるって", 0.0, 0.8), ("言葉", 0.8, 1.1), ("知ってますか。", 1.1, 1.8),
                 ("あ、", 2.6, 2.8), ("聞いたことある。", 2.8, 3.6)])
    caps = phrases.build_captions(ws, line_chars=9)
    assert [c.text for c in caps] == ["ギュられるって言葉知ってますか", "あ聞いたことある"]
    assert caps[0].start == 0.0 and caps[0].end <= caps[1].start
    assert all("、" not in c.text and "。" not in c.text for c in caps)


def test_lines_never_exceed_limit_and_do_not_split_words():
    ws = _words([("なってんだね", 0.0, 0.6), ("対応する", 0.6, 1.0), ("能動系が", 1.0, 1.4),
                 ("なさそうなんですよね", 1.4, 2.4)])
    caps = phrases.build_captions(ws, line_chars=9)
    lines = [ln for c in caps for ln in c.lines]
    assert all(len(ln) <= 9 for ln in lines)
    assert not any(ln.endswith("対応す") for ln in lines)
    assert "".join(lines) == "なってんだね対応する能動系がなさそうなんですよね"


def test_short_pause_starts_new_caption():
    ws = _words([("面白いね", 0.0, 0.6), ("そうなの", 0.9, 1.3)])
    caps = phrases.build_captions(ws, line_chars=9)
    assert [c.text for c in caps] == ["面白いね", "そうなの"]


def test_long_run_is_split_into_several_captions():
    ws = _words([("あいうえおかきくけこ", 0, 1), ("さしすせそたちつてと", 1, 2), ("なにぬねのはひふへほ", 2, 3)])
    caps = phrases.build_captions(ws, line_chars=9, max_lines=2)
    assert len(caps) >= 2
    assert all(len(ln) <= 9 for c in caps for ln in c.lines)


def test_subsfile_roundtrip(tmp_path: Path):
    sf = subsfile.SubsFile("pop", "center", [subsfile.SubLine(0.5, 1.75, "【福井駅駅】/です", True),
                                            subsfile.SubLine(2.0, 3.0, 'say "hi"')])
    p = tmp_path / "a.subs.yaml"
    subsfile.save(sf, p)
    back = subsfile.load(p)
    assert back == sf


def test_subsfile_reports_bad_time(tmp_path: Path):
    p = tmp_path / "bad.subs.yaml"
    p.write_text("style: pop\nposition: lower\nlines:\n- time: 1.0\n  text: x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="time"):
        subsfile.load(p)


def test_ass_color():
    assert ass.ass_color("#FF2D78") == "&H00782DFF"
    assert ass.ass_color("#000000A0") == "&H5F000000"


def test_ass_emphasis_escape_and_layers():
    st = styles.load_style("pop")
    sf = subsfile.SubsFile("pop", "center", [subsfile.SubLine(0, 1, "これは【強調】/{次}の行")])
    text = ass.build_ass(sf, st)
    body = [ln for ln in text.splitlines() if ln.startswith("Dialogue: 1")][0]
    outer = [ln for ln in text.splitlines() if ln.startswith("Dialogue: 0")][0]
    assert ass.ass_color(st.emphasis_color) in body and "強調" in body
    assert "【" not in body and "\\N" in body and "｛次｝" in body
    assert "\\pos(540,960)" in body
    assert ass.ass_color(st.emphasis_color) not in outer  # 外ふちの行は色替えしない


def test_font_size_is_corrected_for_libass():
    family, ratio = ass.font_info("MPLUS1p-Black.ttf")
    assert family == "M PLUS 1p Black"
    assert 1.3 < ratio < 1.5


def test_long_line_is_shrunk_to_fit():
    st = styles.load_style("pop")
    ln = subsfile.SubLine(0, 1, "とてもとても長い字幕の一行がここにあります")
    assert ass.fit_scale(ln, st, 1080) < 1.0
    assert ass.fit_scale(subsfile.SubLine(0, 1, "短い"), st, 1080) == 1.0
