"""赛事数据源适配层（F5）。"""

from app.crawl.router import list_sources_status, route_match_events
from app.crawl.types import FetchResult, MatchEvent

__all__ = [
    "FetchResult",
    "MatchEvent",
    "list_sources_status",
    "route_match_events",
]
