from pathlib import Path
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import Base, SessionLocal, engine
from app import models as _models  # noqa: F401  确保 create_all 建出密保表
from app.routers import admin, admin_dev, auth, calendar, doubles, entries, me, picks, revive
from app.seed import (
    cleanup_demo_tournament,
    ensure_toronto_matches,
    ensure_washington_500,
    seed_if_empty,
)

settings = get_settings()

app = FastAPI(title=settings.app_name, version="0.8.0-web")
_cors = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
_cors_star = _cors == ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _cors_star else _cors,
    allow_credentials=not _cors_star,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(calendar.router)
app.include_router(me.router)
app.include_router(picks.router)
app.include_router(entries.router)
app.include_router(admin.router)
app.include_router(admin_dev.router)
app.include_router(revive.router)
app.include_router(doubles.router)

# 独立管理台静态页
_API_ROOT = Path(__file__).resolve().parents[1]  # .../services/api 或 ~/survivor-api
_ADMIN_CANDIDATES = [
    Path(__file__).resolve().parents[3] / "apps" / "admin",  # 仓库根/apps/admin
    _API_ROOT.parent / "apps" / "admin",  # Oracle: ~/apps/admin
    Path.home() / "apps" / "admin",
    Path("/apps/admin"),  # Docker 扁平布局
]
_ADMIN_UI = next((p for p in _ADMIN_CANDIDATES if p.is_dir()), None)
if _ADMIN_UI is not None:
    # 对外不宣传的管理台路径；/admin-ui 仅作兼容
    app.mount(
        "/gs-ops",
        StaticFiles(directory=str(_ADMIN_UI), html=True),
        name="gs-ops",
    )
    app.mount(
        "/admin-ui",
        StaticFiles(directory=str(_ADMIN_UI), html=True),
        name="admin-ui",
    )

# 球员头像等静态资源
_API_STATIC = Path(__file__).resolve().parents[1] / "static"
if (_API_STATIC / "players").is_dir():
    app.mount("/static", StaticFiles(directory=str(_API_STATIC)), name="static")


def _ensure_sqlite_columns() -> None:
    if not settings.database_url.startswith("sqlite"):
        return
    with engine.connect() as conn:
        entry_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(entries)")).fetchall()]
        if "accept_reassign" not in entry_cols:
            conn.execute(text("ALTER TABLE entries ADD COLUMN accept_reassign BOOLEAN DEFAULT 1"))
        if "start_from_qual" not in entry_cols:
            conn.execute(text("ALTER TABLE entries ADD COLUMN start_from_qual BOOLEAN DEFAULT 0"))
        entry_alters = {
            "tournament_points": "ALTER TABLE entries ADD COLUMN tournament_points FLOAT DEFAULT 0",
            "tournament_prize": "ALTER TABLE entries ADD COLUMN tournament_prize FLOAT DEFAULT 0",
            "revive_eta": "ALTER TABLE entries ADD COLUMN revive_eta FLOAT",
            "revive_out_day": "ALTER TABLE entries ADD COLUMN revive_out_day INTEGER",
            "prize_eligible": "ALTER TABLE entries ADD COLUMN prize_eligible BOOLEAN DEFAULT 1",
            "original_tournament_id": "ALTER TABLE entries ADD COLUMN original_tournament_id VARCHAR(64)",
            "registered_at_ms": "ALTER TABLE entries ADD COLUMN registered_at_ms INTEGER DEFAULT 0",
            "start_from_qual": "ALTER TABLE entries ADD COLUMN start_from_qual BOOLEAN DEFAULT 0",
            "has_day1_bye": "ALTER TABLE entries ADD COLUMN has_day1_bye BOOLEAN DEFAULT 0",
        }
        for name, ddl in entry_alters.items():
            if name not in entry_cols and name != "accept_reassign":
                # re-read after possible accept_reassign add
                pass
        entry_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(entries)")).fetchall()]
        for name, ddl in entry_alters.items():
            if name not in entry_cols:
                conn.execute(text(ddl))

        user_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(users)")).fetchall()]
        if "wallet" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN wallet FLOAT DEFAULT 0"))
        if "role" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN role VARCHAR(16) DEFAULT 'player'"))
        if "password_hash" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN password_hash VARCHAR(255)"))

        match_cols = [r[1] for r in conn.execute(text("PRAGMA table_info(matches)")).fetchall()]
        match_alters = {
            "winner_player_id": "ALTER TABLE matches ADD COLUMN winner_player_id VARCHAR(64)",
            "score_text": "ALTER TABLE matches ADD COLUMN score_text VARCHAR(64) DEFAULT ''",
            "source": "ALTER TABLE matches ADD COLUMN source VARCHAR(32) DEFAULT 'seed'",
            "last_synced_at_ms": "ALTER TABLE matches ADD COLUMN last_synced_at_ms INTEGER DEFAULT 0",
            "admin_override": "ALTER TABLE matches ADD COLUMN admin_override BOOLEAN DEFAULT 0",
            "start_at_ms": "ALTER TABLE matches ADD COLUMN start_at_ms INTEGER DEFAULT 0",
            "discipline": "ALTER TABLE matches ADD COLUMN discipline VARCHAR(16) DEFAULT 'singles'",
            "player_a2_id": "ALTER TABLE matches ADD COLUMN player_a2_id VARCHAR(64)",
            "player_a2_name": "ALTER TABLE matches ADD COLUMN player_a2_name VARCHAR(64)",
            "player_b2_id": "ALTER TABLE matches ADD COLUMN player_b2_id VARCHAR(64)",
            "player_b2_name": "ALTER TABLE matches ADD COLUMN player_b2_name VARCHAR(64)",
            "team_a_id": "ALTER TABLE matches ADD COLUMN team_a_id VARCHAR(128)",
            "team_b_id": "ALTER TABLE matches ADD COLUMN team_b_id VARCHAR(128)",
            "winner_team_id": "ALTER TABLE matches ADD COLUMN winner_team_id VARCHAR(128)",
        }
        for name, ddl in match_alters.items():
            if name not in match_cols:
                conn.execute(text(ddl))

        tour_cols = [
            r[1] for r in conn.execute(text("PRAGMA table_info(tournaments)")).fetchall()
        ]
        tour_alters = {
            "doubles_score_ladder_json": "ALTER TABLE tournaments ADD COLUMN doubles_score_ladder_json TEXT DEFAULT '[]'",
            "doubles_prize_ladder_json": "ALTER TABLE tournaments ADD COLUMN doubles_prize_ladder_json TEXT DEFAULT '[]'",
            "doubles_bye_n": "ALTER TABLE tournaments ADD COLUMN doubles_bye_n INTEGER DEFAULT 0",
            "qual_bye_n": "ALTER TABLE tournaments ADD COLUMN qual_bye_n INTEGER DEFAULT 0",
            "main_draw_size": "ALTER TABLE tournaments ADD COLUMN main_draw_size INTEGER DEFAULT 0",
            "qual_draw_size": "ALTER TABLE tournaments ADD COLUMN qual_draw_size INTEGER DEFAULT 0",
            "doubles_draw_size": "ALTER TABLE tournaments ADD COLUMN doubles_draw_size INTEGER DEFAULT 0",
        }
        for name, ddl in tour_alters.items():
            if name not in tour_cols:
                conn.execute(text(ddl))

        season_cols = [
            r[1] for r in conn.execute(text("PRAGMA table_info(season_events)")).fetchall()
        ]
        if season_cols and "name_zh" not in season_cols:
            conn.execute(
                text("ALTER TABLE season_events ADD COLUMN name_zh VARCHAR(64) DEFAULT ''")
            )

        slot_cols = [
            r[1] for r in conn.execute(text("PRAGMA table_info(calendar_slots)")).fetchall()
        ]
        if slot_cols and "registration_closed" not in slot_cols:
            conn.execute(
                text(
                    "ALTER TABLE calendar_slots ADD COLUMN registration_closed "
                    "BOOLEAN DEFAULT 0"
                )
            )
        slot_cols = [
            r[1] for r in conn.execute(text("PRAGMA table_info(calendar_slots)")).fetchall()
        ]
        if slot_cols and "wta_registration_closed" not in slot_cols:
            conn.execute(
                text(
                    "ALTER TABLE calendar_slots ADD COLUMN wta_registration_closed "
                    "BOOLEAN DEFAULT 0"
                )
            )
        if slot_cols and "wta_registration_close_at_ms" not in slot_cols:
            conn.execute(
                text(
                    "ALTER TABLE calendar_slots ADD COLUMN wta_registration_close_at_ms "
                    "INTEGER DEFAULT 0"
                )
            )

        card_cols = [
            r[1] for r in conn.execute(text("PRAGMA table_info(revive_cards)")).fetchall()
        ]
        if card_cols:
            card_alters = {
                "origin": "ALTER TABLE revive_cards ADD COLUMN origin VARCHAR(16) DEFAULT 'other'",
                "origin_ref": "ALTER TABLE revive_cards ADD COLUMN origin_ref VARCHAR(64)",
                "created_at_ms": "ALTER TABLE revive_cards ADD COLUMN created_at_ms INTEGER DEFAULT 0",
                "discipline": "ALTER TABLE revive_cards ADD COLUMN discipline VARCHAR(16) DEFAULT 'singles'",
            }
            for name, ddl in card_alters.items():
                if name not in card_cols:
                    conn.execute(text(ddl))

        de_cols = [
            r[1]
            for r in conn.execute(text("PRAGMA table_info(doubles_entries)")).fetchall()
        ]
        if de_cols and "has_day1_bye" not in de_cols:
            conn.execute(
                text(
                    "ALTER TABLE doubles_entries ADD COLUMN has_day1_bye BOOLEAN DEFAULT 0"
                )
            )

        pick_cols = [
            r[1] for r in conn.execute(text("PRAGMA table_info(daily_picks)")).fetchall()
        ]
        if pick_cols and "main_opponent_id" not in pick_cols:
            conn.execute(
                text(
                    "ALTER TABLE daily_picks ADD COLUMN main_opponent_id VARCHAR(64)"
                )
            )

        dpick_cols = [
            r[1]
            for r in conn.execute(
                text("PRAGMA table_info(doubles_daily_picks)")
            ).fetchall()
        ]
        if dpick_cols and "main_opponent_team_id" not in dpick_cols:
            conn.execute(
                text(
                    "ALTER TABLE doubles_daily_picks ADD COLUMN main_opponent_team_id VARCHAR(128)"
                )
            )

        # 同一用户同一站仅允许一条 alive 报名（防连点重复）
        idx_rows = conn.execute(text("PRAGMA index_list(entries)")).fetchall()
        idx_names = {r[1] for r in idx_rows}
        if "uq_entries_user_tour_alive" not in idx_names:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX uq_entries_user_tour_alive "
                    "ON entries(user_id, tournament_id) WHERE status = 'alive'"
                )
            )
        conn.commit()


@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns()
    db = SessionLocal()
    try:
        seed_if_empty(db)
        cleanup_demo_tournament(db)
        ensure_toronto_matches(db)
        ensure_washington_500(db)
        try:
            from app.domain.bye_ops import enforce_player_bye_policy

            enforce_player_bye_policy(db)
            db.commit()
        except Exception:
            db.rollback()
            logging.getLogger(__name__).exception("bye policy failed")
        # 不在启动时自动创建演示账号；管理台登录时再 ensure_demo_user
    finally:
        db.close()
    try:
        from app.domain.live_poller import start_live_poller

        start_live_poller()
    except Exception:
        logging.getLogger(__name__).exception("live poller failed to start")


@app.get("/health")
def health():
    return {"ok": True, "version": "0.8.0-web"}
