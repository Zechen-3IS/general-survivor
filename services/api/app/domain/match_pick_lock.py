"""选人锁：比分板一旦动了，该场比赛不可再选。"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import Tournament

logger = logging.getLogger(__name__)


def match_scoreboard_moved(match: Any) -> bool:
    """比分板已动：开赛、完赛、已有比分或已有胜者。"""
    if match is None:
        return False
    status = (getattr(match, "status", None) or "").strip().lower()
    if status in ("in_progress", "finished"):
        return True
    if (getattr(match, "score_text", None) or "").strip():
        return True
    if getattr(match, "winner_player_id", None) or getattr(match, "winner_team_id", None):
        return True
    return False


def match_unpickable_reason(match: Any, *, role: str = "该场比赛") -> Optional[str]:
    if not match_scoreboard_moved(match):
        return None
    status = (getattr(match, "status", None) or "").strip().lower()
    finished = status == "finished" or bool(
        getattr(match, "winner_player_id", None) or getattr(match, "winner_team_id", None)
    )
    if finished:
        return f"{role}已完赛，不可再选"
    return f"{role}比分板已更新，不可再选"


def should_refresh_scoreboard(t: Optional[Tournament]) -> bool:
    if not t:
        return False
    from app.domain.live_sync import tournament_in_draw_watch, tournament_is_live

    return tournament_is_live(t) or tournament_in_draw_watch(t)


def refresh_scoreboard_for_pick(db: Session, tournament_id: str) -> None:
    """选人加载/提交前再抓一次丘网比分，避免轮询间隙仍能选已开赛场次。"""
    t = db.get(Tournament, tournament_id)
    if not should_refresh_scoreboard(t):
        return
    from app.domain.live_sync import refresh_tournament_live, tournament_should_settle

    try:
        refresh_tournament_live(
            db,
            tournament_id,
            min_interval_sec=8,
            settle=tournament_should_settle(db, t),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("scoreboard refresh before pick failed %s: %s", tournament_id, exc)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
