"""管理员截止报名后，玩家不可再报名。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import tournament_accepts_registration
from app.models import CalendarSlot, Tournament


def test_registration_closed_blocks_players():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = Session(engine)
    today = date.today()
    slot = CalendarSlot(
        id="slot-closed-test",
        label="截止测试周",
        note="",
        register_hint="",
        registration_closed=True,
    )
    db.add(slot)
    tour = Tournament(
        id="tour-closed-test",
        slot_id=slot.id,
        name="截止测试站",
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="报名中",
        start_date=today + timedelta(days=10),
        end_date=today + timedelta(days=16),
        days=7,
        bye_n=0,
        entry_count=0,
        candidate_capacity=40,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    peer = Tournament(
        id="tour-closed-test-b",
        slot_id=slot.id,
        name="截止测试站乙",
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="报名中",
        start_date=today + timedelta(days=10),
        end_date=today + timedelta(days=16),
        days=7,
        bye_n=0,
        entry_count=0,
        candidate_capacity=40,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add_all([tour, peer])
    db.commit()
    db.refresh(tour)

    ok, reason = tournament_accepts_registration(tour, today=today, db=db)
    assert ok is False
    assert "截止" in reason

    ok2, _ = tournament_accepts_registration(
        tour, today=today, db=db, ignore_registration_closed=True
    )
    assert ok2 is True
    db.close()
