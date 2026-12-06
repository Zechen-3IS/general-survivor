from __future__ import annotations

from typing import List, Optional

from app.crawl.adapters.fixture import fetch_fixture_events
from app.crawl.adapters.live_tennis import fetch_live_tennis_events
from app.crawl.adapters.official import fetch_official_events
from app.crawl.types import FetchResult, MatchEvent
from app.models import Match


def route_match_events(
    matches: List[Match],
    *,
    use_fixture_fallback: bool = True,
    fixture_scenario: str = "demo-day",
) -> FetchResult:
    """官网 → 丘网 →（可选）fixture 脚本。

    官网/丘网在本地开发常因反爬不可用；fixture 保证 F5 可验收。
    """
    chain: List[FetchResult] = []

    official = fetch_official_events(matches)
    chain.append(official)
    if official.ok and official.events:
        return _with_trace(official, chain)

    live = fetch_live_tennis_events(matches)
    chain.append(live)
    if live.ok and live.events:
        return _with_trace(live, chain)

    if use_fixture_fallback:
        fixture = fetch_fixture_events(matches, scenario=fixture_scenario)
        chain.append(fixture)
        if fixture.ok:
            # 标注：外网失败后使用 fixture
            reasons = [f"{r.source}:{r.error or ('ok' if r.ok else 'fail')}" for r in chain]
            fixture.error = "外网源不可用，已使用 fixture：" + " → ".join(reasons)
            return fixture

    errors = " → ".join(f"{r.source}:{r.error or 'empty'}" for r in chain)
    return FetchResult(ok=False, source="router", events=[], error=errors)


def _with_trace(result: FetchResult, chain: List[FetchResult]) -> FetchResult:
    _ = chain
    return result


def list_sources_status(matches: Optional[List[Match]] = None) -> dict:
    matches = matches or []
    official = fetch_official_events(matches)
    live = fetch_live_tennis_events(matches)
    return {
        "official": {"ok": official.ok, "error": official.error},
        "live_tennis": {"ok": live.ok, "error": live.error or ("reachable" if live.ok else "")},
        "fixture": {"ok": True, "scenarios": ["demo-day", "start-m1", "finish-m1-a", "finish-m1-b", "reset-m1"]},
    }
