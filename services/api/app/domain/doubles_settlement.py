"""双打日结算：个人分（×1）与带系数线；组合均分；奖池入同一钱包。"""

from __future__ import annotations

import json
import math
import time
from typing import Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.doubles_entry_ops import sync_team_points_for_pair
from app.domain.doubles_rules import (
    DoublesMainPick,
    apply_day_points,
    daily_pair_coeff,
)
from app.domain.settlement import day_survived_gets_prize, prize_share_floor
from app.models import (
    DoublesConsumedTeam,
    DoublesDailyPick,
    DoublesDayResult,
    DoublesEntry,
    DoublesPair,
    Match,
    Tournament,
    User,
)


def _ladder(tour: Tournament, *, prize: bool = False) -> List[float]:
    raw = tour.doubles_prize_ladder_json if prize else tour.doubles_score_ladder_json
    try:
        arr = json.loads(raw or "[]")
    except json.JSONDecodeError:
        arr = []
    return [float(x or 0) for x in arr]


def doubles_day_points(db: Session, tournament_id: str, day_index: int) -> float:
    tour = db.get(Tournament, tournament_id)
    if not tour:
        return 0.0
    ladder = _ladder(tour, prize=False)
    # ladder[0]=S0，ladder[t]=S_t
    if 0 <= int(day_index) < len(ladder):
        return float(ladder[int(day_index)])
    return 0.0


def doubles_prev_points(db: Session, tournament_id: str, day_index: int) -> float:
    if int(day_index) <= 1:
        return doubles_day_points(db, tournament_id, 0)
    return doubles_day_points(db, tournament_id, int(day_index) - 1)


def doubles_day_prize(db: Session, tournament_id: str, day_index: int) -> float:
    tour = db.get(Tournament, tournament_id)
    if not tour:
        return 0.0
    ladder = _ladder(tour, prize=True)
    if 0 <= int(day_index) < len(ladder):
        return float(ladder[int(day_index)])
    return 0.0


def doubles_match_days(db: Session, tournament_id: str) -> List[int]:
    rows = db.scalars(
        select(Match.day_index).where(
            Match.tournament_id == tournament_id,
            Match.discipline == "doubles",
        )
    )
    return sorted({int(d) for d in rows if d is not None})


def doubles_segment_finished(db: Session, tournament_id: str, day_index: int) -> bool:
    rows = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == tournament_id,
                Match.discipline == "doubles",
                Match.day_index == int(day_index),
            )
        )
    )
    if not rows:
        return False
    return all((m.status or "") == "finished" for m in rows)


def next_doubles_day(db: Session, tournament_id: str, day_index: int) -> Optional[int]:
    days = doubles_match_days(db, tournament_id)
    if not days:
        tour = db.get(Tournament, tournament_id)
        ladder = _ladder(tour, prize=False) if tour else []
        # 无赛程时按梯长度：1..len-1
        cand = [i for i in range(1, len(ladder)) if i > int(day_index)]
        return cand[0] if cand else None
    later = [d for d in days if d > int(day_index)]
    return later[0] if later else None


def _team_label(match: Match, team_id: str) -> str:
    if team_id and team_id == (match.team_a_id or ""):
        a2 = f" / {match.player_a2_name}" if match.player_a2_name else ""
        return f"{match.player_a_name}{a2}"
    if team_id and team_id == (match.team_b_id or ""):
        b2 = f" / {match.player_b2_name}" if match.player_b2_name else ""
        return f"{match.player_b_name}{b2}"
    return team_id or ""


def _partner_entry(db: Session, de: DoublesEntry) -> Optional[DoublesEntry]:
    if not de.partner_user_id:
        return None
    return db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == de.tournament_id,
            DoublesEntry.user_id == int(de.partner_user_id),
        )
    )


def _coeff_for_day(db: Session, de: DoublesEntry, day_index: int, my_pick: DoublesDailyPick) -> float:
    partner = _partner_entry(db, de)
    their_pick = None
    if partner:
        their_pick = db.scalar(
            select(DoublesDailyPick).where(
                DoublesDailyPick.doubles_entry_id == partner.id,
                DoublesDailyPick.day_index == day_index,
            )
        )
    a = DoublesMainPick(
        user_id=de.user_id,
        match_id=my_pick.main_match_id,
        team_id=my_pick.main_team_id,
        alive=de.play_status == "alive",
    )
    b = None
    if partner and their_pick:
        b = DoublesMainPick(
            user_id=partner.user_id,
            match_id=their_pick.main_match_id,
            team_id=their_pick.main_team_id,
            alive=partner.play_status == "alive",
        )
    return daily_pair_coeff(a, b)


def forced_suicide_doubles_points(db: Session, de: DoublesEntry, elim_day: int) -> dict:
    """与单打相同折算，作用在个人线（×1）。"""
    s_n1 = doubles_prev_points(db, de.tournament_id, elim_day)
    s_n2 = doubles_prev_points(db, de.tournament_id, max(1, int(elim_day) - 1))
    if int(elim_day) <= 1:
        total = float(math.floor(s_n1 + 1e-9))
        return {"total": total, "sN1": s_n1, "sN2": 0.0}
    # 再前一日：若 elim_day-1==1 则 S0
    if int(elim_day) == 2:
        s_n2 = doubles_day_points(db, de.tournament_id, 0)
    delta = max(0.0, float(s_n1) - float(s_n2))
    total = float(math.floor(float(s_n2) + 0.8 * delta + 1e-9))
    total = min(total, float(s_n1))
    return {"total": total, "sN1": s_n1, "sN2": s_n2}


def _day_teams_all_consumed(db: Session, de: DoublesEntry, day_index: int) -> bool:
    matches = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == de.tournament_id,
                Match.discipline == "doubles",
                Match.day_index == day_index,
            )
        )
    )
    team_ids = []
    for m in matches:
        for tid in (m.team_a_id, m.team_b_id):
            if tid:
                team_ids.append(tid)
    if not team_ids:
        return False
    consumed = {
        c.team_id
        for c in db.scalars(
            select(DoublesConsumedTeam).where(DoublesConsumedTeam.doubles_entry_id == de.id)
        )
    }
    return all(tid in consumed for tid in team_ids)


def _grant_doubles_champion_cards(db: Session, de: DoublesEntry) -> None:
    from app.domain.revive import grant_revive_card, tour_level_to_card_level

    tour = db.get(Tournament, de.tournament_id)
    level = tour_level_to_card_level(tour.level if tour else "")
    from app.models import ReviveCard

    refs = [(de.user_id, de.id)]
    if de.partner_user_id:
        refs.append((int(de.partner_user_id), f"{de.id}-partner"))
    for uid, ref in refs:
        exists = db.scalar(
            select(ReviveCard.id).where(
                ReviveCard.user_id == int(uid),
                ReviveCard.origin == "champion",
                ReviveCard.origin_ref == f"doubles:{ref}",
            )
        )
        if exists:
            continue
        grant_revive_card(
            db,
            int(uid),
            level=level,
            max_round="QF",
            origin="champion",
            origin_ref=f"doubles:{ref}",
            discipline="doubles",
            commit=False,
        )


def _advance_doubles(db: Session, de: DoublesEntry, settle_day: int) -> Optional[int]:
    if not doubles_segment_finished(db, de.tournament_id, settle_day):
        return None
    nxt = next_doubles_day(db, de.tournament_id, settle_day)
    if nxt is None:
        if int(de.day_index or 0) == int(settle_day) and de.status == "paired":
            _grant_doubles_champion_cards(db, de)
        return None
    if int(de.day_index or 0) != int(settle_day):
        return None
    de.day_index = int(nxt)
    return int(nxt)


def settle_doubles_entry_day(
    db: Session, de: DoublesEntry, *, source: str = "settle"
) -> Optional[dict]:
    if de.status != "paired" or de.play_status != "alive":
        return None
    settle_day = int(de.day_index or 1)
    existing = db.scalar(
        select(DoublesDayResult).where(
            DoublesDayResult.doubles_entry_id == de.id,
            DoublesDayResult.day_index == settle_day,
        )
    )
    if existing and existing.outcome in ("survived", "eliminated", "revived"):
        advanced = None
        if existing.outcome == "survived" and de.play_status == "alive":
            advanced = _advance_doubles(db, de, settle_day)
        return {
            "doublesEntryId": de.id,
            "dayIndex": settle_day,
            "outcome": existing.outcome,
            "skipped": True,
            "advancedTo": advanced,
        }

    pick = db.scalar(
        select(DoublesDailyPick).where(
            DoublesDailyPick.doubles_entry_id == de.id,
            DoublesDailyPick.day_index == settle_day,
        )
    )
    now = int(time.time() * 1000)

    # 首日轮空
    if not pick and bool(getattr(de, "has_day1_bye", False)):
        days = doubles_match_days(db, de.tournament_id)
        first = days[0] if days else 1
        if int(settle_day) == int(first):
            base_s = doubles_day_points(db, de.tournament_id, settle_day)
            personal = float(base_s)
            coeff_pts = apply_day_points(base_s, 1.0)
            result = existing or DoublesDayResult(
                doubles_entry_id=de.id, day_index=settle_day
            )
            if not existing:
                db.add(result)
            result.outcome = "survived"
            result.effective_match_id = ""
            result.effective_team_id = ""
            result.effective_team_name = "轮空"
            result.coeff = 1.0
            result.personal_points = personal
            result.coeff_points = coeff_pts
            result.message = (
                f"双打首日轮空，幸存第 {settle_day} 日"
                f"（个人 {personal:g}，系数 1→{coeff_pts:g}）"
            )
            result.settled_at_ms = now
            de.personal_points = personal
            de.coeff_points = coeff_pts
            _advance_doubles(db, de, settle_day)
            if de.pair_id:
                sync_team_points_for_pair(db, de.pair_id)
            return {
                "doublesEntryId": de.id,
                "dayIndex": settle_day,
                "outcome": "survived",
                "personalPoints": personal,
                "coeffPoints": coeff_pts,
                "coeff": 1.0,
                "message": result.message,
                "bye": True,
            }

    if not pick:
        if not doubles_segment_finished(db, de.tournament_id, settle_day):
            return {
                "doublesEntryId": de.id,
                "dayIndex": settle_day,
                "outcome": "pending",
                "message": "未提交双打选人",
            }
        if _day_teams_all_consumed(db, de, settle_day):
            scored = forced_suicide_doubles_points(db, de, settle_day)
            points = scored["total"]
            result = existing or DoublesDayResult(
                doubles_entry_id=de.id, day_index=settle_day
            )
            if not existing:
                db.add(result)
            result.outcome = "eliminated"
            result.coeff = 1.0
            result.personal_points = points
            result.coeff_points = points
            result.message = (
                f"双打第 {settle_day} 日无人可选，被迫出局（本站个人 {points:g}）"
            )
            result.settled_at_ms = now
            de.play_status = "eliminated"
            de.personal_points = points
            de.coeff_points = points
            if de.pair_id:
                sync_team_points_for_pair(db, de.pair_id)
            return {
                "doublesEntryId": de.id,
                "dayIndex": settle_day,
                "outcome": "eliminated",
                "personalPoints": points,
                "message": result.message,
            }
        return {
            "doublesEntryId": de.id,
            "dayIndex": settle_day,
            "outcome": "pending",
            "message": "未提交双打选人",
        }

    from app.domain.pick_resolution import resolve_doubles_effective

    main_match = db.get(Match, pick.main_match_id)
    if not main_match or (main_match.discipline or "singles") != "doubles":
        return None
    alt_match = db.get(Match, pick.alt_match_id) if pick.alt_match_id else None
    effective, pending = resolve_doubles_effective(pick, main_match, alt_match)
    if pending:
        return {
            "doublesEntryId": de.id,
            "dayIndex": settle_day,
            "outcome": "pending",
            "message": pending,
        }
    if not effective:
        return None

    match = effective.match
    eff_team = effective.team_id
    winner = match.winner_team_id or ""
    if not winner and match.winner_player_id:
        wid = match.winner_player_id
        if wid in (match.player_a_id, match.player_a2_id):
            winner = match.team_a_id or ""
        elif wid in (match.player_b_id, match.player_b2_id):
            winner = match.team_b_id or ""

    won = winner == eff_team
    base_s = doubles_day_points(db, de.tournament_id, settle_day)
    # 系数仍按双方主选判定（规则：只看主选）
    coeff = _coeff_for_day(db, de, settle_day, pick)
    name = _team_label(match, eff_team)
    label = "备选" if effective.used_alt else "主选"
    result = existing or DoublesDayResult(doubles_entry_id=de.id, day_index=settle_day)
    if not existing:
        db.add(result)

    if won:
        personal = float(base_s)
        coeff_pts = apply_day_points(base_s, coeff)
        result.outcome = "survived"
        result.effective_match_id = match.id
        result.effective_team_id = eff_team
        result.effective_team_name = name
        result.coeff = coeff
        result.personal_points = personal
        result.coeff_points = coeff_pts
        msg = (
            f"{label} {name} 获胜，幸存第 {settle_day} 日"
            f"（个人 {personal:g}，系数 {coeff:g}→{coeff_pts:g}）"
        )
        if effective.used_alt:
            msg = f"{effective.reason} · " + msg
        result.message = msg
        result.settled_at_ms = now
        already = db.scalar(
            select(DoublesConsumedTeam).where(
                DoublesConsumedTeam.doubles_entry_id == de.id,
                DoublesConsumedTeam.team_id == eff_team,
            )
        )
        if not already:
            db.add(
                DoublesConsumedTeam(
                    doubles_entry_id=de.id,
                    team_id=eff_team,
                    team_name=name,
                    note=f"第 {settle_day} 日幸存消耗",
                )
            )
        de.personal_points = personal
        de.coeff_points = coeff_pts
        pick.locked = True
        _advance_doubles(db, de, settle_day)
        if de.pair_id:
            sync_team_points_for_pair(db, de.pair_id)
        return {
            "doublesEntryId": de.id,
            "dayIndex": settle_day,
            "outcome": "survived",
            "personalPoints": personal,
            "coeffPoints": coeff_pts,
            "coeff": coeff,
            "message": result.message,
            "usedAlt": effective.used_alt,
        }

    # 出局：个人/系数线均落到上一存活日对应分（系数线用上一日本人已记账的 coeff 累计逻辑：
    # 简化为上一档 S ×1，因出局当日无幸存分）
    prev = doubles_prev_points(db, de.tournament_id, settle_day)
    # 若此前有带系数累计，出局时组合线取「已确定的上一存活日系数分」：
    # 用上一场 DoublesDayResult.coeff_points，否则 prev
    prev_row = db.scalar(
        select(DoublesDayResult)
        .where(
            DoublesDayResult.doubles_entry_id == de.id,
            DoublesDayResult.outcome.in_(("survived", "revived")),
            DoublesDayResult.day_index < settle_day,
        )
        .order_by(DoublesDayResult.day_index.desc())
    )
    personal = float(prev)
    coeff_pts = float(prev_row.coeff_points) if prev_row else float(prev)
    result.outcome = "eliminated"
    result.effective_match_id = match.id
    result.effective_team_id = eff_team
    result.effective_team_name = name
    result.coeff = coeff
    result.personal_points = personal
    result.coeff_points = coeff_pts
    elim_msg = f"{label} {name} 落败，出局（个人 {personal:g}，组合线 {coeff_pts:g}）"
    if effective.used_alt:
        elim_msg = f"{effective.reason} · " + elim_msg
    result.message = elim_msg
    result.settled_at_ms = now
    de.play_status = "eliminated"
    de.personal_points = personal
    de.coeff_points = coeff_pts
    pick.locked = True
    if de.pair_id:
        sync_team_points_for_pair(db, de.pair_id)
    return {
        "doublesEntryId": de.id,
        "dayIndex": settle_day,
        "outcome": "eliminated",
        "personalPoints": personal,
        "coeffPoints": coeff_pts,
        "message": result.message,
        "usedAlt": effective.used_alt,
    }


def recompute_doubles_prizes(db: Session, tournament_id: str) -> List[dict]:
    """双打奖池：幸存日均分，并入同一钱包；与单打 prize 字段分开记在 doubles_entry.tournament_prize。"""
    entries = list(
        db.scalars(
            select(DoublesEntry).where(
                DoublesEntry.tournament_id == tournament_id,
                DoublesEntry.status == "paired",
            )
        )
    )
    if not entries:
        return []
    by_id = {e.id: e for e in entries}
    for e in entries:
        old = float(e.tournament_prize or 0)
        if old:
            user = db.get(User, e.user_id)
            if user:
                user.wallet = float(user.wallet or 0) - old
        e.tournament_prize = 0.0

    results = list(
        db.scalars(
            select(DoublesDayResult).where(
                DoublesDayResult.doubles_entry_id.in_(list(by_id.keys()))
            )
        )
    )
    by_day: Dict[int, List[DoublesDayResult]] = {}
    for r in results:
        by_day.setdefault(int(r.day_index), []).append(r)

    from app.domain.doubles_segments import match_round_of
    from app.domain.official_ladder import to_game_prize
    from app.domain.prize_pool import entry_gets_day_prize, load_pap_prizes, unit_prize_usd
    from app.models import TournamentDay

    pap_prizes = load_pap_prizes(db, tournament_id, discipline="doubles")
    tour = db.get(Tournament, tournament_id)
    local = tour.start_date if tour and tour.start_date else None
    dbl_matches = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == tournament_id,
                Match.discipline == "doubles",
            )
        )
    )
    all_dbl_entries = list(
        db.scalars(
            select(DoublesEntry).where(DoublesEntry.tournament_id == tournament_id)
        )
    )
    fake_days: List[TournamentDay] = []
    for day_i in doubles_match_days(db, tournament_id):
        group = [m for m in dbl_matches if int(m.day_index or 0) == int(day_i)]
        rnd = match_round_of(group[0]) if group else ""
        fake_days.append(
            TournamentDay(
                tournament_id=tournament_id,
                t=int(day_i),
                local_date=local,
                round_label=(rnd or "R32")[:16],
                s_points=0,
                p_prize=0,
                note="",
            )
        )

    paid: List[dict] = []
    for day_i in sorted(by_day):
        new_pot = None
        if pap_prizes and fake_days:
            day_row = next((d for d in fake_days if int(d.t) == int(day_i)), None)
            if day_row is not None:
                unit = unit_prize_usd(day_row, days=fake_days, prizes=pap_prizes)
                first_seg = int(day_i) == int(fake_days[0].t)
                if first_seg:
                    n = len(all_dbl_entries)
                else:
                    prev = max((int(d.t) for d in fake_days if int(d.t) < int(day_i)), default=0)
                    n = 0
                    if prev:
                        prev_ids = {
                            r.doubles_entry_id
                            for r in results
                            if int(r.day_index) == prev
                            and (r.outcome or "") in ("survived", "revived")
                        }
                        n = sum(1 for did in prev_ids if did in by_id)
                new_pot = float(to_game_prize(unit * n)) if unit > 0 and n > 0 else 0.0
        pot = float(new_pot) if new_pot is not None else doubles_day_prize(db, tournament_id, day_i)
        if pot <= 0:
            continue
        first_day = bool(fake_days) and int(day_i) == int(fake_days[0].t)
        eligible: List[DoublesEntry] = []
        seen: set[str] = set()
        for r in by_day[day_i]:
            e = by_id.get(r.doubles_entry_id)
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
            paid.append({"doublesEntryId": e.id, "dayIndex": day_i, "amount": share})
    db.flush()
    return paid


def settle_finished_doubles(db: Session, tournament_id: Optional[str] = None) -> List[dict]:
    q = select(DoublesEntry).where(
        DoublesEntry.status == "paired",
        DoublesEntry.play_status == "alive",
    )
    if tournament_id:
        q = q.where(DoublesEntry.tournament_id == tournament_id)
    entries = list(db.scalars(q))
    rows = []
    touched: set[str] = set()
    for de in entries:
        row = settle_doubles_entry_day(db, de, source="auto")
        if row and not row.get("skipped") and row.get("outcome") in ("survived", "eliminated"):
            rows.append(row)
            touched.add(de.tournament_id)
    for tid in touched:
        prize_rows = recompute_doubles_prizes(db, tid)
        if prize_rows:
            rows.append({"doublesPrizeShare": prize_rows, "tournamentId": tid})
    return rows
