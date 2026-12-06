"""用丘网 calendar_list 校正本赛季赛事级别。

用法：
  cd services/api
  .venv/bin/python -m scripts.repair_qiu_levels
  .venv/bin/python -m scripts.repair_qiu_levels --audit-only
"""

from __future__ import annotations

import argparse
import json
import sys

from app.core.db import SessionLocal
from app.domain.sync_qiu_levels import audit_levels_vs_qiu, repair_levels_from_qiu


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="丘网级别对账/修复")
    p.add_argument("--season", type=int, default=2026)
    p.add_argument("--audit-only", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    db = SessionLocal()
    try:
        if args.audit_only:
            out = audit_levels_vs_qiu(db, season=args.season)
        else:
            out = repair_levels_from_qiu(db, season=args.season)
            out["audit"] = audit_levels_vs_qiu(db, season=args.season)
    finally:
        db.close()

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    elif args.audit_only:
        print(
            f"ok={out.get('matchedOk')} mismatches={len(out.get('mismatches') or [])} "
            f"missing={len(out.get('missingOnQiu') or [])}"
        )
        for m in out.get("mismatches") or []:
            print(f"  {m['tour']} {m['name']}: DB={m['db']} 丘网={m['qiu']}")
    else:
        print(
            f"repaired events={out.get('eventsUpdated')} tournaments={out.get('tournamentsUpdated')}"
        )
        for e in out.get("events") or []:
            print(f"  {e['tour']} {e['name']}: {e['from']} -> {e['to']}")
        au = out.get("audit") or {}
        print(
            f"audit ok={au.get('matchedOk')} mismatches={len(au.get('mismatches') or [])}"
        )
    bad = (out.get("audit") or out).get("mismatches") or []
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
