from __future__ import annotations

import json
import math
import time
from typing import Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import ConsumedPlayer, DailyPick, DayResult, Entry, Match, Tournament, TournamentDay, User

# 规则 §3.4：第 n 日无人可选，用 S_{n-2} 与 S_{n-1} 加权，结果不超过 S_{n-1}
FORCED_SUICIDE_WEIGHT = 0.8


def forced_suicide_track_score(s_n2: float, s_n1: float) -> float:
    """第 n 日无人可选：⌊0.2 S_{n-2} + 0.8 S_{n-1}⌋，且 ≤ S_{n-1}。"""
    early = float(s_n2 or 0)
    late = float(s_n1 or 0)
    return float(math.floor(early + FORCED_SUICIDE_WEIGHT * (late - early)))


def _player_name(match: Match, player_id: str) -> str:
    if player_id == match.player_a_id:
        return match.player_a_name
    if player_id == match.player_b_id:
        return match.player_b_name
    return player_id


def _day_points(db: Session, tournament_id: str, day_index: int) -> float:
    row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == tournament_id,
            TournamentDay.t == day_index,
        )
    )
    if row:
        return float(row.s_points)
    tour = db.get(Tournament, tournament_id)
    if tour:
        ladder = json.loads(tour.score_ladder_json or "[]")
        if 0 <= day_index < len(ladder):
            return float(ladder[day_index])
    return 0.0


def _prev_day_points(db: Session, tournament_id: str, day_index: int) -> float:
    """上一比赛日积分；资格赛与正赛分轨，首日取该签表 S0。"""
    want_qual = _day_is_qual(db, tournament_id, day_index)
    return _prev_same_track_points(
        db, tournament_id, day_index, want_qual=want_qual
    )


def _day_prize(db: Session, tournament_id: str, day_index: int) -> float:
    row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == tournament_id,
            TournamentDay.t == day_index,
        )
    )
    if row:
        return float(row.p_prize or 0)
    return 0.0


def prize_share_floor(pot: float, n_survivors: int) -> int:
    """当日奖池均分后向下取整（与 S_t / P_t 插值取整一致）。"""
    if n_survivors <= 0:
        return 0
    return int(math.floor(float(pot or 0) / n_survivors))


def day_survived_gets_prize(
    *,
    outcome: str,
    revive_used: bool,
    revive_out_day: Optional[int],
    day_index: int,
) -> bool:
    """旧规则：仅当日幸存可分钱；复活当日及之后不再分。"""
    if (outcome or "") != "survived":
        return False
    if revive_used and revive_out_day is not None and int(day_index) >= int(revive_out_day):
        return False
    return True


def recompute_tournament_prizes(db: Session, tournament_id: str) -> List[dict]:
    """按 DayResult 重算本站每人奖金，并差额写入钱包（可重复执行）。"""
    entries = list(db.scalars(select(Entry).where(Entry.tournament_id == tournament_id)))
    if not entries:
        return []
    by_id = {e.id: e for e in entries}
    eids = list(by_id.keys())

    for e in entries:
        old = float(getattr(e, "tournament_prize", 0) or 0)
        if old:
            user = db.get(User, e.user_id)
            if user:
                user.wallet = float(user.wallet or 0) - old
        e.tournament_prize = 0.0

    results = list(db.scalars(select(DayResult).where(DayResult.entry_id.in_(eids))))
    by_day: Dict[int, List[DayResult]] = {}
    for r in results:
        by_day.setdefault(int(r.day_index), []).append(r)

    from app.domain.prize_pool import (
        day_prize_pot_coins,
        entry_gets_day_prize,
        is_track_first_day,
        load_pap_prizes,
    )

    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    pap_prizes = load_pap_prizes(db, tournament_id, discipline="singles")

    paid: List[dict] = []
    for day_i in sorted(by_day):
        new_pot = (
            day_prize_pot_coins(
                db,
                tournament_id,
                day_i,
                days=days,
                prizes=pap_prizes,
                discipline="singles",
            )
            if pap_prizes
            else None
        )
        pot = float(new_pot) if new_pot is not None else _day_prize(db, tournament_id, day_i)
        if pot <= 0:
            continue
        first_day = bool(new_pot is not None and is_track_first_day(days, day_i))
        eligible: List[Entry] = []
        seen: set[str] = set()
        for r in by_day[day_i]:
            e = by_id.get(r.entry_id)
            if not e or e.id in seen:
                continue
            if new_pot is not None:
                ok = entry_gets_day_prize(
                    outcome=r.outcome,
                    first_day=first_day,
                    revive_used=bool(e.revive_used),
                    revive_out_day=e.revive_out_day,
                    day_index=day_i,
                )
            else:
                ok = day_survived_gets_prize(
                    outcome=r.outcome,
                    revive_used=bool(e.revive_used),
                    revive_out_day=e.revive_out_day,
                    day_index=day_i,
                )
            if not ok:
                continue
            seen.add(e.id)
            eligible.append(e)
        share = prize_share_floor(pot, len(eligible))
        if share <= 0:
            continue
        for e in eligible:
            e.tournament_prize = float(e.tournament_prize or 0) + share
            user = db.get(User, e.user_id)
            if user:
                user.wallet = float(user.wallet or 0) + share
            paid.append({"entryId": e.id, "dayIndex": day_i, "amount": share})
    db.flush()
    return paid


def _day_is_qual(db: Session, tournament_id: str, day_index: int) -> bool:
    from app.domain.official_ladder import is_qual_round_label

    row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == tournament_id,
            TournamentDay.t == day_index,
        )
    )
    return bool(row and is_qual_round_label(row.round_label or ""))


def _track_points_from_results(
    db: Session, entry: Entry
) -> tuple[float, float]:
    """从已幸存 DayResult 还原资格赛分 / 正赛分（DayResult.points 存当日签表 S）。"""
    rows = list(
        db.scalars(
            select(DayResult)
            .where(
                DayResult.entry_id == entry.id,
                DayResult.outcome.in_(("survived", "revived")),
            )
            .order_by(DayResult.day_index.asc())
        )
    )
    qual_pts = 0.0
    main_pts = 0.0
    for r in rows:
        if _day_is_qual(db, entry.tournament_id, int(r.day_index)):
            qual_pts = float(r.points or 0)
        else:
            main_pts = float(r.points or 0)
    return qual_pts, main_pts


def _clear_consumed_for_entry(db: Session, entry_id: str) -> None:
    db.execute(delete(ConsumedPlayer).where(ConsumedPlayer.entry_id == entry_id))
    db.flush()


def _elim_points(db: Session, entry: Entry, elim_day: int) -> float:
    qual_pts, main_pts = _track_points_from_results(db, entry)
    is_q = _day_is_qual(db, entry.tournament_id, elim_day)
    if entry.revive_used and entry.revive_out_day:
        from app.domain.card_display import REVIVE_ETA

        revive_eta = REVIVE_ETA
        # 复活折扣仍按「本签表」进度近似：用合并前逻辑在同轨上折扣
        t = int(entry.revive_out_day)
        if is_q:
            s_before = _prev_day_points(db, entry.tournament_id, t)
            s_later = _prev_day_points(db, entry.tournament_id, elim_day)
            return float(math.floor(s_before + revive_eta * (s_later - s_before)))
        s_before = _prev_day_points(db, entry.tournament_id, t)
        s_later = _prev_day_points(db, entry.tournament_id, elim_day)
        main_disc = float(math.floor(s_before + revive_eta * (s_later - s_before)))
        # 若复活发生在正赛，保留资格赛分
        if not _day_is_qual(db, entry.tournament_id, t):
            return qual_pts + main_disc
        return main_disc
    if is_q:
        return _prev_day_points(db, entry.tournament_id, elim_day)
    # 正赛出局：资格赛分 + 正赛上一存活日分
    return qual_pts + _prev_same_track_points(db, entry.tournament_id, elim_day, want_qual=False)


def _track_s0(db: Session, days: List[TournamentDay], track_first: Optional[TournamentDay]) -> float:
    """该签表（资格赛或正赛）首日出局分 S0。"""
    if track_first is None:
        return 0.0
    import re

    m = re.search(r"S0=(\d+(?:\.\d+)?)", track_first.note or "")
    if m:
        return float(m.group(1))
    if days and int(track_first.t) == int(days[0].t):
        tour = db.get(Tournament, track_first.tournament_id)
        if tour:
            try:
                ladder = json.loads(tour.score_ladder_json or "[]")
            except json.JSONDecodeError:
                ladder = []
            if ladder:
                return float(ladder[0] or 0)
    return 0.0


def _same_track_two_prev(
    db: Session, tournament_id: str, day_index: int, *, want_qual: bool
) -> tuple[float, float]:
    """同签表 S_{n-2}, S_{n-1}；缺档时落到该签表 S0。"""
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    from app.domain.official_ladder import is_qual_round_label

    track = [
        d for d in days if is_qual_round_label(d.round_label or "") == want_qual
    ]
    track_first = track[0] if track else None
    s0 = _track_s0(db, days, track_first)
    prev = [d for d in track if int(d.t) < int(day_index)]
    if len(prev) >= 2:
        return float(prev[-2].s_points or 0), float(prev[-1].s_points or 0)
    if len(prev) == 1:
        return s0, float(prev[-1].s_points or 0)
    return s0, s0


def _prev_same_track_points(
    db: Session, tournament_id: str, day_index: int, *, want_qual: bool
) -> float:
    _s_n2, s_n1 = _same_track_two_prev(db, tournament_id, day_index, want_qual=want_qual)
    return s_n1


def forced_suicide_station_points(db: Session, entry: Entry, elim_day: int) -> dict:
    """本站总分：另一签表已得 + 本签表折算分（S_{n-2} 与 S_{n-1} 加权）。"""
    is_q = _day_is_qual(db, entry.tournament_id, elim_day)
    s_n2, s_n1 = _same_track_two_prev(
        db, entry.tournament_id, elim_day, want_qual=is_q
    )
    track = forced_suicide_track_score(s_n2, s_n1)
    qual_pts, main_pts = _track_points_from_results(db, entry)
    if is_q:
        qual_pts = track
    else:
        main_pts = track
    total = qual_pts + main_pts
    return {
        "total": total,
        "qual": qual_pts,
        "main": main_pts,
        "sN2": s_n2,
        "sN1": s_n1,
        "track": track,
        "isQual": is_q,
    }


def _is_bye_pid(pid: str) -> bool:
    p = (pid or "").lower()
    return (not p) or ("bye" in p)


def _entry_day_pick_matches(db: Session, entry: Entry, day_index: int) -> List[Match]:
    """该玩家当日可选用的单打场次（资格赛/正赛分轨）。"""
    matches = [
        m
        for m in db.scalars(
            select(Match).where(Match.tournament_id == entry.tournament_id)
        )
        if (m.discipline or "singles").lower() != "doubles"
    ]
    from app.domain.match_schedule import matches_for_entry_on_day

    return matches_for_entry_on_day(
        matches,
        entry_draw=entry.draw or "main",
        day_index=day_index,
        day_is_qual=_day_is_qual(db, entry.tournament_id, day_index),
    )


def _day_pick_matches_all_finished(db: Session, entry: Entry, day_index: int) -> bool:
    """当日该签表场次均已完赛，错过选人窗口。"""
    matches = _entry_day_pick_matches(db, entry, day_index)
    if not matches:
        return False
    return all((m.status or "") == "finished" for m in matches)


def _day_players_all_consumed(db: Session, entry: Entry, day_index: int) -> bool:
    """当日出战球员是否全部在消耗池（规则 §3.4 无人可选）。"""
    filtered = _entry_day_pick_matches(db, entry, day_index)
    pids = []
    for m in filtered:
        for pid in (m.player_a_id, m.player_b_id):
            if not _is_bye_pid(pid):
                pids.append(pid)
    if not pids:
        return False
    consumed = {
        c.player_id
        for c in db.scalars(select(ConsumedPlayer).where(ConsumedPlayer.entry_id == entry.id))
    }
    return all(pid in consumed for pid in pids)


def _advance_survived_entry(db: Session, entry: Entry, settle_day: int) -> Optional[int]:
    """已幸存当日但仍停在该日时，推进到下一比赛日。"""
    from app.domain.match_schedule import next_day_index_for_draw
    from app.domain.revive import grant_champion_revive_card

    next_day = next_day_index_for_draw(
        db,
        entry.tournament_id,
        int(settle_day),
        draw=entry.draw or "main",
    )
    if next_day is None:
        # 无后续比赛日：视为本站夺冠，发放同级别复活卡（不计购买限额）
        if int(entry.day_index or 0) == int(settle_day):
            grant_champion_revive_card(db, entry)
        return None
    if int(entry.day_index or 0) != int(settle_day):
        return None
    is_q = _day_is_qual(db, entry.tournament_id, settle_day)
    if is_q and not _day_is_qual(db, entry.tournament_id, int(next_day)):
        _clear_consumed_for_entry(db, entry.id)
    entry.day_index = int(next_day)
    db.flush()
    return int(next_day)


def settle_entry_day(db: Session, entry: Entry, *, source: str = "settle") -> Optional[dict]:
    """对单个对局的当前比赛日结算。已结算则跳过。"""
    if entry.status != "alive":
        return None

    settle_day = entry.day_index
    existing = db.scalar(
        select(DayResult).where(DayResult.entry_id == entry.id, DayResult.day_index == settle_day)
    )
    if existing and existing.outcome in ("survived", "eliminated", "revived", "withdrawn"):
        advanced = None
        if existing.outcome == "survived" and entry.status == "alive":
            advanced = _advance_survived_entry(db, entry, settle_day)
        return {
            "entryId": entry.id,
            "dayIndex": settle_day,
            "outcome": existing.outcome,
            "skipped": True,
            "message": existing.message,
            "advancedTo": advanced,
        }

    pick = db.scalar(
        select(DailyPick).where(DailyPick.entry_id == entry.id, DailyPick.day_index == settle_day)
    )

    # 首日轮空：无需选人，自动幸存（若已提交选人则按选人结算）
    if not pick and bool(getattr(entry, "has_day1_bye", False)):
        from app.domain.match_schedule import first_day_index_for_draw

        first_day = first_day_index_for_draw(
            db, entry.tournament_id, draw=entry.draw or "main"
        )
        if int(settle_day) == int(first_day):
            now = int(time.time() * 1000)
            day_s = _day_points(db, entry.tournament_id, settle_day)
            outcome = "survived"
            is_q = _day_is_qual(db, entry.tournament_id, settle_day)
            if existing:
                result = existing
            else:
                result = DayResult(entry_id=entry.id, day_index=settle_day)
                db.add(result)
            result.outcome = outcome
            result.effective_match_id = ""
            result.effective_player_id = ""
            result.effective_player_name = "轮空"
            result.points = day_s
            result.settled_at_ms = now
            result.source = source
            db.flush()
            qual_pts, main_pts = _track_points_from_results(db, entry)
            if is_q:
                qual_pts = day_s
            else:
                main_pts = day_s
            points = qual_pts + main_pts
            message = (
                f"首日轮空，幸存第 {settle_day} 日"
                f"（{'资格赛' if is_q else '正赛'} {day_s:g}，本站合计 {points:g}）"
            )
            result.message = message
            entry.tournament_points = points
            _advance_survived_entry(db, entry, settle_day)
            return {
                "entryId": entry.id,
                "dayIndex": settle_day,
                "outcome": outcome,
                "points": points,
                "message": message,
                "effectivePlayer": "轮空",
                "bye": True,
            }
    if not pick:
        if _day_players_all_consumed(db, entry, settle_day):
            scored = forced_suicide_station_points(db, entry, settle_day)
            points = scored["total"]
            outcome = "eliminated"
            message = (
                f"第 {settle_day} 日无人可选，被迫出局"
                f"（折算 0.2×{scored['sN2']:g}+0.8×{scored['sN1']:g}"
                f"={'资格赛' if scored['isQual'] else '正赛'} {scored['track']:g}，本站 {points:g}）"
            )
            now = int(time.time() * 1000)
            if existing:
                result = existing
            else:
                result = DayResult(entry_id=entry.id, day_index=settle_day)
                db.add(result)
            result.outcome = outcome
            result.effective_match_id = ""
            result.effective_player_id = ""
            result.effective_player_name = ""
            result.points = points
            result.message = message
            result.settled_at_ms = now
            result.source = source
            entry.status = "eliminated"
            entry.tournament_points = points
            return {
                "entryId": entry.id,
                "dayIndex": settle_day,
                "outcome": outcome,
                "points": points,
                "message": message,
            }
        if _day_pick_matches_all_finished(db, entry, settle_day):
            now = int(time.time() * 1000)
            outcome = "withdrawn"
            points = float(entry.tournament_points or 0)
            message = f"第 {settle_day} 日未提交选人，已退赛"
            if existing:
                result = existing
            else:
                result = DayResult(entry_id=entry.id, day_index=settle_day)
                db.add(result)
            result.outcome = outcome
            result.effective_match_id = ""
            result.effective_player_id = ""
            result.effective_player_name = ""
            result.points = points
            result.message = message
            result.settled_at_ms = now
            result.source = source
            entry.status = "withdrawn"
            db.flush()
            return {
                "entryId": entry.id,
                "dayIndex": settle_day,
                "outcome": outcome,
                "points": points,
                "message": message,
            }
        return {
            "entryId": entry.id,
            "dayIndex": settle_day,
            "outcome": "pending",
            "message": "未提交选人，暂不结算",
        }

    from app.domain.pick_resolution import resolve_singles_effective

    main_match = db.get(Match, pick.main_match_id)
    alt_match = db.get(Match, pick.alt_match_id) if pick.alt_match_id else None
    effective, pending = resolve_singles_effective(pick, main_match, alt_match)
    if pending:
        return {
            "entryId": entry.id,
            "dayIndex": settle_day,
            "outcome": "pending",
            "message": pending,
        }
    if not effective:
        return None

    effective_player = effective.player_id
    effective_match = effective.match
    won = effective_match.winner_player_id == effective_player
    now = int(time.time() * 1000)
    name = _player_name(effective_match, effective_player)
    label = "备选" if effective.used_alt else "主选"

    if won:
        day_s = _day_points(db, entry.tournament_id, settle_day)
        outcome = "survived"
        is_q = _day_is_qual(db, entry.tournament_id, settle_day)
        already = db.scalar(
            select(ConsumedPlayer).where(
                ConsumedPlayer.entry_id == entry.id,
                ConsumedPlayer.player_id == effective_player,
            )
        )
        if not already:
            db.add(
                ConsumedPlayer(
                    entry_id=entry.id,
                    player_id=effective_player,
                    player_name=name,
                    note=f"第 {settle_day} 日幸存消耗",
                )
            )
        if existing:
            result = existing
        else:
            result = DayResult(entry_id=entry.id, day_index=settle_day)
            db.add(result)
        result.outcome = outcome
        result.effective_match_id = effective_match.id
        result.effective_player_id = effective_player
        result.effective_player_name = name
        result.points = day_s
        result.settled_at_ms = now
        result.source = source
        db.flush()

        qual_pts, main_pts = _track_points_from_results(db, entry)
        if is_q:
            qual_pts = day_s
        else:
            main_pts = day_s
        points = qual_pts + main_pts
        message = (
            f"{label} {name} 获胜，幸存第 {settle_day} 日"
            f"（{'资格赛' if is_q else '正赛'} {day_s:g}，本站合计 {points:g}）"
        )
        if effective.used_alt:
            message = f"{effective.reason} · " + message
        result.message = message
        entry.tournament_points = points
        _advance_survived_entry(db, entry, settle_day)
        pick.locked = True
        return {
            "entryId": entry.id,
            "dayIndex": settle_day,
            "outcome": outcome,
            "points": points,
            "message": message,
            "effectivePlayer": name,
            "usedAlt": effective.used_alt,
        }
    else:
        points = _elim_points(db, entry, settle_day)
        outcome = "eliminated"
        message = f"{label} {name} 落败，出局（本站分 {points}）"
        if effective.used_alt:
            message = f"{effective.reason} · " + message
        entry.status = "eliminated"
        entry.tournament_points = points

    if existing:
        result = existing
    else:
        result = DayResult(entry_id=entry.id, day_index=settle_day)
        db.add(result)

    result.outcome = outcome
    result.effective_match_id = effective_match.id
    result.effective_player_id = effective_player
    result.effective_player_name = name
    result.points = points
    result.message = message
    result.settled_at_ms = now
    result.source = source

    pick.locked = True
    return {
        "entryId": entry.id,
        "dayIndex": settle_day,
        "outcome": outcome,
        "points": points,
        "message": message,
        "effectivePlayer": name,
        "usedAlt": effective.used_alt,
    }


def settle_finished_matches(db: Session, tournament_id: Optional[str] = None) -> List[dict]:
    # 开放选人站等：结算前按排名补发尚未发放的首日轮空
    try:
        from app.domain.bye_ops import grant_doubles_day1_byes, grant_singles_day1_byes

        if tournament_id:
            grant_singles_day1_byes(db, tournament_id)
            grant_doubles_day1_byes(db, tournament_id)
        else:
            tids = {
                tid
                for tid in db.scalars(select(Entry.tournament_id).where(Entry.status == "alive"))
            }
            for tid in tids:
                grant_singles_day1_byes(db, tid)
                grant_doubles_day1_byes(db, tid)
    except Exception:
        pass

    q = select(Entry).where(Entry.status == "alive")
    if tournament_id:
        q = q.where(Entry.tournament_id == tournament_id)
    entries = list(db.scalars(q))
    rows = []
    touched_tours: set[str] = set()
    for entry in entries:
        row = settle_entry_day(db, entry, source="auto")
        if row and not row.get("skipped") and row.get("outcome") in (
            "survived",
            "eliminated",
            "withdrawn",
        ):
            rows.append(row)
            touched_tours.add(entry.tournament_id)
    for tid in touched_tours:
        prize_rows = recompute_tournament_prizes(db, tid)
        if prize_rows:
            rows.append({"prizeShare": prize_rows, "tournamentId": tid})
    try:
        from app.domain.doubles_settlement import settle_finished_doubles

        rows.extend(settle_finished_doubles(db, tournament_id))
    except Exception:
        pass
    db.commit()
    return rows
