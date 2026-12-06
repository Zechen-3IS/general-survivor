"""本站奖金：均分下取整、复活后不再分、重算幂等。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import Base
from app.domain.settlement import (
    day_survived_gets_prize,
    prize_share_floor,
    recompute_tournament_prizes,
)
from app.models import CalendarSlot, DayResult, Entry, Tournament, TournamentDay, User


def test_prize_share_floors():
    assert prize_share_floor(100, 3) == 33
    assert prize_share_floor(100, 2) == 50
    assert prize_share_floor(0, 2) == 0
    assert prize_share_floor(50, 0) == 0


def test_revive_day_and_after_get_no_prize():
    assert day_survived_gets_prize(
        outcome="survived", revive_used=False, revive_out_day=None, day_index=1
    )
    assert not day_survived_gets_prize(
        outcome="eliminated", revive_used=False, revive_out_day=None, day_index=1
    )
    assert not day_survived_gets_prize(
        outcome="revived", revive_used=True, revive_out_day=2, day_index=2
    )
    assert day_survived_gets_prize(
        outcome="survived", revive_used=True, revive_out_day=3, day_index=2
    )
    assert not day_survived_gets_prize(
        outcome="survived", revive_used=True, revive_out_day=2, day_index=2
    )
    assert not day_survived_gets_prize(
        outcome="survived", revive_used=True, revive_out_day=2, day_index=3
    )


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_tour(db: Session, pots: list[int]) -> Tournament:
    db.add(CalendarSlot(id="s1", label="slot"))
    t = Tournament(
        id="t1",
        slot_id="s1",
        name="Test",
        tour="ATP",
        level="250",
        capacity=8,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
        days=len(pots),
        candidate_capacity=8,
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    for i, pot in enumerate(pots, start=1):
        db.add(
            TournamentDay(
                tournament_id="t1",
                t=i,
                local_date=date(2026, 1, i),
                round_label="R32",
                s_points=float(i * 10),
                p_prize=float(pot),
            )
        )
    db.flush()
    return t


def _user(db: Session, i: int, wallet: float = 0) -> User:
    u = User(openid=f"u{i}", nickname=f"p{i}", wallet=wallet)
    db.add(u)
    db.flush()
    return u


def _entry(db: Session, user: User, eid: str) -> Entry:
    e = Entry(
        id=eid,
        user_id=user.id,
        tournament_id="t1",
        draw="main",
        status="alive",
        day_index=1,
        tournament_points=0,
        tournament_prize=0,
        prize_eligible=True,
    )
    db.add(e)
    db.flush()
    return e


def _result(db: Session, entry_id: str, day: int, outcome: str) -> None:
    db.add(
        DayResult(
            entry_id=entry_id,
            day_index=day,
            outcome=outcome,
            points=10,
            message="",
        )
    )


def test_recompute_splits_floor_and_skips_eliminated():
    db = _session()
    _seed_tour(db, pots=[100, 200])
    a, b, c = _user(db, 1), _user(db, 2), _user(db, 3)
    ea, eb, ec = _entry(db, a, "ea"), _entry(db, b, "eb"), _entry(db, c, "ec")
    _result(db, ea.id, 1, "survived")
    _result(db, eb.id, 1, "survived")
    _result(db, ec.id, 1, "eliminated")
    _result(db, ea.id, 2, "survived")
    _result(db, eb.id, 2, "eliminated")
    db.flush()

    recompute_tournament_prizes(db, "t1")
    db.refresh(ea)
    db.refresh(eb)
    db.refresh(ec)
    db.refresh(a)
    db.refresh(b)
    db.refresh(c)
    # D1 pot 100 / 2 = 50；D2 pot 200 / 1 = 200
    assert int(ea.tournament_prize) == 250
    assert int(eb.tournament_prize) == 50
    assert int(ec.tournament_prize) == 0
    assert int(a.wallet) == 250
    assert int(b.wallet) == 50
    assert int(c.wallet) == 0

    # 幂等：再算一遍钱包与本站奖金不变
    recompute_tournament_prizes(db, "t1")
    db.refresh(ea)
    db.refresh(a)
    assert int(ea.tournament_prize) == 250
    assert int(a.wallet) == 250

    # 花掉一部分虚拟币后再算，余额不被冲掉
    a.wallet = 20
    db.flush()
    recompute_tournament_prizes(db, "t1")
    db.refresh(a)
    assert int(a.wallet) == 20


def test_recompute_excludes_revive_day():
    db = _session()
    _seed_tour(db, pots=[90, 90])
    u = _user(db, 1)
    e = _entry(db, u, "er")
    e.revive_used = True
    e.revive_out_day = 2
    e.prize_eligible = False
    _result(db, e.id, 1, "survived")
    _result(db, e.id, 2, "revived")
    db.flush()
    recompute_tournament_prizes(db, "t1")
    db.refresh(e)
    assert int(e.tournament_prize) == 90
