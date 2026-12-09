"""双打复活：与单打分轨（DoublesEntry.revive_used），卡池共用。"""

from __future__ import annotations

import time
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.doubles_settlement import (
    doubles_day_points,
    next_doubles_day,
    recompute_doubles_prizes,
)
from app.domain.revive import REVIVE_ETA, list_user_cards
from app.models import (
    DoublesConsumedTeam,
    DoublesDayResult,
    DoublesEntry,
    Match,
    Tournament,
    User,
)


def _auto_pick_doubles_team(db: Session, de: DoublesEntry, day_index: int) -> Optional[dict]:
    matches = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == de.tournament_id,
                Match.discipline == "doubles",
                Match.day_index == day_index,
                Match.status == "finished",
            )
        )
    )
    consumed = {
        c.team_id
        for c in db.scalars(
            select(DoublesConsumedTeam).where(DoublesConsumedTeam.doubles_entry_id == de.id)
        )
    }
    candidates = []
    for m in matches:
        winner = m.winner_team_id or ""
        if not winner or winner in consumed:
            continue
        rank = 0
        if winner == m.team_a_id:
            rank = int(m.player_a_rank or 0)
            name = f"{m.player_a_name}" + (f" / {m.player_a2_name}" if m.player_a2_name else "")
        else:
            rank = int(m.player_b_rank or 0)
            name = f"{m.player_b_name}" + (f" / {m.player_b2_name}" if m.player_b2_name else "")
        candidates.append(
            {
                "matchId": m.id,
                "teamId": winner,
                "teamName": name,
                "rank": rank or 9999,
            }
        )
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x["rank"], x["teamId"]))
    return candidates[0]


def doubles_revive_eligibility(db: Session, de: DoublesEntry, user: User) -> dict:
    if de.user_id != user.id:
        return {"ok": False, "reason": "对局不属于当前用户"}
    if de.status != "paired":
        return {"ok": False, "reason": "尚未完成双打配对"}
    if de.play_status != "eliminated":
        return {"ok": False, "reason": "仅出局后可复活"}
    if de.revive_used:
        return {"ok": False, "reason": "本站双打已使用过复活卡"}
    last = db.scalar(
        select(DoublesDayResult)
        .where(
            DoublesDayResult.doubles_entry_id == de.id,
            DoublesDayResult.outcome == "eliminated",
        )
        .order_by(DoublesDayResult.day_index.desc())
    )
    if not last:
        return {"ok": False, "reason": "无出局记录"}
    if "无人可选" in (last.message or ""):
        return {"ok": False, "reason": "被迫自杀不可复活"}
    day_index = int(last.day_index)
    nxt = next_doubles_day(db, de.tournament_id, day_index)
    if nxt is None:
        return {"ok": False, "reason": "已无后续比赛日"}
    auto = _auto_pick_doubles_team(db, de, day_index)
    if not auto:
        return {"ok": False, "reason": "出局当日无合格代选组合"}
    tour = db.get(Tournament, de.tournament_id)
    from app.domain.revive import tour_level_to_card_level

    tour_level = tour_level_to_card_level(tour.level if tour else "")
    cards = list_user_cards(db, user.id, discipline="doubles")
    # 卡面级别为可用上限：赛事级别数字 ≤ 卡级别；仅双打卡
    usable = [
        c
        for c in cards
        if c.get("status") in ("available", "unused")
        and int(c.get("level") or 0) >= int(tour_level)
    ]
    if not usable:
        return {"ok": False, "reason": "无可用复活卡", "dayIndex": day_index, "autoPick": auto}
    return {
        "ok": True,
        "reason": "",
        "dayIndex": day_index,
        "autoPick": auto,
        "usableCards": usable,
        "tournamentLevel": tour_level,
    }


def use_doubles_revive_card(
    db: Session,
    user: User,
    doubles_entry_id: str,
    card_id: Optional[str] = None,
) -> dict:
    de = db.get(DoublesEntry, doubles_entry_id)
    if not de or de.user_id != user.id:
        raise HTTPException(status_code=404, detail="双打对局不存在")
    info = doubles_revive_eligibility(db, de, user)
    if not info["ok"]:
        raise HTTPException(status_code=400, detail=info["reason"])
    usable = info["usableCards"]
    chosen = None
    if card_id:
        chosen = next((c for c in usable if c["id"] == card_id), None)
        if not chosen:
            raise HTTPException(status_code=400, detail="该卡不可用于本站双打")
    else:
        chosen = sorted(usable, key=lambda c: -int(c["level"]))[0]
    from app.models import ReviveCard

    card = db.get(ReviveCard, chosen["id"])
    auto = info["autoPick"]
    day_index = info["dayIndex"]
    now = int(time.time() * 1000)
    day_result = db.scalar(
        select(DoublesDayResult).where(
            DoublesDayResult.doubles_entry_id == de.id,
            DoublesDayResult.day_index == day_index,
        )
    )
    if not day_result:
        raise HTTPException(status_code=400, detail="无出局日结果")

    card.status = "used"
    card.used_entry_id = de.id
    card.used_at_ms = now

    already = db.scalar(
        select(DoublesConsumedTeam).where(
            DoublesConsumedTeam.doubles_entry_id == de.id,
            DoublesConsumedTeam.team_id == auto["teamId"],
        )
    )
    if not already:
        db.add(
            DoublesConsumedTeam(
                doubles_entry_id=de.id,
                team_id=auto["teamId"],
                team_name=auto["teamName"],
                note=f"第 {day_index} 日双打复活代选",
            )
        )

    points = doubles_day_points(db, de.tournament_id, day_index)
    day_result.outcome = "revived"
    day_result.effective_match_id = auto["matchId"]
    day_result.effective_team_id = auto["teamId"]
    day_result.effective_team_name = auto["teamName"]
    day_result.coeff = 1.0
    day_result.personal_points = points
    day_result.coeff_points = points
    day_result.message = f"双打复活：代选 {auto['teamName']} 幸存第 {day_index} 日"
    day_result.settled_at_ms = now

    de.play_status = "alive"
    de.revive_used = True
    de.revive_eta = REVIVE_ETA
    de.revive_out_day = int(day_index)
    de.prize_eligible = False
    de.personal_points = points
    de.coeff_points = points
    nxt = next_doubles_day(db, de.tournament_id, day_index)
    if nxt is not None:
        de.day_index = int(nxt)
    recompute_doubles_prizes(db, de.tournament_id)
    db.commit()
    return {
        "ok": True,
        "doublesEntryId": de.id,
        "cardId": card.id,
        "autoPick": auto,
        "dayIndex": day_index,
        "message": day_result.message,
    }
