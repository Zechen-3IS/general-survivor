"""双打按轮次切段：超过 8 场才拆，且先上半区再下半区。"""

from types import SimpleNamespace

from app.domain.doubles_segments import (
    assign_doubles_segments,
    infer_doubles_draw_size,
    segment_label_for_matches,
)


def _m(rnd, slot, *, bye=False, cid=None):
    return SimpleNamespace(
        competition_id=cid or f"x-MD-{rnd}-{slot}",
        round_abbr=rnd,
        slot=slot,
        player_a_name="轮空" if bye else f"A{slot}",
        player_b_name=f"B{slot}",
    )


def test_sixteen_draw_keeps_whole_rounds():
    rows = [_m("R16", s) for s in (0, 2, 4, 6, 8, 10, 12, 14)]
    rows += [_m("QF", s) for s in (0, 4, 8, 12)]
    out = assign_doubles_segments(rows)
    assert infer_doubles_draw_size(rows) == 16
    assert set(out[r.competition_id] for r in rows if r.round_abbr == "R16") == {1}
    assert set(out[r.competition_id] for r in rows if r.round_abbr == "QF") == {2}


def test_thirty_two_draw_splits_only_when_playable_over_eight():
    # 24 队：第一轮 8 场可打，整轮
    whole = [_m("R32", s) for s in (2, 4, 10, 12, 18, 20, 26, 28)]
    out = assign_doubles_segments(whole)
    assert set(out.values()) == {1}

    # 32 队：第一轮 16 场，拆成上下半区
    split = [_m("R32", s) for s in range(0, 32, 2)]
    out = assign_doubles_segments(split)
    upper = [m for m in split if m.slot < 16]
    lower = [m for m in split if m.slot >= 16]
    assert set(out[m.competition_id] for m in upper) == {1}
    assert set(out[m.competition_id] for m in lower) == {2}
    assert segment_label_for_matches(upper, all_matches=split).endswith("上半区")
    assert segment_label_for_matches(lower, all_matches=split).endswith("下半区")


def test_sixty_four_draw_splits_first_two_rounds():
    r1 = [_m("R64", s) for s in range(0, 64, 2)]
    r2 = [_m("R32", s) for s in range(0, 64, 4)]
    qf = [_m("QF", s) for s in (0, 8, 16, 24)]
    rows = r1 + r2 + qf
    out = assign_doubles_segments(rows)
    assert infer_doubles_draw_size(rows) == 64
    assert set(out[m.competition_id] for m in r1 if m.slot < 32) == {1}
    assert set(out[m.competition_id] for m in r1 if m.slot >= 32) == {2}
    assert set(out[m.competition_id] for m in r2 if m.slot < 32) == {3}
    assert set(out[m.competition_id] for m in r2 if m.slot >= 32) == {4}
    assert set(out[m.competition_id] for m in qf) == {5}
