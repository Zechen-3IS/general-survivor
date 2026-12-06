#!/usr/bin/env python3
"""清空全部玩家/模拟局数据，并切换到指定赛季赛历（默认 2027）。

用法（services/api 下，需已配置 DATABASE_URL）:
  python -m scripts.reset_to_season --season 2027
"""

from __future__ import annotations

import argparse
import json
from datetime import date

from sqlalchemy import delete, select, text

from app.core.db import Base, SessionLocal, engine
from app.crawl.persist_season import crawl_and_store
from app.domain.entry_ops import materialize_season_events
from app.models import (
    CalendarSlot,
    ConsumedPlayer,
    DailyPick,
    DayResult,
    Entry,
    Match,
    ReviveCard,
    SeasonEvent,
    Tournament,
    TournamentDay,
    User,
)


def wipe_all_play_data(db) -> dict:
    """回到「还没有用户注册」：清空账号与全部局内表（保留表结构）。"""
    counts = {}
    for model, name in [
        (DailyPick, "daily_picks"),
        (DayResult, "day_results"),
        (ConsumedPlayer, "consumed_players"),
        (Entry, "entries"),
        (ReviveCard, "revive_cards"),
        (Match, "matches"),
        (TournamentDay, "tournament_days"),
        (Tournament, "tournaments"),
        (CalendarSlot, "calendar_slots"),
        (SeasonEvent, "season_events"),
        (User, "users"),
    ]:
        n = db.execute(delete(model)).rowcount
        counts[name] = int(n or 0)
    db.commit()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", type=int, default=2027)
    parser.add_argument(
        "--as-of",
        type=str,
        default="",
        help="YYYY-MM-DD，默认今天（用于 finished 判定）",
    )
    parser.add_argument(
        "--skip-crawl",
        action="store_true",
        help="不重新抓丘网，仅清空后物化库内已有 season_events",
    )
    args = parser.parse_args()
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        wiped = wipe_all_play_data(db)
        crawl_info = None
        if not args.skip_crawl:
            crawl_info = crawl_and_store(
                db,
                season=args.season,
                opened_only=False,
                include_wta_125=False,
                as_of=as_of,
            )
        # 去掉其他赛季残留（wipe 已清 season_events；再保险）
        db.execute(delete(SeasonEvent).where(SeasonEvent.season != args.season))
        db.commit()

        mat = materialize_season_events(
            db,
            season=args.season,
            as_of=as_of,
            opened_only=False,
            create_sim_users=False,
        )
        # 确认无用户
        users_left = db.scalar(select(User.id).limit(1))
        seasons = list(
            db.execute(text("select season, count(*) from season_events group by season"))
        )
        out = {
            "ok": True,
            "wiped": wiped,
            "crawl": {
                "ok": (crawl_info or {}).get("ok"),
                "counts": (crawl_info or {}).get("counts"),
                "errors": (crawl_info or {}).get("errors"),
            }
            if crawl_info
            else None,
            "materialize": mat,
            "usersLeft": bool(users_left),
            "seasonEventCounts": {int(s): int(c) for s, c in seasons},
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
