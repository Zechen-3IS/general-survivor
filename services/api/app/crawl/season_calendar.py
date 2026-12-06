from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional


@dataclass
class SeasonTournament:
    external_id: str
    tour: str  # ATP | WTA
    season: int
    name: str
    level: str
    city: str
    country: str
    surface: str
    start_date: str  # YYYY-MM-DD
    end_date: str
    status: str
    source: str
    singles_draw: int = 0
    name_zh: str = ""  # 丘网式举办地中文名
    raw: Optional[Dict[str, Any]] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def fetch_qiu_season_events(
    season: int = 2026,
    *,
    tour: Optional[str] = None,
) -> List[SeasonTournament]:
    """从丘网 calendar_list 构建赛季站列表（唯一数据源）。"""
    from datetime import timedelta

    from app.crawl.live_tennis_pap import fetch_calendar_list_weeks
    from app.crawl.qiu_levels import parse_level_hint

    tour_f = (tour or "").upper() or None
    weeks = fetch_calendar_list_weeks(season)
    out: List[SeasonTournament] = []
    seen: set[str] = set()
    skip_levels = {
        "",
        "NextGen",
        "United Cup",
        "Laver Cup",
        "Davis Cup",
        "Billie Jean King Cup",
    }

    for w in weeks:
        if tour_f and w.tour != tour_f:
            continue
        name = (w.name_zh or "").strip()
        if not name:
            continue
        if (
            name.startswith(("GC ", "J "))
            or " Junior" in name
            or "Junior " in name
            or "Team Finals" in name
            or "Summer Cups" in name
            or "&amp;" in name
            or "Davis Cup" in name
            or "Billie Jean King" in name
            or "拉沃尔" in name
            or "戴维斯" in name
            or "比利简金" in name
            or "比利·简·金" in name
        ):
            continue

        level = parse_level_hint(w.level_hint)
        if level in skip_levels:
            continue
        if level not in ("GS", "1000", "500", "250", "125", "Finals"):
            continue

        year = int(w.year or season)
        draw_id = (w.draw_id or "").strip()
        if not draw_id:
            continue

        ext = f"wta-{draw_id}-{year}" if w.tour == "WTA" else f"{draw_id}-{year}"
        dedupe = f"{w.tour}:{ext}"
        if dedupe in seen:
            continue
        seen.add(dedupe)

        start = w.week_start
        end = start + timedelta(days=6)
        out.append(
            SeasonTournament(
                external_id=ext,
                tour=w.tour,
                season=season,
                name=name,
                level=level,
                city="",
                country="",
                surface="",
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                status="scheduled",
                source="live_tennis",
                singles_draw=0,
                name_zh=name,
                raw={
                    "liveTennisDrawId": draw_id,
                    "liveTennisYear": year,
                    "liveTennisTourHint": w.tour,
                    "tourWeekStart": start.isoformat(),
                    "levelHint": w.level_hint,
                },
            )
        )

    out.sort(key=lambda t: (t.start_date, t.tour, t.name_zh or t.name))
    return out


def filter_opened(rows: List[SeasonTournament], as_of: Optional[date] = None) -> List[SeasonTournament]:
    """已开设：开赛日 <= as_of（默认今天）。"""
    today = as_of or date.today()
    cut = today.isoformat()
    return [r for r in rows if r.start_date and r.start_date <= cut]


def crawl_season_calendar(
    season: int = 2026,
    *,
    opened_only: bool = True,
    as_of: Optional[date] = None,
    include_wta_125: bool = False,
) -> Dict[str, Any]:
    """完整抓取本赛季 ATP/WTA 巡回赛（仅丘网 calendar_list）。"""
    from app.crawl.source_policy import EVENT_SOURCE
    from app.crawl.zh_names import enrich_season_tournament_objects

    errors: List[str] = []
    atp: List[SeasonTournament] = []
    wta: List[SeasonTournament] = []

    try:
        all_qiu = fetch_qiu_season_events(season)
        atp = [t for t in all_qiu if t.tour == "ATP"]
        wta = [t for t in all_qiu if t.tour == "WTA"]
        if not include_wta_125:
            wta = [t for t in wta if (t.level or "") != "125"]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"丘网 calendar_list: {exc}")

    if opened_only:
        atp = filter_opened(atp, as_of=as_of)
        wta = filter_opened(wta, as_of=as_of)

    enrich_season_tournament_objects(atp + wta)

    qiu_level_info: Dict[str, Any] = {}
    try:
        from app.crawl.qiu_levels import apply_qiu_levels_to_rows

        qiu_level_info = apply_qiu_levels_to_rows(atp + wta, year=season)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"丘网级别: {exc}")

    from app.domain.united_cup import filter_out_united_cup

    atp = filter_out_united_cup(atp)
    wta = filter_out_united_cup(wta)

    missing_zh = sum(1 for t in atp + wta if not t.name_zh)

    payload = {
        "ok": not errors or bool(atp or wta),
        "season": season,
        "asOf": (as_of or date.today()).isoformat(),
        "openedOnly": opened_only,
        "fetchedAt": datetime.utcnow().isoformat() + "Z",
        "counts": {"ATP": len(atp), "WTA": len(wta), "total": len(atp) + len(wta)},
        "errors": errors,
        "nameZhMissing": missing_zh,
        "qiuLevels": qiu_level_info,
        "sources": {
            "calendar": "live-tennis.cn/zh/calendar_list",
            "nameZh": "丘网举办地中文",
            "levels": "丘网 level_logo",
            "excluded": "United Cup / Laver Cup / Davis Cup / BJK Cup / NextGen / 青少年 GC",
        },
        "tournaments": [
            t.to_dict() for t in sorted(atp + wta, key=lambda x: (x.start_date, x.tour, x.name))
        ],
    }
    return payload
