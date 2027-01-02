"""单打按轮次切段：正赛自适应，资格赛每轮一段。"""

from datetime import date
from types import SimpleNamespace

from app.domain.singles_segments import (
    assign_singles_segments,
    planned_days_for_round,
    segment_count_for_round,
)


def _m(rnd, slot, *, day=None, bye=False, qual=False, cid=None):
    return SimpleNamespace(
        id=cid or f"x-{'QS' if qual else 'MS'}-{rnd}-{slot}",
        competition_id=cid or f"x-{'QS' if qual else 'MS'}-{rnd}-{slot}",
        round_abbr=rnd,
        start_hint=rnd,
        slot=slot,
        match_date=day,
        is_qualifying=qual,
        player_a_name="轮空" if bye else f"A{slot}",
        player_b_name=f"B{slot}",
        start_at_ms=0,
        tournament_id="t",
    )


def test_opening_two_matches_still_count_as_planned_day():
    rows = [_m("R32", 0, day=date(2026, 9, 23)), _m("R32", 2, day=date(2026, 9, 23))]
    rows += [_m("R32", s, day=date(2026, 9, 24)) for s in range(4, 24, 2)]
    assert planned_days_for_round(rows) == 2


def test_trailing_leftover_does_not_add_planned_day():
    r1 = [_m("R32", s, day=date(2026, 3, 30)) for s in range(0, 10, 2)]
    r1 += [_m("R32", s, day=date(2026, 3, 31)) for s in range(10, 22, 2)]
    r1 += [_m("R32", 22, day=date(2026, 4, 1))]
    r2 = [_m("R16", 0, day=date(2026, 4, 1))]
    assert planned_days_for_round(r1, next_round_matches=r2) == 2


def test_qualifying_is_one_segment_per_round():
    rows = [_m("Q1", s, day=date(2026, 6, 13), qual=True) for s in range(0, 8, 2)]
    rows += [_m("Q1", s, day=date(2026, 6, 14), qual=True) for s in range(8, 16, 2)]
    rows += [_m("Q2", s, day=date(2026, 6, 15), qual=True) for s in range(0, 8, 2)]
    out = assign_singles_segments(rows, level="250")
    assert set(out[m.id] for m in rows if m.round_abbr == "Q1") == {1}
    assert set(out[m.id] for m in rows if m.round_abbr == "Q2") == {2}


def test_gs_and_1000_skip_qualifying_segments():
    rows = [_m("Q1", 0, qual=True), _m("R128", 0), _m("R128", 2)]
    out = assign_singles_segments(rows, level="GS")
    assert rows[0].id not in out
    assert set(out.values()) == {1, 2}
    dated = [
        _m("Q1", 0, day=date(2026, 1, 11), qual=True),
        _m("R128", 0, day=date(2026, 1, 12)),
        _m("R128", 2, day=date(2026, 1, 12)),
    ]
    dated_out = assign_singles_segments(dated, level="GS")
    assert dated[0].id not in dated_out
    assert set(dated_out.values()) == {1}


def test_chengdu_like_first_two_rounds_split_in_two():
    r1 = [_m("R32", s, day=date(2026, 9, 23) if s < 4 else date(2026, 9, 24)) for s in range(0, 24, 2)]
    r2 = [_m("R16", s, day=date(2026, 9, 25) if s < 8 else date(2026, 9, 26)) for s in range(0, 16, 2)]
    qf = [_m("QF", s, day=date(2026, 9, 27)) for s in range(0, 8, 2)]
    rows = r1 + r2 + qf
    out = assign_singles_segments(rows, level="250")
    assert set(out[m.id] for m in r1) == {1, 2}
    assert set(out[m.id] for m in r2) == {3, 4}
    assert set(out[m.id] for m in qf) == {5}


def test_gs_first_round_can_split_into_three():
    assert (
        segment_count_for_round(
            level="GS", round_label="R128", planned_days=3, draw_size=128, qualifying=False
        )
        == 3
    )
    rows = [_m("R128", s, day=date(2026, 1, 12 + (s // 22))) for s in range(0, 128, 2)]
    out = assign_singles_segments(rows, level="GS")
    assert set(out.values()) == {1, 2, 3}


def test_chinese_round_hints_map_to_qual_and_main():
    from app.domain.singles_segments import match_round_label

    q = _m("资格赛第一轮", 0, qual=True)
    q.start_hint = "资格赛第一轮"
    q.round_abbr = ""
    main = _m("第一轮", 0)
    main.start_hint = "第一轮"
    main.round_abbr = ""
    assert match_round_label(q) == "Q1"
    assert match_round_label(main, draw_size=32) == "R32"
    assert match_round_label(main, draw_size=64) == "R64"


def test_semifinal_and_final_stay_one_segment():
    rows = [
        _m("SF", 0, day=date(2026, 5, 15)),
        _m("SF", 2, day=date(2026, 5, 16)),
        _m("F", 0, day=date(2026, 5, 17)),
    ]
    out = assign_singles_segments(rows, level="1000")
    assert set(out[m.id] for m in rows if m.round_abbr == "SF") == {1}
    assert out[rows[-1].id] == 2
