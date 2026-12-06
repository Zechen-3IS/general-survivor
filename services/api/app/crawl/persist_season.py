from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.crawl.season_calendar import crawl_season_calendar
from app.crawl.source_policy import EVENT_SOURCE, scrub_event_raw
from app.crawl.zh_names import resolve_name_zh
from app.models import SeasonEvent


def persist_season_calendar(db: Session, payload: Dict[str, Any]) -> dict:
    season = int(payload["season"])
    rows = payload.get("tournaments") or []
    db.execute(delete(SeasonEvent).where(SeasonEvent.season == season))
    for r in rows:
        name_zh = r.get("name_zh") or ""
        city = r.get("city") or ""
        if not name_zh:
            name_zh, city_hint = resolve_name_zh(
                name=r.get("name") or "", city=city, tour=r.get("tour") or ""
            )
            if not city and city_hint:
                city = city_hint.title() if city_hint.isupper() else city_hint
        raw = scrub_event_raw(r.get("raw") or {})
        db.add(
            SeasonEvent(
                external_id=r["external_id"],
                tour=r["tour"],
                season=season,
                name=r["name"],
                name_zh=name_zh,
                level=r.get("level") or "",
                city=city,
                country=r.get("country") or "",
                surface=r.get("surface") or "",
                start_date=date.fromisoformat(r["start_date"]),
                end_date=date.fromisoformat(r["end_date"] or r["start_date"]),
                status=r.get("status") or "",
                source=EVENT_SOURCE,
                singles_draw=int(r.get("singles_draw") or 0),
                raw_json=json.dumps(raw, ensure_ascii=False),
            )
        )
    db.commit()
    return {"saved": len(rows), "season": season}


def list_season_events(
    db: Session,
    season: int,
    *,
    tour: Optional[str] = None,
    opened_only: bool = False,
    as_of: Optional[date] = None,
) -> List[dict]:
    q = select(SeasonEvent).where(SeasonEvent.season == season).order_by(
        SeasonEvent.start_date.asc(), SeasonEvent.tour.asc()
    )
    if tour:
        q = q.where(SeasonEvent.tour == tour.upper())
    rows = list(db.scalars(q))
    cut_date = as_of or date.today()
    cut = cut_date.isoformat()
    out = []
    dirty = False
    from app.domain.united_cup import is_excluded_team_event
    from app.domain.sim_season import sim_tournament_id
    from app.models import Tournament

    for e in rows:
        if opened_only and e.start_date.isoformat() > cut:
            continue
        if is_excluded_team_event(
            e.name,
            name_zh=e.name_zh or "",
            city=e.city or "",
            level=e.level or "",
            external_id=e.external_id or "",
        ):
            continue
        name_zh = e.name_zh or ""
        if not name_zh:
            name_zh, city_hint = resolve_name_zh(name=e.name, city=e.city, tour=e.tour)
            if name_zh:
                e.name_zh = name_zh
                dirty = True
            if not (e.city or "").strip() and city_hint:
                e.city = city_hint.title() if city_hint.isupper() else city_hint
                dirty = True
        playable_id = sim_tournament_id(e.season, e.tour, e.external_id)
        playable = db.get(Tournament, playable_id)
        finished = bool(e.end_date and e.end_date < cut_date)
        from app.domain.qiu_calendar_weeks import tour_week_start_for_event

        week_start = tour_week_start_for_event(e)
        out.append(
            {
                "id": e.id,
                "externalId": e.external_id,
                "tour": e.tour,
                "season": e.season,
                "name": e.name,
                "nameZh": name_zh or e.name,
                "level": e.level,
                "city": e.city,
                "country": e.country,
                "surface": e.surface,
                "startDate": e.start_date.isoformat(),
                "endDate": e.end_date.isoformat(),
                # 丘网巡回赛周周一；小程序归周优先用这个，避免迪拜/IW 同 ISO 周
                "weekStart": week_start.isoformat() if week_start else e.start_date.isoformat(),
                "status": e.status,
                "source": e.source,
                "singlesDraw": e.singles_draw,
                "playableId": playable_id if playable else None,
                "hasBoard": bool(playable),
                "finished": finished,
            }
        )
    if dirty:
        db.commit()
    # 未结束在前（开赛日升序）；已结束沉底（完赛日降序）
    live = [r for r in out if not r.get("finished")]
    done = [r for r in out if r.get("finished")]
    live.sort(key=lambda r: (r.get("startDate") or "", r.get("tour") or ""))
    done.sort(key=lambda r: (r.get("endDate") or "", r.get("startDate") or ""), reverse=True)
    return live + done


def crawl_and_store(
    db: Session,
    *,
    season: int = 2026,
    opened_only: bool = True,
    include_wta_125: bool = False,
    as_of: Optional[date] = None,
) -> dict:
    # 保留旧 external_id，避免已物化 Tournament id 断裂
    old_rows = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    preserve_ext: Dict[tuple, str] = {}
    preserve_by_draw: Dict[tuple, str] = {}
    for e in old_rows:
        zh = (e.name_zh or "").strip()
        if zh:
            preserve_ext[(e.tour or "", zh)] = e.external_id
        try:
            raw = json.loads(e.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        did = str(raw.get("liveTennisDrawId") or "").strip()
        if did:
            preserve_by_draw[((e.tour or "").upper(), did)] = e.external_id

    payload = crawl_season_calendar(
        season,
        opened_only=opened_only,
        as_of=as_of,
        include_wta_125=include_wta_125,
    )
    preserved_n = 0
    used_ext: set[str] = set()
    for row in payload.get("tournaments") or []:
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        tour = (row.get("tour") or "").upper()
        zh = (row.get("name_zh") or "").strip()
        did = str(raw.get("liveTennisDrawId") or "").strip()
        old_ext = None
        if did:
            old_ext = preserve_by_draw.get((tour, did))
        if not old_ext and zh:
            old_ext = preserve_ext.get((tour, zh))
        new_ext = row.get("external_id")
        # 避免两站抢同一个旧 external_id
        if old_ext and old_ext not in used_ext and old_ext != new_ext:
            raw = dict(raw)
            raw["qiuExternalId"] = new_ext
            raw["preservedExternalId"] = old_ext
            row["raw"] = raw
            row["external_id"] = old_ext
            used_ext.add(old_ext)
            preserved_n += 1
        else:
            # 保证本批次 unique
            ext = str(new_ext or "")
            if ext in used_ext:
                suffix = did or zh or "x"
                ext = f"{ext}-{suffix}"[:120]
                row["external_id"] = ext
            used_ext.add(str(row.get("external_id") or ext))

    saved = persist_season_calendar(db, payload)
    # 丘网巡回赛周（归周权威）
    qiu_weeks = {}
    try:
        from app.domain.qiu_calendar_weeks import apply_qiu_calendar_weeks

        qiu_weeks = apply_qiu_calendar_weeks(db, season=season, prefer_live=True)
    except Exception:  # noqa: BLE001
        qiu_weeks = {"error": "qiu-calendar-weeks-failed"}
    # 大满贯赛历周按正赛纠正（避免澳网资格赛周与阿德莱德等同周）
    gs_fix = {"n": 0}
    try:
        from app.domain.tournament_replay import apply_grand_slam_calendar_weeks

        gs_fix = apply_grand_slam_calendar_weeks(db, season=season)
    except Exception:  # noqa: BLE001
        gs_fix = {"n": 0, "error": "gs-calendar-fix-failed"}
    joint_fix = {"updated": 0}
    try:
        from app.domain.joint_masters import align_joint_masters_dates

        joint_fix = align_joint_masters_dates(db, season=season)
    except Exception:  # noqa: BLE001
        joint_fix = {"updated": 0, "error": "joint-masters-align-failed"}
    # 丘网级别覆盖已物化 Tournament
    qiu_levels = {}
    try:
        from app.domain.sync_qiu_levels import repair_levels_from_qiu

        qiu_levels = repair_levels_from_qiu(db, season=season, update_capacity=True)
    except Exception as exc:  # noqa: BLE001
        qiu_levels = {"error": str(exc)}
    payload["saved"] = saved
    payload["preservedExternalIds"] = preserved_n
    payload["qiuCalendarWeeks"] = qiu_weeks
    payload["grandSlamCalendar"] = gs_fix
    payload["jointMastersAlign"] = joint_fix
    payload["qiuLevelsRepair"] = {
        "eventsUpdated": qiu_levels.get("eventsUpdated"),
        "tournamentsUpdated": qiu_levels.get("tournamentsUpdated"),
        "samples": (qiu_levels.get("events") or [])[:12],
        "error": qiu_levels.get("error"),
    }
    return payload
