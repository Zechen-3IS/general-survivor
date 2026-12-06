"""用真实赛季赛历生成模拟玩家、报名、选人与本站积分，供总榜/管理端验收。"""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    CalendarSlot,
    ConsumedPlayer,
    DailyPick,
    DayResult,
    Entry,
    Match,
    SeasonEvent,
    Tournament,
    TournamentDay,
    User,
)

# 级别 → (比赛日数 R, 积分梯 S_0..S_R, 奖池示意, 正赛容量)
LEVEL_PROFILE: Dict[str, Tuple[int, List[int], List[int], int]] = {
    "GS": (
        14,
        [0, 10, 25, 50, 90, 150, 240, 360, 500, 700, 950, 1250, 1600, 2000, 2500],
        [0, 50, 100, 200, 400, 700, 1100, 1600, 2200, 3000, 4000, 5500, 7500, 10000, 15000],
        128,
    ),
    "1000": (
        7,
        [0, 10, 25, 50, 90, 160, 280, 500],
        [0, 100, 200, 400, 800, 1500, 2800, 5000],
        96,
    ),
    "500": (
        5,
        [0, 8, 20, 40, 70, 120],
        [0, 40, 80, 160, 320, 600],
        48,
    ),
    "250": (
        5,
        [0, 5, 12, 25, 45, 80],
        [0, 20, 40, 80, 150, 300],
        32,
    ),
    "125": (
        4,
        [0, 3, 8, 15, 30],
        [0, 10, 20, 40, 80],
        24,
    ),
    "FINALS": (
        5,
        [0, 50, 120, 220, 350, 500],
        [0, 200, 400, 800, 1500, 3000],
        8,
    ),
    "UNITED CUP": (
        6,
        [0, 10, 25, 50, 90, 150, 250],
        [0, 50, 100, 200, 400, 700, 1200],
        64,
    ),
}

NICK_PREFIX = [
    "旧纳",
    "丘友",
    "签表",
    "幸存",
    "硬地",
    "红土",
    "草场",
    "发球",
    "反手",
    "上网",
    "底线",
    "抢七",
    "破发",
    "Ace",
    "双误",
    "穿越",
    "削球",
    "高压",
    "滑步",
    "放小球",
]


def _norm_level(level: str) -> str:
    lv = (level or "").strip().upper().replace("WTA ", "").replace("ATP ", "")
    if lv in ("GRAND SLAM", "GS"):
        return "GS"
    if "FINAL" in lv:
        return "FINALS"
    if "UNITED" in lv:
        return "UNITED CUP"
    if lv in LEVEL_PROFILE:
        return lv
    if "1000" in lv:
        return "1000"
    if "500" in lv:
        return "500"
    if "250" in lv:
        return "250"
    if "125" in lv:
        return "125"
    return "250"


def _profile(level: str) -> Tuple[int, List[int], List[int], int]:
    return LEVEL_PROFILE[_norm_level(level)]


def _safe_ext(external_id: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (external_id or "x").strip())
    return s[:80] or "x"


def sim_tournament_id(season: int, tour: str, external_id: str) -> str:
    return f"sim-{season}-{tour.lower()}-{_safe_ext(external_id)}"


def sim_slot_id(season: int, start: date) -> str:
    """报名周 slot：用丘网巡回赛周周一（同周 ATP/WTA 合办站一致）。"""
    return f"slot-sim-{season}-{start.isoformat()}"


def event_registration_week(ev: SeasonEvent) -> date:
    """赛历报名周起点：优先丘网 tourWeekStart，否则开赛日。"""
    from app.domain.qiu_calendar_weeks import tour_week_start_for_event

    return tour_week_start_for_event(ev) or ev.start_date


def is_sim_tournament_id(tid: str) -> bool:
    return (tid or "").startswith("sim-")


def is_sim_user_openid(openid: str) -> bool:
    return (openid or "").startswith("sim-player-")


def clear_simulation(db: Session, *, season: int = 2026) -> dict:
    """清除上一轮模拟数据（不影响管理员与手工 Seed 站）。"""
    sim_tours = list(
        db.scalars(select(Tournament).where(Tournament.id.like(f"sim-{season}-%")))
    )
    tids = [t.id for t in sim_tours]
    entry_ids: List[str] = []
    if tids:
        entries = list(db.scalars(select(Entry).where(Entry.tournament_id.in_(tids))))
        entry_ids = [e.id for e in entries]
        if entry_ids:
            db.execute(delete(ConsumedPlayer).where(ConsumedPlayer.entry_id.in_(entry_ids)))
            db.execute(delete(DailyPick).where(DailyPick.entry_id.in_(entry_ids)))
            db.execute(delete(DayResult).where(DayResult.entry_id.in_(entry_ids)))
            db.execute(delete(Entry).where(Entry.id.in_(entry_ids)))
        db.execute(delete(Match).where(Match.tournament_id.in_(tids)))
        db.execute(delete(TournamentDay).where(TournamentDay.tournament_id.in_(tids)))
        db.execute(delete(Tournament).where(Tournament.id.in_(tids)))

    # 空 slot
    slots = list(db.scalars(select(CalendarSlot).where(CalendarSlot.id.like(f"slot-sim-{season}-%"))))
    removed_slots = 0
    for s in slots:
        still = db.scalar(select(Tournament.id).where(Tournament.slot_id == s.id).limit(1))
        if not still:
            db.delete(s)
            removed_slots += 1

    sim_users = list(db.scalars(select(User).where(User.openid.like("sim-player-%"))))
    for u in sim_users:
        # 若还有非 sim 对局则保留用户
        left = db.scalar(
            select(Entry.id).where(Entry.user_id == u.id).limit(1)
        )
        if not left:
            db.delete(u)

    db.commit()
    return {
        "removedTournaments": len(tids),
        "removedEntries": len(entry_ids),
        "removedSlots": removed_slots,
        "removedUsers": len(sim_users),
    }


def ensure_sim_users(db: Session, n: int, *, rng: random.Random) -> List[User]:
    existing = list(
        db.scalars(select(User).where(User.openid.like("sim-player-%")).order_by(User.id.asc()))
    )
    out = list(existing)
    start = len(out) + 1
    for i in range(start, n + 1):
        prefix = NICK_PREFIX[(i - 1) % len(NICK_PREFIX)]
        nick = f"{prefix}{i:02d}"
        u = User(
            openid=f"sim-player-{i:03d}",
            nickname=nick,
            role="player",
            wallet=float(rng.randint(0, 800)),
        )
        db.add(u)
        out.append(u)
    db.commit()
    for u in out:
        db.refresh(u)
    return out[:n]


def _materialize_event(
    db: Session,
    ev: SeasonEvent,
    *,
    as_of: date,
    rng: random.Random,
    pap_cache: Optional[Dict[str, object]] = None,
    draw_refs: Optional[list] = None,
) -> Tournament:
    days_n, score, prize, capacity = _profile(ev.level)
    ladder_note = "级别示意梯"
    try:
        from app.domain.sync_official_ladders import ladder_for_event

        official = ladder_for_event(
            ev,
            pap_cache=pap_cache if pap_cache is not None else {},
            draw_refs=draw_refs,
            use_survivor_schedule=False,
        )
        days_n = len(official.days)
        score = official.score_ladder
        prize = official.prize_ladder
        ladder_note = "丘网官方积分/奖金"
        _official_days = official.days
    except Exception:  # noqa: BLE001
        _official_days = None

    tid = sim_tournament_id(ev.season, ev.tour, ev.external_id)
    week_start = event_registration_week(ev)
    slot_id = sim_slot_id(ev.season, week_start)
    slot = db.get(CalendarSlot, slot_id)
    if not slot:
        slot = CalendarSlot(
            id=slot_id,
            label=f"{ev.season} · {ev.name_zh or ev.name}",
            note=f"模拟赛历 · 正赛 {ev.start_date.isoformat()} 起",
            register_hint="同周 ATP / WTA 各可报名一站",
        )
        db.add(slot)
        db.flush()
    elif slot.label and ("年起" in slot.label or slot.label.endswith("起")):
        slot.label = f"{ev.season} · {ev.name_zh or ev.name}"

    finished = ev.end_date <= as_of
    ongoing = ev.start_date <= as_of < ev.end_date
    if finished:
        status, status_label = "closed", "已结束"
    elif ongoing:
        status, status_label = "open", "进行中"
    elif ev.start_date > as_of:
        status, status_label = "upcoming", "未开赛"
    else:
        status, status_label = "open", "报名中"

    name = ev.name_zh or ev.name
    existing = db.get(Tournament, tid)
    if existing:
        t = existing
        t.slot_id = slot_id
        t.name = name
        t.level = _norm_level(ev.level)
        t.city = ev.city or ""
        t.capacity = capacity
        t.status = status
        t.status_label = status_label
        t.start_date = ev.start_date
        t.end_date = ev.end_date
        t.days = days_n
        t.score_ladder_json = json.dumps(score)
        t.prize_ladder_json = json.dumps(prize)
        t.candidate_capacity = max(1, int(capacity * 0.75))
        t.blurb = f"模拟站 · {ladder_note} · {ev.name}"
    else:
        t = Tournament(
            id=tid,
            slot_id=slot_id,
            name=name,
            tour=ev.tour,
            level=_norm_level(ev.level),
            city=ev.city or "",
            surface=ev.surface or "",
            capacity=capacity,
            status=status,
            status_label=status_label,
            start_date=ev.start_date,
            end_date=ev.end_date,
            days=days_n,
            bye_n=rng.choice([0, 0, 2, 4]) if _norm_level(ev.level) in ("GS", "1000") else 0,
            entry_count=0,
            candidate_capacity=max(1, int(capacity * 0.75)),
            blurb=f"模拟站 · {ladder_note} · {ev.name}",
            score_ladder_json=json.dumps(score),
            prize_ladder_json=json.dumps(prize),
        )
        db.add(t)
        db.flush()

    # 重建比赛日
    db.execute(delete(TournamentDay).where(TournamentDay.tournament_id == tid))
    if _official_days:
        for row in _official_days:
            db.add(
                TournamentDay(
                    tournament_id=tid,
                    t=row.t,
                    local_date=row.local_date,
                    round_label=row.round_label,
                    s_points=float(row.s_points),
                    p_prize=float(row.p_prize),
                    note=row.note,
                )
            )
    else:
        for i in range(1, days_n + 1):
            local = ev.start_date + timedelta(
                days=min(i - 1, max(0, (ev.end_date - ev.start_date).days))
            )
            if local > ev.end_date:
                local = ev.end_date
            round_label = (
                ["R128", "R64", "R32", "R16", "QF", "SF", "F"][min(i - 1, 6)]
                if days_n >= 7
                else f"D{i}"
            )
            db.add(
                TournamentDay(
                    tournament_id=tid,
                    t=i,
                    local_date=local,
                    round_label=round_label,
                    s_points=float(score[i] if i < len(score) else score[-1]),
                    p_prize=float(prize[i] if i < len(prize) else prize[-1]),
                    note="",
                )
            )

    # 完结站不再写示意场次；选人须等丘网同步后按真赛果重放
    finished_ev = ev.end_date <= as_of
    if finished_ev:
        db.execute(delete(Match).where(Match.tournament_id == tid))
        return t

    db.execute(delete(Match).where(Match.tournament_id == tid))
    players = [
        ("sim-a1", "模拟甲", 11),
        ("sim-b1", "模拟乙", 22),
        ("sim-c1", "模拟丙", 33),
        ("sim-d1", "模拟丁", 44),
    ]
    for di in range(1, min(days_n, 3) + 1):
        pa = players[(di - 1) % 2]
        pb = players[2 + ((di - 1) % 2)]
        finished_m = ev.start_date + timedelta(days=di - 1) <= as_of
        mid = f"{tid}-m{di}"
        db.add(
            Match(
                id=mid,
                tournament_id=tid,
                day_index=di,
                court=f"示意场{di}",
                status="finished" if finished_m else "scheduled",
                start_hint="已完赛" if finished_m else "未开赛",
                player_a_id=pa[0],
                player_a_name=pa[1],
                player_a_rank=pa[2],
                player_b_id=pb[0],
                player_b_name=pb[1],
                player_b_rank=pb[2],
                winner_player_id=pa[0] if finished_m else None,
                score_text="6-3 6-4" if finished_m else "",
                source="sim",
            )
        )
    return t


def _skill_tier(user_index: int, n_users: int) -> float:
    """0..1，越小越强。"""
    return user_index / max(1, n_users - 1)


def _sample_survive_day(rng: random.Random, days_n: int, skill: float) -> int:
    """返回存活到的最后一日 t（1..days_n）；首日即死 → 0 分用 t=0。"""
    # 强者更易走远：存活概率随 skill 降低
    p_continue = 0.72 - 0.35 * skill
    t = 0
    for day in range(1, days_n + 1):
        if rng.random() < p_continue:
            t = day
            p_continue *= 0.92
        else:
            break
    return t


def _pick_events_for_user(
    events: Sequence[SeasonEvent],
    *,
    tour_pref: str,
    skill: float,
    rng: random.Random,
    target_count: int,
) -> List[SeasonEvent]:
    """按偏好抽站：强者偏 GS/1000，弱者偏 250。"""
    pool = [e for e in events if e.tour == tour_pref]
    if not pool:
        pool = list(events)
    weights = []
    for e in pool:
        lv = _norm_level(e.level)
        base = {"GS": 1.4, "1000": 1.2, "FINALS": 1.1, "500": 1.0, "250": 0.9, "125": 0.5}.get(
            lv, 0.8
        )
        # 弱者降权高等级
        if skill > 0.6 and lv in ("GS", "1000", "FINALS"):
            base *= 0.55
        if skill < 0.3 and lv in ("GS", "1000"):
            base *= 1.25
        weights.append(base)

    chosen: List[SeasonEvent] = []
    # 同周同线不重复：按 slot 周分组
    by_week: Dict[str, List[Tuple[SeasonEvent, float]]] = defaultdict(list)
    for e, w in zip(pool, weights):
        by_week[sim_slot_id(e.season, e.start_date)].append((e, w))

    weeks = list(by_week.keys())
    rng.shuffle(weeks)
    for wid in weeks:
        if len(chosen) >= target_count:
            break
        group = by_week[wid]
        # 该周该线只选一站
        evs, ws = zip(*group)
        # weighted choice
        total = sum(ws)
        r = rng.random() * total
        acc = 0.0
        pick = evs[0]
        for e, w in group:
            acc += w
            if r <= acc:
                pick = e
                break
        chosen.append(pick)
    return chosen


def simulate_season(
    db: Session,
    *,
    season: int = 2026,
    as_of: Optional[date] = None,
    n_users: int = 400,
    seed: int = 2026,
    opened_only: bool = True,
    clear: bool = True,
    run_allocate: bool = True,
    run_replay: bool = True,
    accept_reassign_ratio: float = 0.7,
) -> dict:
    """物化已开赛站 → 按周报名/调剂 → 丘网真实选人重放 → 总榜摘要。"""
    as_of = as_of or date.today()
    rng = random.Random(seed)
    if clear:
        cleared = clear_simulation(db, season=season)
    else:
        cleared = {}

    q = select(SeasonEvent).where(SeasonEvent.season == season).order_by(
        SeasonEvent.start_date.asc()
    )
    events = list(db.scalars(q))
    if opened_only:
        events = [e for e in events if e.start_date <= as_of]
    from app.domain.united_cup import is_excluded_team_event

    events = [
        e
        for e in events
        if not is_excluded_team_event(
            e.name,
            name_zh=e.name_zh or "",
            city=e.city or "",
            level=e.level or "",
            external_id=e.external_id or "",
        )
        and (
            _norm_level(e.level) in LEVEL_PROFILE
            or "FINAL" in (e.level or "").upper()
        )
        and _norm_level(e.level) != "UNITED CUP"
    ]

    users = ensure_sim_users(db, n_users, rng=rng)
    pap_cache: Dict[str, object] = {}
    draw_refs = None
    try:
        from app.domain.sync_official_ladders import attach_draw_ids, load_draw_refs

        attach_draw_ids(db, season=season, prefer_live=True)
        draw_refs = load_draw_refs(season, prefer_live=True)
    except Exception:  # noqa: BLE001
        draw_refs = None

    tour_map: Dict[str, Tournament] = {}
    for ev in events:
        t = _materialize_event(
            db,
            ev,
            as_of=as_of,
            rng=rng,
            pap_cache=pap_cache,
            draw_refs=draw_refs,
        )
        tour_map[t.id] = t
    db.commit()

    allocate_stats: Dict[str, object] = {
        "slotsAllocated": 0,
        "entries": 0,
        "reassignedCount": 0,
        "qualCount": 0,
        "slotDetails": [],
    }
    if run_allocate:
        allocate_stats = _register_and_allocate_season(
            db,
            users=users,
            events=events,
            tour_map=tour_map,
            rng=rng,
            accept_reassign_ratio=accept_reassign_ratio,
        )
        backfill_stats = _backfill_missing_slot_entries(
            db,
            users=users,
            tour_map=tour_map,
            as_of=as_of,
            rng=rng,
            accept_reassign_ratio=accept_reassign_ratio,
        )
        allocate_stats["backfill"] = backfill_stats
        db.commit()
    else:
        allocate_stats = _count_existing_allocate_stats(db, tour_map=tour_map)

    replay_stats: Dict[str, object] = {
        "replayedTournaments": 0,
        "picks": 0,
        "results": 0,
        "replayErrors": [],
    }
    if run_replay:
        replay_stats = _replay_finished_tournaments(
            db,
            tour_map=tour_map,
            events=events,
            as_of=as_of,
            seed=seed,
        )

    from app.domain.ranking import season_leaderboard

    leaderboard = {
        "ATP": (season_leaderboard(db, as_of=as_of, limit=10, tour="ATP").get("rows") or [])[:10],
        "WTA": (season_leaderboard(db, as_of=as_of, limit=10, tour="WTA").get("rows") or [])[:10],
    }

    return {
        "ok": True,
        "season": season,
        "asOf": as_of.isoformat(),
        "openedOnly": opened_only,
        "cleared": cleared,
        "eventsUsed": len(events),
        "tournamentsMaterialized": len(tour_map),
        "usersCreatedOrEnsured": len(users),
        "users": len(users),
        "seed": seed,
        "allocate": allocate_stats,
        "replay": replay_stats,
        "entries": allocate_stats.get("entries", 0),
        "slotsAllocated": allocate_stats.get("slotsAllocated", 0),
        "reassignedCount": allocate_stats.get("reassignedCount", 0),
        "qualCount": allocate_stats.get("qualCount", 0),
        "replayedTournaments": replay_stats.get("replayedTournaments", 0),
        "picks": replay_stats.get("picks", 0),
        "dayResults": replay_stats.get("results", 0),
        "replayErrors": replay_stats.get("replayErrors", []),
        "leaderboard": leaderboard,
    }


def _count_existing_allocate_stats(
    db: Session, *, tour_map: Dict[str, Tournament]
) -> dict:
    """skip_allocate 时从已有 Entry 汇总报名/调剂统计。"""
    tids = list(tour_map.keys())
    if not tids:
        return {
            "slotsAllocated": 0,
            "entries": 0,
            "reassignedCount": 0,
            "qualCount": 0,
            "slotDetails": [],
        }
    sim_uids = set(
        db.scalars(select(User.id).where(User.openid.like("sim-player-%")))
    )
    entries = list(
        db.scalars(
            select(Entry).where(
                Entry.tournament_id.in_(tids),
                Entry.user_id.in_(list(sim_uids)),
            )
        )
    )
    slots = {(t.slot_id, t.tour) for t in tour_map.values() if t.slot_id}
    reassigned = sum(
        1
        for e in entries
        if e.original_tournament_id
        and e.tournament_id != e.original_tournament_id
        and (e.draw or "") == "main"
    )
    qual = sum(1 for e in entries if (e.draw or "") == "qual")
    return {
        "slotsAllocated": len(slots),
        "entries": len(entries),
        "reassignedCount": reassigned,
        "qualCount": qual,
        "slotDetails": [],
    }


def _user_tour_prefs(idx: int, skill: float) -> List[str]:
    if skill < 0.25:
        return ["ATP", "WTA"]
    if idx % 2 == 0:
        return ["ATP"]
    return ["WTA"]


def _register_and_allocate_season(
    db: Session,
    *,
    users: List[User],
    events: Sequence[SeasonEvent],
    tour_map: Dict[str, Tournament],
    rng: random.Random,
    accept_reassign_ratio: float,
) -> dict:
    """按 (slot, tour) 堆报名并调剂；每人约 14–28 周。"""
    from app.domain.sim_registration import (
        allocate_and_apply_slot,
        pick_primary_tournament,
    )

    # 用户 → 想打的 (slot_id, tour)
    user_targets: Dict[int, set] = {u.id: set() for u in users}
    user_by_id = {u.id: u for u in users}
    for idx, user in enumerate(users):
        skill = _skill_tier(idx, len(users))
        prefs = _user_tour_prefs(idx, skill)
        target = int(14 + (1 - skill) * 10)
        for pref in prefs:
            need = target if len(prefs) == 1 else (target // 2 + (1 if pref == "ATP" else 0))
            chosen = _pick_events_for_user(
                events, tour_pref=pref, skill=skill, rng=rng, target_count=need
            )
            for ev in chosen:
                sid = sim_slot_id(ev.season, event_registration_week(ev))
                user_targets[user.id].add((sid, ev.tour))

    by_slot_tour: Dict[Tuple[str, str], List[Tournament]] = defaultdict(list)
    for t in tour_map.values():
        if t.slot_id:
            by_slot_tour[(t.slot_id, t.tour)].append(t)

    slots_allocated = 0
    entries_n = 0
    reassigned_n = 0
    qual_n = 0
    details: List[dict] = []

    for (sid, tour_line), tours in sorted(
        by_slot_tour.items(), key=lambda x: (x[0][0], x[0][1])
    ):
        tours_sorted = sorted(tours, key=lambda t: (t.start_date or date.min, t.id))
        primary = pick_primary_tournament(tours_sorted)
        # 本周已选中的用户
        participants = [
            user_by_id[uid]
            for uid, targets in user_targets.items()
            if (sid, tour_line) in targets and uid in user_by_id
        ]
        # 超量堆人：至少超过正赛容量，优先保证调剂/资格赛触发
        total_cap = sum(int(t.capacity or 0) for t in tours_sorted)
        primary_cap = int(primary.capacity or 0)
        min_need = max(primary_cap + 8, int(primary_cap * 1.35) + 4)
        if len(tours_sorted) >= 2:
            min_need = max(min_need, primary_cap + max(4, total_cap - primary_cap))
        if len(participants) < min_need:
            already = {p.id for p in participants}
            pool = [u for u in users if u.id not in already]
            rng.shuffle(pool)
            for u in pool:
                if len(participants) >= min_need:
                    break
                if (sid, tour_line) in user_targets[u.id]:
                    continue
                participants.append(u)
                user_targets[u.id].add((sid, tour_line))

        # 同用户同周同线去重
        seen_uids: set = set()
        uniq_participants: List[User] = []
        for u in participants:
            if u.id in seen_uids:
                continue
            seen_uids.add(u.id)
            uniq_participants.append(u)

        if not uniq_participants:
            continue

        # skill 顺序：靠前用户 rank_points 更高
        idx_map = {u.id: i for i, u in enumerate(users)}
        uniq_participants.sort(key=lambda u: idx_map.get(u.id, 9999))

        stats = allocate_and_apply_slot(
            db,
            slot_id=sid,
            tour_line=tour_line,
            tours=tours_sorted,
            users=uniq_participants,
            rng=rng,
            primary=primary,
            accept_reassign_ratio=accept_reassign_ratio,
            rank_base=10_000.0,
            open_tournaments=False,
            entry_id_prefix="sim-e",
        )
        slots_allocated += 1
        entries_n += int(stats.get("applicants") or 0)
        reassigned_n += int(stats.get("reassignedN") or 0)
        qual_n += int(stats.get("qualifyingN") or 0)
        details.append(
            {
                "slotId": sid,
                "tour": tour_line,
                "primary": primary.name,
                "applicants": stats.get("applicants"),
                "reassignedN": stats.get("reassignedN"),
                "qualifyingN": stats.get("qualifyingN"),
            }
        )
        if slots_allocated % 5 == 0:
            db.commit()

    return {
        "slotsAllocated": slots_allocated,
        "entries": entries_n,
        "reassignedCount": reassigned_n,
        "qualCount": qual_n,
        "slotDetails": details[:40],
    }


def _backfill_missing_slot_entries(
    db: Session,
    *,
    users: List[User],
    tour_map: Dict[str, Tournament],
    as_of: date,
    rng: random.Random,
    accept_reassign_ratio: float,
) -> dict:
    """补全「上周有报名、本周同线缺报名」的缺口（增量 sim 时常见）。"""
    from app.domain.sim_registration import (
        allocate_and_apply_slot,
        pick_primary_tournament,
    )

    by_slot_tour: Dict[Tuple[str, str], List[Tournament]] = defaultdict(list)
    for t in tour_map.values():
        if t.slot_id:
            by_slot_tour[(t.slot_id, t.tour)].append(t)

    user_by_id = {u.id: u for u in users}
    filled = 0
    slots = 0
    details: List[dict] = []

    for (sid, tour_line), tours in sorted(
        by_slot_tour.items(), key=lambda x: (x[0][0], x[0][1])
    ):
        tours_sorted = sorted(tours, key=lambda t: (t.start_date or date.min, t.id))
        primary = pick_primary_tournament(tours_sorted)
        if not primary.start_date:
            continue
        if primary.start_date > as_of:
            continue

        tids = [t.id for t in tours_sorted]
        have = set(
            db.scalars(select(Entry.user_id).where(Entry.tournament_id.in_(tids)))
        )
        window_start = primary.start_date - timedelta(days=28)
        prior_uids: set[int] = set()
        for t in tour_map.values():
            if (t.tour or "").upper() != (tour_line or "").upper():
                continue
            if t.id in tids:
                continue
            if t.end_date and t.end_date < window_start:
                continue
            if t.start_date and t.start_date >= primary.start_date:
                continue
            for uid in db.scalars(
                select(Entry.user_id).where(Entry.tournament_id == t.id)
            ):
                prior_uids.add(int(uid))

        missing = [
            user_by_id[uid]
            for uid in prior_uids
            if uid not in have and uid in user_by_id
        ]
        if not missing:
            continue

        idx_map = {u.id: i for i, u in enumerate(users)}
        missing.sort(key=lambda u: idx_map.get(u.id, 9999))
        stats = allocate_and_apply_slot(
            db,
            slot_id=sid,
            tour_line=tour_line,
            tours=tours_sorted,
            users=missing,
            rng=rng,
            primary=primary,
            accept_reassign_ratio=accept_reassign_ratio,
            rank_base=10_000.0,
            open_tournaments=False,
            entry_id_prefix="sim-e",
        )
        n = int(stats.get("applicants") or 0)
        if n:
            slots += 1
            filled += n
            details.append(
                {
                    "slotId": sid,
                    "tour": tour_line,
                    "primary": primary.name,
                    "applicants": n,
                }
            )

    return {"slots": slots, "entries": filled, "slotDetails": details[:30]}


def _replay_finished_tournaments(
    db: Session,
    *,
    tour_map: Dict[str, Tournament],
    events: Sequence[SeasonEvent],
    as_of: date,
    seed: int,
) -> dict:
    from app.domain.tournament_replay import sync_and_replay_tournament

    ev_by_tid = {}
    for ev in events:
        tid = sim_tournament_id(ev.season, ev.tour, ev.external_id)
        ev_by_tid[tid] = ev

    replayed = 0
    picks_n = 0
    results_n = 0
    errors: List[dict] = []

    # 已结束，以及进行中且已开赛（有机会已有完赛场次）
    targets = []
    for tid, t in tour_map.items():
        ev = ev_by_tid.get(tid)
        if not ev:
            continue
        if ev.start_date > as_of:
            continue
        if ev.end_date <= as_of or ev.start_date <= as_of:
            targets.append(t)

    targets.sort(key=lambda t: (t.start_date or date.min, t.id))
    for i, t in enumerate(targets):
        try:
            info = sync_and_replay_tournament(
                db,
                t.id,
                include_qualifying=True,
                seed=seed,
                max_entries=0,
            )
            replayed += 1
            rep = info.get("replay") or {}
            picks_n += int(rep.get("picks") or 0)
            results_n += int(rep.get("results") or 0)
            print(
                f"[replay {i + 1}/{len(targets)}] {t.name} ok "
                f"picks={rep.get('picks')} results={rep.get('results')}",
                flush=True,
            )
        except Exception as ex:  # noqa: BLE001
            errors.append({"tournamentId": t.id, "name": t.name, "error": str(ex)})
            print(f"[replay {i + 1}/{len(targets)}] {t.name} FAIL: {ex}", flush=True)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass

    return {
        "replayedTournaments": replayed,
        "picks": picks_n,
        "results": results_n,
        "replayErrors": errors,
        "attempted": len(targets),
    }

