from __future__ import annotations

import math
import time
import uuid
from typing import List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.card_display import REVIVE_ETA, enrich_card_dict
from app.domain.live_sync import tournament_is_finished
from app.domain.match_schedule import next_day_index_for_draw
from app.domain.settlement import _day_points, _player_name, recompute_tournament_prizes
from app.models import ConsumedPlayer, DayResult, Entry, Match, ReviveCard, Tournament, TournamentDay, User

ROUND_ORDER = {
    "R128": 1,
    "R64": 2,
    "R32": 3,
    "R16": 4,
    "QF": 5,
    "SF": 6,
    "F": 7,
}


def card_label(level: int, max_round: str, eta: float | None = None) -> str:
    _ = eta
    return f"{{{level}}}_{{{max_round}}}_{{{REVIVE_ETA}}}"


def parse_tour_level(level: str) -> int:
    digits = "".join(ch for ch in (level or "") if ch.isdigit())
    return int(digits) if digits else 0


def day_round_label(db: Session, tournament_id: str, day_index: int) -> str:
    row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == tournament_id,
            TournamentDay.t == day_index,
        )
    )
    return (row.round_label if row else "R32") or "R32"


def round_allows_card(day_round: str, card_max_round: str) -> bool:
    """卡面 max_round 及更早轮次可用；SF/F 日一律不可用（规则：最高至 QF）。"""
    day_n = ROUND_ORDER.get(day_round.upper(), 99)
    # 硬顶：超过 QF 不可用
    if day_n > ROUND_ORDER["QF"]:
        return False
    max_n = ROUND_ORDER.get(card_max_round.upper(), 0)
    return day_n <= max_n


def grant_revive_card(
    db: Session,
    user_id: int,
    *,
    level: int = 1000,
    max_round: str = "QF",
    eta: float = REVIVE_ETA,
    origin: str = "other",
    origin_ref: Optional[str] = None,
    discipline: str = "singles",
    commit: bool = True,
) -> ReviveCard:
    from app.domain.card_display import normalize_discipline

    eta = REVIVE_ETA
    disc = normalize_discipline(discipline)
    now = int(time.time() * 1000)
    card = ReviveCard(
        id=f"rc-{uuid.uuid4().hex[:10]}",
        user_id=user_id,
        level=level,
        max_round=max_round,
        eta=eta,
        label=card_label(level, max_round, eta),
        status="available",
        origin=(origin or "other"),
        origin_ref=origin_ref,
        created_at_ms=now,
        discipline=disc,
    )
    db.add(card)
    if commit:
        db.commit()
        db.refresh(card)
    else:
        db.flush()
    return card


def tour_level_to_card_level(level: str) -> int:
    """局内赛事 level 字符串 → 复活卡级别数字。"""
    raw = (level or "").strip().upper()
    if "GS" in raw or "GRAND" in raw or "SLAM" in raw:
        return 2000
    n = parse_tour_level(level)
    if n >= 2000:
        return 2000
    if n >= 1000:
        return 1000
    if n >= 500:
        return 500
    return 250


def grant_champion_revive_card(db: Session, entry: Entry) -> Optional[ReviveCard]:
    """单站夺冠（走完最后比赛日）发放同级别 QF 卡；不计入商店年度购买限额。"""
    if not entry or not entry.user_id:
        return None
    exists = db.scalar(
        select(ReviveCard.id).where(
            ReviveCard.user_id == entry.user_id,
            ReviveCard.origin == "champion",
            ReviveCard.origin_ref == entry.id,
        )
    )
    if exists:
        return None
    tour = db.get(Tournament, entry.tournament_id)
    level = tour_level_to_card_level(tour.level if tour else "")
    return grant_revive_card(
        db,
        entry.user_id,
        level=level,
        max_round="QF",
        origin="champion",
        origin_ref=entry.id,
        discipline="singles",
        commit=False,
    )


def ensure_starter_inventory(db: Session, user: User) -> None:
    """规范化钱包字段；新用户不送复活卡。"""
    if user.wallet is None:
        user.wallet = 0
        db.commit()


def list_user_cards(
    db: Session, user_id: int, *, discipline: Optional[str] = None
) -> List[dict]:
    cards = list(db.scalars(select(ReviveCard).where(ReviveCard.user_id == user_id)))
    rows = []
    want = None
    if discipline is not None:
        from app.domain.card_display import normalize_discipline

        want = normalize_discipline(discipline)
    for c in cards:
        disc = getattr(c, "discipline", None) or "singles"
        if want == "doubles" and disc != "doubles":
            continue
        if want == "singles" and disc == "doubles":
            continue
        rows.append(
            enrich_card_dict(
                {
                    "id": c.id,
                    "label": c.label or card_label(c.level, c.max_round, c.eta),
                    "level": c.level,
                    "maxRound": c.max_round,
                    "eta": c.eta,
                    "status": c.status,
                    "usedEntryId": c.used_entry_id,
                    "discipline": disc,
                }
            )
        )
    # 可用优先，单打在前，再按级别
    rows.sort(
        key=lambda x: (
            0 if x.get("status") == "available" else 1,
            0 if x.get("discipline") != "doubles" else 1,
            -int(x.get("level") or 0),
        )
    )
    return rows


def _find_auto_pick(
    db: Session, entry: Entry, day_index: int
) -> Optional[Tuple[Match, str, str, int]]:
    """当天获胜、排名最高（rank 数字最小）、未在消耗池。"""
    from app.domain.players import player_world_rank

    consumed = {
        c.player_id
        for c in db.scalars(select(ConsumedPlayer).where(ConsumedPlayer.entry_id == entry.id))
    }
    matches = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == entry.tournament_id,
                Match.day_index == day_index,
                Match.status == "finished",
            )
        )
    )
    matches = [m for m in matches if (m.discipline or "singles").lower() != "doubles"]
    candidates = []
    for m in matches:
        wid = m.winner_player_id
        if not wid or wid in consumed:
            continue
        name = _player_name(m, wid)
        stored = m.player_a_rank if wid == m.player_a_id else m.player_b_rank
        rank = int(stored or 0) or player_world_rank(wid, name)
        # 无排名时排到最后，避免 0 被当成世界第一
        sort_rank = rank if rank > 0 else 10_000
        candidates.append((m, wid, name, rank if rank > 0 else 0, sort_rank))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[4], x[2]))
    best = candidates[0]
    return best[0], best[1], best[2], best[3]


def revive_eligibility(db: Session, entry: Entry, user: User) -> dict:
    """复活资格。

    口径（与产品确认）：
    - 仅**赛中**可用；赛事已结束不可复活。
    - 出局后须到**次日**（出局日日历日的下一天）才可使用，不是出局当天。
    - 窗口止于**下一比赛日**当日结束前；错过则不可再复活。
    - 出局日已是本站最后比赛日（无后续日）→ 不可复活。
    """
    from datetime import date, timedelta

    tour = db.get(Tournament, entry.tournament_id)
    if not tour:
        return {"ok": False, "reason": "赛事不存在"}
    if entry.status != "eliminated":
        return {"ok": False, "reason": "仅出局后可复活（当前非出局）"}
    if entry.revive_used:
        return {"ok": False, "reason": "本站已使用过复活卡"}

    today = date.today()
    finished = tournament_is_finished(db, tour)
    if finished:
        return {"ok": False, "reason": "赛事已结束，无法复活"}

    day_index = int(entry.day_index or 0)
    day_result = db.scalar(
        select(DayResult).where(
            DayResult.entry_id == entry.id,
            DayResult.day_index == day_index,
            DayResult.outcome == "eliminated",
        )
    )
    if not day_result:
        return {"ok": False, "reason": "无出局日结算记录"}

    # 被迫自杀不可复活（结算文案含该标记）
    msg = (day_result.message or "")
    if "无人可选" in msg or "被迫" in msg:
        return {"ok": False, "reason": "无人可选被迫出局，不可使用复活卡"}

    elim_day_row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == entry.tournament_id,
            TournamentDay.t == day_index,
        )
    )
    next_day_row = db.scalar(
        select(TournamentDay)
        .where(
            TournamentDay.tournament_id == entry.tournament_id,
            TournamentDay.t > day_index,
        )
        .order_by(TournamentDay.t.asc())
        .limit(1)
    )
    if not next_day_row:
        return {"ok": False, "reason": "已无后续比赛日，无法复活"}

    elim_local = elim_day_row.local_date if elim_day_row and elim_day_row.local_date else None
    next_local = next_day_row.local_date if next_day_row.local_date else None
    # 次日窗口：今天 >= 出局日+1 且 今天 <= 下一比赛日
    if elim_local:
        earliest = elim_local + timedelta(days=1)
        if today < earliest:
            return {"ok": False, "reason": "须于出局次日方可使用复活卡"}
    if next_local and today > next_local:
        return {"ok": False, "reason": "复活窗口已过（须在下一比赛日当日或之前使用）"}

    round_label = day_round_label(db, entry.tournament_id, day_index)
    level = parse_tour_level(tour.level)
    cards = list(
        db.scalars(
            select(ReviveCard).where(
                ReviveCard.user_id == user.id,
                ReviveCard.status == "available",
            )
        )
    )
    usable = []
    for c in cards:
        disc = (getattr(c, "discipline", None) or "singles").lower()
        if disc == "doubles":
            continue
        if c.level >= level and round_allows_card(round_label, c.max_round):
            usable.append(c)
    auto = _find_auto_pick(db, entry, day_index)
    return {
        "ok": bool(usable and auto),
        "reason": (
            ""
            if usable and auto
            else (
                "无可用复活卡"
                if not usable
                else "当日无合格代选球员（需有其他完赛胜者且未消耗）"
            )
        ),
        "dayIndex": day_index,
        "roundLabel": round_label,
        "tournamentLevel": level,
        "window": {
            "earliest": (elim_local + timedelta(days=1)).isoformat() if elim_local else "",
            "latest": next_local.isoformat() if next_local else "",
            "nextDayIndex": int(next_day_row.t),
        },
        "usableCards": [
            enrich_card_dict(
                {
                    "id": c.id,
                    "label": c.label,
                    "eta": c.eta,
                    "maxRound": c.max_round,
                    "level": c.level,
                    "discipline": getattr(c, "discipline", None) or "singles",
                }
            )
            for c in usable
        ],
        "autoPick": (
            {
                "matchId": auto[0].id,
                "playerId": auto[1],
                "playerName": auto[2],
                "rank": auto[3],
            }
            if auto
            else None
        ),
    }


def use_revive_card(
    db: Session,
    user: User,
    entry_id: str,
    card_id: Optional[str] = None,
) -> dict:
    entry = db.get(Entry, entry_id)
    if not entry or entry.user_id != user.id:
        raise HTTPException(status_code=404, detail="对局不存在")

    info = revive_eligibility(db, entry, user)
    if not info["ok"]:
        raise HTTPException(status_code=400, detail=info["reason"])

    usable = info["usableCards"]
    chosen = None
    if card_id:
        chosen = next((c for c in usable if c["id"] == card_id), None)
        if not chosen:
            raise HTTPException(status_code=400, detail="该卡不可用于本站本轮")
    else:
        # 默认级别最高的一张
        chosen = sorted(usable, key=lambda c: -c["level"])[0]

    card = db.get(ReviveCard, chosen["id"])
    auto = info["autoPick"]
    day_index = info["dayIndex"]
    now = int(time.time() * 1000)

    day_result = db.scalar(
        select(DayResult).where(DayResult.entry_id == entry.id, DayResult.day_index == day_index)
    )
    assert day_result

    # 消耗卡
    card.status = "used"
    card.used_entry_id = entry.id
    card.used_at_ms = now

    # 代选球员入池
    already = db.scalar(
        select(ConsumedPlayer).where(
            ConsumedPlayer.entry_id == entry.id,
            ConsumedPlayer.player_id == auto["playerId"],
        )
    )
    if not already:
        db.add(
            ConsumedPlayer(
                entry_id=entry.id,
                player_id=auto["playerId"],
                player_name=auto["playerName"],
                note=f"第 {day_index} 日复活代选消耗",
            )
        )

    points = _day_points(db, entry.tournament_id, day_index)
    day_result.outcome = "revived"
    day_result.effective_match_id = auto["matchId"]
    day_result.effective_player_id = auto["playerId"]
    day_result.effective_player_name = auto["playerName"]
    day_result.points = points
    from app.domain.card_display import card_title_zh

    title = card_title_zh(int(card.level), str(card.max_round or "QF"))
    day_result.message = (
        f"使用 {title} 复活：代选 {auto['playerName']}（R{auto['rank']}）幸存第 {day_index} 日"
    )
    day_result.settled_at_ms = now
    day_result.source = "revive"

    entry.status = "alive"
    entry.revive_used = True
    entry.revive_eta = REVIVE_ETA
    entry.revive_out_day = int(day_index)
    entry.prize_eligible = False  # 复活后本站不再分奖金
    entry.tournament_points = points  # 暂记存活日分；最终出局再按折扣结算

    next_day = next_day_index_for_draw(
        db,
        entry.tournament_id,
        int(day_index),
        draw=entry.draw or "main",
    )
    if next_day is not None:
        entry.day_index = int(next_day)

    recompute_tournament_prizes(db, entry.tournament_id)
    db.commit()
    return {
        "ok": True,
        "entryId": entry.id,
        "cardId": card.id,
        "cardLabel": card.label,
        "autoPick": auto,
        "dayIndex": day_index,
        "message": day_result.message,
        "tournamentPoints": entry.tournament_points,
        "tournamentPrize": int(float(entry.tournament_prize or 0)),
    }
