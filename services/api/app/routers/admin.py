"""正式管理 API（仅 role=admin）。与玩家小程序分离，供 apps/admin 使用。"""

from __future__ import annotations

import json
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.db import get_db
from app.core.security import get_admin_user
from app.domain.card_display import enrich_card_dict
from app.domain.entry_ops import (
    admin_register_user,
    apply_allocation,
    list_slots,
    preview_allocation,
    registration_board,
)
from app.domain.revive import card_label, grant_revive_card, list_user_cards
from app.models import CalendarSlot, Entry, Match, ReviveCard, Tournament, TournamentDay, User
from app.serializers import entry_to_dict, tournament_to_dict, user_to_dict

router = APIRouter(prefix="/admin", tags=["admin"])


class PatchUserBody(BaseModel):
    nickname: Optional[str] = None
    wallet: Optional[float] = None
    role: Optional[str] = None


class GrantCardBody(BaseModel):
    level: int = 1000
    maxRound: str = "QF"
    eta: float = Field(default=0.8, ge=0.8, le=0.8)


class DayRowBody(BaseModel):
    t: int
    date: Optional[str] = None
    roundLabel: Optional[str] = None
    S: Optional[int] = None
    P: Optional[int] = None
    note: Optional[str] = None


class UpdateDaysBody(BaseModel):
    days: List[DayRowBody]


class ForceEntryStatusBody(BaseModel):
    status: str = Field(description="alive | eliminated | withdrawn")


class AdminRegisterBody(BaseModel):
    userId: int
    tournamentId: str
    acceptReassign: bool = True


class AllocateBody(BaseModel):
    dryRun: bool = False


@router.get("/overview")
def admin_overview(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    _ = admin
    user_n = db.scalar(select(func.count()).select_from(User)) or 0
    admin_n = db.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
    tours = list(db.scalars(select(Tournament).order_by(Tournament.start_date.asc())))
    alive = db.scalar(select(func.count()).select_from(Entry).where(Entry.status == "alive")) or 0
    return {
        "users": int(user_n),
        "admins": int(admin_n),
        "aliveEntries": int(alive),
        "tournaments": [
            {
                "id": t.id,
                "name": t.name,
                "tour": t.tour,
                "level": t.level,
                "status": t.status,
                "entryCount": t.entry_count,
            }
            for t in tours
        ],
    }


@router.get("/users")
def list_users(
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    filters = []
    if q:
        like = f"%{q}%"
        filters.append(or_(User.nickname.ilike(like), User.openid.ilike(like)))
    count_stmt = select(func.count()).select_from(User)
    stmt = select(User).order_by(User.id.asc())
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)
    total = db.scalar(count_stmt) or 0
    rows = list(db.scalars(stmt.offset(offset).limit(limit)))
    return {
        "total": int(total),
        "users": [user_to_dict(u) for u in rows],
    }


@router.get("/users/{user_id}")
def get_user(user_id: int, admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    _ = admin
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    entries = list(db.scalars(select(Entry).where(Entry.user_id == user.id)))
    entry_rows = []
    for e in entries:
        t = db.get(Tournament, e.tournament_id)
        entry_rows.append(
            {
                **entry_to_dict(e, t.name if t else ""),
                "tour": t.tour if t else "",
            }
        )
    return {
        "user": user_to_dict(user),
        "entries": entry_rows,
        "reviveCards": list_user_cards(db, user.id),
    }


@router.patch("/users/{user_id}")
def patch_user(
    user_id: int,
    body: PatchUserBody,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if body.nickname is not None:
        user.nickname = body.nickname.strip() or user.nickname
    if body.wallet is not None:
        if body.wallet < 0:
            raise HTTPException(status_code=400, detail="钱包不能为负")
        user.wallet = float(body.wallet)
    if body.role is not None:
        if body.role not in ("player", "admin"):
            raise HTTPException(status_code=400, detail="role 仅支持 player|admin")
        if user.id == admin.id and body.role != "admin":
            raise HTTPException(status_code=400, detail="不能取消自己的管理员身份")
        # 至少保留一名 admin
        if body.role != "admin" and (getattr(user, "role", None) or "player") == "admin":
            other = db.scalar(
                select(User.id).where(User.role == "admin", User.id != user.id).limit(1)
            )
            if not other:
                raise HTTPException(status_code=400, detail="系统至少需要一名管理员")
        user.role = body.role
    db.commit()
    db.refresh(user)
    return {"ok": True, "user": user_to_dict(user)}


@router.post("/users/{user_id}/revive-cards")
def admin_grant_card_to_user(
    user_id: int,
    body: GrantCardBody,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    card = grant_revive_card(
        db, user.id, level=body.level, max_round=body.maxRound, eta=body.eta
    )
    return {
        "ok": True,
        "card": enrich_card_dict(
            {
                "id": card.id,
                "label": card.label or card_label(card.level, card.max_round, card.eta),
                "level": card.level,
                "maxRound": card.max_round,
                "eta": card.eta,
                "status": card.status,
            }
        ),
    }


@router.post("/users/{user_id}/entries/{entry_id}/force-status")
def force_entry_status(
    user_id: int,
    entry_id: str,
    body: ForceEntryStatusBody,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    if body.status not in ("alive", "eliminated", "withdrawn"):
        raise HTTPException(status_code=400, detail="status 非法")
    entry = db.get(Entry, entry_id)
    if not entry or entry.user_id != user_id:
        raise HTTPException(status_code=404, detail="对局不存在")
    entry.status = body.status
    db.commit()
    t = db.get(Tournament, entry.tournament_id)
    return {"ok": True, "entry": entry_to_dict(entry, t.name if t else "")}


@router.get("/tournaments")
def list_tournaments(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    _ = admin
    tours = list(
        db.scalars(
            select(Tournament)
            .options(selectinload(Tournament.day_rows))
            .order_by(Tournament.start_date.asc())
        )
    )
    return {"tournaments": [tournament_to_dict(t) for t in tours]}


@router.get("/tournaments/{tournament_id}")
def get_tournament(
    tournament_id: str,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    t = db.scalar(
        select(Tournament)
        .where(Tournament.id == tournament_id)
        .options(selectinload(Tournament.day_rows))
    )
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")
    alive = db.scalar(
        select(func.count())
        .select_from(Entry)
        .where(Entry.tournament_id == tournament_id, Entry.status == "alive")
    ) or 0
    eliminated = db.scalar(
        select(func.count())
        .select_from(Entry)
        .where(Entry.tournament_id == tournament_id, Entry.status == "eliminated")
    ) or 0
    matches = list(
        db.scalars(
            select(Match)
            .where(Match.tournament_id == tournament_id)
            .order_by(Match.day_index.asc(), Match.id.asc())
        )
    )
    unfinished = sum(1 for m in matches if m.status != "finished")
    return {
        "tournament": tournament_to_dict(t),
        "stats": {
            "alive": int(alive),
            "eliminated": int(eliminated),
            "matches": len(matches),
            "unfinishedMatches": unfinished,
        },
        "matches": [
            {
                "id": m.id,
                "dayIndex": m.day_index,
                "court": m.court,
                "status": m.status,
                "startHint": m.start_hint,
                "scoreText": m.score_text or "",
                "playerA": {"id": m.player_a_id, "name": m.player_a_name, "rank": m.player_a_rank},
                "playerB": {"id": m.player_b_id, "name": m.player_b_name, "rank": m.player_b_rank},
                "winnerPlayerId": m.winner_player_id,
                "source": m.source,
            }
            for m in matches
        ],
    }


@router.put("/tournaments/{tournament_id}/days")
def update_tournament_days(
    tournament_id: str,
    body: UpdateDaysBody,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    t = db.scalar(
        select(Tournament)
        .where(Tournament.id == tournament_id)
        .options(selectinload(Tournament.day_rows))
    )
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")
    by_t = {d.t: d for d in t.day_rows}
    for row in body.days:
        day = by_t.get(row.t)
        if not day:
            if not row.date:
                raise HTTPException(status_code=400, detail=f"新建第 {row.t} 日须提供 date")
            day = TournamentDay(
                tournament_id=t.id,
                t=row.t,
                local_date=date.fromisoformat(row.date),
                round_label=row.roundLabel or f"D{row.t}",
                s_points=int(row.S or 0),
                p_prize=int(row.P or 0),
                note=row.note or "",
            )
            db.add(day)
            by_t[row.t] = day
            continue
        if row.date is not None:
            day.local_date = date.fromisoformat(row.date)
        if row.roundLabel is not None:
            day.round_label = row.roundLabel
        if row.S is not None:
            day.s_points = int(row.S)
        if row.P is not None:
            day.p_prize = int(row.P)
        if row.note is not None:
            day.note = row.note

    # 同步 ladder：index = day.t
    max_t = max(by_t.keys()) if by_t else 0
    score = [0] * (max_t + 1)
    prize = [0] * (max_t + 1)
    for d in by_t.values():
        if 0 <= d.t < len(score):
            score[d.t] = int(d.s_points or 0)
            prize[d.t] = int(d.p_prize or 0)
    t.score_ladder_json = json.dumps(score)
    t.prize_ladder_json = json.dumps(prize)
    t.days = max_t
    db.commit()
    db.refresh(t)
    t = db.scalar(
        select(Tournament)
        .where(Tournament.id == tournament_id)
        .options(selectinload(Tournament.day_rows))
    )
    return {"ok": True, "tournament": tournament_to_dict(t)}


@router.get("/slots")
def admin_list_slots(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    _ = admin
    return {"slots": list_slots(db)}


@router.get("/slots/{slot_id}/registration")
def admin_registration_board(
    slot_id: str,
    tour: str = Query(default="ATP"),
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    if tour.upper() not in ("ATP", "WTA"):
        raise HTTPException(status_code=400, detail="tour 须为 ATP 或 WTA")
    slot = db.get(CalendarSlot, slot_id)
    if not slot:
        raise HTTPException(status_code=404, detail="赛历时段不存在")
    return registration_board(db, slot_id, tour.upper())


@router.post("/slots/{slot_id}/allocate")
def admin_allocate(
    slot_id: str,
    body: AllocateBody,
    tour: str = Query(default="ATP"),
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    if tour.upper() not in ("ATP", "WTA"):
        raise HTTPException(status_code=400, detail="tour 须为 ATP 或 WTA")
    if not db.get(CalendarSlot, slot_id):
        raise HTTPException(status_code=404, detail="赛历时段不存在")
    try:
        return apply_allocation(db, slot_id, tour.upper(), dry_run=body.dryRun)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/slots/{slot_id}/allocate/preview")
def admin_allocate_preview(
    slot_id: str,
    tour: str = Query(default="ATP"),
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    if tour.upper() not in ("ATP", "WTA"):
        raise HTTPException(status_code=400, detail="tour 须为 ATP 或 WTA")
    if not db.get(CalendarSlot, slot_id):
        raise HTTPException(status_code=404, detail="赛历时段不存在")
    try:
        return apply_allocation(db, slot_id, tour.upper(), dry_run=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/entries/register")
def admin_register(
    body: AdminRegisterBody,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    try:
        entry, message = admin_register_user(
            db,
            user_id=body.userId,
            tournament_id=body.tournamentId,
            accept_reassign=body.acceptReassign,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    tour = db.get(Tournament, entry.tournament_id)
    return {
        "ok": True,
        "message": message,
        "entry": {
            **entry_to_dict(entry, tour.name if tour else ""),
            "tour": tour.tour if tour else "",
            "acceptReassign": entry.accept_reassign,
        },
    }


@router.get("/tournaments/{tournament_id}/entries")
def admin_tournament_entries(
    tournament_id: str,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = admin
    t = db.get(Tournament, tournament_id)
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")
    entries = list(
        db.scalars(
            select(Entry)
            .where(Entry.tournament_id == tournament_id)
            .order_by(Entry.id.asc())
        )
    )
    rows = []
    for e in entries:
        u = db.get(User, e.user_id)
        rows.append(
            {
                **entry_to_dict(e, t.name),
                "nickname": u.nickname if u else f"用户{e.user_id}",
                "userId": e.user_id,
                "acceptReassign": e.accept_reassign,
                "originalTournamentId": getattr(e, "original_tournament_id", None)
                or e.tournament_id,
            }
        )
    return {"tournamentId": tournament_id, "entries": rows}
