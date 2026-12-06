#!/usr/bin/env python3
"""抓取本赛季 ATP/WTA 已开设巡回赛并落盘。

用法（在 services/api 下）:
  source .venv/bin/activate
  python -m scripts.crawl_season --season 2026 --opened-only
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from app.core.db import Base, SessionLocal, engine
from app.crawl.persist_season import crawl_and_store
from app.crawl.season_calendar import crawl_season_calendar


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", type=int, default=2026)
    parser.add_argument("--opened-only", action="store_true", default=True)
    parser.add_argument("--full-season", action="store_true", help="抓全年，不只已开赛")
    parser.add_argument("--include-wta-125", action="store_true")
    parser.add_argument("--as-of", type=str, default="", help="YYYY-MM-DD")
    parser.add_argument("--no-db", action="store_true")
    args = parser.parse_args()

    opened_only = not args.full_season
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()

    out_dir = Path(__file__).resolve().parents[1] / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"season_{args.season}_{'opened' if opened_only else 'full'}.json"

    if args.no_db:
        payload = crawl_season_calendar(
            args.season,
            opened_only=opened_only,
            as_of=as_of,
            include_wta_125=args.include_wta_125,
        )
    else:
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            payload = crawl_and_store(
                db,
                season=args.season,
                opened_only=opened_only,
                include_wta_125=args.include_wta_125,
                as_of=as_of,
            )
        finally:
            db.close()

    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": payload.get("ok"), "counts": payload.get("counts"), "file": str(out_path), "errors": payload.get("errors")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
