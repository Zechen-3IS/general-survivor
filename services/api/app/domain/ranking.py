"""从数据库组装世界排名 / 冠军排名（ATP·WTA 分线）。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.season_total import (
    MODE_CHAMPION,
    MODE_WORLD,
    ResultRow,
    SeasonTotalBreakdown,
    compute_season_total,
    is_grand_slam,
    mandatory_1000_category_from_identity,
    mandatory_1000_identity,
    normalize_rank_mode,
    window_bounds,
)
from app.models import DoublesEntry, Entry, SeasonEvent, Tournament, TournamentDay, User


def _refresh_live_week_settlements(db: Session, *, as_of: Optional[date] = None) -> int:
    """拉榜前结算已开打的站，使排名反映当日存活即时分。资格赛可能早于赛历开赛日。"""
    from app.domain.live_sync import list_poll_tournaments, tournament_should_settle
    from app.domain.settlement import settle_finished_matches

    today = as_of or date.today()
    n = 0
    for t in list_poll_tournaments(db, today=today):
        if not tournament_should_settle(db, t):
            continue
        rows = settle_finished_matches(db, t.id)
        if rows:
            n += 1
    return n


def _tournament_counts_for_ranking(
    db: Optional[Session], tour: Tournament, *, as_of: date
) -> tuple[bool, bool]:
    """返回 (是否计入排名, 是否按进行中即时计分)。"""
    from app.domain.live_sync import tournament_has_started_play, tournament_is_live

    start = tour.start_date
    sched_end = tour.end_date
    play_started = bool(db is not None and tournament_has_started_play(db, tour.id))
    if start and start > as_of and not play_started:
        return False, False

    live_tour = tournament_is_live(tour, today=as_of) or (
        play_started and (not sched_end or as_of <= sched_end + timedelta(days=4))
    )
    if not live_tour and sched_end and sched_end > as_of:
        return False, False
    return True, live_tour


def _entry_to_result_row(
    entry: Entry,
    tour: Tournament,
    *,
    as_of: date,
    db: Optional[Session] = None,
) -> Optional[ResultRow]:
    if entry.status not in ("alive", "eliminated"):
        return None

    start = tour.start_date
    sched_end = tour.end_date
    counts, live_tour = _tournament_counts_for_ranking(db, tour, as_of=as_of)
    if not counts:
        return None

    alive_now = entry.status == "alive" and live_tour
    if alive_now:
        rank_end = as_of
    elif live_tour:
        # 本周站已出局：当日快照仍计入冠军/世界榜
        rank_end = as_of
    else:
        rank_end = sched_end or as_of

    return ResultRow(
        key=tour.id,
        points=float(entry.tournament_points or 0),
        tour=tour.tour or "",
        level=tour.level or "",
        name=tour.name,
        city=tour.city or "",
        start_date=start,
        end_date=rank_end,
        live=alive_now,
    )


def user_tournament_results(
    db: Session, user_id: int, *, as_of: Optional[date] = None
) -> List[ResultRow]:
    as_of = as_of or date.today()
    entries = list(db.scalars(select(Entry).where(Entry.user_id == user_id)))
    out: List[ResultRow] = []
    for e in entries:
        tour = db.get(Tournament, e.tournament_id)
        if not tour:
            continue
        row = _entry_to_result_row(e, tour, as_of=as_of, db=db)
        if row:
            out.append(row)
    return out


def _window_events_and_tours(db: Session, as_of: date, *, mode: str):
    start, end = window_bounds(as_of, mode=mode)
    events = list(
        db.scalars(
            select(SeasonEvent).where(
                SeasonEvent.end_date >= start,
                SeasonEvent.end_date <= end,
            )
        )
    )
    tours = list(
        db.scalars(
            select(Tournament).where(
                Tournament.end_date >= start,
                Tournament.end_date <= end,
            )
        )
    )
    return start, end, events, tours


def _gs_calendar(db: Session, as_of: date, *, mode: str = MODE_WORLD) -> List[ResultRow]:
    start, end, events, tours = _window_events_and_tours(db, as_of, mode=mode)
    rows: List[ResultRow] = []
    for ev in events:
        if not is_grand_slam(ev.name_zh or ev.name, ev.city or "", ev.level or ""):
            continue
        # 世界排名窗口用开区间左端与 compute 一致：start < end_date
        if mode == MODE_WORLD and not (start < ev.end_date <= end):
            continue
        rows.append(
            ResultRow(
                key=f"season-gs-{ev.external_id or ev.id}",
                points=0.0,
                tour=ev.tour or "",
                level=ev.level or "GS",
                name=ev.name_zh or ev.name,
                city=ev.city or "",
                end_date=ev.end_date,
                category="gs",
            )
        )
    seen = {r.name.lower() for r in rows}
    for t in tours:
        if not is_grand_slam(t.name, t.city or "", t.level or ""):
            continue
        if mode == MODE_WORLD and t.end_date and not (start < t.end_date <= end):
            continue
        if t.name.lower() in seen:
            continue
        rows.append(
            ResultRow(
                key=f"tour-gs-{t.id}",
                points=0.0,
                tour=t.tour or "",
                level=t.level or "GS",
                name=t.name,
                city=t.city or "",
                end_date=t.end_date,
                category="gs",
            )
        )
    return rows


def _mandatory_1000_calendar(
    db: Session, as_of: date, *, mode: str = MODE_WORLD
) -> List[ResultRow]:
    """窗口内 ATP/WTA 强制 1000 赛历占位（供有排名者缺席计 0）。"""
    start, end, events, tours = _window_events_and_tours(db, as_of, mode=mode)
    rows: List[ResultRow] = []
    seen_ids: set[str] = set()

    def _add(name: str, city: str, level: str, tour: str, key: str, end_d) -> None:
        if mode == MODE_WORLD and end_d and not (start < end_d <= end):
            return
        ident = mandatory_1000_identity(name, city, level or "1000", tour)
        if not ident or ident in seen_ids:
            return
        seen_ids.add(ident)
        rows.append(
            ResultRow(
                key=key,
                points=0.0,
                tour=tour or "",
                level=level or "1000",
                name=name,
                city=city or "",
                end_date=end_d,
                category=mandatory_1000_category_from_identity(ident),
            )
        )

    for ev in events:
        _add(
            ev.name_zh or ev.name,
            ev.city or "",
            ev.level or "1000",
            ev.tour or "",
            f"season-m1000-{ev.external_id or ev.id}",
            ev.end_date,
        )
    for t in tours:
        _add(
            t.name,
            t.city or "",
            t.level or "1000",
            t.tour or "",
            f"tour-m1000-{t.id}",
            t.end_date,
        )
    return rows


def _normalize_tour(tour: Optional[str]) -> str:
    t = (tour or "ATP").upper()
    if t not in ("ATP", "WTA"):
        t = "ATP"
    return t


def compute_user_season_total(
    db: Session,
    user_id: int,
    *,
    as_of: Optional[date] = None,
    tour: Optional[str] = None,
    mode: str = MODE_WORLD,
) -> SeasonTotalBreakdown:
    as_of = as_of or date.today()
    tour_u = _normalize_tour(tour)
    mode_u = normalize_rank_mode(mode)
    results = user_tournament_results(db, user_id, as_of=as_of)
    gs_events = _gs_calendar(db, as_of, mode=mode_u)
    m1000_events = _mandatory_1000_calendar(db, as_of, mode=mode_u)
    # 本线有过成绩/报名即视为有排名者：缺席强制 1000 站记 0
    ranked = any((r.tour or "").upper() == tour_u for r in results) if tour_u else bool(results)
    return compute_season_total(
        results,
        as_of=as_of,
        gs_events=gs_events,
        mandatory_1000_events=m1000_events,
        ranked=ranked,
        tour=tour_u,
        mode=mode_u,
    )


def _user_ids_on_tour(db: Session, tour: str) -> List[int]:
    """本性别线至少有过一站报名的用户。"""
    rows = db.execute(
        select(Entry.user_id)
        .join(Tournament, Tournament.id == Entry.tournament_id)
        .where(Tournament.tour == tour)
        .distinct()
    ).all()
    return [int(r[0]) for r in rows]


def _board_copy(tour_u: str, mode_u: str, as_of: date) -> dict:
    daily = f"每日更新（截至 {as_of.isoformat()}）；本周进行中站按当日存活即时计分。"
    if mode_u == MODE_CHAMPION:
        title = f"冠军排名 · {tour_u} · {as_of.year}"
        if tour_u == "ATP":
            note = (
                f"ATP 冠军排名：{as_of.year} 年度累加；{daily} "
                "最多 18 站 + 年终 1 站；大满贯强制计入；强制 1000 计 5/8。"
            )
        else:
            note = (
                f"WTA 冠军排名：{as_of.year} 年度累加；{daily} "
                "最多 18 站 + 年终 1 站；大满贯强制计入；非合赛 1000 计 1、合赛 1000 计 6。"
            )
    else:
        title = f"世界排名 · {tour_u}"
        if tour_u == "ATP":
            note = (
                f"ATP 世界排名：滚动 52 周、同站新一届替换上一届；{daily} "
                "最多 18 站 + 年终 1 站；大满贯强制计入；强制 1000 计 5/8。"
            )
        else:
            note = (
                f"WTA 世界排名：滚动 52 周、同站新一届替换上一届；{daily} "
                "最多 18 站 + 年终 1 站；大满贯强制计入；非合赛 1000 计 1、合赛 1000 计 6。"
            )
    return {"title": title, "note": note}


def season_leaderboard(
    db: Session,
    *,
    as_of: Optional[date] = None,
    limit: int = 100,
    include_details: bool = False,
    tour: Optional[str] = None,
    mode: str = MODE_WORLD,
) -> dict:
    as_of = as_of or date.today()
    tour_u = _normalize_tour(tour)
    mode_u = normalize_rank_mode(mode)
    refreshed = _refresh_live_week_settlements(db, as_of=as_of)
    start, _ = window_bounds(as_of, mode=mode_u)
    gs_events = _gs_calendar(db, as_of, mode=mode_u)
    m1000_events = _mandatory_1000_calendar(db, as_of, mode=mode_u)

    user_ids = _user_ids_on_tour(db, tour_u)
    board = []
    live_count = 0
    for uid in user_ids:
        user = db.get(User, uid)
        if not user:
            continue
        results = user_tournament_results(db, uid, as_of=as_of)
        ranked = any((r.tour or "").upper() == tour_u for r in results)
        breakdown = compute_season_total(
            results,
            as_of=as_of,
            gs_events=gs_events,
            mandatory_1000_events=m1000_events,
            ranked=ranked,
            tour=tour_u,
            mode=mode_u,
        )
        row = {
            "userId": uid,
            "nickname": user.nickname,
            "points": breakdown.total,
            "countedCount": len(breakdown.counted),
            "droppedCount": len(breakdown.dropped),
            "tour": tour_u,
            "mode": mode_u,
        }
        if include_details:
            row["counted"] = [
                {
                    "key": c.key,
                    "name": c.name,
                    "points": c.points,
                    "category": c.category,
                    "reason": c.reason,
                    "forceZero": c.force_zero,
                }
                for c in breakdown.counted
            ]
        board.append(row)

    board.sort(key=lambda r: (-r["points"], r["nickname"]))
    for i, row in enumerate(board[:limit], start=1):
        row["rank"] = i

    from app.domain.live_sync import list_poll_tournaments, tournament_should_settle

    week_ids = {
        t.id
        for t in list_poll_tournaments(db, today=as_of)
        if tournament_should_settle(db, t)
    }
    if week_ids:
        live_count = sum(
            1
            for uid in user_ids
            for e in db.scalars(select(Entry).where(Entry.user_id == uid))
            if e.tournament_id in week_ids and e.status == "alive"
        )

    copy = _board_copy(tour_u, mode_u, as_of)
    return {
        "title": copy["title"],
        "tour": tour_u,
        "mode": mode_u,
        "note": copy["note"],
        "asOf": as_of.isoformat(),
        "windowStart": start.isoformat(),
        "liveWeekSettled": refreshed,
        "liveEntries": live_count,
        "rows": board[:limit],
    }


def _gender_label(tour_u: str) -> str:
    return "女子" if tour_u == "WTA" else "男子"


def _prize_user_ids_on_tour(db: Session, tour: str) -> List[int]:
    """本性别线有过单打或双打席位的用户。"""
    ids = set(_user_ids_on_tour(db, tour))
    doubles_ids = db.execute(
        select(DoublesEntry.user_id)
        .join(Tournament, Tournament.id == DoublesEntry.tournament_id)
        .where(Tournament.tour == tour)
        .distinct()
    ).all()
    for row in doubles_ids:
        ids.add(int(row[0]))
    return list(ids)


def prize_leaderboard(
    db: Session,
    *,
    as_of: Optional[date] = None,
    limit: int = 100,
    tour: Optional[str] = None,
) -> dict:
    """按性别线累计已获奖金（单打+双打），与钱包余额分开。"""
    as_of = as_of or date.today()
    tour_u = _normalize_tour(tour)
    refreshed = _refresh_live_week_settlements(db, as_of=as_of)
    gender = _gender_label(tour_u)

    singles_rows = db.execute(
        select(Entry.user_id, Entry.tournament_prize)
        .join(Tournament, Tournament.id == Entry.tournament_id)
        .where(Tournament.tour == tour_u)
    ).all()
    doubles_rows = db.execute(
        select(DoublesEntry.user_id, DoublesEntry.tournament_prize)
        .join(Tournament, Tournament.id == DoublesEntry.tournament_id)
        .where(Tournament.tour == tour_u)
    ).all()

    singles_by_user: dict[int, float] = {}
    doubles_by_user: dict[int, float] = {}
    for uid, prize in singles_rows:
        singles_by_user[int(uid)] = singles_by_user.get(int(uid), 0.0) + float(prize or 0)
    for uid, prize in doubles_rows:
        doubles_by_user[int(uid)] = doubles_by_user.get(int(uid), 0.0) + float(prize or 0)

    board = []
    for uid in _prize_user_ids_on_tour(db, tour_u):
        user = db.get(User, uid)
        if not user:
            continue
        singles = float(singles_by_user.get(uid, 0.0))
        doubles = float(doubles_by_user.get(uid, 0.0))
        board.append(
            {
                "userId": uid,
                "nickname": user.nickname,
                "prize": singles + doubles,
                "singlesPrize": singles,
                "doublesPrize": doubles,
                "tour": tour_u,
            }
        )

    board.sort(key=lambda r: (-r["prize"], r["nickname"]))
    for i, row in enumerate(board[:limit], start=1):
        row["rank"] = i

    return {
        "title": f"奖金排名 · {gender} · {tour_u}",
        "tour": tour_u,
        "note": f"{gender}（{tour_u}）奖金榜：累计本线单打与双打已获奖金；与钱包余额无关。",
        "asOf": as_of.isoformat(),
        "liveWeekSettled": refreshed,
        "rows": board[:limit],
    }


REASON_LABELS = {
    "gs_force": "大满贯强制计入",
    "gs_zero": "大满贯强制计 0（未参赛）",
    "atp_m1000": "ATP 强制 1000 配额",
    "atp_m1000_zero": "ATP 强制 1000 计 0（有排名未参赛）",
    "wta_nc": "WTA 非合赛 1000",
    "wta_nc_zero": "WTA 非合赛 1000 计 0（有排名未参赛）",
    "wta_c": "WTA 合赛 1000",
    "wta_c_zero": "WTA 合赛 1000 计 0（有排名未参赛）",
    "fill": "其余最高分填补",
    "live": "本周进行中（即时分）",
    "year_end": "年终赛（额外一站）",
    "dropped": "未计入总榜",
    "edition_replaced": "已被同站新一届替换",
    "united_cup_excluded": "联合杯（暂不计入主榜）",
    "laver_cup_excluded": "拉沃尔杯（暂不计入主榜）",
    "davis_cup_excluded": "戴维斯杯（暂不计入主榜）",
    "bjk_cup_excluded": "比利简金杯（暂不计入主榜）",
}


def _detail_row(c, *, dropped: bool = False) -> dict:
    if not dropped:
        reason = c.reason
    elif c.reason in (
        "edition_replaced",
        "united_cup_excluded",
        "laver_cup_excluded",
        "davis_cup_excluded",
        "bjk_cup_excluded",
    ) or str(c.reason or "").endswith("_excluded"):
        reason = c.reason
    else:
        reason = "dropped"
    return {
        "key": c.key,
        "name": c.name,
        "points": c.points,
        "category": c.category,
        "reason": reason,
        "reasonLabel": REASON_LABELS.get(reason, reason),
        "forceZero": c.force_zero,
        "counted": not dropped,
    }


def user_season_detail(
    db: Session,
    user_id: int,
    *,
    as_of: Optional[date] = None,
    tour: Optional[str] = None,
    mode: str = MODE_WORLD,
) -> Optional[dict]:
    """单用户世界/冠军排名明细（计入站 + 未计入站），按性别线分榜。"""
    user = db.get(User, user_id)
    if not user:
        return None
    as_of = as_of or date.today()
    tour_u = _normalize_tour(tour)
    mode_u = normalize_rank_mode(mode)
    _refresh_live_week_settlements(db, as_of=as_of)
    breakdown = compute_user_season_total(
        db, user_id, as_of=as_of, tour=tour_u, mode=mode_u
    )
    start, _ = window_bounds(as_of, mode=mode_u)
    copy = _board_copy(tour_u, mode_u, as_of)

    meta = {}
    day_rows_cache: dict = {}
    for e in db.scalars(select(Entry).where(Entry.user_id == user_id)):
        t = db.get(Tournament, e.tournament_id)
        if t:
            from app.domain.live_sync import tournament_is_live

            alive_live = (
                e.status == "alive" and tournament_is_live(t, today=as_of)
            )
            meta[t.id] = {
                "tour": t.tour or "",
                "level": t.level or "",
                "endDate": t.end_date.isoformat() if t.end_date else "",
                "status": e.status,
                "draw": e.draw,
                "dayIndex": e.day_index,
                "live": alive_live,
            }

    def _day_label(tournament_id: str, day_index: Optional[int]) -> str:
        if not tournament_id or day_index is None:
            return ""
        if tournament_id not in day_rows_cache:
            day_rows_cache[tournament_id] = list(
                db.scalars(
                    select(TournamentDay)
                    .where(TournamentDay.tournament_id == tournament_id)
                    .order_by(TournamentDay.t)
                )
            )
        from app.domain.day_labels import day_label_for

        return day_label_for(day_rows_cache[tournament_id], int(day_index))

    def enrich(rows, *, dropped: bool):
        out = []
        for c in rows:
            row = _detail_row(c, dropped=dropped)
            m = meta.get(c.key) or {}
            row.update(m)
            if m.get("dayIndex") is not None:
                row["dayLabel"] = _day_label(c.key, m.get("dayIndex"))
            if m.get("live") and not dropped:
                row["reason"] = "live"
                row["reasonLabel"] = REASON_LABELS["live"]
            out.append(row)
        return out

    counted = enrich(breakdown.counted, dropped=False)
    dropped_rows = enrich(breakdown.dropped, dropped=True)
    return {
        "userId": user.id,
        "nickname": user.nickname,
        "tour": tour_u,
        "mode": mode_u,
        "title": copy["title"],
        "points": breakdown.total,
        "countedCount": len(counted),
        "droppedCount": len(dropped_rows),
        "asOf": as_of.isoformat(),
        "windowStart": start.isoformat(),
        "counted": counted,
        "dropped": dropped_rows,
    }
