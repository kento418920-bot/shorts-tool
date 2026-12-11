import pytest

from captions import ass, styles, subsfile
from layout import classify, render
from layout.detect import Analysis, Face, Sample


def face(cx, w=0.08, cy=0.35):
    return Face(cx, cy, w, w * 1.3, 0.9)


def analysis(per_sample, duration=10.0, cuts=None):
    samples = [Sample(i * 0.5, list(fs)) for i, fs in enumerate(per_sample)]
    return Analysis(1920, 1080, duration, 30.0, cuts or [], samples)


def test_one_person_is_single():
    an = analysis([[face(0.45)]] * 20)
    d = classify.classify(an)
    assert d.layout == "single" and len(d.parts) == 1
    assert len(d.parts[0].track) == 1 and d.parts[0].track[0].cx == pytest.approx(0.45)


def test_two_people_side_by_side_is_split_even_if_one_face_is_sometimes_missed():
    # 横を向いた人は検出されにくいので、2 人並びは半分以下でも split にする
    an = analysis([[face(0.25), face(0.72)]] * 8 + [[face(0.25)]] * 12)
    d = classify.classify(an)
    assert d.layout == "split"
    left, right = d.parts[0].pair
    assert left.cx == pytest.approx(0.25) and right.cx == pytest.approx(0.72)


def test_group_is_blur():
    an = analysis([[face(0.1), face(0.3), face(0.5), face(0.7), face(0.9)]] * 20)
    assert classify.classify(an).layout == "blur"


def test_no_faces_is_blur_and_tiny_faces_are_ignored():
    assert classify.classify(analysis([[]] * 20)).layout == "blur"
    assert classify.classify(analysis([[face(0.5, w=0.01)]] * 20)).layout == "blur"


def test_close_faces_are_not_a_pair():
    an = analysis([[face(0.45), face(0.55)]] * 20)  # 肩を並べた 2 人は 1 枚の切り取りで足りる
    assert classify.classify(an).layout == "single"


def test_single_track_follows_cuts_and_ignores_small_jitter():
    per = [[face(0.30 + (0.02 if i % 2 else 0))] for i in range(10)] + [[face(0.75)] for _ in range(10)]
    d = classify.classify(analysis(per, cuts=[5.0]))
    assert d.layout == "single" and len(d.parts) == 1  # どちらのカットも 1 人なので 1 区間にまとまる
    track = d.parts[0].track
    assert [round(s.cx, 2) for s in track] == [0.30, 0.75]  # 0.02 の揺れでは動かない
    assert track[0].end == pytest.approx(5.0)


def test_forced_layout_and_bad_name():
    an = analysis([[face(0.45)]] * 20)
    assert classify.classify(an, "blur").layout == "blur"
    with pytest.raises(ValueError):
        classify.classify(an, "zoom")


def test_single_filter_switches_crop_at_segment_end():
    f = render.single_filter([classify.Segment(0, 5, 0.3), classify.Segment(5, 10, 0.75)], 1920, 1080)
    assert "crop=w=608:h=1080" in f and "if(lt(t,5.000),272,1136)" in f


def test_split_filter_keeps_crops_inside_frame():
    f = render.split_filter((classify.Person(0.02, 0.3, 0.08), classify.Person(0.98, 0.3, 0.08)), 1920, 1080)
    assert "crop=972:864:0:" in f and "crop=972:864:948:" in f and "vstack" in f


def test_placements_put_subtitles_below_video_for_blur():
    pl = render.placements("blur", 1920, 1080)
    assert pl["subtitle_y"] > (1920 + 608) // 2 and pl["title_y"] < (1920 - 608) // 2
    assert render.placements("split", 1920, 1080)["subtitle_y"] == 960


def test_title_is_drawn_for_whole_video_at_layout_position():
    st = styles.load_style("pop")
    sf = subsfile.SubsFile("pop", "auto", [subsfile.SubLine(0, 1, "字幕")], title="【福井駅駅】/って何!?")
    text = ass.build_ass(sf, st, duration=54.2, placement={"subtitle_y": 1500, "title_y": 300})
    title = [ln for ln in text.splitlines() if ln.startswith("Dialogue: 2")][0]
    assert "0:00:54.20" in title and "\\pos(540,300)" in title and "\\N" in title
    assert ass.ass_color(st.title_emphasis_color) in title
    assert any(ln.startswith("Style: Title") and ",3," in ln for ln in text.splitlines())  # 帯
    body = [ln for ln in text.splitlines() if ln.startswith("Dialogue: 1")][0]
    assert "\\pos(540,1500)" in body


def test_no_title_no_title_event_and_auto_falls_back_without_layout():
    st = styles.load_style("pop")
    sf = subsfile.SubsFile("pop", "auto", [subsfile.SubLine(0, 1, "字幕")])
    text = ass.build_ass(sf, st)
    assert "Dialogue: 2" not in text
    assert f"\\pos(540,{int(1920 * 0.74)})" in text  # 判定結果がなければ下寄り


def test_layout_switches_per_shot():
    # 0〜5 秒: 会場の引き（顔が小さく数えない）/ 5〜10 秒: 登壇者のアップ
    per = [[face(0.5, w=0.01)] for _ in range(10)] + [[face(0.6, w=0.2)] for _ in range(10)]
    d = classify.classify(analysis(per, cuts=[5.0]))
    assert d.layout == "mixed"
    assert [(p.start, p.end, p.layout) for p in d.parts] == [(0.0, 5.0, "blur"), (5.0, 10.0, "single")]
    assert d.parts[1].track[0].start == 0.0  # 区間の頭を 0 秒とした時刻


def test_short_shot_follows_previous_layout():
    # 0〜5 秒 アップ / 5〜5.5 秒（0.5 秒）だけ引き / 5.5〜10 秒 アップ → 切り替えずに 1 区間
    per = [[face(0.6, w=0.2)] for _ in range(10)] + [[face(0.5, w=0.01)]] + [[face(0.6, w=0.2)] for _ in range(9)]
    d = classify.classify(analysis(per, cuts=[5.0, 5.5]))
    assert d.layout == "single" and len(d.parts) == 1


def test_forced_layout_ignores_shots():
    per = [[face(0.5, w=0.01)] for _ in range(10)] + [[face(0.6, w=0.2)] for _ in range(10)]
    d = classify.classify(analysis(per, cuts=[5.0]), "blur")
    assert d.layout == "blur" and len(d.parts) == 1


def test_mixed_filter_trims_parts_and_concats():
    per = [[face(0.5, w=0.01)] for _ in range(10)] + [[face(0.6, w=0.2)] for _ in range(10)]
    d = classify.classify(analysis(per, cuts=[5.0]))
    f = render.build_filter(d, 1920, 1080)
    assert "trim=start=0.000:end=5.000" in f and "trim=start=5.000,setpts" in f
    assert "[p0][p1]concat=n=2:v=1:a=0[v]" in f
    assert "[bg0]" in f and "crop=w=608" in f


def test_mixed_placements_avoid_covering_people():
    per = [[face(0.5, w=0.01)] for _ in range(10)] + [[face(0.6, w=0.2)] for _ in range(10)]
    d = classify.classify(analysis(per, cuts=[5.0]))
    assert render.placements_for(d, 1920, 1080) == render.placements("single", 1920, 1080)


def test_emphasis_across_line_break_is_closed_per_line():
    st = styles.load_style("pop")
    assert ass.plain_lines("これ【データと/全く関係】ありません") == ["これデータと", "全く関係ありません"]
    body = ass.body_text("これ【データと/全く関係】ありません", st, True)
    assert "【" not in body and "】" not in body and body.count(ass.ass_color(st.emphasis_color)) == 2
