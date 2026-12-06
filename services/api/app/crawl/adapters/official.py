from __future__ import annotations

from typing import List

from app.crawl.types import FetchResult, MatchEvent
from app.models import Match


def fetch_official_events(matches: List[Match]) -> FetchResult:
    """ATP/WTA 官网适配器占位：F5 先声明失败，交给丘网降级。

    真实抓取受 Cloudflare/反爬限制，后续再补解析。
    """
    _ = matches
    return FetchResult(
        ok=False,
        source="official",
        events=[],
        error="官网适配器尚未接入（F5 占位），自动降级丘网",
    )
