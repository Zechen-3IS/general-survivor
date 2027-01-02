"""资格赛与正赛日序：正赛第一天应展示 D1 而非 D3。"""

from __future__ import annotations

from datetime import date

from app.domain.day_labels import build_day_label_map, day_label_for
from app.domain.match_schedule import (
    first_day_index_for_draw,
    is_qual_match_row,
    schedule_needs_qual_realign,
)
from app.domain.official_ladder import is_qual_round_label
from app.models import TournamentDay


class _Day:
    def __init__(self, t: int, round_label: str):
        self.t = t
        self.round_label = round_label


def test_main_first_day_label_skips_qual_days():
    days = [_Day(1, "Q1"), _Day(2, "Q2"), _Day(3, "R128"), _Day(4, "R64")]
    assert day_label_for(days, 3) == "D1"
    assert day_label_for(days, 4) == "D2"
    assert build_day_label_map(days)[3] == "D1"


def test_schedule_needs_realign_when_qual_matches_without_qual_days():
    days = [_Day(1, "R128"), _Day(2, "R64")]
    qm = type("Q", (), {"is_qualifying": True})()
    main = type("M", (), {"is_qualifying": False})()
    assert schedule_needs_qual_realign(days, [qm, main]) is True
    assert schedule_needs_qual_realign([_Day(1, "Q1"), _Day(2, "R128")], [qm]) is False


def test_is_qual_match_row_detects_qs_draw():
    m = type(
        "M",
        (),
        {"start_hint": "Q1", "id": "t-qiu-20422-QS-Q1-0"},
    )()
    assert is_qual_match_row(m) is True
    m2 = type("M", (), {"start_hint": "R128", "id": "t-qiu-20422-MS-R128-0"})()
    assert is_qual_match_row(m2) is False


def test_first_main_day_index_from_tournament_days():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.core.db import Base
    from app.models import Match, Tournament, TournamentDay

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = Tournament(
            id="t-test",
            name="Test",
            tour="ATP",
            level="1000",
            city="",
            surface="Hard",
            capacity=128,
            status="open",
            status_label="",
            start_date=date(2026, 8, 13),
            end_date=date(2026, 8, 20),
            days=4,
            slot_id="s1",
            candidate_capacity=0,
            blurb="",
        )
        db.add(t)
        for i, lab in enumerate(["Q1", "Q2", "R128", "R64"], start=1):
            db.add(
                TournamentDay(
                    tournament_id=t.id,
                    t=i,
                    local_date=date(2026, 8, 12 + i),
                    round_label=lab,
                    s_points=10.0,
                    p_prize=100.0,
                    note="",
                )
            )
        db.add(
            Match(
                id="m-q",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="finished",
                start_hint="Q1",
                player_a_id="a",
                player_a_name="A",
                player_b_id="b",
                player_b_name="B",
                source="live_tennis",
            )
        )
        db.add(
            Match(
                id="m-main",
                tournament_id=t.id,
                day_index=3,
                court="",
                status="scheduled",
                start_hint="R128",
                player_a_id="c",
                player_a_name="C",
                player_b_id="d",
                player_b_name="D",
                source="live_tennis",
            )
        )
        db.commit()
        assert first_day_index_for_draw(db, t.id, draw="main") == 3
        assert first_day_index_for_draw(db, t.id, draw="qual") == 1
        assert day_label_for(
            db.scalars(
                __import__("sqlalchemy").select(TournamentDay).where(
                    TournamentDay.tournament_id == t.id
                )
            ).all(),
            3,
        ) == "D1"


def test_main_draw_does_not_start_on_qual_only_schedule():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.core.db import Base
    from app.models import Match, Tournament, TournamentDay

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = Tournament(
            id="t-qual-only",
            name="QualOnly",
            tour="WTA",
            level="500",
            city="",
            surface="Hard",
            capacity=32,
            status="upcoming",
            status_label="",
            start_date=date(2027, 1, 4),
            end_date=date(2027, 1, 10),
            days=1,
            slot_id="s1",
            candidate_capacity=0,
            blurb="",
        )
        db.add(t)
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=date(2027, 1, 1),
                round_label="Q1",
                s_points=10.0,
                p_prize=100.0,
                note="",
            )
        )
        db.add(
            Match(
                id="m-q1",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="scheduled",
                start_hint="资格赛第一轮",
                player_a_id="a",
                player_a_name="A",
                player_b_id="b",
                player_b_name="B",
                source="live_tennis",
            )
        )
        db.commit()
        assert first_day_index_for_draw(db, t.id, draw="qual") == 1
        assert first_day_index_for_draw(db, t.id, draw="main") == 2
