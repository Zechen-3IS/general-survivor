"""双打席位发放、首日互选落库。"""

from __future__ import annotations

import time
import uuid
from typing import List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.doubles_rules import ordered_pair_user_ids, resolve_mutual_pairs
from app.models import DoublesEntry, DoublesPair, Entry, Tournament


def ensure_doubles_seat_for_singles_entry(
    db: Session, entry: Entry, *, tournament: Optional[Tournament] = None
) -> DoublesEntry:
    """单打落位后发放同站双打席（幂等）。"""
    tour = tournament or db.get(Tournament, entry.tournament_id)
    if not tour:
        raise ValueError("赛事不存在")
    existing = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.user_id == entry.user_id,
            DoublesEntry.tournament_id == entry.tournament_id,
        )
    )
    if existing:
        if not existing.singles_entry_id:
            existing.singles_entry_id = entry.id
        return existing
    row = DoublesEntry(
        id=f"dentry-{uuid.uuid4().hex[:12]}",
        user_id=entry.user_id,
        tournament_id=entry.tournament_id,
        singles_entry_id=entry.id,
        status="eligible",
        play_status="alive",
        day_index=1,
        created_at_ms=int(time.time() * 1000),
    )
    db.add(row)
    db.flush()
    return row


def grant_doubles_seats_for_tournament(db: Session, tournament_id: str) -> int:
    """为本站所有存活单打报名发放双打席。"""
    entries = list(
        db.scalars(
            select(Entry).where(
                Entry.tournament_id == tournament_id,
                Entry.status == "alive",
            )
        )
    )
    n = 0
    for e in entries:
        ensure_doubles_seat_for_singles_entry(db, e)
        n += 1
    return n


def list_eligible_partner_user_ids(
    db: Session, *, tournament_id: str, exclude_user_id: int
) -> List[int]:
    rows = list(
        db.scalars(
            select(DoublesEntry).where(
                DoublesEntry.tournament_id == tournament_id,
                DoublesEntry.status.in_(("eligible", "pending_pair", "paired")),
            )
        )
    )
    return sorted(
        {r.user_id for r in rows if r.user_id != exclude_user_id and r.status != "failed_pair"}
    )


def finalize_day1_pairing(
    db: Session,
    *,
    tournament_id: str,
    intentions: Sequence[Tuple[int, int]],
) -> dict:
    """根据首日互选意向落库配对；返回成功对与失败者。"""
    pairs, failed = resolve_mutual_pairs(intentions)
    now = int(time.time() * 1000)
    created = []
    for lo, hi in pairs:
        existing = db.scalar(
            select(DoublesPair).where(
                DoublesPair.tournament_id == tournament_id,
                DoublesPair.user_a_id == lo,
                DoublesPair.user_b_id == hi,
            )
        )
        if existing:
            pair = existing
        else:
            pair = DoublesPair(
                id=f"dpair-{uuid.uuid4().hex[:12]}",
                tournament_id=tournament_id,
                user_a_id=lo,
                user_b_id=hi,
                team_points=0,
                created_at_ms=now,
            )
            db.add(pair)
            db.flush()
        for uid, partner in ((lo, hi), (hi, lo)):
            de = db.scalar(
                select(DoublesEntry).where(
                    DoublesEntry.tournament_id == tournament_id,
                    DoublesEntry.user_id == uid,
                )
            )
            if not de:
                continue
            de.status = "paired"
            de.partner_user_id = partner
            de.pair_id = pair.id
            de.play_status = "alive"
        created.append({"pairId": pair.id, "userIds": [lo, hi]})

    for uid in failed:
        de = db.scalar(
            select(DoublesEntry).where(
                DoublesEntry.tournament_id == tournament_id,
                DoublesEntry.user_id == uid,
            )
        )
        if de and de.status != "paired":
            de.status = "failed_pair"
            de.partner_user_id = None
            de.pair_id = None

    return {"pairs": created, "failedUserIds": failed}


def sync_team_points_for_pair(db: Session, pair_id: str) -> float:
    pair = db.get(DoublesPair, pair_id)
    if not pair:
        return 0.0
    entries = list(
        db.scalars(select(DoublesEntry).where(DoublesEntry.pair_id == pair_id))
    )
    if len(entries) < 2:
        return float(pair.team_points or 0)
    from app.domain.doubles_rules import team_station_points

    pts = team_station_points(entries[0].coeff_points, entries[1].coeff_points)
    pair.team_points = pts
    return pts
