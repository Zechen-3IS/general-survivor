"""报名调剂压力模拟 CLI。

用法：
  cd services/api
  .venv/bin/python -m scripts.sim_registration --users 120 --tour ATP
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from app.core.db import SessionLocal
from app.domain.sim_registration import simulate_registration_reassign


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="模拟报名调剂 / 资格赛")
    p.add_argument("--tour", default="ATP", choices=["ATP", "WTA"])
    p.add_argument("--users", type=int, default=120)
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--accept-ratio", type=float, default=0.65)
    p.add_argument("--slot", default="", help="指定 CalendarSlot id")
    p.add_argument("--primary", default="", help="热门报名站 tournament id")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    db = SessionLocal()
    try:
        out = simulate_registration_reassign(
            db,
            tour=args.tour,
            users=args.users,
            seed=args.seed,
            accept_reassign_ratio=args.accept_ratio,
            slot_id=args.slot or None,
            primary_tournament_id=args.primary or None,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    sc = out.get("scenario") or {}
    sm = out.get("summary") or {}
    print(f"slot={sc.get('slotId')} tour={sc.get('tour')} primary={sc.get('primaryName')}")
    print(f"users={sc.get('users')} n={sm.get('n')} m={sm.get('m')} capacities={sm.get('capacities')}")
    print(f"drawCounts={sm.get('drawCounts')}")
    print(f"reasonCounts={sm.get('reasonCounts')}")
    print(
        f"triggeredReassign={sm.get('triggeredReassign')} ({sm.get('reassignedN')})  "
        f"triggeredQualifying={sm.get('triggeredQualifying')} ({sm.get('qualifyingN')})"
    )
    print("byStation:")
    for tid, row in (sm.get("byStation") or {}).items():
        print(
            f"  {row.get('name')}: main={row.get('main')} qual={row.get('qual')} "
            f"c={row.get('candidateCapacity')}/{row.get('capacity')}"
        )
    samples = out.get("samples") or {}
    if samples.get("reassigned"):
        print("reassigned samples:")
        for s in samples["reassigned"][:5]:
            print(f"  {s['nickname']} rank={s['rank']} -> {s['to']} ({s['reason']})")
    if samples.get("qualifying"):
        print("qualifying samples:")
        for s in samples["qualifying"][:5]:
            print(
                f"  {s['nickname']} rank={s['rank']} accept={s['acceptReassign']} ({s['reason']})"
            )
    ok = bool(sm.get("triggeredReassign")) and bool(sm.get("triggeredQualifying"))
    print("OK" if ok else "PARTIAL (check capacities / user count)")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
