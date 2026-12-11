from pipeline.highlight import (check_candidate, format_lines, make_chunks, merge, per_chunk_count,
                                render_prompt, same_topic)
from pipeline.schemas import HighlightCandidate, HighlightResponse, Segment


def seg(i, s, e, text="あ"):
    return Segment(id=i, start=s, end=e, text=text)


def cand(s, e, score=50):
    return HighlightCandidate(start=s, end=e, score=score, topic="話題", hook="h", payoff="p", reason="r",
                              title="t", hashtags=["#a"])


def test_short_video_is_one_chunk():
    segs = [seg(i, i * 10, i * 10 + 9) for i in range(60)]
    chunks = make_chunks(segs, 600, 600, 60)
    assert len(chunks) == 1 and len(chunks[0][2]) == 60


def test_long_video_chunks_overlap_and_cover_everything():
    segs = [seg(i, i * 10, i * 10 + 9) for i in range(180)]  # 30 分
    chunks = make_chunks(segs, 1800, 600, 60)
    assert chunks[0][0] == 0 and chunks[-1][1] == 1800
    for (s1, e1, _), (s2, _, _) in zip(chunks, chunks[1:]):
        assert s2 < e1  # 重なりがある
    covered = {s.id for _, _, ss in chunks for s in ss}
    assert covered == set(range(180))


def test_last_short_tail_is_merged():
    segs = [seg(i, i * 10, i * 10 + 9) for i in range(96)]  # 16 分
    chunks = make_chunks(segs, 960, 600, 60)
    assert len(chunks) == 2 and chunks[-1][1] == 960


def test_merge_removes_overlaps_and_keeps_best():
    cands = [
        {"start": 0, "end": 30, "score": 60},
        {"start": 5, "end": 35, "score": 90},   # 上と大きく重なる → 点数の高いこちらが残る
        {"start": 100, "end": 130, "score": 70},
        {"start": 200, "end": 230, "score": 40},
    ]
    picked = merge(cands, 2)
    assert [p["score"] for p in picked] == [90, 70]


def test_check_candidate():
    assert check_candidate(cand(10, 40), 0, 600, 20, 60, 3) == []
    assert check_candidate(cand(10, 15), 0, 600, 20, 60, 3)        # 短すぎ
    assert check_candidate(cand(10, 100), 0, 600, 20, 60, 3)       # 長すぎ
    assert check_candidate(cand(700, 730), 0, 600, 20, 60, 3)      # 範囲外
    assert check_candidate(cand(40, 10), 0, 600, 20, 60, 3)        # 逆転


def test_schema_forbids_extra_fields():
    schema = HighlightResponse.model_json_schema()
    assert schema["additionalProperties"] is False


def test_prompt_rendering():
    text = render_prompt("{{n}} 本、{{transcript}}", n=3, transcript=format_lines([seg(0, 1.0, 2.5, "こんにちは")]))
    assert text == "3 本、[1.0-2.5] こんにちは"


def test_per_chunk_count():
    assert per_chunk_count(5, 1) == 7
    assert 3 <= per_chunk_count(5, 4) <= 7


def test_same_topic_detects_rephrased_topic():
    assert same_topic("ポケカ5万6千円の支払い", "ポケカ5万6千円を誰が払うか")
    assert same_topic("ポケカ5万6千円", "ポケカ5万6千円の支払い")
    assert not same_topic("ポケカ5万6千円の支払い", "Gショックでタイトル詐欺")
    assert not same_topic("", "何か")


def test_merge_skips_same_topic_even_if_times_differ():
    cands = [
        {"start": 300, "end": 340, "score": 80, "topic": "ポケカ5万6千円の支払い"},
        {"start": 450, "end": 480, "score": 73, "topic": "ポケカ5万6千円の値段"},
        {"start": 800, "end": 850, "score": 70, "topic": "Gショックの話"},
    ]
    picked = merge(cands, 3)
    assert [c["start"] for c in picked] == [300, 800]


def test_merge_uses_claude_groups_when_present():
    cands = [
        {"start": 300, "end": 340, "score": 85, "topic": "ポケカボックス5万6千円の男気じゃんけん", "group": 0},
        {"start": 450, "end": 480, "score": 80, "topic": "ポケカ5万6千円をイカれた世界と一蹴", "group": 0},
        {"start": 20, "end": 60, "score": 78, "topic": "酔って後輩におごる告白", "group": 1},
    ]
    assert [c["start"] for c in merge(cands, 3)] == [300, 20]


def test_group_topics_assigns_groups(monkeypatch):
    from pipeline import highlight
    cands = [{"start": 0, "end": 30, "topic": "a"}, {"start": 40, "end": 70, "topic": "b"},
             {"start": 80, "end": 110, "topic": "c"}]
    monkeypatch.setattr(highlight, "_call_claude_code", lambda ctx, p, s: ({"groups": [[0, 2], [1]]}, {}))
    out = highlight.group_topics(None, cands)
    assert out[0]["group"] == out[2]["group"] != out[1]["group"]
    assert "group" not in cands[0]  # 元の候補は書き換えない
