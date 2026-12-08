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


def _open_play_matchday_preview(
    db: Session, user: User, tour: Tournament
) -> dict:
    """开放选人站、尚未首日选人：返回可预览赛程，不创建 entry。"""
    from app.domain.day_labels import day_label_for, is_qual_day
    from app.domain.entry_ops import OPEN_PLAY_HINT, _day_index_for
    from app.domain.live_sync import (
        current_round_matches,
        live_match_payload,
        tournament_is_live,
        refresh_tournament_live,
    )
    from app.models import TournamentDay

    live_enabled = tournament_is_live(tour)
    if live_enabled:
        refresh_tournament_live(db, tour.id, min_interval_sec=20, settle=True)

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
        if (m.discipline or "singles").lower() != "doubles"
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
    from app.domain.live_sync import (
        current_round_matches,
        live_match_payload,
        tournament_is_live,
        refresh_tournament_live,
    )

    live_enabled = bool(tour and tournament_is_live(tour))
    if live_enabled:
        refresh_tournament_live(db, entry.tournament_id, min_interval_sec=20, settle=True)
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
    day_row = next((d for d in day_rows if int(d.t) == int(entry.day_index)), None)
    pick_matches = [m for m in all_matches if int(m.day_index) == int(entry.day_index)]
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
    live_view = pick_matches
    return {
        "entry": {
            **entry_to_dict(entry, tour.name if tour else "", days=day_rows),
            "tour": tour.tour if tour else "",
        },
        "entryOptions": entry_options,
        "live": {
            "enabled": live_enabled,
            "pollIntervalMs": 20000,
            "lastSyncedAt": last_sync,
            "inProgress": sum(1 for m in live_view if m.status == "in_progress"),
            "scheduled": sum(1 for m in live_view if m.status == "scheduled"),
            "finished": sum(1 for m in live_view if m.status == "finished"),
            "roundLabel": live_round or round_label or "",
            "dayLabel": day_label_for(day_rows, int(live_day.t)) if live_day else "",
            "sameAsPickDay": True,
            "matches": [],
        },
        "matchDay": {
            "tournamentId": entry.tournament_id,
            "dayIndex": int(day_row.t) if day_row else entry.day_index,
            "dayLabel": day_label_for(day_rows, int(day_row.t if day_row else entry.day_index or 0)),
            "localDate": day_row.local_date.isoformat() if day_row and day_row.local_date else "",
            "roundLabel": round_label,
            "isQualifying": bool(day_row and is_qual_day(day_row)),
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
        "currentPick": _pick_payload(pick, pick_matches) if pick else None,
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
    from app.domain.live_sync import current_round_matches, tournament_is_live
    from app.models import TournamentDay

    all_matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == entry.tournament_id))
        if (m.discipline or "singles").lower() != "doubles"
    ]
    if tour and tournament_is_live(tour):
        days = list(
            db.scalars(
                select(TournamentDay)
                .where(TournamentDay.tournament_id == entry.tournament_id)
                .order_by(TournamentDay.t.asc())
            )
        )
        matches, _ = current_round_matches(all_matches, days)
        if not matches:
            matches = [m for m in all_matches if int(m.day_index) == int(entry.day_index)]
    else:
        matches = [m for m in all_matches if int(m.day_index) == int(entry.day_index)]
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
    if main_m.status == "in_progress":
        raise HTTPException(status_code=400, detail="主选比赛已开赛，不可再选")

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
        if alt_m.status == "in_progress":
            raise HTTPException(status_code=400, detail="备选比赛已开赛，不可再选")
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
