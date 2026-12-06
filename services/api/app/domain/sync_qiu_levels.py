"""用丘网 calendar_list 校正 SeasonEvent / Tournament 级别与容量。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawl.qiu_levels import (
    apply_qiu_levels_to_rows,
    build_qiu_level_index,
    lookup_qiu_level,
)
from app.crawl.zh_names import resolve_name_zh
from app.domain.sim_season import LEVEL_PROFILE, _norm_level, sim_tournament_id
from app.models import SeasonEvent, Tournament


def repair_levels_from_qiu(
    db: Session,
    *,
    season: int = 2026,
    update_capacity: bool = True,
) -> Dict[str, Any]:
    """拉取丘网最新级别，写回 SeasonEvent；同步已物化 Tournament.level/capacity。"""
    index = build_qiu_level_index(season)
    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    event_updates: List[dict] = []
    tour_updates: List[dict] = []

    for ev in events:
        name_zh = (ev.name_zh or "").strip()
        if not name_zh:
            resolved, city_hint = resolve_name_zh(
                name=ev.name or "", city=ev.city or "", tour=ev.tour or ""
            )
            if resolved:
                ev.name_zh = resolved
                name_zh = resolved
                if city_hint and not (ev.city or "").strip():
                    ev.city = city_hint.title() if city_hint.isupper() else city_hint

        ref = lookup_qiu_level(
            index, tour=ev.tour or "", name_zh=name_zh, name=ev.name or ""
        )
        if not ref:
            continue
        new_lv = ref.level
        if new_lv in (
            "United Cup",
            "NextGen",
            "Laver Cup",
            "Davis Cup",
            "Billie Jean King Cup",
        ):
            continue
        old = ev.level or ""
        if _norm_level(old) == _norm_level(new_lv):
            # 仍可能缺 name_zh，上面已补
            continue

        ev.level = new_lv
        event_updates.append(
            {
                "externalId": ev.external_id,
                "name": name_zh or ev.name,
                "tour": ev.tour,
                "from": old,
                "to": new_lv,
                "week": ref.week_start.isoformat(),
            }
        )

        tid = sim_tournament_id(season, ev.tour, ev.external_id)
        t = db.get(Tournament, tid)
        if not t:
            # WTA external_id 已含 wta- 前缀时 sim id 仍正确
            continue
        old_t_lv = t.level
        t.level = _norm_level(new_lv)
        row: Dict[str, Any] = {
            "tournamentId": tid,
            "name": t.name,
            "from": old_t_lv,
            "to": t.level,
        }
        if update_capacity:
            profile_lv = t.level if t.level in LEVEL_PROFILE else _norm_level(new_lv)
            if profile_lv in LEVEL_PROFILE:
                _days, _s, _p, capacity = LEVEL_PROFILE[profile_lv]
                row["capacityFrom"] = t.capacity
                t.capacity = capacity
                t.candidate_capacity = max(1, int(capacity * 0.75))
                row["capacityTo"] = capacity
        tour_updates.append(row)

    db.commit()
    return {
        "ok": True,
        "season": season,
        "qiuStations": len(index),
        "eventsUpdated": len(event_updates),
        "tournamentsUpdated": len(tour_updates),
        "events": event_updates,
        "tournaments": tour_updates,
    }


def audit_levels_vs_qiu(db: Session, *, season: int = 2026) -> Dict[str, Any]:
    """只读对账：DB vs 丘网。"""
    index = build_qiu_level_index(season)
    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    mismatches: List[dict] = []
    missing: List[dict] = []
    ok = 0
    for ev in events:
        name_zh = (ev.name_zh or "").strip()
        ref = lookup_qiu_level(
            index, tour=ev.tour or "", name_zh=name_zh, name=ev.name or ""
        )
        if not ref:
            missing.append(
                {
                    "tour": ev.tour,
                    "name": name_zh or ev.name,
                    "level": ev.level,
                    "externalId": ev.external_id,
                }
            )
            continue
        if ref.level in (
            "United Cup",
            "NextGen",
            "Laver Cup",
            "Davis Cup",
            "Billie Jean King Cup",
        ):
            ok += 1
            continue
        if _norm_level(ev.level or "") == _norm_level(ref.level):
            ok += 1
        else:
            mismatches.append(
                {
                    "tour": ev.tour,
                    "name": name_zh or ev.name,
                    "db": ev.level,
                    "qiu": ref.level,
                    "week": ref.week_start.isoformat(),
                    "externalId": ev.external_id,
                }
            )
    return {
        "ok": True,
        "season": season,
        "matchedOk": ok,
        "mismatches": mismatches,
        "missingOnQiu": missing,
        "qiuStations": len(index),
    }
