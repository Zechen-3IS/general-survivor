"""赛历/赛程系统性健康检查。

覆盖已知故障模式：
1. 完结站仍只有示意场（sim），未同步丘网真实签表
2. 赛历周早于正赛 ≥5 天
3. 大满贯仍落在资格赛周
4. 日历跨度异常偏长（未裁正赛）
5. 缺少丘网 drawId
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.sim_season import sim_tournament_id
from app.domain.tournament_replay import (
    LEGACY_REAL_SOURCES,
    REAL_MATCH_SOURCE,
    _is_grand_slam_level,
    apply_grand_slam_calendar_weeks,
    sync_and_replay_tournament,
)
from app.domain.united_cup import is_excluded_team_event
from app.models import Match, SeasonEvent, Tournament, TournamentDay


def _raw(ev: SeasonEvent) -> dict:
    try:
        raw = json.loads(ev.raw_json or "{}")
    except json.JSONDecodeError:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def _draw_id(raw: dict) -> Optional[str]:
    did = str(raw.get("liveTennisDrawId") or "").strip()
    return did or None


def audit_season_schedules(
    db: Session,
    *,
    season: int = 2026,
    as_of: Optional[date] = None,
) -> dict:
    """全量检查本赛季站次，返回分组问题清单。"""
    as_of = as_of or date.today()
    events = list(
        db.scalars(
            select(SeasonEvent)
            .where(SeasonEvent.season == season)
            .order_by(SeasonEvent.start_date.asc(), SeasonEvent.tour.asc())
        )
    )
    issues: List[dict] = []
    ok_n = 0
    skipped_united = 0

    for ev in events:
        if is_excluded_team_event(
            ev.name,
            name_zh=ev.name_zh or "",
            city=ev.city or "",
            level=ev.level or "",
            external_id=ev.external_id or "",
        ):
            skipped_united += 1
            continue

        raw = _raw(ev)
        tid = sim_tournament_id(ev.season, ev.tour, ev.external_id)
        t = db.get(Tournament, tid)
        finished = bool(ev.end_date and ev.end_date < as_of)
        span = (
            (ev.end_date - ev.start_date).days + 1
            if ev.start_date and ev.end_date
            else 0
        )
        draw_id = _draw_id(raw)
        md_s = str(raw.get("mainDrawStart") or "").strip()
        md_e = str(raw.get("mainDrawEnd") or "").strip()
        flags: List[str] = []

        row: Dict[str, Any] = {
            "tour": ev.tour,
            "name": ev.name_zh or ev.name,
            "level": ev.level,
            "externalId": ev.external_id,
            "tournamentId": tid if t else None,
            "startDate": ev.start_date.isoformat() if ev.start_date else "",
            "endDate": ev.end_date.isoformat() if ev.end_date else "",
            "isoWeek": ev.start_date.isocalendar()[1] if ev.start_date else None,
            "spanDays": span,
            "finished": finished,
            "drawId": draw_id,
            "mainDrawStart": md_s,
            "mainDrawEnd": md_e,
            "hasPlayable": bool(t),
        }

        if not t:
            flags.append("no_tournament")
        else:
            n_real = int(
                db.scalar(
                    select(func.count())
                    .select_from(Match)
                    .where(
                        Match.tournament_id == tid,
                        Match.source.in_(LEGACY_REAL_SOURCES),
                    )
                )
                or 0
            )
            n_qiu = int(
                db.scalar(
                    select(func.count())
                    .select_from(Match)
                    .where(
                        Match.tournament_id == tid,
                        Match.source == REAL_MATCH_SOURCE,
                    )
                )
                or 0
            )
            n_sim = int(
                db.scalar(
                    select(func.count())
                    .select_from(Match)
                    .where(Match.tournament_id == tid, Match.source == "sim")
                )
                or 0
            )
            n_days = int(
                db.scalar(
                    select(func.count())
                    .select_from(TournamentDay)
                    .where(TournamentDay.tournament_id == tid)
                )
                or 0
            )
            row.update(
                {
                    "realMatches": n_real,
                    "qiuMatches": n_qiu,
                    "simMatches": n_sim,
                    "dayRows": n_days,
                    "tournamentStart": t.start_date.isoformat() if t.start_date else "",
                    "tournamentEnd": t.end_date.isoformat() if t.end_date else "",
                }
            )
            if not draw_id:
                flags.append("missing_qiu_draw_id")
            if finished and n_real == 0:
                flags.append("finished_no_real")
            if finished and n_sim > 0 and n_real == 0:
                flags.append("finished_stub_only")
            if finished and draw_id and n_qiu == 0:
                flags.append("finished_syncable")
            if span >= 14 and not _is_grand_slam_level(ev.level or ""):
                flags.append("long_calendar_span")
            if md_s:
                try:
                    gap = (date.fromisoformat(md_s) - ev.start_date).days
                except ValueError:
                    gap = None
                row["gapToMain"] = gap
                if gap is not None and gap >= 5 and ev.start_date.isoformat() != md_s:
                    flags.append("calendar_before_main_by_5d")
            if _is_grand_slam_level(ev.level or ""):
                if not md_s and span >= 14:
                    flags.append("gs_possibly_qual_window")
                elif md_s and ev.start_date.isoformat() != md_s:
                    flags.append("gs_calendar_not_main")

        if flags:
            row["flags"] = flags
            issues.append(row)
        else:
            ok_n += 1

    by_flag = Counter(f for r in issues for f in r.get("flags") or [])
    syncable = [
        r
        for r in issues
        if "finished_syncable" in (r.get("flags") or []) and r.get("tournamentId")
    ]
    return {
        "season": season,
        "asOf": as_of.isoformat(),
        "totals": {
            "events": len(events) - skipped_united,
            "ok": ok_n,
            "issues": len(issues),
            "skippedUnitedCup": skipped_united,
            "finishedSyncable": len(syncable),
        },
        "byFlag": dict(by_flag),
        "issues": issues,
        "finishedSyncable": [
            {
                "tournamentId": r["tournamentId"],
                "tour": r["tour"],
                "name": r["name"],
                "level": r["level"],
                "drawId": r.get("drawId"),
                "startDate": r["startDate"],
            }
            for r in syncable
        ],
        "note": (
            "finished_stub_only=完结站仍是示意场；"
            "finished_syncable=有丘网 drawId 可批量重算；"
            "missing_qiu_draw_id=未绑定丘网签表；"
            "calendar_before_main_by_5d / long_calendar_span=赛历窗早于正赛；"
            "gs_*=大满贯资格赛窗问题"
        ),
    }


def repair_season_schedules(
    db: Session,
    *,
    season: int = 2026,
    sync_finished: bool = True,
    tour: Optional[str] = None,
    limit: Optional[int] = None,
    seed: int = 2026,
    as_of: Optional[date] = None,
) -> dict:
    """统一修复：大满贯赛历周 +（可选）完结站丘网签表同步重放。"""
    as_of = as_of or date.today()
    gs = apply_grand_slam_calendar_weeks(db, season=season, fetch_qiu_if_needed=False)

    synced: List[dict] = []
    errors: List[dict] = []
    if sync_finished:
        audit = audit_season_schedules(db, season=season, as_of=as_of)
        targets = audit.get("finishedSyncable") or []
        if tour:
            targets = [x for x in targets if x.get("tour") == tour.upper()]
        level_rank = {"250": 0, "500": 1, "125": 2, "1000": 3, "GS": 4}

        def _rank(x: dict) -> tuple:
            lv = str(x.get("level") or "").upper().replace("WTA ", "").replace("ATP ", "")
            return (level_rank.get(lv, 5), x.get("startDate") or "")

        targets = sorted(targets, key=_rank)
        if limit is not None:
            targets = targets[: max(0, int(limit))]

        for item in targets:
            tid = item["tournamentId"]
            try:
                info = sync_and_replay_tournament(db, tid, seed=seed)
                synced.append(
                    {
                        "tournamentId": tid,
                        "name": item.get("name"),
                        "schedule": info.get("schedule"),
                        "matches": (info.get("sync") or {}).get("matches"),
                        "picks": (info.get("replay") or {}).get("picks"),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(
                    {
                        "tournamentId": tid,
                        "name": item.get("name"),
                        "error": str(exc),
                    }
                )

    after = audit_season_schedules(db, season=season, as_of=as_of)
    return {
        "grandSlamCalendar": gs,
        "synced": synced,
        "syncErrors": errors,
        "syncedN": len(synced),
        "errorN": len(errors),
        "auditAfter": {
            "totals": after["totals"],
            "byFlag": after["byFlag"],
            "finishedSyncableLeft": after["totals"].get("finishedSyncable"),
        },
    }
