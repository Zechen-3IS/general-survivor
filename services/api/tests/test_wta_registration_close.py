"""WTA 可单独定时截止报名，且不影响 ATP。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import (
    admin_register_user,
    ensure_scheduled_wta_close_and_allocate,
    entry_board_publish_state,
    tournament_accepts_registration,
)
from app.models import CalendarSlot, Entry, Tournament, User


def _tour(tid: str, slot_id: str, name: str, tour: str, start: date) -> Tournament:
    return Tournament(
        id=tid,
        slot_id=slot_id,
        name=name,
        tour=tour,
        level="250",
        city="",
        surface="",
        capacity=32,
        status="upcoming",
        status_label="未开赛",
        start_date=start,
        end_date=start + timedelta(days=6),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )


def _seed(db: Session, *, start: date, close_at_ms: int = 0):
    slot = CalendarSlot(
        id="slot-wta-close",
        label="截止测试周",
        note="",
        register_hint="",
        wta_registration_close_at_ms=close_at_ms,
    )
    db.add(slot)
    wta_a = _tour("t-wta-a", slot.id, "WTA甲", "WTA", start)
    wta_b = _tour("t-wta-b", slot.id, "WTA乙", "WTA", start)
    atp_a = _tour("t-atp-a", slot.id, "ATP甲", "ATP", start)
    atp_b = _tour("t-atp-b", slot.id, "ATP乙", "ATP", start)
    db.add_all([wta_a, wta_b, atp_a, atp_b])
    user = User(openid="web:wta-close", nickname="wta-close", wallet=0)
    db.add(user)
    db.commit()
    db.refresh(user)
    db.refresh(slot)
    return user, slot, wta_a, atp_a


def test_wta_close_at_blocks_wta_but_not_atp():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=10)
    past = 1
    with Session(engine) as db:
        _, slot, wta, atp = _seed(db, start=start, close_at_ms=past)
        ok_wta, reason = tournament_accepts_registration(wta, today=date.today(), db=db)
        assert ok_wta is False
        assert "WTA" in reason
        ok_atp, _ = tournament_accepts_registration(atp, today=date.today(), db=db)
        assert ok_atp is True
        assert slot.registration_closed is False


def test_wta_close_at_in_future_still_open():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=10)
    future = 9_999_999_999_999
    with Session(engine) as db:
        _, _, wta, atp = _seed(db, start=start, close_at_ms=future)
        ok_wta, _ = tournament_accepts_registration(wta, today=date.today(), db=db)
        ok_atp, _ = tournament_accepts_registration(atp, today=date.today(), db=db)
        assert ok_wta is True
        assert ok_atp is True


def test_wta_board_publishes_after_scheduled_close_and_allocate():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=10)
    with Session(engine) as db:
        user, slot, wta, _atp = _seed(db, start=start, close_at_ms=1)
        admin_register_user(db, user_id=user.id, tournament_id=wta.id)
        entry = db.query(Entry).filter(Entry.user_id == user.id).one()
        assert entry.draw == "pending"
        hidden, reason = entry_board_publish_state(db, wta, today=date.today())
        assert hidden is False
        assert "调剂尚未完成" in reason

        out = ensure_scheduled_wta_close_and_allocate(db)
        assert out and out[0]["ok"] is True
        db.refresh(slot)
        db.refresh(entry)
        assert slot.wta_registration_closed is True
        assert entry.draw in ("main", "qual")
        ok, pub_reason = entry_board_publish_state(db, wta, today=date.today())
        assert ok is True
        assert pub_reason == ""
