"""大满贯/1000 与同周独站不开放报名；多站并行才可报非 GS/1000。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import tournament_accepts_registration
from app.models import CalendarSlot, Tournament


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def _tour(db, *, tid, slot_id, tour="ATP", level="250", name="站"):
    today = date.today()
    t = Tournament(
        id=tid,
        slot_id=slot_id,
        name=name,
        tour=tour,
        level=level,
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="报名中",
        start_date=today + timedelta(days=7),
        end_date=today + timedelta(days=13),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=32,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    return t


def test_gs_and_1000_never_open():
    db = _db()
    db.add(CalendarSlot(id="s-multi", label="多站周", note="", register_hint=""))
    _tour(db, tid="t-gs", slot_id="s-multi", level="GS", name="大满贯")
    _tour(db, tid="t-250a", slot_id="s-multi", level="250", name="A")
    db.commit()
    gs = db.get(Tournament, "t-gs")
    ok, reason = tournament_accepts_registration(gs, db=db)
    assert ok is False
    assert "大满贯" in reason or "1000" in reason


def test_solo_week_closed():
    db = _db()
    db.add(CalendarSlot(id="s-solo", label="独站周", note="", register_hint=""))
    _tour(db, tid="t-solo", slot_id="s-solo", level="250", name="独站")
    db.commit()
    t = db.get(Tournament, "t-solo")
    ok, reason = tournament_accepts_registration(t, db=db)
    assert ok is False
    assert "仅一站" in reason


def test_multi_week_250_open_but_1000_closed():
    db = _db()
    db.add(CalendarSlot(id="s-mix", label="混合周", note="", register_hint=""))
    _tour(db, tid="t-1000", slot_id="s-mix", level="1000", name="千禧")
    _tour(db, tid="t-250", slot_id="s-mix", level="250", name="250站")
    db.commit()
    m = db.get(Tournament, "t-1000")
    b = db.get(Tournament, "t-250")
    ok_m, reason_m = tournament_accepts_registration(m, db=db)
    ok_b, _ = tournament_accepts_registration(b, db=db)
    assert ok_m is False
    assert "1000" in reason_m or "大满贯" in reason_m
    assert ok_b is True
