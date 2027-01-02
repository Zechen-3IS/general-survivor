"""增量奖池：相邻档差额 × 人数，再除以 100。"""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import Base
from app.domain.prize_pool import (
    day_prize_pot_coins,
    unit_prize_usd,
)
from app.domain.settlement import recompute_tournament_prizes
from app.models import (
    CalendarSlot,
    DayResult,
    Entry,
    SeasonEvent,
    Tournament,
    TournamentDay,
    User,
)


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _brisbane_pap() -> dict:
    return {
        "prizeCurrency": "USD",
        "sections": {
            "女单Q": [
                {"round": "Qualify", "points": 25, "prize": 0},
                {"round": "Q2", "points": 13, "prize": 9955},
                {"round": "Q1", "points": 1, "prize": 5115},
            ],
            "女单": [
                {"round": "W", "points": 500, "prize": 214530},
                {"round": "F", "points": 325, "prize": 134600},
                {"round": "R64", "points": 1, "prize": 11920},
                {"round": "R32", "points": 32, "prize": 13735},
            ],
        },
    }


def _seed_brisbane(db: Session) -> Tournament:
    db.add(CalendarSlot(id="slot-bne", label="bne"))
    t = Tournament(
        id="sim-2027-wta-wta-30800-2027",
        slot_id="slot-bne",
        name="布里斯班",
        tour="WTA",
        level="500",
        city="Brisbane",
        surface="hard",
        capacity=32,
        status="open",
        status_label="",
        start_date=date(2027, 1, 4),
        end_date=date(2027, 1, 10),
        days=4,
        candidate_capacity=32,
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    for i, lab, p in (
        (1, "Q1", 100),
        (2, "Q2", 105),
        (3, "R64", 137),
        (4, "R32", 199),
    ):
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=i,
                local_date=date(2027, 1, 3 + i),
                round_label=lab,
                s_points=float(i),
                p_prize=float(p),
            )
        )
    db.add(
        SeasonEvent(
            external_id="wta-30800-2027",
            tour="WTA",
            season=2027,
            name="Brisbane",
            name_zh="布里斯班",
            level="500",
            start_date=date(2027, 1, 4),
            end_date=date(2027, 1, 10),
            raw_json=json.dumps({"pap": _brisbane_pap()}),
        )
    )
    db.flush()
    return t


def _user(db: Session, nick: str) -> User:
    u = User(openid=f"web:{nick}", nickname=nick, wallet=0)
    db.add(u)
    db.flush()
    return u


def _qual_entry(db: Session, user: User, eid: str, *, status: str) -> Entry:
    e = Entry(
        id=eid,
        user_id=user.id,
        tournament_id="sim-2027-wta-wta-30800-2027",
        draw="qual",
        status=status,
        day_index=2,
        start_from_qual=True,
        tournament_prize=0,
    )
    db.add(e)
    db.flush()
    return e


def test_brisbane_q1_unit_and_q2_increment():
    db = _session()
    t = _seed_brisbane(db)
    from sqlalchemy import select

    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    prizes = {
        "Q1": 5115.0,
        "Q2": 9955.0,
        "QUALIFY": 0.0,
        "R64": 11920.0,
        "R32": 13735.0,
    }
    assert unit_prize_usd(days[0], days=days, prizes=prizes) == 5115
    assert unit_prize_usd(days[1], days=days, prizes=prizes) == 4840
    assert unit_prize_usd(days[2], days=days, prizes=prizes) == 11920
    assert unit_prize_usd(days[3], days=days, prizes=prizes) == 1815


def test_brisbane_q1_withdrawals_leave_full_pool_to_picker():
    db = _session()
    _seed_brisbane(db)
    a = _user(db, "alive")
    b = _user(db, "wd1")
    c = _user(db, "wd2")
    ea = _qual_entry(db, a, "ea", status="alive")
    eb = _qual_entry(db, b, "eb", status="withdrawn")
    ec = _qual_entry(db, c, "ec", status="withdrawn")
    db.add(DayResult(entry_id=ea.id, day_index=1, outcome="survived", points=13, message=""))
    db.add(DayResult(entry_id=eb.id, day_index=1, outcome="withdrawn", points=0, message=""))
    db.add(DayResult(entry_id=ec.id, day_index=1, outcome="withdrawn", points=0, message=""))
    db.flush()

    pot = day_prize_pot_coins(db, ea.tournament_id, 1)
    assert pot == 153  # 5115*3 / 100 = 153.45 → 153

    recompute_tournament_prizes(db, ea.tournament_id)
    db.refresh(ea)
    db.refresh(a)
    db.refresh(b)
    assert int(ea.tournament_prize) == 153
    assert int(a.wallet) == 153
    assert int(b.wallet) == 0


def test_first_day_eliminated_picker_still_gets_share():
    db = _session()
    _seed_brisbane(db)
    a = _user(db, "lose")
    b = _user(db, "win")
    c = _user(db, "wd")
    ea = _qual_entry(db, a, "ea", status="eliminated")
    eb = _qual_entry(db, b, "eb", status="alive")
    ec = _qual_entry(db, c, "ec", status="withdrawn")
    db.add(DayResult(entry_id=ea.id, day_index=1, outcome="eliminated", points=1, message=""))
    db.add(DayResult(entry_id=eb.id, day_index=1, outcome="survived", points=13, message=""))
    db.add(DayResult(entry_id=ec.id, day_index=1, outcome="withdrawn", points=0, message=""))
    db.flush()
    recompute_tournament_prizes(db, ea.tournament_id)
    db.refresh(ea)
    db.refresh(eb)
    # 153 / 2 = 76
    assert int(ea.tournament_prize) == 76
    assert int(eb.tournament_prize) == 76


def test_q2_requires_survive_and_uses_previous_survivors():
    db = _session()
    _seed_brisbane(db)
    a = _user(db, "q2")
    ea = _qual_entry(db, a, "ea", status="eliminated")
    db.add(DayResult(entry_id=ea.id, day_index=1, outcome="survived", points=13, message=""))
    db.add(DayResult(entry_id=ea.id, day_index=2, outcome="eliminated", points=13, message=""))
    db.flush()
    pot = day_prize_pot_coins(db, ea.tournament_id, 2)
    assert pot == 48  # 4840*1 / 100 = 48.4 → 48
    recompute_tournament_prizes(db, ea.tournament_id)
    db.refresh(ea)
    db.refresh(a)
    # Q1 首日幸存拿 5115/100→51；Q2 出局不分
    assert int(ea.tournament_prize) == 51
    assert int(a.wallet) == 51
