"""报名调剂算法单测。"""

from __future__ import annotations

from app.domain.registration import (
    Applicant,
    TourSpec,
    allocate_slot_entries,
    compute_candidate_capacities,
    provisional_draw_for_register,
)


def test_candidate_capacity_formula():
    tours = [
        TourSpec("a", "A", "1000", 96),
        TourSpec("b", "B", "500", 4),
    ]
    c, alpha, m = compute_candidate_capacities(tours, n=10)
    assert m == 100
    assert abs(alpha["a"] - 0.96) < 1e-9
    assert c["a"] == 9  # floor(0.96*10)=9
    assert c["b"] == 0  # floor(0.04*10)=0


def test_solo_1000_all_main():
    tours = [TourSpec("mtl", "Montreal", "1000", 96)]
    apps = [
        Applicant("e1", 1, "u1", "mtl", True, 10),
        Applicant("e2", 2, "u2", "mtl", False, 5),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    assert out.solo_auto_main
    assert all(p.draw == "main" for p in out.plans)


def test_reassign_to_higher_other_event():
    tours = [
        TourSpec("mtl", "Montreal", "1000", 2),
        TourSpec("was", "Washington", "500", 2),
    ]
    # 3 人报蒙特利尔：c_mtl = min(floor(2/4*3),2)=min(1,2)=1
    apps = [
        Applicant("e1", 1, "top", "mtl", True, 100),
        Applicant("e2", 2, "mid", "mtl", True, 50),
        Applicant("e3", 3, "low", "mtl", False, 10),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main" and by["e1"].to_tournament_id == "mtl"
    # e2 服从调剂 → 华盛顿正赛
    assert by["e2"].draw == "main" and by["e2"].to_tournament_id == "was"
    # e3 不服从 → 本站资格赛
    assert by["e3"].draw == "qual" and by["e3"].to_tournament_id == "mtl"


def test_reassign_failed_back_to_qual():
    tours = [
        TourSpec("mtl", "Montreal", "1000", 1),
        TourSpec("was", "Washington", "500", 0),  # 无正赛名额
    ]
    apps = [
        Applicant("e1", 1, "a", "mtl", True, 10),
        Applicant("e2", 2, "b", "mtl", True, 9),
    ]
    out = allocate_slot_entries(slot_id="s", tour_line="ATP", tours=tours, applicants=apps)
    by = {p.entry_id: p for p in out.plans}
    assert by["e1"].draw == "main"
    assert by["e2"].draw == "qual"
    assert by["e2"].reason == "reassign_failed_no_seat"


def test_provisional_over_capacity():
    tours = [
        TourSpec("mtl", "Montreal", "1000", 2),
        TourSpec("was", "Washington", "500", 2),
    ]
    draw, reason = provisional_draw_for_register(
        tours_same_line=tours,
        target=tours[0],
        line_alive_count_after=4,
        target_alive_before=2,
    )
    # c_mtl = min(floor(0.5*4),2)=2；已有 2 人，本笔超员
    assert draw == "qual"
    assert "over_capacity" in reason
