from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class MatchEvent:
    """归一化后的赛场事件，写入 Match / 驱动锁选与结算。"""

    match_id: str
    status: str  # scheduled | in_progress | finished
    winner_player_id: Optional[str] = None
    score_text: str = ""
    start_hint: str = ""
    source: str = ""
    raw: Optional[dict] = None


@dataclass
class FetchResult:
    ok: bool
    source: str
    events: List[MatchEvent] = field(default_factory=list)
    error: str = ""
