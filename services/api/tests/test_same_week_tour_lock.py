"""同周同性别只能报名一站。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import (
    admin_register_user,
    same_week_same_tour_block_reason,
    same_week_same_tour_conflict,
)
from app.models import CalendarSlot, Tournament, User


def _seed_week(db: Session):
    slot = CalendarSlot(id="slot-lock-test", label="测试周", note="", register_hint="")
    db.add(slot)
    atp_a = Tournament(
        id="t-atp-a",
        slot_id=slot.id,
        name="ATP甲",
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="upcoming",
        status_label="未开赛",
        start_date=date(2027, 2, 1),
        end_date=date(2027, 2, 7),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    atp_b = Tournament(
        id="t-atp-b",
        slot_id=slot.id,
        name="ATP乙",
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="upcoming",
        status_label="未开赛",
        start_date=date(2027, 2, 1),
        end_date=date(2027, 2, 7),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    wta = Tournament(
        id="t-wta-a",
        slot_id=slot.id,
        name="WTA甲",
        tour="WTA",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="upcoming",
        status_label="未开赛",
        start_date=date(2027, 2, 1),
        end_date=date(2027, 2, 7),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    wta_b = Tournament(
        id="t-wta-b",
        slot_id=slot.id,
        name="WTA乙",
        tour="WTA",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="upcoming",
        status_label="未开赛",
        start_date=date(2027, 2, 1),
        end_date=date(2027, 2, 7),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add_all([atp_a, atp_b, wta, wta_b])
    user = User(openid="web:lock-tester", nickname="lock-tester", wallet=0)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, atp_a, atp_b, wta


def test_same_week_same_tour_blocks_second_atp():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user, atp_a, atp_b, _wta = _seed_week(db)
        admin_register_user(db, user_id=user.id, tournament_id=atp_a.id)
        assert same_week_same_tour_conflict(db, user_id=user.id, tournament=atp_b) is atp_a
        reason = same_week_same_tour_block_reason(db, user_id=user.id, tournament=atp_b)
        assert "只能报名一站" in reason
        assert "ATP甲" in reason
        try:
            admin_register_user(db, user_id=user.id, tournament_id=atp_b.id)
            assert False, "should block"
        except ValueError as exc:
            assert "只能报名一站" in str(exc)


def test_same_week_allows_atp_plus_wta():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user, atp_a, _atp_b, wta = _seed_week(db)
        admin_register_user(db, user_id=user.id, tournament_id=atp_a.id)
        assert same_week_same_tour_conflict(db, user_id=user.id, tournament=wta) is None
        entry, _msg = admin_register_user(db, user_id=user.id, tournament_id=wta.id)
        assert entry.tournament_id == wta.id
