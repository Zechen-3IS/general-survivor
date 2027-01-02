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
from app.domain.day_labels import day_label_for
from app.domain.entry_ops import (
    admin_register_user,
    apply_allocation,
    list_slots,
    preview_allocation,
    registration_board,
)
from app.domain.live_sync import format_cn_date, format_start_texts, match_local_date
from app.domain.match_schedule import infer_match_round_label, is_qual_match_row
from app.domain.official_ladder import is_qual_round_label
from app.domain.doubles_settlement import _team_label
from app.domain.revive import list_user_cards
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


def _match_team_name(
    match: Optional[Match],
    team_id: Optional[str],
    *,
    db: Optional[Session] = None,
    match_id: Optional[str] = None,
) -> str:
    if not team_id:
        return ""
    m = match
    if m is None and db is not None and match_id:
        m = db.get(Match, match_id)
    if m is None:
        return team_id
    return _team_label(m, team_id) or team_id


def _partner_nickname(
    db: Session,
    *,
    entry: DoublesEntry,
    pick: Optional[DoublesDailyPick] = None,
) -> str:
    uid = entry.partner_user_id
    if not uid and pick is not None:
        uid = pick.partner_user_id
    if uid is None or uid == 0:
        return ""
    if int(uid) < 0:
        return "随机配对"
    u = db.get(User, int(uid))
    return u.nickname if u else f"用户{uid}"


def _doubles_pick_meta(
    *,
    match: Optional[Match],
    days: List[TournamentDay],
    day_index: int,
) -> dict:
    day = None
    if match is not None:
        from app.domain.doubles_segments import segment_label_for_matches

        payload = admin_match_dict(match, None)
        label = segment_label_for_matches([match], all_matches=None) or payload["roundLabel"]
        return {
            "draw": "main",
            "drawLabel": "正赛",
            "isQualifying": False,
            "roundLabel": label,
            "dateLabel": "",
            "dayLabel": label or "双打",
            "discipline": "doubles",
            "disciplineLabel": "双打",
        }
    label = day_label_for(days, day_index) if days else f"D{day_index}"
    local = None
    if days:
        hit = next((d for d in days if int(d.t) == int(day_index)), None)
        if hit is not None:
            local = hit.local_date
    return {
        "draw": "main",
        "drawLabel": "正赛",
        "isQualifying": False,
        "roundLabel": "",
        "dateLabel": format_cn_date(local) if local else "",
        "dayLabel": label,
        "discipline": "doubles",
        "disciplineLabel": "双打",
    }


def _doubles_entry_status(entry: DoublesEntry) -> str:
    if (entry.status or "") == "paired":
        return entry.play_status or "alive"
    return entry.status or ""


def _doubles_pick_row(
    db: Session,
    *,
    entry: DoublesEntry,
    pick: DoublesDailyPick,
    user: Optional[User],
    tour: Optional[Tournament],
    match: Optional[Match],
    result: Optional[DoublesDayResult],
) -> dict:
    days = list(tour.day_rows) if tour is not None else []
    meta = _doubles_pick_meta(match=match, days=days, day_index=int(pick.day_index or 0))
    main_name = _match_team_name(match, pick.main_team_id, db=db, match_id=pick.main_match_id)
    alt_name = _match_team_name(
        None, pick.alt_team_id, db=db, match_id=pick.alt_match_id
    )
    partner = _partner_nickname(db, entry=entry, pick=pick)
    return {
        "entryId": entry.id,
        "userId": entry.user_id,
        "nickname": user.nickname if user else f"用户{entry.user_id}",
        "tournamentId": entry.tournament_id,
        "tournamentName": tour.name if tour else entry.tournament_id,
        "tour": tour.tour if tour else "",
        "entryStatus": _doubles_entry_status(entry),
        "entryDraw": "main",
        "pairStatus": entry.status or "",
        "partnerUserId": entry.partner_user_id or pick.partner_user_id,
        "partnerNickname": partner,
        "dayIndex": pick.day_index,
        **meta,
        "mainPlayerId": pick.main_team_id,
        "mainPlayerName": main_name,
        "altPlayerId": pick.alt_team_id or "",
        "altPlayerName": alt_name,
        "locked": bool(pick.locked),
        "submittedAtMs": int(pick.submitted_at_ms or 0),
        "outcome": result.outcome if result else "",
        "effectivePlayerName": (result.effective_team_name if result else "") or "",
        "points": float(result.personal_points) if result else None,
    }


def _days_by_index(days: List[TournamentDay]) -> dict:
    return {int(d.t): d for d in days}


def _round_from_match_id(match_id: str) -> str:
    mid = (match_id or "").upper()
    for token in ("R128", "R64", "R32", "R16", "QF", "SF"):
        if f"-{token}-" in mid or mid.endswith(f"-{token}"):
            return token
    if mid.endswith("-F") or "-F-" in mid:
        return "F"
    return ""


def admin_match_dict(m: Match, day: Optional[TournamentDay] = None) -> dict:
    """管理台场次：标出资格赛/正赛、轮次与日期。"""
    is_q = is_qual_match_row(m)
    day_round = (getattr(day, "round_label", None) or "") if day else ""
    if not is_q and is_qual_round_label(day_round):
        day_round = _round_from_match_id(m.id)
    local = match_local_date(m)
    if local is None and day is not None:
        local = getattr(day, "local_date", None)
    unix = int((getattr(m, "start_at_ms", 0) or 0) / 1000) or None
    from app.domain.venue_tz import tz_for_match

    times = format_start_texts(unix, tz_for_match(m))
    disc = (getattr(m, "discipline", None) or "singles").lower()
    return {
        "id": m.id,
        "dayIndex": m.day_index,
        "court": m.court,
        "status": m.status,
        "startHint": m.start_hint,
        "scoreText": m.score_text or "",
        "playerA": {"id": m.player_a_id, "name": m.player_a_name, "rank": m.player_a_rank},
        "playerB": {"id": m.player_b_id, "name": m.player_b_name, "rank": m.player_b_rank},
        "playerA2": {
            "id": getattr(m, "player_a2_id", None) or "",
            "name": getattr(m, "player_a2_name", None) or "",
        },
        "playerB2": {
            "id": getattr(m, "player_b2_id", None) or "",
            "name": getattr(m, "player_b2_name", None) or "",
        },
        "winnerPlayerId": m.winner_player_id,
        "source": m.source,
        "discipline": disc,
        "disciplineLabel": "双打" if disc == "doubles" else "单打",
        "isQualifying": is_q,
        "draw": "qual" if is_q else "main",
        "drawLabel": "资格赛" if is_q else "正赛",
        "roundLabel": infer_match_round_label(m, day_round),
        "date": local.isoformat() if local else "",
        "dateLabel": format_cn_date(local) if local else "",
        "startAtLocal": times.get("startAtLocal") or "",
    }


def _pick_draw_meta(
    *,
    entry: Entry,
    match: Optional[Match],
    days: List[TournamentDay],
) -> dict:
    day = None
    if match is not None:
        day = next((d for d in days if int(d.t) == int(match.day_index or 0)), None)
        payload = admin_match_dict(match, day)
        return {
            "draw": payload["draw"],
            "drawLabel": payload["drawLabel"],
            "isQualifying": payload["isQualifying"],
            "roundLabel": payload["roundLabel"],
            "dateLabel": payload["dateLabel"],
            "dayLabel": payload["drawLabel"],
            "disciplineLabel": payload["disciplineLabel"],
        }
    draw = (entry.draw or "main").lower()
    is_q = draw in ("qual", "qualifying")
    day_index = int(getattr(entry, "day_index", 0) or 0)
    label = day_label_for(days, day_index) if days else f"D{day_index}"
    local = None
    if days:
        hit = next((d for d in days if int(d.t) == day_index), None)
        if hit is not None:
            local = hit.local_date
    return {
        "draw": "qual" if is_q else "main",
        "drawLabel": "资格赛" if is_q else "正赛",
        "isQualifying": is_q,
        "roundLabel": "",
        "dateLabel": format_cn_date(local) if local else "",
        "dayLabel": label,
        "disciplineLabel": "单打",
    }


def _annotate_day_timeline(timeline: list, matches: List[Match]) -> list:
    by_day: dict = {}
    for m in matches:
        by_day.setdefault(int(m.day_index or 0), []).append(m)
    out = []
    for row in timeline:
        day_matches = by_day.get(int(row.get("t") or 0), [])
        qual_n = sum(1 for m in day_matches if is_qual_match_row(m))
        main_n = len(day_matches) - qual_n
        if qual_n and main_n:
            kind, label = "mixed", "资格赛+正赛"
        elif qual_n or row.get("isQualifying"):
            kind, label = "qual", "资格赛"
        else:
            kind, label = "main", "正赛"
        out.append(
            {
                **row,
                "drawKind": kind,
                "drawLabel": label,
                "qualMatchCount": qual_n,
                "mainMatchCount": main_n,
            }
        )
    return out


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
    limit: int = Query(default=200, ge=1, le=200),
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
    stmt = select(User).order_by(User.id.desc())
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
        days = list(t.day_rows) if t is not None else []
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
            match = db.get(Match, p.main_match_id) if p.main_match_id else None
            meta = _pick_draw_meta(entry=e, match=match, days=days)
            pick_rows.append(
                {
                    "dayIndex": p.day_index,
                    **meta,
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
                **entry_to_dict(e, t.name if t else "", days=days),
                "tour": t.tour if t else "",
                "discipline": "singles",
                "disciplineLabel": "单打",
                "picks": pick_rows,
            }
        )
    doubles_entries = list(
        db.scalars(select(DoublesEntry).where(DoublesEntry.user_id == user.id))
    )
    doubles_rows = []
    for de in doubles_entries:
        t = db.get(Tournament, de.tournament_id)
        picks = list(
            db.scalars(
                select(DoublesDailyPick)
                .where(DoublesDailyPick.doubles_entry_id == de.id)
                .order_by(DoublesDailyPick.day_index.asc())
            )
        )
        results = {
            r.day_index: r
            for r in db.scalars(
                select(DoublesDayResult).where(DoublesDayResult.doubles_entry_id == de.id)
            )
        }
        pick_rows = []
        for p in picks:
            match = db.get(Match, p.main_match_id) if p.main_match_id else None
            pick_rows.append(
                _doubles_pick_row(
                    db,
                    entry=de,
                    pick=p,
                    user=user,
                    tour=t,
                    match=match,
                    result=results.get(p.day_index),
                )
            )
        doubles_rows.append(
            {
                "id": de.id,
                "tournamentId": de.tournament_id,
                "tournamentName": t.name if t else de.tournament_id,
                "tour": t.tour if t else "",
                "discipline": "doubles",
                "disciplineLabel": "双打",
                "status": de.status,
                "playStatus": de.play_status,
                "dayIndex": de.day_index,
                "partnerUserId": de.partner_user_id,
                "partnerNickname": _partner_nickname(db, entry=de),
                "personalPoints": de.personal_points,
                "tournamentPrize": de.tournament_prize,
                "picks": pick_rows,
            }
        )
    return {
        "user": user_to_dict(user),
        "entries": entry_rows,
        "doublesEntries": doubles_rows,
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

    doubles_q = select(DoublesEntry)
    if userId is not None:
        doubles_q = doubles_q.where(DoublesEntry.user_id == userId)
    if tournamentId:
        doubles_q = doubles_q.where(DoublesEntry.tournament_id == tournamentId)
    elif slotId:
        tour_ids = list(
            db.scalars(select(Tournament.id).where(Tournament.slot_id == slotId))
        )
        if not tour_ids:
            return {"picks": [], "total": 0}
        doubles_q = doubles_q.where(DoublesEntry.tournament_id.in_(tour_ids))
    doubles_entries = list(
        db.scalars(doubles_q.order_by(DoublesEntry.id.asc()).limit(limit))
    )

    if not entries and not doubles_entries:
        return {"picks": [], "total": 0}

    user_ids = {e.user_id for e in entries} | {de.user_id for de in doubles_entries}
    users = {
        u.id: u
        for u in db.scalars(select(User).where(User.id.in_(user_ids)))
    } if user_ids else {}
    tour_ids_needed = {e.tournament_id for e in entries} | {
        de.tournament_id for de in doubles_entries
    }
    tours = {
        t.id: t
        for t in db.scalars(
            select(Tournament)
            .where(Tournament.id.in_(tour_ids_needed))
            .options(selectinload(Tournament.day_rows))
        )
    } if tour_ids_needed else {}
    rows = []
    if entries:
        entry_ids = [e.id for e in entries]
        picks = list(
            db.scalars(
                select(DailyPick)
                .where(DailyPick.entry_id.in_(entry_ids))
                .order_by(DailyPick.entry_id.asc(), DailyPick.day_index.asc())
            )
        )
        match_ids = {p.main_match_id for p in picks if p.main_match_id}
        matches_by_id = {
            m.id: m
            for m in db.scalars(select(Match).where(Match.id.in_(match_ids)))
        } if match_ids else {}
        results = {
            (r.entry_id, r.day_index): r
            for r in db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids)))
        }
        entry_by_id = {e.id: e for e in entries}
        for p in picks:
            e = entry_by_id.get(p.entry_id)
            if not e:
                continue
            u = users.get(e.user_id)
            t = tours.get(e.tournament_id)
            r = results.get((p.entry_id, p.day_index))
            match = matches_by_id.get(p.main_match_id) if p.main_match_id else None
            days = list(t.day_rows) if t is not None else []
            meta = _pick_draw_meta(entry=e, match=match, days=days)
            rows.append(
                {
                    "entryId": e.id,
                    "userId": e.user_id,
                    "nickname": u.nickname if u else f"用户{e.user_id}",
                    "tournamentId": e.tournament_id,
                    "tournamentName": t.name if t else e.tournament_id,
                    "tour": t.tour if t else "",
                    "entryStatus": e.status,
                    "entryDraw": e.draw,
                    "discipline": "singles",
                    "disciplineLabel": meta.get("disciplineLabel") or "单打",
                    "partnerNickname": "",
                    "dayIndex": p.day_index,
                    **meta,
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
    if doubles_entries:
        d_ids = [de.id for de in doubles_entries]
        d_picks = list(
            db.scalars(
                select(DoublesDailyPick)
                .where(DoublesDailyPick.doubles_entry_id.in_(d_ids))
                .order_by(
                    DoublesDailyPick.doubles_entry_id.asc(),
                    DoublesDailyPick.day_index.asc(),
                )
            )
        )
        d_match_ids = {p.main_match_id for p in d_picks if p.main_match_id} | {
            p.alt_match_id for p in d_picks if p.alt_match_id
        }
        d_matches = {
            m.id: m
            for m in db.scalars(select(Match).where(Match.id.in_(d_match_ids)))
        } if d_match_ids else {}
        d_results = {
            (r.doubles_entry_id, r.day_index): r
            for r in db.scalars(
                select(DoublesDayResult).where(DoublesDayResult.doubles_entry_id.in_(d_ids))
            )
        }
        d_by_id = {de.id: de for de in doubles_entries}
        for p in d_picks:
            de = d_by_id.get(p.doubles_entry_id)
            if not de:
                continue
            rows.append(
                _doubles_pick_row(
                    db,
                    entry=de,
                    pick=p,
                    user=users.get(de.user_id),
                    tour=tours.get(de.tournament_id),
                    match=d_matches.get(p.main_match_id) if p.main_match_id else None,
                    result=d_results.get((p.doubles_entry_id, p.day_index)),
                )
            )
    rows.sort(
        key=lambda r: (
            r.get("tournamentName") or "",
            r.get("nickname") or "",
            r.get("discipline") or "",
            int(r.get("dayIndex") or 0),
        )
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
    from app.domain.bye_ops import attach_player_bye_counts

    rows = []
    for t in tours:
        row = tournament_to_dict(t)
        attach_player_bye_counts(db, row, t)
        rows.append(row)
    return {"tournaments": rows}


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
    from app.domain.venue_tz import remember_tournament_tz

    remember_tournament_tz(t)
    days = sorted(t.day_rows, key=lambda d: d.t)
    day_map = _days_by_index(days)
    unfinished = sum(1 for m in matches if m.status != "finished")
    qual_matches = [m for m in matches if is_qual_match_row(m)]
    main_matches = [m for m in matches if not is_qual_match_row(m)]
    tour = tournament_to_dict(t)
    from app.domain.bye_ops import attach_player_bye_counts

    attach_player_bye_counts(db, tour, t)
    tour["dayTimeline"] = _annotate_day_timeline(tour.get("dayTimeline") or [], matches)
    return {
        "tournament": tour,
        "stats": {
            "alive": int(alive),
            "eliminated": int(eliminated),
            "matches": len(matches),
            "unfinishedMatches": unfinished,
            "qualMatches": len(qual_matches),
            "mainMatches": len(main_matches),
            "unfinishedQualMatches": sum(1 for m in qual_matches if m.status != "finished"),
            "unfinishedMainMatches": sum(1 for m in main_matches if m.status != "finished"),
        },
        "matches": [admin_match_dict(m, day_map.get(int(m.day_index or 0))) for m in matches],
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
