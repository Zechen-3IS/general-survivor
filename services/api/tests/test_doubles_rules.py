"""双打系数、配对、组合均分。"""

from __future__ import annotations

from app.domain.doubles_rules import (
    DoublesMainPick,
    apply_day_points,
    daily_pair_coeff,
    resolve_mutual_pairs,
    team_station_points,
)


def test_coeff_diff_same_opposite():
    a = DoublesMainPick(1, "m1", "tA")
    b_diff = DoublesMainPick(2, "m2", "tB")
    b_same = DoublesMainPick(2, "m1", "tA")
    b_opp = DoublesMainPick(2, "m1", "tB")
    assert daily_pair_coeff(a, b_diff) == 1.5
    assert daily_pair_coeff(a, b_same) == 1.0
    assert daily_pair_coeff(a, b_opp) == 0.5


def test_coeff_when_partner_out():
    a = DoublesMainPick(1, "m1", "tA", alive=True)
    b = DoublesMainPick(2, "m2", "tB", alive=False)
    assert daily_pair_coeff(a, b) == 1.0


def test_apply_and_team_average():
    assert apply_day_points(100, 1.5) == 150
    assert apply_day_points(100, 0.5) == 50
    assert team_station_points(150, 50) == 100
    assert team_station_points(101, 100) == 100  # floor


def test_mutual_pairs_c_fails_alone():
    # A↔B 成功；C→B 失败
    pairs, failed = resolve_mutual_pairs([(1, 2), (2, 1), (3, 2)])
    assert pairs == [(1, 2)]
    assert failed == [3]


def test_one_way_both_fail():
    pairs, failed = resolve_mutual_pairs([(1, 2), (3, 4)])
    assert pairs == []
    assert failed == [1, 3]


def test_personal_vs_team_score_paths():
    """个人恒 ×1；组合线带系数后再平均。"""
    base = 100.0
    personal_a = apply_day_points(base, 1.0)
    personal_b = apply_day_points(base, 1.0)
    coeff = 1.5
    line_a = apply_day_points(base, coeff)
    line_b = apply_day_points(base, coeff)
    assert personal_a == 100 and personal_b == 100
    assert team_station_points(line_a, line_b) == 150
