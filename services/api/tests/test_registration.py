"""报名调剂算法单测。"""

from __future__ import annotations

from app.domain.registration import (
    Applicant,
    TourSpec,
    allocate_slot_entries,
    compute_candidate_capacities,
    compute_qual_candidate_capacities,
    compute_slot_capacities,
    provisional_draw_for_register,
)


def test_low_n_uses_full_draw_capacity():
    """人少：t_i=M_i，故 c_i=m_i、d_i=q_i，不收缩。"""
    tours = [
        TourSpec("a", "A", "250", 32, qual_capacity=16),
        TourSpec("b", "B", "250", 32, qual_capacity=16),
    ]
    c, alpha, m = compute_candidate_capacities(tours, n=20)
    assert m == 64
    assert abs(alpha["a"] - 0.5) < 1e-9
    assert c["a"] == 32
    assert c["b"] == 32
    d = compute_qual_candidate_capacities(tours, 20)
    assert d["a"] == 16 and d["b"] == 16


def test_high_n_grows_beyond_draw():
    """人多：t_i=⌊α n⌋ > M_i，c/d 按比例放大，不 min 回签表。"""
    tours = [
        TourSpec("a", "A", "250", 32, qual_capacity=16),
        TourSpec("b", "B", "250", 32, qual_capacity=16),
    ]
    c, d, alpha, m, totals = compute_slot_capacities(tours, n=200)
    assert m == 64
    assert totals["a"] == 100  # max(⌊0.5*200⌋, 48) = 100
    assert c["a"] == 66  # ⌊100*32/48⌋
    assert d["a"] == 34
    assert c["a"] + d["a"] == totals["a"]
    assert abs(alpha["a"] - 0.5) < 1e-9


def test_solo_1000_all_main():
    tours = [TourSpec("mtl", "Montreal", "1000", 96)]
    apps = [
        Applicant("e1", 1, "u1", "mtl", True, 10),
        Applicant("e2", 2, "u2", "mtl", False, 5),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    assert out.solo_auto_main
    assert all(p.draw == "main" for p in out.plans)


def test_undersubscribed_keeps_home_main():
    """人少时本站签表未满：前 c_i 名本站正赛；不服从者进本站资格赛。"""
    tours = [
        TourSpec("mtl", "Montreal", "1000", 2, qual_capacity=0),
        TourSpec("was", "Washington", "500", 2, qual_capacity=0),
    ]
    apps = [
        Applicant("e1", 1, "top", "mtl", True, 100),
        Applicant("e2", 2, "mid", "mtl", True, 50),
        Applicant("e3", 3, "low", "mtl", False, 10),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main" and by["e1"].to_tournament_id == "mtl"
    assert by["e2"].draw == "main" and by["e2"].to_tournament_id == "mtl"
    assert by["e3"].draw == "qual" and by["e3"].to_tournament_id == "mtl"


def test_reassign_to_higher_other_event_when_home_full():
    tours = [
        TourSpec("mtl", "Montreal", "1000", 1, qual_capacity=0),
        TourSpec("was", "Washington", "500", 2, qual_capacity=0),
    ]
    apps = [
        Applicant("e1", 1, "top", "mtl", True, 100),
        Applicant("e2", 2, "mid", "mtl", True, 50),
        Applicant("e3", 3, "low", "mtl", False, 10),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main" and by["e1"].to_tournament_id == "mtl"
    assert by["e2"].draw == "main" and by["e2"].to_tournament_id == "was"
    assert by["e3"].draw == "qual" and by["e3"].to_tournament_id == "mtl"


def test_reassign_home_qual_before_other_qual():
    """正赛满后：服从调剂优先进本站资，本站资满再调他站资。"""
    tours = [
        TourSpec("a", "A", "250", 1, qual_capacity=1),
        TourSpec("b", "B", "250", 1, qual_capacity=2),
    ]
    # n=5；M=2+3=5，α_a=2/5，t_a=max(⌊2⌋,2)=2 → c=1,d=1
    # α_b=3/5，t_b=max(⌊3⌋,3)=3 → c=1,d=2
    apps = [
        Applicant("e1", 1, "a1", "a", True, 100),
        Applicant("e2", 2, "a2", "a", True, 90),
        Applicant("e3", 3, "a3", "a", True, 80),
        Applicant("e4", 4, "b1", "b", True, 70),
        Applicant("e5", 5, "b2", "b", True, 60),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main" and by["e1"].to_tournament_id == "a"
    assert by["e4"].draw == "main" and by["e4"].to_tournament_id == "b"
    # e2 调剂：他站正赛已满（b 的 c 已被 e4/e5 中一人占用）— e5 可能进 b 正赛或资
    # e2 应先试他站正赛；若 b 正赛还有空则进 b 正赛，否则本站资
    assert by["e2"].to_tournament_id in ("a", "b")
    # 本站资优先：e2/e3 中至少有一人留 a 资（若未调到 b 正赛）
    a_qual = [
        p
        for p in out.plans
        if p.to_tournament_id == "a" and p.draw == "qual" and p.reason != "voluntary_start_from_qual"
    ]
    assert any(p.reason == "reassigned_home_qual" for p in a_qual) or any(
        p.reason.startswith("reassigned_to_") for p in out.plans if p.entry_id in ("e2", "e3")
    )


def test_home_qual_full_then_other_qual():
    tours = [
        TourSpec("a", "A", "250", 1, qual_capacity=1),
        TourSpec("b", "B", "250", 1, qual_capacity=2),
    ]
    # a: c=1 d=1；三人报 a 且全部服从 → 1 正赛、1 本站资、1 调 b 资或 b 正赛
    apps = [
        Applicant("e1", 1, "a1", "a", True, 100),
        Applicant("e2", 2, "a2", "a", True, 90),
        Applicant("e3", 3, "a3", "a", True, 80),
        Applicant("e4", 4, "b1", "b", True, 70),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main" and by["e1"].to_tournament_id == "a"
    assert by["e4"].draw == "main" and by["e4"].to_tournament_id == "b"
    # e2 先试 b 正赛（已满）→ 本站资
    assert by["e2"].draw == "qual" and by["e2"].to_tournament_id == "a"
    assert by["e2"].reason == "reassigned_home_qual"
    # e3 本站资满 → 调 b 资
    assert by["e3"].draw == "qual" and by["e3"].to_tournament_id == "b"
    assert by["e3"].reason == "reassigned_qual_to_b"


def test_voluntary_start_from_qual_skips_rank_and_capacity():
    tours = [
        TourSpec("a", "A", "250", 1, qual_capacity=1),
        TourSpec("b", "B", "250", 1, qual_capacity=1),
    ]
    apps = [
        Applicant("e1", 1, "top", "a", True, 100, start_from_qual=True),
        Applicant("e2", 2, "mid", "a", True, 50),
        Applicant("e3", 3, "low", "a", True, 10),
        Applicant("e4", 4, "b1", "b", True, 5),  # 占满 b 正赛，逼 e3 回本站资
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "qual" and by["e1"].reason == "voluntary_start_from_qual"
    # 自愿资不占 d_i：e2 仍可进正赛，e3 仍可进本站资
    assert by["e2"].draw == "main" and by["e2"].to_tournament_id == "a"
    assert by["e3"].draw == "qual" and by["e3"].to_tournament_id == "a"
    assert by["e3"].reason == "reassigned_home_qual"


def test_reassign_failed_back_to_qual():
    tours = [
        TourSpec("mtl", "Montreal", "1000", 1, qual_capacity=0),
        TourSpec("was", "Washington", "500", 1, qual_capacity=0),
    ]
    apps = [
        Applicant("e1", 1, "a", "mtl", True, 10),
        Applicant("e2", 2, "b", "mtl", True, 9),
        Applicant("e3", 3, "c", "was", True, 8),  # 占满 was 正赛
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main"
    assert by["e3"].draw == "main" and by["e3"].to_tournament_id == "was"
    assert by["e2"].draw == "qual"
    assert by["e2"].reason == "reassign_failed_no_seat"


def test_provisional_over_home_main():
    tours = [
        TourSpec("mtl", "Montreal", "1000", 2, qual_capacity=0),
        TourSpec("was", "Washington", "500", 2, qual_capacity=0),
    ]
    draw, reason = provisional_draw_for_register(
        tours_same_line=tours,
        target=tours[0],
        line_alive_count_after=4,
        target_alive_before=2,
    )
    assert draw == "qual"
    assert "over" in reason


def test_provisional_voluntary_qual():
    tours = [
        TourSpec("a", "A", "250", 32),
        TourSpec("b", "B", "250", 32),
    ]
    draw, reason = provisional_draw_for_register(
        tours_same_line=tours,
        target=tours[0],
        line_alive_count_after=1,
        target_alive_before=0,
        start_from_qual=True,
    )
    assert draw == "qual"
    assert reason == "voluntary_start_from_qual"
