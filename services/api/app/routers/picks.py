from __future__ import annotations

import time
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.domain.players import enrich_player
from app.models import ConsumedPlayer, DailyPick, DayResult, Entry, Match, Tournament, User
from app.serializers import entry_to_dict

router = APIRouter(tags=["picks"])


class PickSide(BaseModel):
    matchId: str
    playerId: str


class SubmitPickBody(BaseModel):
    main: PickSide
    alt: Optional[PickSide] = None
    useAltOnOpponentChange: bool = False
    entryId: Optional[str] = None
    tournamentId: Optional[str] = None


def _player_in_match(match: Match, player_id: str) -> bool:
    return player_id in (match.player_a_id, match.player_b_id)


def _label(match: Match, player_id: str) -> str:
    if player_id == match.player_a_id:
        return match.player_a_name
    return match.player_b_name


def _pick_payload(pick: DailyPick, matches: List[Match]) -> dict:
    by_id = {m.id: m for m in matches}
    main_m = by_id.get(pick.main_match_id)
    alt_m = by_id.get(pick.alt_match_id) if pick.alt_match_id else None
    return {
        "entryId": pick.entry_id,
        "dayIndex": pick.day_index,
        "main": {"matchId": pick.main_match_id, "playerId": pick.main_player_id},
        "alt": (
            {"matchId": pick.alt_match_id, "playerId": pick.alt_player_id}
            if pick.alt_match_id and pick.alt_player_id
            else None
        ),
        "useAltOnOpponentChange": pick.use_alt_on_opponent_change,
        "submittedAt": pick.submitted_at_ms,
        "locked": pick.locked,
        "mainLabel": _label(main_m, pick.main_player_id) if main_m else "",
        "altLabel": _label(alt_m, pick.alt_player_id) if alt_m and pick.alt_player_id else "",
    }


def _resolve_entry(
    db: Session,
    user: User,
    entry_id: Optional[str],
    *,
    tournament_id: Optional[str] = None,
    create_open_play: bool = False,
) -> Entry:
    """解析进行中对局。

    若显式传入 entryId：必须是该用户的 **alive** 对局；
    已出局/不存在时返回 404（禁止静默换成另一站，否则「查看已结束站选人」会串台）。

    开放选人站可传 tournamentId：已有 entry 则返回；create_open_play 时在首日选人落库前创建。
    """
    if entry_id:
        owned = db.scalar(
            select(Entry).where(Entry.id == entry_id, Entry.user_id == user.id)
        )
        if not owned:
            raise HTTPException(status_code=404, detail="对局不存在或不属于当前用户")
        if owned.status != "alive":
            raise HTTPException(
                status_code=404,
                detail="该对局已结束，请查看选人记录",
            )
        return owned

    tid = (tournament_id or "").strip()
    if tid:
        owned = db.scalar(
            select(Entry).where(
                Entry.user_id == user.id,
                Entry.tournament_id == tid,
                Entry.status == "alive",
            )
        )
        if owned:
            return owned
        if create_open_play:
            from app.domain.entry_ops import ensure_open_play_entry

            tour = db.get(Tournament, tid)
            if not tour:
                raise HTTPException(status_code=404, detail="赛事不存在")
            try:
                entry = ensure_open_play_entry(db, user=user, tournament=tour)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return entry
        raise HTTPException(
            status_code=404,
            detail="你尚未参赛本站：开放选人站须在首日选人后生效",
        )

    preferred = _preferred_owned_entry(db, user)
    if preferred and preferred.status == "alive":
        return preferred
    entry = db.scalar(
        select(Entry).where(Entry.user_id == user.id, Entry.status == "alive").limit(1)
    )
    if not entry:
        raise HTTPException(status_code=404, detail="无进行中的对局")
    return entry


def _preferred_owned_entry(db: Session, user: User) -> Optional[Entry]:
    from app.domain.live_sync import current_week_tournaments

    week = current_week_tournaments(db)
    week_ids = [t.id for t in week]
    if week_ids:
        rows = list(
            db.scalars(
                select(Entry).where(
                    Entry.user_id == user.id,
                    Entry.tournament_id.in_(week_ids),
                )
            )
        )
        if rows:
            tour_rank = {t.id: i for i, t in enumerate(week)}

            def sk(e: Entry):
                return (
                    0 if e.status == "alive" else 1,
                    tour_rank.get(e.tournament_id, 99),
                )

            rows.sort(key=sk)
            return rows[0]
    entry = db.scalar(
        select(Entry)
        .where(Entry.user_id == user.id, Entry.status == "alive")
        .limit(1)
    )
    if entry:
        return entry
    return db.scalar(
        select(Entry)
        .where(Entry.user_id == user.id)
        .order_by(Entry.registered_at_ms.desc())
        .limit(1)
    )


def _resolve_owned_entry(
    db: Session,
    user: User,
    entry_id: Optional[str],
    *,
    tournament_id: Optional[str] = None,
) -> Entry:
    """任意归属本用户的对局（含已出局），用于查看选人记录。"""
    if entry_id:
        entry = db.scalar(
            select(Entry).where(Entry.id == entry_id, Entry.user_id == user.id)
        )
        if entry:
            return entry
        raise HTTPException(status_code=404, detail="对局不存在或不属于当前用户")
    if tournament_id:
        entry = db.scalar(
            select(Entry)
            .where(
                Entry.user_id == user.id,
                Entry.tournament_id == tournament_id,
            )
            .order_by(Entry.registered_at_ms.desc())
            .limit(1)
        )
        if entry:
            return entry
        raise HTTPException(status_code=404, detail="你未报名本站，无选人记录")
    entry = _preferred_owned_entry(db, user)
    if not entry:
        raise HTTPException(status_code=404, detail="当前用户暂无对局")
    return entry


@router.get("/entries/me/pick-history")
def my_pick_history(
    entryId: Optional[str] = Query(default=None),
    tournamentId: Optional[str] = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户某站选人轨迹（含已出局），供「我的选人」页。"""
    from app.domain.day_labels import build_day_label_map, is_qual_day
    from app.domain.players import enrich_player
    from app.models import TournamentDay

    entry = _resolve_owned_entry(
        db, user, entryId, tournament_id=(tournamentId or "").strip() or None
    )
    tour = db.get(Tournament, entry.tournament_id)
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == entry.tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    label_map = build_day_label_map(days)
    picks = list(
        db.scalars(
            select(DailyPick)
            .where(DailyPick.entry_id == entry.id)
            .order_by(DailyPick.day_index.asc())
        )
    )
    results = list(
        db.scalars(
            select(DayResult)
            .where(DayResult.entry_id == entry.id)
            .order_by(DayResult.day_index.asc())
        )
    )
    by_day = {}
    for p in picks:
        by_day.setdefault(int(p.day_index), {})["pick"] = {
            "playerId": p.main_player_id,
            "matchId": p.main_match_id,
            "locked": p.locked,
        }
    for r in results:
        by_day.setdefault(int(r.day_index), {})["result"] = {
            "outcome": r.outcome,
            "playerName": r.effective_player_name,
            "points": r.points,
            "message": r.message,
        }
        cell = by_day[int(r.day_index)]
        if "pick" in cell and r.effective_player_name:
            cell["pick"]["playerName"] = r.effective_player_name

    for d, cell in by_day.items():
        pk = cell.get("pick") or {}
        mid = pk.get("matchId")
        if mid and not pk.get("playerName"):
            m = db.get(Match, mid)
            if m:
                pk["playerName"] = (
                    m.player_a_name if pk.get("playerId") == m.player_a_id else m.player_b_name
                )
                cell["pick"] = pk
        # 补头像
        pid = pk.get("playerId") or ""
        pname = pk.get("playerName") or ""
        if pid:
            enriched = enrich_player(pid, pname, 0)
            pk["photo"] = enriched.get("photo")
            pk["photoUrl"] = enriched.get("photoUrl")
            if not pk.get("playerName"):
                pk["playerName"] = enriched.get("name") or pname
            cell["pick"] = pk

    timeline = []
    seen_days: set[int] = set()
    for d in days:
        t = int(d.t)
        seen_days.add(t)
        cell = by_day.get(t) or {}
        timeline.append(
            {
                "dayIndex": t,
                "dayLabel": label_map.get(t, f"D{t}"),
                "isQualifying": is_qual_day(d),
                "roundLabel": d.round_label,
                "localDate": d.local_date.isoformat() if d.local_date else "",
                "pick": cell.get("pick"),
                "result": cell.get("result"),
            }
        )
    # 若选人/结算日不在 TournamentDay 里，仍补进轨迹，避免「有数据但列表空」
    for t in sorted(by_day.keys()):
        if t in seen_days:
            continue
        cell = by_day[t]
        timeline.append(
            {
                "dayIndex": t,
                "dayLabel": label_map.get(t, f"D{t}"),
                "isQualifying": False,
                "roundLabel": "",
                "localDate": "",
                "pick": cell.get("pick"),
                "result": cell.get("result"),
            }
        )
    timeline.sort(key=lambda x: int(x["dayIndex"]))

    all_entries = list(
        db.scalars(select(Entry).where(Entry.user_id == user.id).order_by(Entry.registered_at_ms.desc()))
    )
    from app.domain.live_sync import current_week_tournaments

    week = current_week_tournaments(db)
    week_ids = [t.id for t in week]
    week_set = set(week_ids)
    week_entries = [e for e in all_entries if e.tournament_id in week_set]
    week_entries.sort(
        key=lambda e: (
            0 if e.status == "alive" else 1,
            week_ids.index(e.tournament_id) if e.tournament_id in week_set else 99,
        )
    )
    option_entries = list(week_entries)
    if entry.id not in {e.id for e in option_entries}:
        option_entries.insert(0, entry)
    seen_e: set[str] = set()
    entry_options = []
    for e in option_entries:
        if e.id in seen_e:
            continue
        seen_e.add(e.id)
        t = db.get(Tournament, e.tournament_id)
        edays = sorted(t.day_rows, key=lambda x: x.t) if t else None
        entry_options.append(
            {
                **entry_to_dict(e, t.name if t else "", days=edays),
                "tour": t.tour if t else "",
                "tournamentPoints": float(e.tournament_points or 0),
                "tournamentPrize": int(float(e.tournament_prize or 0)),
            }
        )
    current_entry_ids = [e.id for e in week_entries]
    preferred = week_entries[0] if week_entries else entry

    from app.domain.consumed import consumed_players_ordered

    consumed = consumed_players_ordered(db, entry.id)
    finished = bool(
        tour
        and (
            (tour.status or "") == "closed"
            or (tour.end_date and tour.end_date < __import__("datetime").date.today())
        )
    )
    return {
        "viewer": {
            "userId": user.id,
            "nickname": user.nickname,
            "isSimPlayer": str(user.openid or "").startswith("sim-player-"),
        },
        "entry": {
            **entry_to_dict(entry, tour.name if tour else "", days=days),
            "tour": tour.tour if tour else "",
            "tournamentPoints": float(entry.tournament_points or 0),
            "tournamentPrize": int(float(entry.tournament_prize or 0)),
        },
        "tournament": {
            "id": tour.id if tour else entry.tournament_id,
            "name": tour.name if tour else "",
            "tour": tour.tour if tour else "",
            "level": tour.level if tour else "",
            "status": tour.status if tour else "",
            "finished": finished,
        },
        "entryOptions": entry_options,
        "currentEntryIds": current_entry_ids,
        "preferredEntryId": preferred.id,
        "timeline": timeline,
        "consumedPlayers": [
            {**enrich_player(c.player_id, c.player_name, 0), "note": c.note}
            for c in consumed
        ],
        "readOnly": entry.status != "alive",
    }


def _entry_pick_slate(entry: Entry, tour: Optional[Tournament], all_matches: List[Match], day_rows) -> tuple:
    """返回该对局此刻可选场次、比赛日，以及不能选人时的说明。"""
    from app.domain.day_labels import is_qual_day
    from app.domain.live_sync import (
        current_round_matches,
        current_round_matches_for_draw,
        matches_for_entry_draw,
        qualifying_unfinished,
        tournament_in_draw_watch,
        tournament_is_live,
    )
    from app.domain.match_schedule import is_qual_match_row, matches_for_entry_on_day

    draw = (entry.draw or "main").lower()
    day_row = next((d for d in day_rows if int(d.t) == int(entry.day_index or 0)), None)
    live_day = None
    from app.domain.singles_segments import opens_qualifying

    unfinished_qual = qualifying_unfinished(all_matches, day_rows)
    if (
        draw != "qual"
        and unfinished_qual
        and opens_qualifying(getattr(tour, "level", "") or "")
    ):
        pick_matches = []
        can_pick = False
        reason = "资格赛选人仅限资格赛选手" if entry.status == "alive" else "当前不能选人"
        return pick_matches, day_row, live_day, can_pick, reason

    from app.domain.live_sync import is_displayable_match

    pool = matches_for_entry_draw(all_matches, day_rows, entry_draw=draw)
    day_is_qual = bool(day_row and is_qual_day(day_row))
    pick_matches = [
        m
        for m in matches_for_entry_on_day(
            pool,
            entry_draw=draw,
            day_index=int(entry.day_index or 0),
            day_is_qual=day_is_qual,
        )
        if is_displayable_match(m)
    ]
    can_pick = entry.status == "alive" and bool(pick_matches)
    reason = ""
    if entry.status != "alive":
        reason = "当前不能选人"
    elif not can_pick:
        display, display_day = current_round_matches(all_matches, day_rows)
        display_qual = bool(display_day and is_qual_day(display_day)) or any(
            is_qual_match_row(m) for m in display
        )
        if display_qual and draw != "qual":
            reason = "资格赛选人仅限资格赛选手"
        else:
            reason = "暂无当日场次"
    return pick_matches, day_row, live_day, can_pick, reason


def _open_play_matchday_preview(
    db: Session, user: User, tour: Tournament
) -> dict:
    """开放选人站、尚未首日选人：返回可预览赛程，不创建 entry。"""
    from app.domain.day_labels import day_label_for, is_qual_day
    from app.domain.entry_ops import OPEN_PLAY_HINT, _day_index_for
    from app.domain.live_sync import (
        current_round_matches,
        is_displayable_match,
        live_match_payload,
        tournament_is_live,
    )
    from app.domain.match_pick_lock import refresh_scoreboard_for_pick, should_refresh_scoreboard
    from app.models import TournamentDay

    from app.domain.venue_tz import remember_tournament_tz

    remember_tournament_tz(tour)
    live_enabled = should_refresh_scoreboard(tour) or tournament_is_live(tour)
    if live_enabled:
        refresh_scoreboard_for_pick(db, tour.id)

    day_rows = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tour.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    day_index = _day_index_for(db, tour.id, "main")
    all_matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tour.id))
        if (m.discipline or "singles").lower() != "doubles" and is_displayable_match(m)
    ]
    day_row = next((d for d in day_rows if int(d.t) == int(day_index)), None)
    pick_matches = [m for m in all_matches if int(m.day_index) == int(day_index)]
    live_slate, live_day = ([], None)
    if live_enabled:
        live_slate, live_day = current_round_matches(all_matches, day_rows)
        if live_slate:
            pick_matches = live_slate
            if live_day:
                day_row = live_day
    round_label = day_row.round_label if day_row else ""
    live_round = (live_day.round_label if live_day else "") or round_label
    last_sync = max((int(m.last_synced_at_ms or 0) for m in all_matches), default=0)
    match_rows = [live_match_payload(m, round_label=round_label or "") for m in pick_matches]
    return {
        "entry": None,
        "openPlayPending": True,
        "openPlayHint": OPEN_PLAY_HINT,
        "entryOptions": [],
        "live": {
            "enabled": live_enabled,
            "pollIntervalMs": 20000,
            "lastSyncedAt": last_sync,
            "inProgress": sum(1 for m in pick_matches if m.status == "in_progress"),
            "scheduled": sum(1 for m in pick_matches if m.status == "scheduled"),
            "finished": sum(1 for m in pick_matches if m.status == "finished"),
            "roundLabel": live_round or round_label or "",
            "dayLabel": day_label_for(day_rows, int(live_day.t)) if live_day else "",
            "sameAsPickDay": True,
            "matches": [],
        },
        "matchDay": {
            "tournamentId": tour.id,
            "dayIndex": int(day_row.t) if day_row else day_index,
            "dayLabel": day_label_for(
                day_rows, int(day_row.t if day_row else day_index or 0)
            ),
            "localDate": day_row.local_date.isoformat() if day_row and day_row.local_date else "",
            "roundLabel": round_label,
            "isQualifying": bool(day_row and is_qual_day(day_row)),
            "matches": match_rows,
        },
        "consumedPlayerIds": [],
        "consumedPlayers": [],
        "currentPick": None,
        "tournament": {
            "id": tour.id,
            "name": tour.name,
            "tour": tour.tour or "",
            "level": tour.level or "",
        },
    }


def _segment_date(day_row, matches) -> str:
    if day_row and getattr(day_row, "local_date", None):
        return day_row.local_date.isoformat()
    from app.domain.singles_segments import segment_open_date

    opened = segment_open_date(matches)
    return opened.isoformat() if opened else ""


def _match_play_iso(m) -> str:
    from app.domain.play_day import match_play_date, qiu_play_date

    played = qiu_play_date(m) or match_play_date(m)
    return played.isoformat() if played else ""


def _board_dates(matches, fallback: str) -> list:
    dates = []
    undated = False
    for m in matches or []:
        iso = _match_play_iso(m)
        if iso:
            dates.append(iso)
        else:
            undated = True
    uniq = sorted(set(dates))
    if (undated or not uniq) and fallback and fallback not in uniq:
        uniq.append(fallback)
        uniq.sort()
    return uniq


def _matches_on_date(matches, date_key: str, fallback: str):
    dated = [(m, _match_play_iso(m)) for m in matches or []]
    on_day = [m for m, iso in dated if iso == date_key]
    if on_day:
        return on_day
    if not any(iso for _, iso in dated) and date_key == fallback:
        return list(matches or [])
    undated = [m for m, iso in dated if not iso]
    if undated and date_key == fallback:
        return undated
    return []


@router.get("/entries/me/pick-slate")
def my_pick_slate(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按日期汇总当前可选项：系统根据拆分方案给出当天该选的赛事，不需玩家自己挑站。"""
    from datetime import date as _date

    from app.domain.day_labels import day_label_for, is_qual_day
    from app.domain.entry_ops import tournament_is_open_play
    from app.domain.live_sync import (
        current_week_tournaments,
        format_cn_date,
        is_displayable_match,
        live_doubles_match_payload,
        live_match_payload,
    )
    from app.domain.singles_segments import opens_qualifying, segment_label_for_matches
    from app.domain.venue_tz import remember_tournament_tz
    from app.models import DoublesEntry, TournamentDay

    today = _date.today()
    boards = []

    entries = list(
        db.scalars(select(Entry).where(Entry.user_id == user.id, Entry.status == "alive"))
    )
    seen_tours = set()
    for entry in entries:
        tour = db.get(Tournament, entry.tournament_id)
        if not tour:
            continue
        remember_tournament_tz(tour)
        seen_tours.add(tour.id)
        day_rows = list(
            db.scalars(
                select(TournamentDay)
                .where(TournamentDay.tournament_id == tour.id)
                .order_by(TournamentDay.t.asc())
            )
        )
        all_matches = [
            m
            for m in db.scalars(select(Match).where(Match.tournament_id == tour.id))
            if (m.discipline or "singles").lower() != "doubles"
        ]
        pick_matches, day_row, _, can_pick, reason = _entry_pick_slate(
            entry, tour, all_matches, day_rows
        )
        display = [m for m in (pick_matches or []) if is_displayable_match(m)]
        local = _segment_date(day_row, display)
        if not local and not display:
            continue
        is_qual = bool(day_row and is_qual_day(day_row)) or (
            display and all((m.start_hint or "").upper().startswith("Q") for m in display)
        )
        if is_qual and not opens_qualifying(tour.level or ""):
            continue
        round_label = (day_row.round_label if day_row else "") or ""
        boards.append(
            {
                "kind": "singles",
                "date": local,
                "tournamentId": tour.id,
                "tournamentName": tour.name,
                "tour": tour.tour,
                "level": tour.level,
                "entryId": entry.id,
                "draw": entry.draw,
                "dayIndex": int(entry.day_index or 0),
                "dayLabel": day_label_for(day_rows, int(entry.day_index or 0)),
                "segmentLabel": segment_label_for_matches(
                    display, all_matches=all_matches, level=tour.level or "250"
                )
                or ("资格赛" if is_qual else "正赛"),
                "canPick": bool(can_pick),
                "pickBlockedReason": reason or "",
                "matchCount": len(display),
                "matches": display,
                "matchPayloads": [
                    live_match_payload(m, round_label=round_label) for m in display
                ],
                "href": f"#/pick?entryId={entry.id}&tournamentId={tour.id}",
            }
        )

    for tour in current_week_tournaments(db, today=today):
        if tour.id in seen_tours:
            continue
        open_play, _ = tournament_is_open_play(tour, today=today, db=db)
        if not open_play:
            continue
        remember_tournament_tz(tour)
        day_rows = list(
            db.scalars(
                select(TournamentDay)
                .where(TournamentDay.tournament_id == tour.id)
                .order_by(TournamentDay.t.asc())
            )
        )
        main_days = [d for d in day_rows if not is_qual_day(d)]
        if not main_days:
            continue
        first = main_days[0]
        matches = [
            m
            for m in db.scalars(select(Match).where(Match.tournament_id == tour.id))
            if (m.discipline or "singles").lower() != "doubles"
            and int(m.day_index or 0) == int(first.t)
            and is_displayable_match(m)
        ]
        local = _segment_date(first, matches)
        if not local:
            continue
        boards.append(
            {
                "kind": "singles",
                "date": local,
                "tournamentId": tour.id,
                "tournamentName": tour.name,
                "tour": tour.tour,
                "level": tour.level,
                "entryId": "",
                "draw": "main",
                "dayIndex": int(first.t),
                "dayLabel": day_label_for(day_rows, int(first.t)),
                "segmentLabel": segment_label_for_matches(
                    matches, all_matches=matches, level=tour.level or "250"
                )
                or "正赛",
                "canPick": True,
                "pickBlockedReason": "",
                "matchCount": len(matches),
                "matches": matches,
                "matchPayloads": [
                    live_match_payload(m, round_label=first.round_label or "") for m in matches
                ],
                "href": f"#/pick?tournamentId={tour.id}",
            }
        )

    doubles_rows = list(
        db.scalars(select(DoublesEntry).where(DoublesEntry.user_id == user.id))
    )
    for de in doubles_rows:
        if (de.status or "") == "withdrawn" or (de.play_status or "alive") == "eliminated":
            continue
        tour = db.get(Tournament, de.tournament_id)
        if not tour:
            continue
        remember_tournament_tz(tour)
        day_index = int(de.day_index or 1)
        matches = [
            m
            for m in db.scalars(
                select(Match).where(
                    Match.tournament_id == tour.id,
                    Match.discipline == "doubles",
                    Match.day_index == day_index,
                )
            )
            if is_displayable_match(m)
        ]
        from app.domain.singles_segments import segment_open_date

        opened = segment_open_date(matches)
        local = opened.isoformat() if opened else (tour.start_date.isoformat() if tour.start_date else "")
        if not local:
            continue
        boards.append(
            {
                "kind": "doubles",
                "date": local,
                "tournamentId": tour.id,
                "tournamentName": tour.name,
                "tour": tour.tour,
                "level": tour.level,
                "entryId": de.id,
                "draw": "doubles",
                "dayIndex": day_index,
                "dayLabel": f"双打第{day_index}段",
                "segmentLabel": f"双打第{day_index}段",
                "canPick": (de.play_status or "alive") == "alive",
                "pickBlockedReason": "",
                "matchCount": len(matches),
                "matches": matches,
                "matchPayloads": [
                    live_doubles_match_payload(m, round_label=f"双打第{day_index}段")
                    for m in matches
                ],
                "href": f"#/doubles-pick?tournamentId={tour.id}",
            }
        )

    by_date = {}
    for board in boards:
        source_matches = board.pop("matches", []) or []
        payloads = board.pop("matchPayloads", []) or []
        payload_by_id = {str(p.get("id") or ""): p for p in payloads}
        fallback = board.get("date") or ""
        if not source_matches and not board.get("canPick"):
            continue
        dated = [_match_play_iso(m) for m in source_matches]
        fully_dated = bool(source_matches) and all(dated)
        keys = sorted({d for d in dated if d}) if fully_dated else ([fallback] if fallback else [])
        for key in keys:
            day_matches = (
                _matches_on_date(source_matches, key, fallback) if fully_dated else source_matches
            )
            if not day_matches and source_matches:
                continue
            item = dict(board)
            item["date"] = key
            item["matches"] = [
                payload_by_id[m.id] for m in day_matches if m.id in payload_by_id
            ]
            item["matchCount"] = len(item["matches"])
            if not item["matches"] and not item.get("canPick"):
                continue
            by_date.setdefault(key, []).append(item)
    dates = []
    for key in sorted(by_date):
        try:
            label = format_cn_date(_date.fromisoformat(key))
        except ValueError:
            label = key
        dates.append({"date": key, "label": label, "boards": by_date[key]})
    default = ""
    today_s = today.isoformat()
    if any(d["date"] == today_s for d in dates):
        default = today_s
    elif dates:
        upcoming = [d["date"] for d in dates if d["date"] >= today_s]
        default = upcoming[0] if upcoming else dates[-1]["date"]
    return {"today": today_s, "defaultDate": default, "dates": dates}


@router.get("/entries/me/active/matchday")
def active_matchday(
    entryId: Optional[str] = Query(default=None),
    tournamentId: Optional[str] = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tid = (tournamentId or "").strip() or None
    if not entryId and tid:
        owned = db.scalar(
            select(Entry).where(
                Entry.user_id == user.id,
                Entry.tournament_id == tid,
                Entry.status == "alive",
            )
        )
        if not owned:
            from app.domain.entry_ops import tournament_is_open_play

            tour_preview = db.get(Tournament, tid)
            if not tour_preview:
                raise HTTPException(status_code=404, detail="赛事不存在")
            open_play, reason = tournament_is_open_play(tour_preview, db=db)
            if open_play:
                from app.domain.entry_ops import same_week_same_tour_block_reason

                block = same_week_same_tour_block_reason(
                    db, user_id=user.id, tournament=tour_preview
                )
                if block:
                    raise HTTPException(status_code=400, detail=block)
                return _open_play_matchday_preview(db, user, tour_preview)
            raise HTTPException(
                status_code=404,
                detail=reason or "你未报名本站，无选人数据",
            )
        entry = owned
    else:
        entry = _resolve_entry(db, user, entryId, tournament_id=tid)
    tour = db.get(Tournament, entry.tournament_id)
    from app.domain.venue_tz import remember_tournament_tz

    if tour:
        remember_tournament_tz(tour)
    from app.domain.live_sync import live_match_payload, tournament_is_live
    from app.domain.match_pick_lock import refresh_scoreboard_for_pick, should_refresh_scoreboard

    live_enabled = bool(tour and (should_refresh_scoreboard(tour) or tournament_is_live(tour)))
    if live_enabled:
        refresh_scoreboard_for_pick(db, entry.tournament_id)
        db.refresh(entry)

    from app.domain.consumed import consumed_players_ordered

    consumed = consumed_players_ordered(db, entry.id)
    pick = db.scalar(
        select(DailyPick).where(DailyPick.entry_id == entry.id, DailyPick.day_index == entry.day_index)
    )
    from app.domain.live_sync import current_week_id_set

    week_ids = current_week_id_set(db)
    all_entries = list(
        db.scalars(select(Entry).where(Entry.user_id == user.id, Entry.status == "alive"))
    )
    if week_ids:
        all_entries = [e for e in all_entries if e.tournament_id in week_ids]
    if entry.status == "alive" and entry.id not in {e.id for e in all_entries}:
        all_entries.insert(0, entry)
    entry_options = []
    seen_tour: set[str] = set()
    for e in all_entries:
        if e.tournament_id in seen_tour:
            continue
        seen_tour.add(e.tournament_id)
        t = db.get(Tournament, e.tournament_id)
        days = sorted(t.day_rows, key=lambda x: x.t) if t else None
        entry_options.append(
            {
                **entry_to_dict(e, t.name if t else "", days=days),
                "tour": t.tour if t else "",
            }
        )
    from app.domain.day_labels import day_label_for, is_qual_day
    from app.models import TournamentDay

    day_rows = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == entry.tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    all_matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == entry.tournament_id))
        if (m.discipline or "singles").lower() != "doubles"
    ]
    pick_matches, day_row, live_day, can_pick, pick_blocked = _entry_pick_slate(
        entry, tour, all_matches, day_rows
    )
    from app.domain.live_sync import current_round_matches, pick_date_label, qualifying_unfinished
    from app.domain.match_schedule import infer_match_round_label, is_qual_match_row

    display_matches = list(pick_matches)
    display_day = day_row
    unfinished_qual = qualifying_unfinished(all_matches, day_rows)
    if not display_matches and unfinished_qual:
        display_matches, qual_day = current_round_matches(all_matches, day_rows)
        if qual_day:
            display_day = qual_day
    is_qualifying = bool(display_matches) and all(is_qual_match_row(m) for m in display_matches)
    if not display_matches:
        is_qualifying = bool(display_day and is_qual_day(display_day))
    fallback_round = display_day.round_label if display_day else ""
    inferred_rounds = [
        infer_match_round_label(m, fallback="" if is_qualifying else fallback_round)
        for m in display_matches
    ]
    round_label = next((lab for lab in inferred_rounds if lab), "") or fallback_round
    if is_qualifying and not str(round_label).upper().startswith("Q"):
        round_label = infer_match_round_label(display_matches[0], "Q1") if display_matches else "Q1"
    fallback_date = display_day.local_date if display_day and display_day.local_date else None
    # 有开赛时间时以场次日期为准；资格赛否则再回退到比赛日
    date_label, local_date = pick_date_label(display_matches, fallback_date)
    draw_label = "资格赛" if is_qualifying else "正赛"
    day_label = f"{draw_label}{round_label}" if is_qualifying else (
        day_label_for(day_rows, int(day_row.t if day_row else entry.day_index or 0))
    )
    live_round = round_label or ((live_day.round_label if live_day else "") or "")
    last_sync = max((int(m.last_synced_at_ms or 0) for m in all_matches), default=0)
    # 正赛选手资格赛期间不能选，但仍展示当日资格赛签表
    board_matches = display_matches or pick_matches
    match_rows = [live_match_payload(m, round_label=round_label or "") for m in board_matches]
    live_view = pick_matches
    return {
        "entry": {
            **entry_to_dict(entry, tour.name if tour else "", days=day_rows),
            "tour": tour.tour if tour else "",
            "canPick": can_pick,
            "pickBlockedReason": pick_blocked,
        },
        "canPick": can_pick,
        "pickBlockedReason": pick_blocked,
        "entryOptions": entry_options,
        "live": {
            "enabled": live_enabled,
            "pollIntervalMs": 20000,
            "lastSyncedAt": last_sync,
            "inProgress": sum(1 for m in live_view if m.status == "in_progress"),
            "scheduled": sum(1 for m in live_view if m.status == "scheduled"),
            "finished": sum(1 for m in live_view if m.status == "finished"),
            "roundLabel": live_round or round_label or "",
            "dayLabel": day_label,
            "sameAsPickDay": True,
            "matches": [],
        },
        "matchDay": {
            "tournamentId": entry.tournament_id,
            "dayIndex": int(day_row.t) if day_row else entry.day_index,
            "dayLabel": day_label,
            "drawLabel": draw_label,
            "localDate": local_date,
            "dateLabel": date_label,
            "roundLabel": round_label,
            "isQualifying": is_qualifying,
            "matches": match_rows,
        },
        "consumedPlayerIds": [c.player_id for c in consumed],
        "consumedPlayers": [
            {
                **enrich_player(c.player_id, c.player_name, 0),
                "note": c.note,
            }
            for c in consumed
        ],
        "currentPick": _pick_payload(pick, all_matches) if pick else None,
    }



@router.put("/entries/me/active/pick")
def submit_pick(
    body: SubmitPickBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tid = (body.tournamentId or "").strip() or None
    # 开放选人站：首日选人时创建 entry（= 参赛）
    entry = _resolve_entry(
        db,
        user,
        body.entryId,
        tournament_id=tid,
        create_open_play=bool(tid and not body.entryId),
    )
    tour = db.get(Tournament, entry.tournament_id)
    from app.domain.match_pick_lock import match_unpickable_reason, refresh_scoreboard_for_pick
    from app.domain.venue_tz import remember_tournament_tz

    if tour:
        remember_tournament_tz(tour)
        refresh_scoreboard_for_pick(db, tour.id)
    from app.models import TournamentDay

    all_matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == entry.tournament_id))
        if (m.discipline or "singles").lower() != "doubles"
    ]
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == entry.tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    matches, _, _, can_pick, pick_blocked = _entry_pick_slate(entry, tour, all_matches, days)
    if not can_pick:
        raise HTTPException(status_code=400, detail=pick_blocked or "当前不能选人")
    by_id = {m.id: m for m in matches}
    consumed_ids = {
        c.player_id
        for c in db.scalars(select(ConsumedPlayer).where(ConsumedPlayer.entry_id == entry.id))
    }

    main_m = by_id.get(body.main.matchId)
    if not main_m or not _player_in_match(main_m, body.main.playerId):
        raise HTTPException(status_code=400, detail="主选不合法")
    if body.main.playerId in consumed_ids:
        raise HTTPException(status_code=400, detail="主选球员已在消耗池中")
    blocked = match_unpickable_reason(main_m, role="主选比赛")
    if blocked:
        raise HTTPException(status_code=400, detail=blocked)

    alt_match_id = None
    alt_player_id = None
    use_alt = False
    if body.alt and body.alt.playerId:
        alt_m = by_id.get(body.alt.matchId)
        if not alt_m or not _player_in_match(alt_m, body.alt.playerId):
            raise HTTPException(status_code=400, detail="备选不合法")
        if body.alt.matchId == body.main.matchId:
            raise HTTPException(status_code=400, detail="备选须与主选为不同场比赛")
        if body.alt.playerId == body.main.playerId:
            raise HTTPException(status_code=400, detail="备选不能与主选为同一人")
        if body.alt.playerId in consumed_ids:
            raise HTTPException(status_code=400, detail="备选球员已在消耗池中")
        blocked = match_unpickable_reason(alt_m, role="备选比赛")
        if blocked:
            raise HTTPException(status_code=400, detail=blocked)
        alt_match_id = body.alt.matchId
        alt_player_id = body.alt.playerId
        use_alt = bool(body.useAltOnOpponentChange)

    pick = db.scalar(
        select(DailyPick).where(DailyPick.entry_id == entry.id, DailyPick.day_index == entry.day_index)
    )
    now = int(time.time() * 1000)
    if pick and pick.locked:
        raise HTTPException(status_code=400, detail="已锁选，不可修改")
    if not pick:
        pick = DailyPick(entry_id=entry.id, day_index=entry.day_index)
        db.add(pick)

    pick.main_match_id = body.main.matchId
    pick.main_player_id = body.main.playerId
    from app.domain.pick_resolution import opponent_player_id

    pick.main_opponent_id = opponent_player_id(main_m, body.main.playerId)
    pick.alt_match_id = alt_match_id
    pick.alt_player_id = alt_player_id
    pick.use_alt_on_opponent_change = use_alt
    pick.submitted_at_ms = now
    db.commit()
    db.refresh(pick)
    return _pick_payload(pick, matches)


@router.delete("/entries/me/active/pick")
def clear_pick(
    entryId: Optional[str] = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    entry = _resolve_entry(db, user, entryId)
    pick = db.scalar(
        select(DailyPick).where(DailyPick.entry_id == entry.id, DailyPick.day_index == entry.day_index)
    )
    if pick:
        if pick.locked:
            raise HTTPException(status_code=400, detail="已锁选，不可清空")
        db.delete(pick)
        db.commit()
    return {"cleared": True}
