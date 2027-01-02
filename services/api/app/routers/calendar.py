from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.db import get_db
from app.core.security import get_optional_user
from app.crawl.persist_season import list_season_events
from app.models import CalendarSlot, Entry, Match, Tournament, User
from app.serializers import entry_to_dict, tournament_to_dict

router = APIRouter(tags=["calendar"])


@router.get("/calendar/season/{season}")
def season_calendar(
    season: int,
    tour: Optional[str] = None,
    openedOnly: bool = False,
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(get_optional_user),
):
    """爬虫落库后的本赛季巡回赛日历（默认全年，含未开赛）。"""
    rows = list_season_events(db, season, tour=tour, opened_only=openedOnly)
    my_by_tid: dict[str, str] = {}
    if user:
        for e in db.scalars(
            select(Entry)
            .where(Entry.user_id == user.id, Entry.status == "alive")
            .order_by(Entry.registered_at_ms.desc())
        ):
            if e.tournament_id not in my_by_tid:
                my_by_tid[e.tournament_id] = e.id
    for r in rows:
        pid = r.get("playableId") or ""
        eid = my_by_tid.get(pid) if pid else None
        r["myEntryId"] = eid
        r["registered"] = bool(eid)
    atp = [r for r in rows if r["tour"] == "ATP"]
    wta = [r for r in rows if r["tour"] == "WTA"]
    return {
        "season": season,
        "openedOnly": openedOnly,
        "counts": {"ATP": len(atp), "WTA": len(wta), "total": len(rows)},
        "tournaments": rows,
    }


def _load_slot_tournaments(db: Session, slot_id: str) -> list[Tournament]:
    return list(
        db.scalars(
            select(Tournament)
            .where(Tournament.slot_id == slot_id)
            .options(selectinload(Tournament.day_rows), selectinload(Tournament.slot))
            .order_by(Tournament.tour.asc(), Tournament.start_date.asc())
        )
    )


def _nearest_week_tournaments(db: Session, *, today):
    """当前无进行中站时，回退到时间上最近的一周（过去优先于未来）。"""
    from app.domain.live_sync import SEED_TOURNAMENT_IDS

    candidates = [
        t
        for t in db.scalars(select(Tournament))
        if t.slot_id and t.id not in SEED_TOURNAMENT_IDS and (t.start_date or t.end_date)
    ]
    if not candidates:
        candidates = [
            t for t in db.scalars(select(Tournament)) if t.slot_id and (t.start_date or t.end_date)
        ]
    if not candidates:
        return [], None

    def _proximity(t: Tournament):
        start = t.start_date or t.end_date
        end = t.end_date or t.start_date
        if start <= today <= end:
            return (0, 0, end, t.id)
        if end < today:
            return (1, (today - end).days, end, t.id)
        return (2, (start - today).days, end, t.id)

    best = min(candidates, key=_proximity)
    tours = _load_slot_tournaments(db, best.slot_id)
    slot = tours[0].slot if tours else best.slot
    return tours, slot


@router.get("/calendar/slots")
def calendar_slots(db: Session = Depends(get_db), user: Optional[User] = Depends(get_optional_user)):
    from datetime import date as _date

    from app.domain.live_sync import _unfinished_match_count, current_week_tournaments

    today = _date.today()
    try:
        from app.domain.entry_ops import (
            ensure_allocations_due,
            ensure_scheduled_wta_close_and_allocate,
        )

        ensure_scheduled_wta_close_and_allocate(db)
        ensure_allocations_due(db, today=today, days_before=1)
    except Exception:
        pass

    week_tours = current_week_tournaments(db, today=today)
    slot = None
    tournaments_src: list[Tournament] = []
    live_week = True
    if week_tours:
        tournaments_src = _load_slot_tournaments(db, week_tours[0].slot_id) or week_tours
        slot = tournaments_src[0].slot if tournaments_src else week_tours[0].slot
    else:
        from app.domain.live_sync import list_live_tournaments

        live = list_live_tournaments(db, today=today)
        if live:
            best = max(
                live,
                key=lambda t: (
                    _unfinished_match_count(db, t.id),
                    t.end_date or _date.min,
                    t.start_date or _date.min,
                    t.id,
                ),
            )
            if best.slot_id:
                tournaments_src = _load_slot_tournaments(db, best.slot_id)
                slot = tournaments_src[0].slot if tournaments_src else best.slot
            else:
                tournaments_src = [best]
                slot = best.slot
        else:
            live_week = False
            tournaments_src, slot = _nearest_week_tournaments(db, today=today)

    if not slot:
        # 避免首页因空库报 404 被前端当成“连不上”
        return {
            "slot": {
                "id": "",
                "label": "暂无赛历",
                "note": "库中尚无可用赛事周",
                "registerHint": "",
            },
            "weekLabel": "暂无赛历",
            "tournaments": [],
            "weekEntries": [],
            "activeEntry": None,
            "activeEntries": [],
            "liveWeek": False,
        }

    week_ids = {t.id for t in tournaments_src}
    my_by_tid: dict[str, Entry] = {}
    if user:
        for entry in db.scalars(
            select(Entry)
            .where(Entry.user_id == user.id, Entry.status == "alive")
            .order_by(Entry.registered_at_ms.desc())
        ):
            if entry.tournament_id in week_ids and entry.tournament_id not in my_by_tid:
                my_by_tid[entry.tournament_id] = entry

    from app.domain.entry_ops import (
        allocation_window_started,
        registration_policy_closed,
    )

    tournaments = []
    week_entries = []
    for t in tournaments_src:
        days = sorted(t.day_rows, key=lambda x: x.t)
        row = tournament_to_dict(t, days=days, include_timeline=False)
        from app.domain.bye_ops import attach_player_bye_counts

        attach_player_bye_counts(db, row, t)
        no_formal, _ = registration_policy_closed(t, db=db)
        if not no_formal and not allocation_window_started(db, t, today=today):
            row["entryCount"] = None
            row["showStationEntryCount"] = False
        else:
            row["showStationEntryCount"] = True
        mine = my_by_tid.get(t.id)
        if mine:
            ed = {
                **entry_to_dict(mine, t.name, days=days),
                "tour": t.tour,
            }
            row["myEntry"] = ed
            row["myEntryId"] = mine.id
            row["myStatus"] = mine.status
            row["myStatusText"] = "在赛" if mine.status == "alive" else "已出局"
            week_entries.append(ed)
        else:
            row["myEntry"] = None
            row["myEntryId"] = ""
            row["myStatus"] = ""
            row["myStatusText"] = "未报名"
        tournaments.append(row)

    names = " / ".join(
        dict.fromkeys(t.name for t in tournaments_src if t.name)
    )
    slot_label = names or slot.label
    if live_week and names:
        slot_note = f"本周正在进行：{names}"
    elif names:
        slot_note = f"当前无进行中赛事，展示最近一周：{names}"
    else:
        slot_note = slot.note

    return {
        "slot": {
            "id": slot.id,
            "label": slot_label,
            "note": slot_note,
            "registerHint": slot.register_hint or "同周 ATP / WTA 各可报名一站",
        },
        "weekLabel": slot_label,
        "tournaments": tournaments,
        "weekEntries": week_entries,
        "activeEntry": week_entries[0] if week_entries else None,
        "activeEntries": week_entries,
        "liveWeek": live_week,
    }


@router.get("/tournaments/{tournament_id}")
def tournament_detail(
    tournament_id: str,
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(get_optional_user),
):
    t = db.scalar(
        select(Tournament)
        .where(Tournament.id == tournament_id)
        .options(selectinload(Tournament.day_rows), selectinload(Tournament.slot))
    )
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")

    payload = tournament_to_dict(t)
    from app.domain.bye_ops import attach_player_bye_counts

    attach_player_bye_counts(db, payload, t)
    from datetime import date as _date

    from app.domain.entry_ops import (
        OPEN_PLAY_HINT,
        allocation_window_started,
        live_candidate_capacity_for_tournament,
        registration_policy_closed,
        same_week_same_tour_block_reason,
        tournament_accepts_registration,
        tournament_is_open_play,
    )

    today = _date.today()
    can_reg, reg_reason = tournament_accepts_registration(t, today=today, db=db)
    open_play, _ = tournament_is_open_play(t, today=today, db=db)
    # 政策层不开放正式报名（GS/1000/独站）：展示用，与是否已参赛/是否已结束无关
    no_formal_reg, _ = registration_policy_closed(t, db=db)
    # 开放报名站：正赛候选容量按当前本线报名即时重算（勿用物化时的写死值）
    if not no_formal_reg:
        live_c, line_n, live_alpha, live_q, line_k = (
            live_candidate_capacity_for_tournament(db, t)
        )
        payload["candidateCapacity"] = live_c
        payload["qualCandidateCapacity"] = live_q
        payload["lineAliveCount"] = line_n
        payload["lineTournamentCount"] = line_k
        payload["alpha"] = live_alpha
        payload["mainDrawCapacity"] = int(t.capacity or 0)
        # 调剂开始前：不暴露单站报名人数，只保留本线总人数
        show_station = allocation_window_started(db, t, today=today)
        payload["showStationEntryCount"] = show_station
        if not show_station:
            payload["entryCount"] = None
    else:
        payload["showStationEntryCount"] = True
    already = None
    line_block = ""
    if user:
        already = db.scalar(
            select(Entry).where(
                Entry.user_id == user.id,
                Entry.tournament_id == t.id,
                Entry.status == "alive",
            )
        )
        if not already:
            line_block = same_week_same_tour_block_reason(
                db, user_id=user.id, tournament=t
            )
    payload["noFormalRegistration"] = bool(no_formal_reg)
    if already:
        payload["canRegister"] = False
        payload["registerBlockedReason"] = (
            "你已参赛本站" if no_formal_reg else "你已报名本站"
        )
        # 展示仍按开放选人站处理，避免已参赛后退化成「报名 n / 128」
        payload["openPlay"] = bool(no_formal_reg)
        payload["openPlayHint"] = OPEN_PLAY_HINT if no_formal_reg else ""
        payload["canEnterByPick"] = False
    elif line_block:
        payload["canRegister"] = False
        payload["registerBlockedReason"] = line_block
        payload["openPlay"] = bool(no_formal_reg or open_play)
        payload["openPlayHint"] = OPEN_PLAY_HINT if (no_formal_reg or open_play) else ""
        payload["canEnterByPick"] = False
    else:
        payload["canRegister"] = can_reg
        payload["registerBlockedReason"] = "" if can_reg else (reg_reason or "")
        payload["openPlay"] = bool(open_play or no_formal_reg)
        if no_formal_reg or open_play:
            payload["registerBlockedReason"] = OPEN_PLAY_HINT
            payload["openPlayHint"] = OPEN_PLAY_HINT
        else:
            payload["openPlayHint"] = ""
        payload["canEnterByPick"] = bool(open_play)
    if t.start_date and t.start_date > today:
        payload["earlyRegister"] = True
        payload["allocateHint"] = ""
    else:
        payload["earlyRegister"] = False
        payload["allocateHint"] = ""
    payload["slot"] = {
        "id": t.slot.id,
        "label": t.slot.label,
        "note": t.slot.note,
        "registerHint": t.slot.register_hint,
    }

    active = None
    if user:
        entry = db.scalar(
            select(Entry).where(
                Entry.user_id == user.id,
                Entry.tournament_id == t.id,
                Entry.status == "alive",
            )
        )
        if entry:
            active = entry_to_dict(entry, t.name, days=sorted(t.day_rows, key=lambda x: x.t))
            from app.routers.picks import _entry_pick_slate

            day_rows = sorted(t.day_rows, key=lambda x: x.t)
            all_matches = [
                m
                for m in db.scalars(select(Match).where(Match.tournament_id == t.id))
                if (m.discipline or "singles").lower() != "doubles"
            ]
            _, _, _, can_pick, pick_blocked = _entry_pick_slate(
                entry, t, all_matches, day_rows
            )
            active["canPick"] = can_pick
            active["pickBlockedReason"] = pick_blocked

    payload["isActiveEntry"] = active is not None
    payload["activeEntry"] = active
    payload["finished"] = bool(t.end_date and t.end_date < __import__("datetime").date.today())
    return payload


@router.get("/tournaments/{tournament_id}/board")
def tournament_board(
    tournament_id: str,
    sync: bool = False,
    db: Session = Depends(get_db),
):
    """本站选人榜：丘网真实签表 + 模拟玩家按真结果结算。

    sync=true 时会从丘网拉签表并重放结算（完结站详情页可按需触发）。
    """
    from app.domain.tournament_replay import (
        LEGACY_REAL_SOURCES,
        build_tournament_board,
        sync_and_replay_tournament,
    )

    t = db.get(Tournament, tournament_id)
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")

    real_matches = list(
        db.scalars(
            select(Match)
            .where(
                Match.tournament_id == tournament_id,
                Match.source.in_(LEGACY_REAL_SOURCES),
            )
            .limit(1)
        )
    )
    # 完结站且尚无真实赛程时自动同步
    finished = bool(t.end_date and t.end_date < __import__("datetime").date.today())
    if sync or (finished and not real_matches):
        try:
            sync_and_replay_tournament(db, tournament_id)
        except Exception as exc:  # noqa: BLE001
            board = build_tournament_board(db, tournament_id)
            board["syncError"] = str(exc)
            board["needsSync"] = not bool(real_matches)
            return board
    board = build_tournament_board(db, tournament_id)
    board["needsSync"] = not bool(
        list(
            db.scalars(
                select(Match)
                .where(
                    Match.tournament_id == tournament_id,
                    Match.source.in_(LEGACY_REAL_SOURCES),
                )
                .limit(1)
            )
        )
    )
    return board


@router.get("/tournaments/{tournament_id}/live")
def tournament_live(
    tournament_id: str,
    db: Session = Depends(get_db),
):
    """进行中赛事的实时签表/比分（不重放选人）。"""
    from app.domain.live_sync import build_live_board

    t = db.get(Tournament, tournament_id)
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")
    try:
        return build_live_board(db, tournament_id, refresh=True)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
