"""奖金排名按 ATP/WTA 分线，累计本线单打与双打奖金。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.ranking import prize_leaderboard
from app.models import CalendarSlot, DoublesEntry, Entry, Tournament, User


def _tour(db: Session, *, tid: str, slot_id: str, tour: str, name: str) -> Tournament:
    t = Tournament(
        id=tid,
        slot_id=slot_id,
        name=name,
        tour=tour,
        level="250",
        city="",
        surface="",
        capacity=32,
        status="open",
        status_label="报名中",
        start_date=date.today() - timedelta(days=2),
        end_date=date.today() + timedelta(days=4),
        days=5,
        bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    return t


def test_prize_board_splits_gender_and_ignores_wallet():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        slot = CalendarSlot(id="slot-prize", label="奖金周", note="", register_hint="")
        db.add(slot)
        atp = _tour(db, tid="t-atp", slot_id=slot.id, tour="ATP", name="男子站")
        wta = _tour(db, tid="t-wta", slot_id=slot.id, tour="WTA", name="女子站")
        man = User(openid="web:man", nickname="男选手", wallet=999)
        woman = User(openid="web:woman", nickname="女选手", wallet=0)
        both = User(openid="web:both", nickname="两线选手", wallet=50)
        db.add_all([man, woman, both])
        db.commit()
        db.refresh(man)
        db.refresh(woman)
        db.refresh(both)
        db.add_all(
            [
                Entry(
                    id="e-man-atp",
                    user_id=man.id,
                    tournament_id=atp.id,
                    status="alive",
                    tournament_prize=40,
                ),
                Entry(
                    id="e-woman-wta",
                    user_id=woman.id,
                    tournament_id=wta.id,
                    status="alive",
                    tournament_prize=100,
                ),
                Entry(
                    id="e-both-atp",
                    user_id=both.id,
                    tournament_id=atp.id,
                    status="alive",
                    tournament_prize=10,
                ),
                Entry(
                    id="e-both-wta",
                    user_id=both.id,
                    tournament_id=wta.id,
                    status="alive",
                    tournament_prize=25,
                ),
                DoublesEntry(
                    id="d-both-wta",
                    user_id=both.id,
                    tournament_id=wta.id,
                    status="paired",
                    play_status="alive",
                    tournament_prize=15,
                ),
            ]
        )
        db.commit()

        atp_board = prize_leaderboard(db, tour="ATP")
        wta_board = prize_leaderboard(db, tour="WTA")

        atp_by_name = {r["nickname"]: r for r in atp_board["rows"]}
        wta_by_name = {r["nickname"]: r for r in wta_board["rows"]}

        assert atp_by_name["男选手"]["prize"] == 40
        assert atp_by_name["两线选手"]["prize"] == 10
        assert "女选手" not in atp_by_name

        assert wta_by_name["女选手"]["prize"] == 100
        assert wta_by_name["两线选手"]["prize"] == 40
        assert wta_by_name["两线选手"]["singlesPrize"] == 25
        assert wta_by_name["两线选手"]["doublesPrize"] == 15
        assert "男选手" not in wta_by_name

        assert atp_board["rows"][0]["nickname"] == "男选手"
        assert wta_board["rows"][0]["nickname"] == "女选手"
        assert atp_board["title"].startswith("奖金排名 · 男子")
        assert wta_board["title"].startswith("奖金排名 · 女子")
        # 钱包含开发者充值等，不能拿来当奖金榜
        assert man.wallet == 999
        assert atp_by_name["男选手"]["prize"] != man.wallet
