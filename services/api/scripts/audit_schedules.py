#!/usr/bin/env python3
"""赛历/赛程健康检查与可选批量修复。

用法：
  .venv/bin/python -m scripts.audit_schedules
  .venv/bin/python -m scripts.audit_schedules --repair --tour ATP --limit 15
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.db import SessionLocal  # noqa: E402
from app.domain.schedule_audit import (  # noqa: E402
    audit_season_schedules,
    repair_season_schedules,
)


def main() -> None:
    p = argparse.ArgumentParser(description="Audit / repair season schedules")
    p.add_argument("--season", type=int, default=2026)
    p.add_argument("--repair", action="store_true")
    p.add_argument("--tour", default="ATP", help="ATP | WTA | ALL")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-sync", action="store_true", help="repair 时只修正大满贯周，不同步丘网签表")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    db = SessionLocal()
    try:
        if args.repair:
            tour = None if args.tour.upper() == "ALL" else args.tour.upper()
            result = repair_season_schedules(
                db,
                season=args.season,
                sync_finished=not args.no_sync,
                tour=tour,
                limit=None if args.limit < 0 else args.limit,
            )
        else:
            result = audit_season_schedules(db, season=args.season)

        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return

        if args.repair:
            print("grandSlam", result.get("grandSlamCalendar"))
            print(f"synced {result.get('syncedN')}  errors {result.get('errorN')}")
            for s in result.get("synced") or []:
                sch = s.get("schedule") or {}
                print(
                    f"  OK {s.get('name')}: {sch.get('calendarStart')}~{sch.get('calendarEnd')}"
                    f" main {sch.get('startDate')}~{sch.get('endDate')} matches={s.get('matches')}"
                )
            for e in result.get("syncErrors") or []:
                print(f"  ERR {e.get('name')}: {e.get('error')}")
            after = (result.get("auditAfter") or {}).get("byFlag") or {}
            print("auditAfter flags", after)
            return

        totals = result.get("totals") or {}
        print(
            f"season {result.get('season')} asOf {result.get('asOf')} "
            f"events={totals.get('events')} ok={totals.get('ok')} "
            f"issues={totals.get('issues')} syncable={totals.get('finishedSyncable')}"
        )
        print("byFlag", result.get("byFlag"))
        print("--- finished_syncable (sample) ---")
        for row in (result.get("finishedSyncable") or [])[:25]:
            print(
                f"  {row.get('tour')} {row.get('level')} {row.get('name')} "
                f"{row.get('startDate')} draw={row.get('liveTennisDrawId')}"
            )
        left = len(result.get("finishedSyncable") or [])
        if left > 25:
            print(f"  ... +{left - 25} more")
    finally:
        db.close()


if __name__ == "__main__":
    main()
