from __future__ import annotations

from typing import List, Optional

import httpx

from app.crawl.types import FetchResult, MatchEvent
from app.models import Match

LIVE_TENNIS_HOME = "https://www.live-tennis.cn/zh/home"


def _normalize_name(name: str) -> str:
    return (name or "").replace("·", "").replace("-", "").replace(" ", "").lower()


def _guess_status_from_html(html: str, match: Match) -> Optional[MatchEvent]:
    """尽力从首页 HTML 里找球员名；无法可靠解析比分时返回 None。"""
    a = _normalize_name(match.player_a_name)
    b = _normalize_name(match.player_b_name)
    raw = _normalize_name(html)
    if not a or not b:
        return None
    if a not in raw and b not in raw:
        return None
    return MatchEvent(
        match_id=match.id,
        status=match.status or "scheduled",
        winner_player_id=match.winner_player_id,
        score_text=match.score_text or "",
        start_hint=match.start_hint or "丘网可访问（未解析到开赛态）",
        source="live_tennis",
        raw={"note": "homepage_hit_only"},
    )


def fetch_live_tennis_events(matches: List[Match]) -> FetchResult:
    """丘网备源：尝试拉取首页，Cloudflare 拦截时记失败。"""
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            resp = client.get(
                LIVE_TENNIS_HOME,
                headers={
                    "User-Agent": "general-survivor-f5/0.5 (+local-dev)",
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                },
            )
    except Exception as exc:  # noqa: BLE001
        return FetchResult(ok=False, source="live_tennis", error=f"请求失败: {exc}")

    if resp.status_code != 200:
        return FetchResult(
            ok=False,
            source="live_tennis",
            error=f"HTTP {resp.status_code}",
        )
    text = resp.text or ""
    if "Just a moment" in text or "cf-challenge" in text.lower():
        return FetchResult(
            ok=False,
            source="live_tennis",
            error="被 Cloudflare 拦截，暂无法解析比分板",
        )

    events: List[MatchEvent] = []
    for m in matches:
        ev = _guess_status_from_html(text, m)
        if ev:
            events.append(ev)

    # 首页命中不等于赛果可用；F5 把「可访问」算半成功，事件不强制改状态
    return FetchResult(
        ok=True,
        source="live_tennis",
        events=[],  # 不把猜测状态写入，避免脏数据；仅证明源通
        error="" if events or "辛纳" in text or "网球" in text else "页面无有效赛事信号",
    )
