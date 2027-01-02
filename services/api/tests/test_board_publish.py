"""报名截止前 / 调剂完成前不公示参赛名单。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import (
    admin_register_user,
    allocation_window_started,
    entry_board_publish_state,
)
from app.domain.tournament_replay import build_tournament_board
from app.models import CalendarSlot, Entry, Tournament, User


def _seed(db: Session, *, start: date):
    slot = CalendarSlot(id="slot-pub", label="公示测试周", note="", register_hint="")
    db.add(slot)
    t = Tournament(
        id="t-pub-atp",
        slot_id=slot.id,
        name="公示站",
        tour="ATP",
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
    peer = Tournament(
        id="t-pub-atp-b",
        slot_id=slot.id,
        name="公示站乙",
        tour="ATP",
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
    db.add_all([t, peer])
    user = User(openid="web:pub-tester", nickname="pub-tester", wallet=0)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, t


def test_board_hidden_while_pending_before_cutoff():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=20)
    with Session(engine) as db:
        user, t = _seed(db, start=start)
        admin_register_user(db, user_id=user.id, tournament_id=t.id)
        ok, reason = entry_board_publish_state(db, t, today=date.today())
        assert ok is False
        assert ("报名尚未截止" in reason) or ("调剂尚未完成" in reason)
        board = build_tournament_board(db, t.id)
        assert board["boardPublished"] is False
        assert board["board"] == []
        assert board["showStationEntryCount"] is False
        assert board["registeredCount"] is None
        assert allocation_window_started(db, t, today=date.today()) is False
        assert allocation_window_started(
            db, t, today=start - timedelta(days=1)
        ) is True


def test_board_visible_after_allocate_and_cutoff():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    # 开赛前 1 天 = 今天 → 已到截止/调剂窗口
    start = date.today() + timedelta(days=1)
    with Session(engine) as db:
        user, t = _seed(db, start=start)
        admin_register_user(db, user_id=user.id, tournament_id=t.id)
        entry = db.query(Entry).filter(Entry.user_id == user.id).one()
        entry.draw = "qual"
        db.commit()
        ok, reason = entry_board_publish_state(db, t, today=date.today())
        assert ok is True
        assert reason == ""
        board = build_tournament_board(db, t.id)
        assert board["boardPublished"] is True
        assert len(board["board"]) == 1
        assert board["board"][0]["draw"] == "qual"
        assert board["qualCount"] == 1
        assert board["mainCount"] == 0


def test_board_shows_withdrawn_qual_and_main_entries():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=1)
    with Session(engine) as db:
        user, t = _seed(db, start=start)
        admin_register_user(db, user_id=user.id, tournament_id=t.id)
        entry = db.query(Entry).filter(Entry.user_id == user.id).one()
        entry.draw = "qual"
        gone = User(openid="web:withdrawn-tester", nickname="withdrawn-tester", wallet=0)
        pending = User(openid="web:pending-withdrawn", nickname="pending-withdrawn", wallet=0)
        db.add_all([gone, pending])
        db.commit()
        db.refresh(gone)
        db.refresh(pending)
        admin_register_user(db, user_id=gone.id, tournament_id=t.id)
        admin_register_user(db, user_id=pending.id, tournament_id=t.id)
        withdrawn = db.query(Entry).filter(Entry.user_id == gone.id).one()
        withdrawn.draw = "qual"
        withdrawn.status = "withdrawn"
        pending_entry = db.query(Entry).filter(Entry.user_id == pending.id).one()
        pending_entry.draw = "pending"
        pending_entry.status = "withdrawn"
        db.commit()
        board = build_tournament_board(db, t.id)
        assert board["boardPublished"] is True
        nicks = [r["nickname"] for r in board["board"]]
        assert "pub-tester" in nicks
        assert "withdrawn-tester" in nicks
        assert "pending-withdrawn" not in nicks
        withdrawn_row = next(r for r in board["board"] if r["nickname"] == "withdrawn-tester")
        assert withdrawn_row["status"] == "withdrawn"
        assert board["entryTotal"] == 2
        assert board["qualCount"] == 2


def test_board_still_hidden_if_pending_after_cutoff():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=1)
    with Session(engine) as db:
        user, t = _seed(db, start=start)
        admin_register_user(db, user_id=user.id, tournament_id=t.id)
        # still pending
        ok, reason = entry_board_publish_state(db, t, today=date.today())
        assert ok is False
        assert "调剂尚未完成" in reason
