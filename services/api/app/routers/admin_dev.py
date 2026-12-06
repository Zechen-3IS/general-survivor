from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_admin_user
from app.crawl.adapters.fixture import FIXTURE_SCENARIOS, build_override_event, fetch_fixture_events
from app.crawl.persist_season import crawl_and_store, list_season_events
from app.crawl.router import list_sources_status, route_match_events
from app.domain.match_sync import apply_match_events
from app.domain.settlement import settle_finished_matches
from app.models import DailyPick, Match, User

router = APIRouter(prefix="/admin/dev", tags=["admin-dev"])


class MatchIdBody(BaseModel):
    matchId: str


class SyncBody(BaseModel):
    useFixtureFallback: bool = True
    fixtureScenario: str = "demo-day"
    settle: bool = True


class FixtureBody(BaseModel):
    scenario: str = "finish-m1-a"
    settle: bool = True


class OverrideBody(BaseModel):
    matchId: str
    status: str = Field(description="scheduled | in_progress | finished")
    winnerSide: Optional[str] = Field(default=None, description="a | b，finished 时建议填写")
    scoreText: str = ""
    settle: bool = True


class CrawlSeasonBody(BaseModel):
    season: int = 2026
    openedOnly: bool = False
    includeWta125: bool = False
    asOf: Optional[str] = None


class MaterializeSeasonBody(BaseModel):
    season: int = 2027
    openedOnly: bool = False
    asOf: Optional[str] = None
    createSimUsers: bool = False


class SimSeasonBody(BaseModel):
    season: int = 2026
    users: int = Field(default=400, ge=10, le=500)
    seed: int = 2026
    asOf: Optional[str] = None
    openedOnly: bool = False
    skipCrawl: bool = False
    clear: bool = True
    runAllocate: bool = True
    runReplay: bool = True


class SyncOfficialLaddersBody(BaseModel):
    season: int = 2026
    preferLiveCalendar: bool = True
    useSurvivorSchedule: bool = True
    limit: Optional[int] = None


class SimRegistrationBody(BaseModel):
    tour: str = Field(default="ATP", description="ATP | WTA")
    users: int = Field(default=120, ge=20, le=500)
    seed: int = 2026
    acceptReassignRatio: float = Field(default=0.65, ge=0.05, le=0.95)
    slotId: Optional[str] = None
    primaryTournamentId: Optional[str] = None
    openTournaments: bool = True


@router.post("/crawl-season-calendar")
def crawl_season_calendar_api(
    body: CrawlSeasonBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """真实抓取本赛季 ATP/WTA 巡回赛日历并入库。"""
    _ = user
    from datetime import date as date_cls

    as_of = date_cls.fromisoformat(body.asOf) if body.asOf else None
    payload = crawl_and_store(
        db,
        season=body.season,
        opened_only=body.openedOnly,
        include_wta_125=body.includeWta125,
        as_of=as_of,
    )
    return {
        "ok": payload.get("ok"),
        "season": payload.get("season"),
        "counts": payload.get("counts"),
        "errors": payload.get("errors"),
        "sources": payload.get("sources"),
        "saved": payload.get("saved"),
        "asOf": payload.get("asOf"),
        "sample": (payload.get("tournaments") or [])[:8],
    }


@router.post("/materialize-season")
def materialize_season_api(
    body: MaterializeSeasonBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """把赛历 SeasonEvent 物化为可报名 Tournament（默认含未开赛全年站）。"""
    _ = user
    from datetime import date as date_cls

    from app.domain.entry_ops import materialize_season_events

    as_of = date_cls.fromisoformat(body.asOf) if body.asOf else date_cls.today()
    return materialize_season_events(
        db,
        season=body.season,
        as_of=as_of,
        opened_only=body.openedOnly,
        create_sim_users=body.createSimUsers,
    )


@router.post("/sim-season")
def sim_season_api(
    body: SimSeasonBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """抓取真实赛历并为每站生成模拟玩家、选人与本站积分。"""
    _ = user
    from datetime import date as date_cls

    from app.domain.sim_season import simulate_season

    as_of = date_cls.fromisoformat(body.asOf) if body.asOf else date_cls.today()
    crawl_info = None
    if not body.skipCrawl:
        crawl_info = crawl_and_store(
            db,
            season=body.season,
            opened_only=body.openedOnly,
            include_wta_125=False,
            as_of=as_of,
        )
    result = simulate_season(
        db,
        season=body.season,
        as_of=as_of,
        n_users=body.users,
        seed=body.seed,
        opened_only=body.openedOnly,
        clear=body.clear,
        run_allocate=body.runAllocate,
        run_replay=body.runReplay,
    )
    return {"crawl": crawl_info, "simulate": result}


class RepairQiuLevelsBody(BaseModel):
    season: int = 2026
    updateCapacity: bool = True


@router.post("/repair-qiu-levels")
def repair_qiu_levels_api(
    body: RepairQiuLevelsBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """用丘网 calendar_list 最新级别校正赛历与已开设站。"""
    _ = user
    from app.domain.sync_qiu_levels import repair_levels_from_qiu

    return repair_levels_from_qiu(
        db, season=body.season, update_capacity=body.updateCapacity
    )


@router.get("/audit-qiu-levels")
def audit_qiu_levels_api(
    season: int = 2026,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """对账：库内级别 vs 丘网 calendar_list。"""
    _ = user
    from app.domain.sync_qiu_levels import audit_levels_vs_qiu

    return audit_levels_vs_qiu(db, season=season)


@router.post("/sim-registration-reassign")
def sim_registration_reassign_api(
    body: SimRegistrationBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """同周多站堆报名并执行调剂，触发调剂正赛 + 资格赛。"""
    _ = user
    from app.domain.sim_registration import simulate_registration_reassign

    try:
        return simulate_registration_reassign(
            db,
            tour=body.tour,
            users=body.users,
            seed=body.seed,
            accept_reassign_ratio=body.acceptReassignRatio,
            slot_id=body.slotId,
            primary_tournament_id=body.primaryTournamentId,
            open_tournaments=body.openTournaments,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sync-official-ladders")
def sync_official_ladders_api(
    body: SyncOfficialLaddersBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """从丘网签表 PAP 同步各站官方积分/奖金到每日 S/P。"""
    _ = user
    from app.domain.sync_official_ladders import sync_season_official_ladders

    return sync_season_official_ladders(
        db,
        season=body.season,
        prefer_live_calendar=body.preferLiveCalendar,
        use_survivor_schedule=body.useSurvivorSchedule,
        limit=body.limit,
    )


class RepairSeasonSchedulesBody(BaseModel):
    season: int = 2026
    syncFinished: bool = True
    tour: Optional[str] = Field(default="ATP", description="ATP | WTA | null=全部")
    limit: Optional[int] = Field(default=20, description="最多同步多少完结站；null=不限制")
    seed: int = 2026


class QiuCalendarWeeksBody(BaseModel):
    season: int = 2026


@router.post("/sync-tournament-replay")
def sync_tournament_replay_api(
    body: SyncTournamentReplayBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """同步丘网真实签表/赛果，并按真结果重放模拟选人结算。"""
    _ = user
    from app.domain.tournament_replay import sync_and_replay_tournament

    try:
        return sync_and_replay_tournament(
            db,
            body.tournamentId,
            include_qualifying=body.includeQualifying,
            seed=body.seed,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/audit-season-schedules")
def audit_season_schedules_api(
    season: int = Query(default=2026),
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """全量检查赛历虚窗 / 完结站示意场 / 大满贯归周等问题。"""
    _ = user
    from app.domain.schedule_audit import audit_season_schedules

    return audit_season_schedules(db, season=season)


@router.post("/repair-season-schedules")
def repair_season_schedules_api(
    body: RepairSeasonSchedulesBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """统一修复：大满贯赛历周 + 批量同步完结站丘网签表并重放选人。"""
    _ = user
    from app.domain.schedule_audit import repair_season_schedules

    return repair_season_schedules(
        db,
        season=body.season,
        sync_finished=body.syncFinished,
        tour=body.tour,
        limit=body.limit,
        seed=body.seed,
    )


@router.post("/sync-qiu-calendar-weeks")
def sync_qiu_calendar_weeks_api(
    body: QiuCalendarWeeksBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """从丘网 calendar_list 同步巡回赛周（赛历归周权威）。"""
    _ = user
    from app.domain.qiu_calendar_weeks import apply_qiu_calendar_weeks

    return apply_qiu_calendar_weeks(db, season=body.season, prefer_live=True)


@router.get("/season-calendar/{season}")
def admin_season_calendar(
    season: int,
    tour: Optional[str] = Query(default=None),
    openedOnly: bool = Query(default=True),
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = user
    rows = list_season_events(db, season, tour=tour, opened_only=openedOnly)
    return {"season": season, "count": len(rows), "tournaments": rows}


@router.get("/sources")
def sources_status(user: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    _ = user
    matches = list(db.scalars(select(Match).limit(20)))
    return list_sources_status(matches)


@router.post("/sync-scores")
def sync_scores(
    body: SyncBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """官网 → 丘网 → fixture 降级；可选随后日结算。"""
    _ = user
    matches = list(db.scalars(select(Match)))
    fetched = route_match_events(
        matches,
        use_fixture_fallback=body.useFixtureFallback,
        fixture_scenario=body.fixtureScenario,
    )
    if not fetched.ok:
        raise HTTPException(status_code=502, detail=fetched.error or "同步失败")

    applied = apply_match_events(db, fetched.events)
    settled: List[dict] = []
    if body.settle:
        settled = settle_finished_matches(db)

    return {
        "ok": True,
        "source": fetched.source,
        "note": fetched.error,
        "events": len(fetched.events),
        "applied": applied,
        "settled": settled,
        "message": f"同步完成（源={fetched.source}，事件 {len(fetched.events)}）",
    }


@router.post("/fixture")
def apply_fixture(
    body: FixtureBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """直接套用 fixture 场景（本地验收用）。"""
    _ = user
    if body.scenario not in FIXTURE_SCENARIOS:
        raise HTTPException(
            status_code=400,
            detail=f"未知 scenario；可选：{', '.join(FIXTURE_SCENARIOS)}",
        )
    matches = list(db.scalars(select(Match)))
    fetched = fetch_fixture_events(matches, scenario=body.scenario)
    applied = apply_match_events(db, fetched.events, force=True)

    # 重置场景：清掉相关日结算，并把 demo 对局拉回 alive，方便反复验收
    if body.scenario == "reset-m1":
        from app.models import ConsumedPlayer, DayResult, Entry

        for mid in {e.match_id for e in fetched.events}:
            picks = list(
                db.scalars(
                    select(DailyPick).where(
                        or_(DailyPick.main_match_id == mid, DailyPick.alt_match_id == mid)
                    )
                )
            )
            for p in picks:
                p.locked = False
                old = db.scalar(
                    select(DayResult).where(
                        DayResult.entry_id == p.entry_id,
                        DayResult.day_index == p.day_index,
                    )
                )
                if old:
                    # 回滚当日消耗（仅清本场生效球员）
                    if old.effective_player_id:
                        eaten = db.scalar(
                            select(ConsumedPlayer).where(
                                ConsumedPlayer.entry_id == p.entry_id,
                                ConsumedPlayer.player_id == old.effective_player_id,
                            )
                        )
                        if eaten:
                            db.delete(eaten)
                    db.delete(old)
                entry = db.get(Entry, p.entry_id)
                if entry and entry.status == "eliminated":
                    entry.status = "alive"
                    entry.day_index = p.day_index
                if entry:
                    entry.revive_used = False
                    entry.revive_eta = None
                    entry.revive_out_day = None
                    entry.prize_eligible = True
                    entry.tournament_points = 0
                    old_prize = float(getattr(entry, "tournament_prize", 0) or 0)
                    if old_prize:
                        owner = db.get(User, entry.user_id)
                        if owner:
                            owner.wallet = float(owner.wallet or 0) - old_prize
                    entry.tournament_prize = 0
        db.commit()

    settled: List[dict] = []
    if body.settle and body.scenario != "reset-m1":
        settled = settle_finished_matches(db)
    return {
        "ok": True,
        "scenario": body.scenario,
        "applied": applied,
        "settled": settled,
        "message": f"已应用 fixture「{body.scenario}」",
    }


@router.post("/override-match")
def override_match(
    body: OverrideBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = user
    if body.status not in ("scheduled", "in_progress", "finished"):
        raise HTTPException(status_code=400, detail="status 非法")
    match = db.get(Match, body.matchId)
    if not match:
        raise HTTPException(status_code=404, detail="比赛不存在")
    if body.status == "finished" and body.winnerSide not in ("a", "b"):
        raise HTTPException(status_code=400, detail="完赛须指定 winnerSide=a|b")

    ev = build_override_event(match, body.status, body.winnerSide, body.scoreText)
    applied = apply_match_events(db, [ev], force=True)
    settled: List[dict] = []
    if body.settle and body.status == "finished":
        settled = settle_finished_matches(db, tournament_id=match.tournament_id)
    return {
        "ok": True,
        "matchId": match.id,
        "status": body.status,
        "applied": applied,
        "settled": settled,
        "message": "管理端覆盖已写入",
    }


@router.post("/settle-day")
def settle_day(
    tournamentId: Optional[str] = Query(default=None),
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    _ = user
    rows = settle_finished_matches(db, tournament_id=tournamentId)
    return {"ok": True, "settled": rows, "count": len(rows)}


@router.post("/lock-match")
def lock_match(
    body: MatchIdBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """开发用：模拟比分板「比赛开始」，锁定相关选人。"""
    _ = user
    match = db.get(Match, body.matchId)
    if not match:
        raise HTTPException(status_code=404, detail="比赛不存在")

    match.status = "in_progress"
    match.start_hint = "比赛中（已开赛）"
    match.source = "admin"
    match.admin_override = True

    picks = list(
        db.scalars(
            select(DailyPick).where(
                or_(
                    DailyPick.main_match_id == body.matchId,
                    DailyPick.alt_match_id == body.matchId,
                )
            )
        )
    )
    locked_n = 0
    for p in picks:
        if not p.locked:
            p.locked = True
            locked_n += 1

    db.commit()
    return {
        "ok": True,
        "matchId": match.id,
        "matchStatus": match.status,
        "lockedPicks": locked_n,
        "message": f"已模拟开赛并锁定 {locked_n} 份选人",
    }


@router.post("/unlock-match")
def unlock_match(
    body: MatchIdBody,
    user: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """开发用：撤销开赛锁选，便于继续验收。"""
    _ = user
    match = db.get(Match, body.matchId)
    if not match:
        raise HTTPException(status_code=404, detail="比赛不存在")

    match.status = "scheduled"
    match.start_hint = "未开赛"
    match.winner_player_id = None
    match.score_text = ""
    match.admin_override = False
    match.source = "admin"

    picks = list(
        db.scalars(
            select(DailyPick).where(
                or_(
                    DailyPick.main_match_id == body.matchId,
                    DailyPick.alt_match_id == body.matchId,
                )
            )
        )
    )
    for p in picks:
        p.locked = False

    db.commit()
    return {"ok": True, "matchId": match.id, "unlockedPicks": len(picks)}
