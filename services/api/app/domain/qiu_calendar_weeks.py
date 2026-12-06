"""用丘网 calendar_list 的「巡回赛周」覆盖赛历归周。

丘网按周一标注一周（如 2026-02-23 迪拜、2026-03-02 印第安维尔斯）。
若用开赛日 ISO 周，迪拜周一与印第安维尔斯周日会挤进同一 ISO 周。
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawl.live_tennis_pap import (
    QiuCalendarWeekTour,
    fetch_calendar_list_weeks,
)
from app.models import SeasonEvent

log = logging.getLogger(__name__)


def _merge_raw(raw_json: str, patch: dict) -> str:
    try:
        raw = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    raw.update(patch)
    return json.dumps(raw, ensure_ascii=False)


def _match_week_tour(
    weeks: List[QiuCalendarWeekTour],
    *,
    name_zh: str,
    tour: str,
    draw_id: str = "",
    event_start: Optional[date] = None,
) -> Optional[QiuCalendarWeekTour]:
    name = (name_zh or "").strip()
    tour_u = (tour or "").upper()
    did = (draw_id or "").strip()
    cand = [w for w in weeks if w.tour == tour_u]

    def _pick(pool: List[QiuCalendarWeekTour]) -> Optional[QiuCalendarWeekTour]:
        if not pool:
            return None
        if event_start is None or len(pool) == 1:
            return pool[0]
        # 同名多周（如印第安维尔斯 正赛 vs 年终总决赛）：取离赛事开赛日最近的一周
        return min(pool, key=lambda w: abs((w.week_start - event_start).days))

    if did:
        by_draw = [w for w in cand if w.draw_id == did]
        hit = _pick(by_draw)
        # drawId 可能指错站（如 WTA Finals 的印第安维尔斯），开赛日差过大则忽略
        if hit and (
            event_start is None or abs((hit.week_start - event_start).days) <= 45
        ):
            return hit
    if not name:
        return None
    exact = [w for w in cand if w.name_zh == name]
    if exact:
        return _pick(exact)
    fuzzy = [w for w in cand if name in w.name_zh or w.name_zh in name]
    if fuzzy:
        return _pick(fuzzy)
    return None


def apply_qiu_calendar_weeks(
    db: Session,
    *,
    season: int = 2026,
    prefer_live: bool = True,
    weeks: Optional[List[QiuCalendarWeekTour]] = None,
) -> dict:
    """给 SeasonEvent 写入 tourWeekStart（丘网巡回赛周周一）。"""
    if weeks is None:
        if not prefer_live:
            return {"matched": 0, "missed": 0, "weeksParsed": 0, "skipped": True}
        try:
            weeks = fetch_calendar_list_weeks(season)
        except Exception as exc:  # noqa: BLE001
            log.warning("拉取丘网 calendar_list 失败: %s", exc)
            return {"matched": 0, "missed": 0, "weeksParsed": 0, "error": str(exc)}

    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    matched = []
    missed = []
    for ev in events:
        try:
            raw = json.loads(ev.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        draw_id = str(raw.get("liveTennisDrawId") or "").strip()
        hit = _match_week_tour(
            weeks,
            name_zh=ev.name_zh or "",
            tour=ev.tour,
            draw_id=draw_id,
            event_start=ev.start_date,
        )
        if not hit:
            missed.append(
                {
                    "name": ev.name_zh or ev.name,
                    "tour": ev.tour,
                    "externalId": ev.external_id,
                }
            )
            continue
        ev.raw_json = _merge_raw(
            ev.raw_json,
            {
                "tourWeekStart": hit.week_start.isoformat(),
                "liveTennisDrawId": hit.draw_id or draw_id,
                "liveTennisYear": hit.year or season,
                "qiuCalendarSource": "calendar_list",
            },
        )
        matched.append(
            {
                "name": ev.name_zh or ev.name,
                "tour": ev.tour,
                "tourWeekStart": hit.week_start.isoformat(),
            }
        )
    db.commit()
    return {
        "season": season,
        "weeksParsed": len(weeks),
        "matched": len(matched),
        "missed": len(missed),
        "matchedSample": matched[:20],
        "missedSample": missed[:20],
    }


def tour_week_start_for_event(ev: SeasonEvent) -> Optional[date]:
    """读取已写入的丘网周；没有则 None（调用方回退）。"""
    try:
        raw = json.loads(ev.raw_json or "{}")
    except json.JSONDecodeError:
        raw = {}
    s = str(raw.get("tourWeekStart") or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None
