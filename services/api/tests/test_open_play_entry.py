"""不开放报名站：全民可凭首日选人参赛。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import (
    ensure_open_play_entry,
    registration_policy_closed,
    tournament_accepts_registration,
    tournament_is_open_play,
)
from app.models import CalendarSlot, Entry, Match, Tournament, User


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def _tour(db, *, tid, slot_id, tour="ATP", level="GS", name="大满贯", live=True):
    today = date.today()
    t = Tournament(
        id=tid,
        slot_id=slot_id,
        name=name,
        tour=tour,
        level=level,
        city="",
        surface="",
        capacity=128,
        status="live" if live else "open",
        status_label="进行中" if live else "报名中",
        start_date=today if live else today + timedelta(days=7),
        end_date=today + timedelta(days=13),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=128,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    return t


def _user(db, nick="u1"):
    u = User(openid=f"web:{nick}", nickname=nick, wallet=0)
    db.add(u)
    db.flush()
    return u


def test_gs_policy_closed_but_open_play():
    db = _db()
    db.add(CalendarSlot(id="s1", label="独站", note="", register_hint=""))
    gs = _tour(db, tid="t-gs", slot_id="s1", level="GS")
    db.commit()
    assert tournament_accepts_registration(gs, db=db)[0] is False
    assert registration_policy_closed(gs, db=db)[0] is True
    assert tournament_is_open_play(gs, db=db)[0] is True


def test_first_pick_creates_main_entry():
    db = _db()
    db.add(CalendarSlot(id="s1", label="独站", note="", register_hint=""))
    gs = _tour(db, tid="t-gs", slot_id="s1", level="GS")
    u = _user(db)
    db.add(
        Match(
            id="m1",
            tournament_id="t-gs",
            day_index=1,
            status="scheduled",
            player_a_id="p1",
            player_a_name="A",
            player_b_id="p2",
            player_b_name="B",
        )
    )
    db.commit()
    entry = ensure_open_play_entry(db, user=u, tournament=gs)
    db.commit()
    assert entry.draw == "main"
    assert entry.status == "alive"
    assert entry.user_id == u.id
    again = ensure_open_play_entry(db, user=u, tournament=gs)
    assert again.id == entry.id


def test_before_start_cannot_enter_yet():
    db = _db()
    db.add(CalendarSlot(id="s1", label="独站", note="", register_hint=""))
    gs = _tour(db, tid="t-gs", slot_id="s1", level="GS", live=False)
    u = _user(db)
    db.commit()
    try:
        ensure_open_play_entry(db, user=u, tournament=gs)
        assert False, "expected pre-start block"
    except ValueError as exc:
        assert "尚未开赛" in str(exc)


def test_late_join_blocked_after_first_day():
    db = _db()
    db.add(CalendarSlot(id="s1", label="独站", note="", register_hint=""))
    gs = _tour(db, tid="t-gs", slot_id="s1", level="GS")
    u = _user(db)
    db.add(
        Match(
            id="m1",
            tournament_id="t-gs",
            day_index=1,
            status="finished",
            player_a_id="p1",
            player_a_name="A",
            player_b_id="p2",
            player_b_name="B",
            winner_player_id="p1",
        )
    )
    db.add(
        Match(
            id="m2",
            tournament_id="t-gs",
            day_index=2,
            status="scheduled",
            player_a_id="p3",
            player_a_name="C",
            player_b_id="p4",
            player_b_name="D",
        )
    )
    db.commit()
    try:
        ensure_open_play_entry(db, user=u, tournament=gs)
        assert False, "expected late join to fail"
    except ValueError as exc:
        assert "首日" in str(exc)


def test_same_week_conflict_blocks_open_play():
    db = _db()
    db.add(CalendarSlot(id="s-mix", label="混合", note="", register_hint=""))
    gs = _tour(db, tid="t-gs", slot_id="s-mix", level="GS", name="大满贯")
    _tour(db, tid="t-250", slot_id="s-mix", level="250", name="250站", live=False)
    u = _user(db)
    db.add(
        Entry(
            id="e-250",
            user_id=u.id,
            tournament_id="t-250",
            draw="main",
            status="alive",
            day_index=1,
            registered_at_ms=1,
        )
    )
    db.commit()
    try:
        ensure_open_play_entry(db, user=u, tournament=gs)
        assert False, "expected same-week conflict"
    except ValueError as exc:
        assert "只能报名一站" in str(exc) or "一站" in str(exc)
