"""消耗池按比赛日顺序展示。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import Base
from app.domain.consumed import consumed_players_ordered
from app.models import CalendarSlot, ConsumedPlayer, DayResult, Entry, Tournament, User


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_consumed_ordered_by_day_result_not_insert_id():
    db = _session()
    db.add(CalendarSlot(id="slot-test", label="test"))
    user = User(openid="test-consumed-order", nickname="排序测")
    db.add(user)
    db.flush()
    t = Tournament(
        id="t-consumed-order",
        slot_id="slot-test",
        name="测",
        tour="ATP",
        level="500",
        capacity=10,
        candidate_capacity=10,
        start_date=date(2026, 8, 10),
        end_date=date(2026, 8, 16),
        days=6,
    )
    db.add(t)
    e = Entry(
        id="e-consumed-order",
        user_id=user.id,
        tournament_id=t.id,
        draw="main",
        status="alive",
        day_index=7,
    )
    db.add(e)
    db.flush()
    specs = [
        ("p1", "球员1", "D1", 3),
        ("p2", "球员2", "D2", 4),
        ("p4", "球员4", "D4", 6),
        ("p5", "球员5", "D5", 7),
        ("p6", "球员6", "D6", 8),
        ("p3", "球员3", "D3", 5),
    ]
    for pid, name, note, day_i in specs:
        db.add(
            ConsumedPlayer(entry_id=e.id, player_id=pid, player_name=name, note=note)
        )
        db.add(
            DayResult(
                entry_id=e.id,
                day_index=day_i,
                outcome="survived",
                effective_player_id=pid,
                effective_player_name=name,
                points=10.0,
                message=f"{note} ok",
                settled_at_ms=1,
                source="test",
            )
        )
    db.commit()

    ordered = consumed_players_ordered(db, e.id)
    assert [c.player_name for c in ordered] == [
        "球员1",
        "球员2",
        "球员3",
        "球员4",
        "球员5",
        "球员6",
    ]
    assert [c.note for c in ordered] == ["D1", "D2", "D3", "D4", "D5", "D6"]
