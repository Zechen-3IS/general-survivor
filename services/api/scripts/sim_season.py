"""用今年真实赛历生成模拟玩家与选人/积分结果。

用法（在 services/api 下）:
  # 推荐：400 用户 + 截止今日已开赛站 + 报名调剂 + 丘网重放
  python -m scripts.sim_season --season 2026 --users 400 --as-of 2026-08-17

  # 跳过丘网重放（仅报名/调剂）
  python -m scripts.sim_season --users 400 --skip-replay

  # 含未开赛站
  python -m scripts.sim_season --all-events
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from app.core.db import Base, SessionLocal, engine
from app.crawl.persist_season import crawl_and_store
from app.domain.sim_season import simulate_season
from app.main import _ensure_sqlite_columns


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", type=int, default=2026)
    parser.add_argument("--users", type=int, default=400)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--as-of", type=str, default="")
    parser.add_argument(
        "--opened-only",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="仅物化/模拟 as_of 前已开赛的站（默认开；--no-opened-only 等同 --all-events）",
    )
    parser.add_argument(
        "--all-events",
        action="store_true",
        help="包含未开赛站（覆盖 --opened-only）",
    )
    parser.add_argument("--skip-crawl", action="store_true", help="不重新抓赛历，用库内 SeasonEvent")
    parser.add_argument("--no-clear", action="store_true", help="不清理上一轮 sim-* 数据")
    parser.add_argument("--skip-allocate", action="store_true", help="跳过报名/调剂")
    parser.add_argument("--skip-replay", action="store_true", help="跳过丘网同步与选人重放")
    args = parser.parse_args()

    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    opened_only = False if args.all_events else bool(args.opened_only)
    crawl_full = not opened_only

    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns()
    db = SessionLocal()
    try:
        if not args.skip_crawl:
            print(
                f"crawling {'full' if crawl_full else 'opened'} season {args.season}…",
                flush=True,
            )
            payload = crawl_and_store(
                db,
                season=args.season,
                opened_only=not crawl_full,
                include_wta_125=False,
                as_of=as_of,
            )
            print(
                "crawl counts:",
                payload.get("counts"),
                "errors:",
                payload.get("errors"),
                flush=True,
            )

        print(
            f"simulating users={args.users} allocate={not args.skip_allocate} "
            f"replay={not args.skip_replay}…",
            flush=True,
        )
        result = simulate_season(
            db,
            season=args.season,
            as_of=as_of,
            n_users=args.users,
            seed=args.seed,
            opened_only=opened_only,
            clear=not args.no_clear,
            run_allocate=not args.skip_allocate,
            run_replay=not args.skip_replay,
        )
    finally:
        db.close()

    out = Path(__file__).resolve().parents[1] / "data" / f"sim_season_{args.season}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    # 摘要写入：slotDetails / replayErrors 全量保留
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        k: result.get(k)
        for k in (
            "ok",
            "season",
            "asOf",
            "usersCreatedOrEnsured",
            "tournamentsMaterialized",
            "entries",
            "slotsAllocated",
            "reassignedCount",
            "qualCount",
            "replayedTournaments",
            "picks",
            "dayResults",
            "leaderboard",
        )
        if k in result
    }
    summary["replayErrorCount"] = len(result.get("replayErrors") or [])
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("wrote", out)


if __name__ == "__main__":
    main()
