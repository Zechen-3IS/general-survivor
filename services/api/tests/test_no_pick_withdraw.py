"""资格赛当日完赛后未选人 → 退赛；已选人照常结算。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.live_sync import tournament_should_settle
from app.domain.settlement import settle_entry_day
from app.models import CalendarSlot, DailyPick, Entry, Match, Tournament, TournamentDay, User


def _seed(db: Session, *, start: date):
    slot = CalendarSlot(id="slot-nopick", label="未选人测试周", note="", register_hint="")
    db.add(slot)
    t = Tournament(
        id="t-nopick-wta",
        slot_id=slot.id,
        name="未选人站",
        tour="WTA",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="报名中",
        start_date=start,
        end_date=start + timedelta(days=6),
        days=4,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    db.add(
        TournamentDay(
            tournament_id=t.id,
            t=1,
            local_date=start,
            round_label="Q1",
            s_points=1,
            p_prize=0,
            note="S0=0",
        )
    )
    db.add(
        TournamentDay(
            tournament_id=t.id,
            t=2,
            local_date=start + timedelta(days=1),
            round_label="Q2",
            s_points=2,
            p_prize=0,
            note="",
        )
    )
    db.add(
        TournamentDay(
            tournament_id=t.id,
            t=3,
            local_date=start + timedelta(days=2),
            round_label="R64",
            s_points=10,
            p_prize=0,
            note="",
        )
    )
    return t


def _match(
    t: Tournament,
    *,
    mid: str,
    day: int,
    status: str,
    hint: str,
    a_id: str,
    b_id: str,
    winner: str | None = None,
) -> Match:
    return Match(
        id=mid,
        tournament_id=t.id,
        day_index=day,
        status=status,
        start_hint=hint,
        player_a_id=a_id,
        player_a_name=a_id,
        player_b_id=b_id,
        player_b_name=b_id,
        winner_player_id=winner,
        score_text="6-3 6-3" if status == "finished" else "",
        source="qiu",
    )


def _user_entry(db: Session, t: Tournament, *, nick: str, draw: str, day_index: int) -> Entry:
    user = User(openid=f"web:{nick}", nickname=nick, wallet=0)
    db.add(user)
    db.commit()
    db.refresh(user)
    entry = Entry(
        id=f"entry-{nick}",
        user_id=user.id,
        tournament_id=t.id,
        draw=draw,
        status="alive",
        day_index=day_index,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def test_no_pick_stays_pending_before_qual_day_finishes():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        db.add(
            _match(
                t,
                mid="q1-open",
                day=1,
                status="scheduled",
                hint="Q1",
                a_id="pa",
                b_id="pb",
            )
        )
        db.commit()
        entry = _user_entry(db, t, nick="late-picker", draw="qual", day_index=1)
        row = settle_entry_day(db, entry)
        assert row["outcome"] == "pending"
        db.refresh(entry)
        assert entry.status == "alive"


def test_no_pick_after_qual_day_finished_is_withdrawn():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        db.add(
            _match(
                t,
                mid="q1-done",
                day=1,
                status="finished",
                hint="Q1",
                a_id="pa",
                b_id="pb",
                winner="pa",
            )
        )
        db.commit()
        entry = _user_entry(db, t, nick="no-pick", draw="qual", day_index=1)
        row = settle_entry_day(db, entry)
        db.flush()
        assert row["outcome"] == "withdrawn"
        assert "未提交选人" in row["message"]
        db.refresh(entry)
        assert entry.status == "withdrawn"


def test_day1_bye_survives_without_pick_after_day_finished():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        db.add(
            _match(
                t,
                mid="q1-bye-day",
                day=1,
                status="finished",
                hint="Q1",
                a_id="pa",
                b_id="pb",
                winner="pa",
            )
        )
        db.add(
            _match(
                t,
                mid="q2-later",
                day=2,
                status="scheduled",
                hint="Q2",
                a_id="pa",
                b_id="pc",
            )
        )
        db.commit()
        entry = _user_entry(db, t, nick="bye-player", draw="qual", day_index=1)
        entry.has_day1_bye = True
        db.commit()
        row = settle_entry_day(db, entry)
        db.flush()
        assert row["outcome"] == "survived"
        db.refresh(entry)
        assert entry.status == "alive"
        assert entry.day_index == 2


def test_picked_winner_survives_qual_day():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        db.add(
            _match(
                t,
                mid="q1-picked",
                day=1,
                status="finished",
                hint="Q1",
                a_id="zhang",
                b_id="opp",
                winner="zhang",
            )
        )
        db.add(
            _match(
                t,
                mid="q2-next",
                day=2,
                status="scheduled",
                hint="Q2",
                a_id="zhang",
                b_id="next",
            )
        )
        db.commit()
        entry = _user_entry(db, t, nick="picker", draw="qual", day_index=1)
        db.add(
            DailyPick(
                entry_id=entry.id,
                day_index=1,
                main_match_id="q1-picked",
                main_player_id="zhang",
                locked=True,
            )
        )
        db.commit()
        row = settle_entry_day(db, entry)
        db.flush()
        assert row["outcome"] == "survived"
        db.refresh(entry)
        assert entry.status == "alive"
        assert entry.day_index == 2


def test_main_player_not_withdrawn_while_qual_finishes():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        db.add(
            _match(
                t,
                mid="q1-main-wait",
                day=1,
                status="finished",
                hint="Q1",
                a_id="pa",
                b_id="pb",
                winner="pa",
            )
        )
        db.add(
            _match(
                t,
                mid="r64-later",
                day=3,
                status="scheduled",
                hint="R64",
                a_id="ma",
                b_id="mb",
            )
        )
        db.commit()
        entry = _user_entry(db, t, nick="main-player", draw="main", day_index=3)
        row = settle_entry_day(db, entry)
        assert row["outcome"] == "pending"
        db.refresh(entry)
        assert entry.status == "alive"


def test_settle_runs_when_qual_starts_before_calendar_date():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        db.commit()
        assert tournament_should_settle(db, t) is False
        db.add(
            _match(
                t,
                mid="q1-started",
                day=1,
                status="finished",
                hint="Q1",
                a_id="pa",
                b_id="pb",
                winner="pa",
            )
        )
        db.commit()
        db.refresh(t)
        assert tournament_should_settle(db, t) is True
