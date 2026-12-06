from __future__ import annotations

from typing import List, Optional

from app.crawl.types import FetchResult, MatchEvent
from app.models import Match

# 可验收的脚本化赛果：不依赖外网，对应 Seed 场次
FIXTURE_SCENARIOS = {
    "demo-day": [
        MatchEvent(
            match_id="m-1",
            status="finished",
            winner_player_id="p-alcaraz",
            score_text="6-3 6-4",
            start_hint="已完赛",
            source="fixture",
        ),
        MatchEvent(
            match_id="m-2",
            status="in_progress",
            start_hint="比赛中（fixture）",
            source="fixture",
        ),
        MatchEvent(
            match_id="m-3",
            status="scheduled",
            start_hint="未开赛",
            source="fixture",
        ),
    ],
    "start-m1": [
        MatchEvent(
            match_id="m-1",
            status="in_progress",
            start_hint="比赛中（fixture）",
            source="fixture",
        ),
    ],
    "finish-m1-a": [
        MatchEvent(
            match_id="m-1",
            status="finished",
            winner_player_id="p-alcaraz",
            score_text="6-4 7-5",
            start_hint="已完赛",
            source="fixture",
        ),
    ],
    "finish-m1-b": [
        MatchEvent(
            match_id="m-1",
            status="finished",
            winner_player_id="p-ruud",
            score_text="3-6 6-3 6-4",
            start_hint="已完赛",
            source="fixture",
        ),
        # 同日另场完赛，供复活代选
        MatchEvent(
            match_id="m-3",
            status="finished",
            winner_player_id="p-zverev",
            score_text="6-2 6-2",
            start_hint="已完赛",
            source="fixture",
        ),
    ],
    "reset-m1": [
        MatchEvent(
            match_id="m-1",
            status="scheduled",
            winner_player_id=None,
            score_text="",
            start_hint="未开赛",
            source="fixture",
        ),
        MatchEvent(
            match_id="m-3",
            status="scheduled",
            winner_player_id=None,
            score_text="",
            start_hint="未开赛",
            source="fixture",
        ),
    ],
}


def fetch_fixture_events(
    matches: List[Match],
    scenario: str = "demo-day",
) -> FetchResult:
    events = FIXTURE_SCENARIOS.get(scenario)
    if events is None:
        return FetchResult(
            ok=False,
            source="fixture",
            error=f"未知 scenario: {scenario}；可选 {', '.join(FIXTURE_SCENARIOS)}",
        )
    known = {m.id for m in matches}
    filtered = [e for e in events if e.match_id in known]
    return FetchResult(ok=True, source="fixture", events=filtered)


def build_override_event(
    match: Match,
    status: str,
    winner_side: Optional[str] = None,
    score_text: str = "",
) -> MatchEvent:
    winner_id = None
    if winner_side == "a":
        winner_id = match.player_a_id
    elif winner_side == "b":
        winner_id = match.player_b_id
    hint = {
        "scheduled": "未开赛",
        "in_progress": "比赛中（管理端覆盖）",
        "finished": "已完赛（管理端覆盖）",
    }.get(status, status)
    return MatchEvent(
        match_id=match.id,
        status=status,
        winner_player_id=winner_id,
        score_text=score_text,
        start_hint=hint,
        source="admin",
    )
