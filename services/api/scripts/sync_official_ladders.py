"""同步丘网官方积分/奖金到本站每日 S/P。

用法:
  .venv/bin/python -m scripts.sync_official_ladders
  .venv/bin/python -m scripts.sync_official_ladders --limit 5
"""

from __future__ import annotations

import argparse
import json

from app.core.db import SessionLocal
from app.domain.sync_official_ladders import (
    refresh_pap_prizes_to_usd,
    sync_season_official_ladders,
)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--season", type=int, default=2026)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--no-live-calendar", action="store_true")
    p.add_argument("--no-survivor-schedule", action="store_true")
    p.add_argument("--usd-prizes", action="store_true", help="只把 PAP 奖金折成美元并重算奖池")
    args = p.parse_args()
    db = SessionLocal()
    try:
        if args.usd_prizes:
            out = refresh_pap_prizes_to_usd(db, season=args.season)
        else:
            out = sync_season_official_ladders(
                db,
                season=args.season,
                prefer_live_calendar=not args.no_live_calendar,
                use_survivor_schedule=not args.no_survivor_schedule,
                limit=args.limit,
            )
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
