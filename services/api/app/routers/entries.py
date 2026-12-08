from __future__ import annotations

import time
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.domain.entry_ops import (
    register_draw_for_tournament,
    same_week_same_tour_block_reason,
    tournament_accepts_registration,
    tours_in_slot_line,
)
from app.domain.registration import TourSpec, provisional_draw_for_register
from app.models import Entry, Match, Tournament, User
from app.serializers import entry_to_dict

router = APIRouter(tags=["entries"])


class RegisterBody(BaseModel):
    acceptReassign: bool = Field(default=True)
    startFromQual: bool = Field(default=False)


def _alive_entries_for_user(db: Session, user_id: int) -> List[Entry]:
    return list(db.scalars(select(Entry).where(Entry.user_id == user_id, Entry.status == "alive")))


def _tour_of(db: Session, tournament_id: str) -> Optional[Tournament]:
    return db.get(Tournament, tournament_id)


@router.get("/entries/me")
def my_entries(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    entries = _alive_entries_for_user(db, user.id)
    rows = []
    for e in entries:
        t = _tour_of(db, e.tournament_id)
        rows.append(
            {
                **entry_to_dict(e, t.name if t else ""),
                "tour": t.tour if t else "",
                "acceptReassign": e.accept_reassign,
                "startFromQual": bool(getattr(e, "start_from_qual", False)),
            }
        )
    return {"entries": rows}


@router.post("/tournaments/{tournament_id}/entries")
def register_tournament(
    tournament_id: str,
    body: RegisterBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from datetime import date as _date

    from app.domain.entry_ops import _day_index_for

    today = _date.today()
    tour = db.get(Tournament, tournament_id)
    if not tour:
        raise HTTPException(status_code=404, detail="赛事不存在")
    ok, reason = tournament_accepts_registration(tour, today=today, db=db)
    if not ok:
        raise HTTPException(status_code=400, detail=reason)

    existing_same = db.scalar(
        select(Entry).where(
            Entry.user_id == user.id,
            Entry.tournament_id == tournament_id,
            Entry.status == "alive",
        )
    )
    if existing_same:
        raise HTTPException(status_code=400, detail="你已报名本站")

    block = same_week_same_tour_block_reason(db, user_id=user.id, tournament=tour)
    if block:
        raise HTTPException(status_code=400, detail=block)

    line = tours_in_slot_line(db, tour.slot_id, tour.tour)
    specs = [
        TourSpec(id=t.id, name=t.name, level=t.level or "", capacity=int(t.capacity or 0))
        for t in line
    ]
    early_draw, early_reason = register_draw_for_tournament(tour, today=today)
    if early_draw:
        draw, alloc_reason = early_draw, early_reason
    else:
        target_before = (
            db.scalar(
                select(func.count())
                .select_from(Entry)
                .where(Entry.tournament_id == tournament_id, Entry.status == "alive")
            )
            or 0
        )
        line_before = 0
        for t in line:
            line_before += (
                db.scalar(
                    select(func.count())
                    .select_from(Entry)
                    .where(Entry.tournament_id == t.id, Entry.status == "alive")
                )
                or 0
            )
        draw, alloc_reason = provisional_draw_for_register(
            tours_same_line=specs,
            target=TourSpec(
                id=tour.id, name=tour.name, level=tour.level or "", capacity=int(tour.capacity or 0)
            ),
            line_alive_count_after=int(line_before) + 1,
            target_alive_before=int(target_before),
            start_from_qual=bool(body.startFromQual),
        )

    if body.startFromQual and draw != "pending":
        draw, alloc_reason = "qual", "voluntary_start_from_qual"

    day_index = _day_index_for(
        db, tournament_id, "main" if draw == "pending" else draw
    )

    entry = Entry(
        id=f"entry-{uuid.uuid4().hex[:12]}",
        user_id=user.id,
        tournament_id=tournament_id,
        draw=draw,
        status="alive",
        day_index=day_index,
        revive_used=False,
        accept_reassign=False if body.startFromQual else body.acceptReassign,
        start_from_qual=bool(body.startFromQual),
        original_tournament_id=tournament_id,
        registered_at_ms=int(time.time() * 1000),
    )
    db.add(entry)
    tour.entry_count = int(tour.entry_count or 0) + 1
    try:
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        again = db.scalar(
            select(Entry).where(
                Entry.user_id == user.id,
                Entry.tournament_id == tournament_id,
                Entry.status == "alive",
            )
        )
        if again:
            raise HTTPException(status_code=400, detail="你已报名本站") from exc
        raise
    db.refresh(entry)

    if draw != "pending":
        try:
            from app.domain.doubles_entry_ops import ensure_doubles_seat_for_singles_entry

            ensure_doubles_seat_for_singles_entry(db, entry, tournament=tour)
            db.commit()
        except Exception:
            db.rollback()

    if draw == "pending":
        if body.startFromQual:
            message = "报名成功（从本站资格赛打起 · 开赛前统一落位）"
        else:
            message = "报名成功（提前报名 · 开赛前统一调剂正赛/资格赛）"
    else:
        draw_label = "正赛" if draw == "main" else "资格赛"
        hint = ""
        if body.startFromQual:
            hint = "；已选择从本站资格赛打起"
        elif draw == "qual" and body.acceptReassign:
            hint = "；已勾选服从调剂，待执行调剂后可能转入其他站正赛"
        elif draw == "qual":
            hint = "；未服从调剂，留在本站资格赛"
        message = f"报名成功（{draw_label}）{hint}"

    return {
        "entry": {
            **entry_to_dict(entry, tour.name),
            "tour": tour.tour,
            "acceptReassign": entry.accept_reassign,
            "startFromQual": bool(entry.start_from_qual),
        },
        "message": message,
        "allocateReason": alloc_reason,
    }


@router.delete("/tournaments/{tournament_id}/entries/me")
def withdraw_tournament(
    tournament_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    entry = db.scalar(
        select(Entry).where(
            Entry.user_id == user.id,
            Entry.tournament_id == tournament_id,
            Entry.status == "alive",
        )
    )
    if not entry:
        raise HTTPException(status_code=404, detail="未报名本站")
    entry.status = "withdrawn"
    tour = db.get(Tournament, tournament_id)
    if tour and tour.entry_count > 0:
        tour.entry_count -= 1
    db.commit()
    return {"ok": True}
