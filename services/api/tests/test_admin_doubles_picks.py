"""管理台应能看到双打选人。"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import (
    CalendarSlot,
    DoublesDailyPick,
    DoublesEntry,
    Match,
    Tournament,
    TournamentDay,
    User,
)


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


def test_admin_lists_doubles_picks_and_user_detail():
    client, db = _client()
    day = date.today() - timedelta(days=1)
    db.add(CalendarSlot(id="s-dbl", label="双打周", note="", register_hint=""))
    db.add(
        Tournament(
            id="t-dbl",
            slot_id="s-dbl",
            name="布里斯班",
            tour="WTA",
            level="500",
            city="",
            surface="",
            capacity=32,
            status="open",
            status_label="进行中",
            start_date=day,
            end_date=day + timedelta(days=6),
            days=5,
            bye_n=0,
            entry_count=2,
            candidate_capacity=32,
            blurb="",
            score_ladder_json="[]",
            prize_ladder_json="[]",
        )
    )
    db.add(
        TournamentDay(
            tournament_id="t-dbl",
            t=1,
            local_date=day,
            round_label="R16",
            s_points=10,
            p_prize=0,
        )
    )
    admin = User(
        openid="web:ops",
        nickname="ops",
        password_hash=hash_password("pass1234"),
        role="admin",
    )
    a = User(openid="web:甲", nickname="甲", password_hash=hash_password("pass1234"))
    b = User(openid="web:乙", nickname="乙", password_hash=hash_password("pass1234"))
    db.add_all([admin, a, b])
    db.flush()
    db.add(
        Match(
            id="m-dbl",
            tournament_id="t-dbl",
            day_index=1,
            status="scheduled",
            discipline="doubles",
            player_a_id="p1",
            player_a_name="球员甲",
            player_a2_id="p2",
            player_a2_name="球员乙",
            player_b_id="p3",
            player_b_name="球员丙",
            player_b2_id="p4",
            player_b2_name="球员丁",
            team_a_id="team-a",
            team_b_id="team-b",
            source="live_tennis",
        )
    )
    db.add(
        DoublesEntry(
            id="de-a",
            user_id=a.id,
            tournament_id="t-dbl",
            status="paired",
            play_status="alive",
            day_index=1,
            partner_user_id=b.id,
        )
    )
    db.add(
        DoublesDailyPick(
            doubles_entry_id="de-a",
            day_index=1,
            partner_user_id=b.id,
            main_match_id="m-dbl",
            main_team_id="team-a",
            alt_match_id="m-dbl",
            alt_team_id="team-b",
        )
    )
    db.commit()

    token = create_access_token(admin.id)
    headers = {"Authorization": f"Bearer {token}"}

    listed = client.get("/admin/picks", headers=headers)
    assert listed.status_code == 200
    doubles = [p for p in listed.json()["picks"] if p.get("discipline") == "doubles"]
    assert len(doubles) == 1
    row = doubles[0]
    assert row["nickname"] == "甲"
    assert row["mainPlayerName"] == "球员甲 / 球员乙"
    assert row["altPlayerName"] == "球员丙 / 球员丁"
    assert row["partnerNickname"] == "乙"
    assert row["disciplineLabel"] == "双打"

    detail = client.get(f"/admin/users/{a.id}", headers=headers)
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["doublesEntries"]
    de = payload["doublesEntries"][0]
    assert de["partnerNickname"] == "乙"
    assert de["picks"][0]["mainPlayerName"] == "球员甲 / 球员乙"
