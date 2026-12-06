from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_db
from app.core.security import get_current_user
from app.domain.ranking import season_leaderboard, user_season_detail
from app.domain.revive import ensure_starter_inventory, list_user_cards, revive_eligibility
from app.models import Entry, Tournament, User
from app.serializers import entry_to_dict

router = APIRouter(tags=["me"])

RULES_SUMMARY = [
    {
        "title": "核心玩法",
        "lines": [
            "每个比赛日从当日出赛场次中选一名主选球员；获胜则幸存，输球则出局。",
            "本站得分按存活到的最后一日积分结算；使用复活卡后按折扣公式结算。",
            "同周 ATP / WTA 各可报名一站。",
        ],
    },
    {
        "title": "当前版本",
        "lines": [
            "F6：复活卡代选、本站排行榜、52 周总榜、虚拟钱包（幸存日奖池均分）。",
            "复活须赛中、出局次日窗口内使用；赛事结束后不可复活；每站最多一次。",
        ],
    },
]


def _catch_up_user_entries_task(user_id: int) -> None:
    db = SessionLocal()
    try:
        from app.domain.live_sync import catch_up_user_entries

        catch_up_user_entries(db, user_id)
    finally:
        db.close()


@router.get("/meta/rules-summary")
def rules_summary():
    return RULES_SUMMARY


@router.get("/me")
def me(
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_starter_inventory(db, user)
    db.refresh(user)

    from app.domain.live_sync import (
        current_week_id_set,
        tournament_has_started,
        tournament_is_finished,
    )

    background_tasks.add_task(_catch_up_user_entries_task, user.id)

    entries = list(db.scalars(select(Entry).where(Entry.user_id == user.id)))

    week_ids = current_week_id_set(db)
    alive_raw = [e for e in entries if e.status == "alive"]
    if week_ids:
        alive_raw = [e for e in alive_raw if e.tournament_id in week_ids]
    seen_tour: set[str] = set()
    alive = []
    for e in alive_raw:
        if e.tournament_id in seen_tour:
            continue
        seen_tour.add(e.tournament_id)
        alive.append(e)
    eliminated_raw = [e for e in entries if e.status == "eliminated"]
    rows = []
    for entry in alive + eliminated_raw:
        tour = db.get(Tournament, entry.tournament_id)
        days = sorted(tour.day_rows, key=lambda x: x.t) if tour else None
        row = {
            **entry_to_dict(entry, tour.name if tour else "", days=days),
            "tour": tour.tour if tour else "",
            "tournamentPoints": entry.tournament_points or 0,
            "tournamentPrize": int(float(entry.tournament_prize or 0)),
            "prizeEligible": entry.prize_eligible,
            "startDate": tour.start_date.isoformat() if tour and tour.start_date else "",
            "endDate": tour.end_date.isoformat() if tour and tour.end_date else "",
            "seasonYear": tour.start_date.year if tour and tour.start_date else 0,
            "tournamentFinished": tournament_is_finished(db, tour) if tour else False,
            "tournamentStarted": tournament_has_started(tour) if tour else True,
            "tournamentStatus": (tour.status if tour else "") or "",
        }
        if entry.status == "eliminated" and not entry.revive_used:
            row["revive"] = revive_eligibility(db, entry, user)
        rows.append(row)

    cards = list_user_cards(db, user.id)
    eliminated = [r for r in rows if r["status"] == "eliminated"]
    return {
        "nickname": user.nickname,
        "userId": user.id,
        "role": getattr(user, "role", None) or "player",
        "entry": next((r for r in rows if r["status"] == "alive"), None),
        "entries": [r for r in rows if r["status"] == "alive"],
        "eliminatedEntries": [
            r
            for r in eliminated
            if r.get("tournamentFinished") and r.get("tournamentStarted")
        ],
        "pendingEliminatedEntries": [
            r for r in eliminated if not r.get("tournamentFinished")
        ],
        "wallet": float(user.wallet or 0),
        "reviveCards": cards,
        "reviveCardCount": len([c for c in cards if c["status"] == "available"]),
        "isSimPlayer": str(user.openid or "").startswith("sim-player-"),
    }


@router.get("/rankings/season")
def rank_season(tour: str = "ATP", mode: str = "world", db: Session = Depends(get_db)):
    """世界排名 / 冠军排名（按 ATP / WTA 分线）。mode=world|champion"""
    return season_leaderboard(db, tour=tour, mode=mode)


@router.get("/rankings/season/users/{user_id}")
def rank_season_user(
    user_id: int, tour: str = "ATP", mode: str = "world", db: Session = Depends(get_db)
):
    """单用户世界/冠军排名各站得分明细（按 ATP / WTA 分线）。"""
    detail = user_season_detail(db, user_id, tour=tour, mode=mode)
    if not detail:
        raise HTTPException(status_code=404, detail="用户不存在")
    return detail


@router.get("/rankings/tournament/current")
def rank_current(db: Session = Depends(get_db)):
    """当前 Seed 站（蒙特利尔）本站榜。"""
    return _tournament_rank(db, "t-montreal-1000")


@router.get("/rankings/tournament/{tournament_id}")
def rank_tournament(tournament_id: str, db: Session = Depends(get_db)):
    return _tournament_rank(db, tournament_id)


def _tournament_rank(db: Session, tournament_id: str) -> dict:
    tour = db.get(Tournament, tournament_id)
    if not tour:
        return {"title": "排行榜", "note": "赛事不存在", "rows": []}

    entries = list(
        db.scalars(
            select(Entry).where(
                Entry.tournament_id == tournament_id,
                Entry.status.in_(("alive", "eliminated")),
            )
        )
    )
    rows = []
    day_rows = sorted(tour.day_rows, key=lambda x: x.t) if tour else []
    from app.domain.day_labels import day_label_for

    for e in entries:
        user = db.get(User, e.user_id)
        rows.append(
            {
                "entryId": e.id,
                "nickname": user.nickname if user else f"用户{e.user_id}",
                "status": e.status,
                "dayIndex": e.day_index,
                "dayLabel": day_label_for(day_rows, int(e.day_index or 0)),
                "points": float(e.tournament_points or 0),
                "prize": int(float(e.tournament_prize or 0)),
                "reviveUsed": e.revive_used,
                "draw": e.draw,
            }
        )
    rows.sort(key=lambda r: (-r["points"], 0 if r["status"] == "alive" else 1, r["nickname"]))
    for i, r in enumerate(rows, start=1):
        r["rank"] = i

    return {
        "title": f"{tour.name} · 本站榜",
        "tournamentId": tour.id,
        "note": "按本站积分排序；复活折扣在再次出局后计入。",
        "rows": rows,
    }
