"""正式管理 API（仅 role=admin）。供 apps/admin 使用。"""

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
from app.domain.entry_ops import (
    admin_register_user,
    apply_allocation,
    list_slots,
    preview_allocation,
    registration_board,
)
from app.domain.revive import list_user_cards
from app.models import (
    CalendarSlot,
    DailyPick,
    DayResult,
    Entry,
    Match,
    Tournament,
    TournamentDay,
    User,
)
from app.serializers import entry_to_dict, tournament_to_dict, user_to_dict

router = APIRouter(prefix="/admin", tags=["admin"])


def _match_player_name(db: Session, match_id: Optional[str], player_id: Optional[str]) -> str:
    if not match_id or not player_id:
        return ""
    m = db.get(Match, match_id)
    if not m:
        return player_id
    if m.player_a_id == player_id:
        return m.player_a_name or player_id
    if m.player_b_id == player_id:
        return m.player_b_name or player_id
    return player_id


class PatchUserBody(BaseModel):
    nickname: Optional[str] = None
    wallet: Optional[float] = None
    role: Optional[str] = None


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
    startFromQual: bool = False


class AllocateBody(BaseModel):
    dryRun: bool = False
    force: bool = False


class CloseRegistrationBody(BaseModel):
    allocate: bool = True
    tours: List[str] = Field(default_factory=lambda: ["ATP", "WTA"])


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
        picks = list(
            db.scalars(
                select(DailyPick)
                .where(DailyPick.entry_id == e.id)
                .order_by(DailyPick.day_index.asc())
            )
        )
        results = {
            r.day_index: r
            for r in db.scalars(select(DayResult).where(DayResult.entry_id == e.id))
        }
        pick_rows = []
        for p in picks:
            r = results.get(p.day_index)
            pick_rows.append(
                {
                    "dayIndex": p.day_index,
                    "mainPlayerId": p.main_player_id,
                    "mainPlayerName": _match_player_name(db, p.main_match_id, p.main_player_id),
                    "altPlayerId": p.alt_player_id,
                    "altPlayerName": _match_player_name(db, p.alt_match_id, p.alt_player_id),
                    "locked": bool(p.locked),
                    "outcome": r.outcome if r else "",
                    "effectivePlayerName": (r.effective_player_name if r else "") or "",
                }
            )
        entry_rows.append(
            {
                **entry_to_dict(e, t.name if t else ""),
                "tour": t.tour if t else "",
                "picks": pick_rows,
            }
        )
    return {
        "user": user_to_dict(user),
        "entries": entry_rows,
        "reviveCards": list_user_cards(db, user.id),
    }


@router.get("/picks")
def admin_list_picks(
    tournamentId: Optional[str] = Query(default=None),
    userId: Optional[int] = Query(default=None),
    slotId: Optional[str] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """全站选人总览：主选 / 备选 / 锁定 / 结算结果。"""
    _ = admin
    entry_q = select(Entry)
    if userId is not None:
        entry_q = entry_q.where(Entry.user_id == userId)
    if tournamentId:
        entry_q = entry_q.where(Entry.tournament_id == tournamentId)
    elif slotId:
        tour_ids = list(
            db.scalars(select(Tournament.id).where(Tournament.slot_id == slotId))
        )
        if not tour_ids:
            return {"picks": [], "total": 0}
        entry_q = entry_q.where(Entry.tournament_id.in_(tour_ids))
    entries = list(db.scalars(entry_q.order_by(Entry.id.asc()).limit(limit)))
    if not entries:
        return {"picks": [], "total": 0}

    entry_ids = [e.id for e in entries]
    users = {
        u.id: u
        for u in db.scalars(
            select(User).where(User.id.in_({e.user_id for e in entries}))
        )
    }
    tours = {
        t.id: t
        for t in db.scalars(
            select(Tournament).where(Tournament.id.in_({e.tournament_id for e in entries}))
        )
    }
    picks = list(
        db.scalars(
            select(DailyPick)
            .where(DailyPick.entry_id.in_(entry_ids))
            .order_by(DailyPick.entry_id.asc(), DailyPick.day_index.asc())
        )
    )
    results = {
        (r.entry_id, r.day_index): r
        for r in db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids)))
    }
    entry_by_id = {e.id: e for e in entries}
    rows = []
    for p in picks:
        e = entry_by_id.get(p.entry_id)
        if not e:
            continue
        u = users.get(e.user_id)
        t = tours.get(e.tournament_id)
        r = results.get((p.entry_id, p.day_index))
        rows.append(
            {
                "entryId": e.id,
                "userId": e.user_id,
                "nickname": u.nickname if u else f"用户{e.user_id}",
                "tournamentId": e.tournament_id,
                "tournamentName": t.name if t else e.tournament_id,
                "tour": t.tour if t else "",
                "entryStatus": e.status,
                "dayIndex": p.day_index,
                "mainPlayerId": p.main_player_id,
                "mainPlayerName": _match_player_name(db, p.main_match_id, p.main_player_id),
                "altPlayerId": p.alt_player_id or "",
                "altPlayerName": _match_player_name(db, p.alt_match_id, p.alt_player_id),
                "locked": bool(p.locked),
                "submittedAtMs": int(p.submitted_at_ms or 0),
                "outcome": r.outcome if r else "",
                "effectivePlayerName": (r.effective_player_name if r else "") or "",
                "points": float(r.points) if r else None,
            }
        )
    return {"picks": rows, "total": len(rows)}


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
        return apply_allocation(
            db, slot_id, tour.upper(), dry_run=body.dryRun, force=body.force
        )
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
        return apply_allocation(db, slot_id, tour.upper(), dry_run=True, force=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/slots/{slot_id}/close-registration")
def admin_close_registration(
    slot_id: str,
    body: CloseRegistrationBody,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """结束该时段报名；可选立刻对 ATP/WTA 强制执行调剂。"""
    _ = admin
    slot = db.get(CalendarSlot, slot_id)
    if not slot:
        raise HTTPException(status_code=404, detail="赛历时段不存在")
    slot.registration_closed = True
    db.commit()

    allocations = []
    if body.allocate:
        for raw in body.tours or ["ATP", "WTA"]:
            line = (raw or "").upper()
            if line not in ("ATP", "WTA"):
                allocations.append({"tour": raw, "ok": False, "reason": "tour 须为 ATP 或 WTA"})
                continue
            try:
                payload = apply_allocation(db, slot_id, line, dry_run=False, force=True)
                allocations.append(
                    {
                        "tour": line,
                        "ok": True,
                        "n": payload.get("n"),
                        "applied": len(payload.get("applied") or []),
                    }
                )
            except ValueError as exc:
                allocations.append({"tour": line, "ok": False, "reason": str(exc)})

    return {
        "ok": True,
        "slotId": slot_id,
        "registrationClosed": True,
        "allocations": allocations,
    }


@router.post("/slots/{slot_id}/open-registration")
def admin_open_registration(
    slot_id: str,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """重新开放该时段报名（不撤销已执行的调剂结果）。"""
    _ = admin
    slot = db.get(CalendarSlot, slot_id)
    if not slot:
        raise HTTPException(status_code=404, detail="赛历时段不存在")
    slot.registration_closed = False
    db.commit()
    return {"ok": True, "slotId": slot_id, "registrationClosed": False}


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
            start_from_qual=body.startFromQual,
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
            "startFromQual": bool(getattr(entry, "start_from_qual", False)),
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
                "startFromQual": bool(getattr(e, "start_from_qual", False)),
                "originalTournamentId": getattr(e, "original_tournament_id", None)
                or e.tournament_id,
            }
        )
    return {"tournamentId": tournament_id, "entries": rows}
