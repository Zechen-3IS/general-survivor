"""该选人段全部完赛前，本站名单不公示玩家选人。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.board_privacy import build_doubles_tournament_board
from app.domain.entry_ops import admin_register_user
from app.domain.tournament_replay import build_tournament_board
from app.models import (
    CalendarSlot,
    DailyPick,
    DayResult,
    DoublesDailyPick,
    DoublesDayResult,
    DoublesEntry,
    Entry,
    Match,
    Tournament,
    TournamentDay,
    User,
)


def _seed_tour(db: Session):
    start = date.today() + timedelta(days=1)
    slot = CalendarSlot(id="slot-reveal", label="公示周", note="", register_hint="")
    tour = Tournament(
        id="t-reveal",
        slot_id=slot.id,
        name="公示站",
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="进行中",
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
    peer = Tournament(
        id="t-reveal-b",
        slot_id=slot.id,
        name="公示站乙",
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="进行中",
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
    user = User(openid="web:reveal-tester", nickname="reveal-tester", wallet=0)
    db.add_all([slot, tour, peer, user])
    db.commit()
    db.refresh(user)
    admin_register_user(db, user_id=user.id, tournament_id=tour.id)
    entry = db.query(Entry).filter(Entry.user_id == user.id).one()
    entry.draw = "main"
    entry.tournament_points = 12
    db.add(
        TournamentDay(
            tournament_id=tour.id,
            t=1,
            local_date=start,
            round_label="R32",
            s_points=12,
            p_prize=0,
        )
    )
    db.add_all(
        [
            Match(
                id="m-reveal-1",
                tournament_id=tour.id,
                day_index=1,
                status="finished",
                start_hint="R32",
                player_a_id="pa",
                player_a_name="甲",
                player_b_id="pb",
                player_b_name="乙",
                winner_player_id="pa",
                source="live_tennis",
            ),
            Match(
                id="m-reveal-2",
                tournament_id=tour.id,
                day_index=1,
                status="scheduled",
                start_hint="R32",
                player_a_id="pc",
                player_a_name="丙",
                player_b_id="pd",
                player_b_name="丁",
                source="live_tennis",
            ),
        ]
    )
    db.add(
        DailyPick(
            entry_id=entry.id,
            day_index=1,
            main_match_id="m-reveal-1",
            main_player_id="pa",
        )
    )
    db.add(
        DayResult(
            entry_id=entry.id,
            day_index=1,
            outcome="survived",
            effective_match_id="m-reveal-1",
            effective_player_id="pa",
            effective_player_name="甲",
            points=12,
        )
    )
    db.commit()
    return tour, entry


def test_board_hides_picks_until_segment_finished():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        tour, _entry = _seed_tour(db)
        board = build_tournament_board(db, tour.id)
        row = board["board"][0]
        assert row["points"] == 0
        assert row["status"] == "alive"
        day = row["timeline"][0]
        assert day["picksRevealed"] is False
        assert day["pick"] is None
        assert day["result"] is None

        pending = db.get(Match, "m-reveal-2")
        pending.status = "finished"
        pending.winner_player_id = "pc"
        db.commit()
        board = build_tournament_board(db, tour.id)
        row = board["board"][0]
        assert row["points"] == 12
        day = row["timeline"][0]
        assert day["picksRevealed"] is True
        assert day["pick"]["playerName"] == "甲"
        assert day["result"]["outcome"] == "survived"


def test_doubles_board_hides_picks_until_segment_finished():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        tour, entry = _seed_tour(db)
        user = db.get(User, entry.user_id)
        de = DoublesEntry(
            id="de-reveal",
            user_id=user.id,
            tournament_id=tour.id,
            singles_entry_id=entry.id,
            status="paired",
            play_status="alive",
            day_index=1,
            personal_points=8,
        )
        db.add(de)
        db.add_all(
            [
                Match(
                    id="d-reveal-1",
                    tournament_id=tour.id,
                    day_index=1,
                    discipline="doubles",
                    status="finished",
                    start_hint="R16",
                    player_a_id="a1",
                    player_a_name="A1",
                    player_a2_id="a2",
                    player_a2_name="A2",
                    player_b_id="b1",
                    player_b_name="B1",
                    player_b2_id="b2",
                    player_b2_name="B2",
                    team_a_id="ta",
                    team_b_id="tb",
                    winner_team_id="ta",
                    source="live_tennis",
                ),
                Match(
                    id="d-reveal-2",
                    tournament_id=tour.id,
                    day_index=1,
                    discipline="doubles",
                    status="in_progress",
                    start_hint="R16",
                    player_a_id="c1",
                    player_a_name="C1",
                    player_a2_id="c2",
                    player_a2_name="C2",
                    player_b_id="d1",
                    player_b_name="D1",
                    player_b2_id="d2",
                    player_b2_name="D2",
                    team_a_id="tc",
                    team_b_id="td",
                    source="live_tennis",
                ),
            ]
        )
        db.add(
            DoublesDailyPick(
                doubles_entry_id=de.id,
                day_index=1,
                main_match_id="d-reveal-1",
                main_team_id="ta",
            )
        )
        db.add(
            DoublesDayResult(
                doubles_entry_id=de.id,
                day_index=1,
                outcome="survived",
                effective_match_id="d-reveal-1",
                effective_team_id="ta",
                effective_team_name="A1 / A2",
                personal_points=8,
            )
        )
        db.commit()
        hidden = build_doubles_tournament_board(db, tour.id)
        row = hidden["board"][0]
        assert row["points"] == 0
        assert row["timeline"][0]["pick"] is None

        live = db.get(Match, "d-reveal-2")
        live.status = "finished"
        live.winner_team_id = "tc"
        db.commit()
        shown = build_doubles_tournament_board(db, tour.id)
        row = shown["board"][0]
        assert row["points"] == 8
        assert row["timeline"][0]["pick"]["playerName"] == "A1 / A2"
