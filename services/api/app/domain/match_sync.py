from __future__ import annotations

import time
from typing import List

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.crawl.types import MatchEvent
from app.models import DailyPick, DoublesDailyPick, Match


def apply_match_events(
    db: Session,
    events: List[MatchEvent],
    *,
    force: bool = False,
) -> dict:
    """把归一化事件写回 Match，并在进入 in_progress/finished 时锁选。"""
    updated = 0
    locked_picks = 0
    skipped_override = 0
    now = int(time.time() * 1000)

    for ev in events:
        match = db.get(Match, ev.match_id)
        if not match:
            continue
        if match.admin_override and not force and ev.source != "admin":
            skipped_override += 1
            continue

        prev = match.status
        match.status = ev.status
        if ev.start_hint:
            match.start_hint = ev.start_hint
        if ev.status == "finished":
            match.winner_player_id = ev.winner_player_id
            match.score_text = ev.score_text or match.score_text
            if not match.start_hint or match.start_hint == "未开赛":
                match.start_hint = "已完赛"
        elif ev.status == "scheduled":
            match.winner_player_id = None
            match.score_text = ""
            match.start_hint = ev.start_hint or "未开赛"
        elif ev.status == "in_progress":
            match.start_hint = ev.start_hint or "比赛中"

        match.source = ev.source or match.source
        match.last_synced_at_ms = now
        if ev.source == "admin":
            match.admin_override = True
        updated += 1

        if ev.status in ("in_progress", "finished") and prev != "finished":
            locked_picks += _lock_picks_for_match(db, match.id)

    db.commit()
    return {
        "updated": updated,
        "lockedPicks": locked_picks,
        "skippedOverride": skipped_override,
    }


def _lock_picks_for_match(db: Session, match_id: str) -> int:
    picks = list(
        db.scalars(
            select(DailyPick).where(
                or_(
                    DailyPick.main_match_id == match_id,
                    DailyPick.alt_match_id == match_id,
                )
            )
        )
    )
    n = 0
    for p in picks:
        if not p.locked:
            p.locked = True
            n += 1
    doubles = list(
        db.scalars(
            select(DoublesDailyPick).where(
                or_(
                    DoublesDailyPick.main_match_id == match_id,
                    DoublesDailyPick.alt_match_id == match_id,
                )
            )
        )
    )
    for p in doubles:
        if not p.locked:
            p.locked = True
            n += 1
    return n
