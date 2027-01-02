"""资格赛早于赛历开赛日打完后，存活积分应计入排名。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.ranking import compute_user_season_total, user_tournament_results
from app.models import CalendarSlot, Entry, Match, Tournament, User


def _seed(db: Session, *, start: date) -> Tournament:
    slot = CalendarSlot(id="slot-rank-qual", label="资格赛排名周", note="", register_hint="")
    db.add(slot)
    t = Tournament(
        id="t-rank-qual-wta",
        slot_id=slot.id,
        name="资格赛排名站",
        tour="WTA",
        level="500",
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
    return t


def test_future_start_without_play_is_excluded_from_ranking():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        user = User(openid="web:rank-qual-idle", nickname="rank-qual-idle", wallet=0)
        db.add(user)
        db.commit()
        db.refresh(user)
        db.add(
            Entry(
                id="entry-rank-idle",
                user_id=user.id,
                tournament_id=t.id,
                draw="qual",
                status="alive",
                day_index=1,
                tournament_points=0,
            )
        )
        db.commit()
        rows = user_tournament_results(db, user.id, as_of=date.today())
        assert rows == []


def test_qual_points_count_before_calendar_start():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        t = _seed(db, start=start)
        user = User(openid="web:rank-qual-live", nickname="rank-qual-live", wallet=0)
        db.add(user)
        db.commit()
        db.refresh(user)
        db.add(
            Entry(
                id="entry-rank-live",
                user_id=user.id,
                tournament_id=t.id,
                draw="qual",
                status="alive",
                day_index=2,
                tournament_points=13,
            )
        )
        db.add(
            Match(
                id="q1-rank-done",
                tournament_id=t.id,
                day_index=1,
                status="finished",
                start_hint="Q1",
                player_a_id="pa",
                player_a_name="张帅",
                player_b_id="pb",
                player_b_name="对手",
                winner_player_id="pa",
                score_text="6-3 6-3",
                source="qiu",
            )
        )
        db.commit()
        rows = user_tournament_results(db, user.id, as_of=date.today())
        assert len(rows) == 1
        assert rows[0].points == 13
        assert rows[0].live is True
        total = compute_user_season_total(db, user.id, tour="WTA", mode="world")
        assert total.total == 13
