"""无人可选被迫自杀折算（规则 §3.4）。"""

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import Base
from app.domain.settlement import _prev_day_points, _same_track_two_prev, forced_suicide_track_score
from app.models import CalendarSlot, Tournament, TournamentDay


def test_forced_suicide_uses_n_minus_2_and_n_minus_1():
    # 第 n 日无人可选：0.2×S_{n-2} + 0.8×S_{n-1}，且不超过 S_{n-1}
    # S_{n-2}=100, S_{n-1}=200 → 180 < 200
    assert forced_suicide_track_score(100, 200) == 180
    assert forced_suicide_track_score(325, 400) == 385
    assert forced_suicide_track_score(10, 30) == 26
    assert forced_suicide_track_score(50, 50) == 50
    # 非整数向下取整：0.2×1 + 0.8×10 = 8.2 → 8
    assert forced_suicide_track_score(1, 10) == 8


def test_forced_suicide_never_exceeds_previous_day():
    pairs = [(0, 10), (1, 10), (10, 30), (100, 200), (325, 400), (50, 50)]
    for early, late in pairs:
        out = forced_suicide_track_score(early, late)
        assert out <= late
        if early < late:
            assert out < late


def test_anchors_use_previous_two_days_not_current():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(CalendarSlot(id="s1", label="s"))
    db.add(
        Tournament(
            id="t1",
            slot_id="s1",
            name="T",
            tour="ATP",
            level="250",
            capacity=8,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
            days=3,
            candidate_capacity=8,
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t1",
            t=1,
            local_date=date(2026, 1, 1),
            round_label="R64",
            s_points=10,
            p_prize=0,
            note="S0=1",
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t1",
            t=2,
            local_date=date(2026, 1, 2),
            round_label="R32",
            s_points=30,
            p_prize=0,
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t1",
            t=3,
            local_date=date(2026, 1, 3),
            round_label="R16",
            s_points=50,
            p_prize=0,
        )
    )
    db.flush()
    # 第 3 日无人可选 → S1=10, S2=30，不用当日 50
    assert _same_track_two_prev(db, "t1", 3, want_qual=False) == (10.0, 30.0)
    assert forced_suicide_track_score(10, 30) == 26
    assert 26 < 30
    # 第 2 日 → S0 与 S1
    assert _same_track_two_prev(db, "t1", 2, want_qual=False) == (1.0, 10.0)
    # 第 1 日 → 两档都是 S0
    assert _same_track_two_prev(db, "t1", 1, want_qual=False) == (1.0, 1.0)


def test_prev_day_points_stay_on_qual_or_main_track():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(CalendarSlot(id="s2", label="s"))
    db.add(
        Tournament(
            id="t2",
            slot_id="s2",
            name="T2",
            tour="ATP",
            level="250",
            capacity=32,
            start_date=date(2027, 1, 4),
            end_date=date(2027, 1, 10),
            days=3,
            candidate_capacity=32,
            score_ladder_json="[0, 1, 3, 6]",
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t2",
            t=1,
            local_date=date(2027, 1, 2),
            round_label="Q1",
            s_points=1,
            p_prize=1,
            note="资格赛日 · S0=0",
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t2",
            t=2,
            local_date=date(2027, 1, 4),
            round_label="R32",
            s_points=3,
            p_prize=85,
            note="官方 R32→R16 · S0=0",
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t2",
            t=3,
            local_date=date(2027, 1, 5),
            round_label="R32",
            s_points=6,
            p_prize=92,
            note="",
        )
    )
    db.flush()
    assert _prev_day_points(db, "t2", 1) == 0.0
    assert _prev_day_points(db, "t2", 2) == 0.0
    assert _prev_day_points(db, "t2", 3) == 3.0
