"""比分板动了的场次不可再选。"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.core.security import create_access_token, hash_password
from app.domain.match_pick_lock import match_scoreboard_moved, match_unpickable_reason
from app.main import app
from app.models import CalendarSlot, Entry, Match, Tournament, TournamentDay, User


def test_scoreboard_moved_rules():
    scheduled = SimpleNamespace(
        status="scheduled", score_text="", winner_player_id=None, winner_team_id=None
    )
    scored = SimpleNamespace(
        status="scheduled", score_text="1-0", winner_player_id=None, winner_team_id=None
    )
    live = SimpleNamespace(
        status="in_progress", score_text="", winner_player_id=None, winner_team_id=None
    )
    done = SimpleNamespace(
        status="finished", score_text="6-2 6-1", winner_player_id="p1", winner_team_id=None
    )
    assert match_scoreboard_moved(scheduled) is False
    assert match_unpickable_reason(scheduled, role="主选比赛") is None
    assert match_scoreboard_moved(scored) is True
    assert "比分板已更新" in (match_unpickable_reason(scored, role="主选比赛") or "")
    assert match_scoreboard_moved(live) is True
    assert match_scoreboard_moved(done) is True
    assert "已完赛" in (match_unpickable_reason(done, role="主选比赛") or "")


def _client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()

    def _override():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override
    return TestClient(app), db


def test_submit_rejects_match_after_scoreboard_moves():
    client, db = _client()
    old = date.today() - timedelta(days=40)
    db.add(CalendarSlot(id="s-lock", label="锁选", note="", register_hint=""))
    db.add(
        Tournament(
            id="t-lock",
            slot_id="s-lock",
            name="锁选站",
            tour="WTA",
            level="250",
            city="",
            surface="",
            capacity=32,
            status="open",
            status_label="进行中",
            start_date=old,
            end_date=old + timedelta(days=6),
            days=5,
            bye_n=0,
            entry_count=1,
            candidate_capacity=32,
            blurb="",
            score_ladder_json="[]",
            prize_ladder_json="[]",
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t-lock",
            t=1,
            local_date=old,
            round_label="R32",
            s_points=10,
            p_prize=0,
        )
    )
    user = User(openid="web:锁选甲", nickname="锁选甲", password_hash=hash_password("pass1234"))
    db.add(user)
    db.flush()
    db.add(
        Entry(
            id="e-lock",
            user_id=user.id,
            tournament_id="t-lock",
            draw="main",
            status="alive",
            day_index=1,
        )
    )
    db.add(
        Match(
            id="m-open",
            tournament_id="t-lock",
            day_index=1,
            status="scheduled",
            player_a_id="pa",
            player_a_name="球员甲",
            player_b_id="pb",
            player_b_name="球员乙",
            source="live_tennis",
        )
    )
    db.add(
        Match(
            id="m-live",
            tournament_id="t-lock",
            day_index=1,
            status="scheduled",
            score_text="1-0",
            player_a_id="pc",
            player_a_name="球员丙",
            player_b_id="pd",
            player_b_name="球员丁",
            source="live_tennis",
        )
    )
    db.add(
        Match(
            id="m-done",
            tournament_id="t-lock",
            day_index=1,
            status="finished",
            score_text="6-2 6-1",
            winner_player_id="pe",
            player_a_id="pe",
            player_a_name="球员戊",
            player_b_id="pf",
            player_b_name="球员己",
            source="live_tennis",
        )
    )
    db.commit()
    token = create_access_token(user.id)
    headers = {"Authorization": f"Bearer {token}"}

    live = client.put(
        "/entries/me/active/pick",
        headers=headers,
        json={
            "entryId": "e-lock",
            "main": {"matchId": "m-live", "playerId": "pc"},
        },
    )
    assert live.status_code == 400, live.text
    assert "比分板已更新" in live.json()["detail"]

    done = client.put(
        "/entries/me/active/pick",
        headers=headers,
        json={
            "entryId": "e-lock",
            "main": {"matchId": "m-done", "playerId": "pe"},
        },
    )
    assert done.status_code == 400, done.text
    assert "已完赛" in done.json()["detail"]

    ok = client.put(
        "/entries/me/active/pick",
        headers=headers,
        json={
            "entryId": "e-lock",
            "main": {"matchId": "m-open", "playerId": "pa"},
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["main"]["matchId"] == "m-open"
    app.dependency_overrides.clear()
    db.close()
