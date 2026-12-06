"""消耗池：按比赛日顺序展示。"""

from __future__ import annotations

import re
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ConsumedPlayer, DayResult

_D_LABEL = re.compile(r"^D(\d+)$", re.I)
_DAY_NOTE = re.compile(r"第\s*(\d+)\s*日")


def _day_index_from_note(note: str) -> Optional[int]:
    s = (note or "").strip()
    m = _D_LABEL.match(s)
    if m:
        return int(m.group(1))
    m = _DAY_NOTE.search(s)
    if m:
        return int(m.group(1))
    return None


def consumed_players_ordered(db: Session, entry_id: str) -> List[ConsumedPlayer]:
    """按消耗时的比赛日先后排序（非数据库插入顺序）。"""
    rows = list(
        db.scalars(select(ConsumedPlayer).where(ConsumedPlayer.entry_id == entry_id))
    )
    if len(rows) <= 1:
        return rows

    day_by_player: dict[str, int] = {}
    for r in db.scalars(
        select(DayResult)
        .where(
            DayResult.entry_id == entry_id,
            DayResult.outcome.in_(("survived", "revived")),
        )
        .order_by(DayResult.day_index.asc())
    ):
        pid = (r.effective_player_id or "").strip()
        if pid and pid not in day_by_player:
            day_by_player[pid] = int(r.day_index)

    def sort_key(c: ConsumedPlayer) -> tuple:
        if c.player_id in day_by_player:
            return (0, day_by_player[c.player_id], c.id)
        parsed = _day_index_from_note(c.note)
        if parsed is not None:
            return (1, parsed, c.id)
        return (2, c.id, 0)

    return sorted(rows, key=sort_key)
