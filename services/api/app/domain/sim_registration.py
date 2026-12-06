"""报名 / 调剂 / 资格赛压力模拟。

在「同周多站」上堆大量模拟玩家（多数报名同一热门站），再跑 allocate，
确保触发：
- 调剂到其他站正赛（accept_reassign=True 且他站有空位）
- 本站资格赛（不服从调剂，或调剂失败无空位）

全季模拟复用 `pick_primary_tournament` / `allocate_and_apply_slot`。
"""

from __future__ import annotations

import random
import time
import uuid
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entry_ops import _day_index_for, _result_payload, _specs
from app.domain.registration import (
    Applicant,
    SlotAllocationResult,
    allocate_slot_entries,
    level_sort_key,
    normalize_level,
)
from app.domain.sim_season import ensure_sim_users
from app.models import Entry, Tournament, User

USERS_MAX = 500


def _is_solo_auto_main_levels(tours: List[Tournament]) -> bool:
    if len(tours) != 1:
        return False
    lv = normalize_level(tours[0].level or "")
    return lv in ("GS", "1000")


def pick_reassign_slot(
    db: Session,
    *,
    tour: str = "ATP",
    prefer_open: bool = True,
) -> Tuple[str, List[Tournament]]:
    """选一周 ≥2 站、非单站 GS/1000 的性别线，便于触发调剂。"""
    tour_u = (tour or "ATP").upper()
    rows = list(
        db.scalars(
            select(Tournament)
            .where(Tournament.tour == tour_u)
            .order_by(Tournament.start_date.asc(), Tournament.id.asc())
        )
    )
    by_slot: Dict[str, List[Tournament]] = {}
    for t in rows:
        if not t.slot_id:
            continue
        by_slot.setdefault(t.slot_id, []).append(t)

    candidates: List[Tuple[int, str, List[Tournament]]] = []
    for sid, tours in by_slot.items():
        if len(tours) < 2:
            continue
        if _is_solo_auto_main_levels(tours):
            continue
        # 跳过全是 GS/1000 的周（调剂规则不同）
        levels = {normalize_level(t.level or "") for t in tours}
        if levels <= {"GS", "1000"}:
            continue
        open_n = sum(1 for t in tours if (t.status or "") in ("open", "upcoming"))
        score = open_n * 10 + len(tours)
        if prefer_open and open_n == 0:
            score -= 5
        candidates.append((score, sid, tours))

    if not candidates:
        raise ValueError(f"找不到可调剂的同周多站（{tour_u}）")
    candidates.sort(key=lambda x: (-x[0], x[1]))
    _, sid, tours = candidates[0]
    return sid, tours


def pick_primary_tournament(tours: Sequence[Tournament]) -> Tournament:
    """热门主站：级别优先（GS > 1000 > 500…），同级容量大者优先。"""
    return sorted(
        tours,
        key=lambda t: (
            level_sort_key(t.level or ""),
            -int(t.capacity or 0),
            t.name or "",
            t.id,
        ),
    )[0]


def _clear_slot_sim_entries(db: Session, tournament_ids: List[str]) -> int:
    """清掉这些站上模拟玩家的 alive 报名，避免与旧数据冲突。"""
    if not tournament_ids:
        return 0
    sim_uids = list(
        db.scalars(select(User.id).where(User.openid.like("sim-player-%")))
    )
    if not sim_uids:
        return 0
    old = list(
        db.scalars(
            select(Entry).where(
                Entry.tournament_id.in_(tournament_ids),
                Entry.user_id.in_(sim_uids),
                Entry.status == "alive",
            )
        )
    )
    n = len(old)
    for e in old:
        db.delete(e)
    db.flush()
    return n


def apply_allocation_plans(
    db: Session,
    tours: Sequence[Tournament],
    result: SlotAllocationResult,
) -> List[dict]:
    """把 allocate_slot_entries 结果落到 Entry / entry_count。"""
    tour_map = {t.id: t for t in tours}
    for tid, c in result.capacities.items():
        t = tour_map.get(tid)
        if t:
            t.candidate_capacity = int(c)

    applied: List[dict] = []
    for plan in result.plans:
        entry = db.get(Entry, plan.entry_id)
        if not entry or entry.status != "alive":
            continue
        if not entry.original_tournament_id:
            entry.original_tournament_id = entry.tournament_id
        old_tid = entry.tournament_id
        new_tid = plan.to_tournament_id
        if new_tid != old_tid:
            clash = db.scalar(
                select(Entry).where(
                    Entry.user_id == entry.user_id,
                    Entry.tournament_id == new_tid,
                    Entry.status == "alive",
                    Entry.id != entry.id,
                )
            )
            if clash:
                entry.draw = "qual"
                applied.append(
                    {
                        "entryId": entry.id,
                        "error": "target_occupied",
                        "draw": "qual",
                        "tournamentId": old_tid,
                    }
                )
                continue
            old_t = tour_map.get(old_tid)
            new_t = tour_map.get(new_tid)
            if old_t and int(old_t.entry_count or 0) > 0:
                old_t.entry_count -= 1
            if new_t:
                new_t.entry_count = int(new_t.entry_count or 0) + 1
            entry.tournament_id = new_tid
        entry.draw = plan.draw
        if new_tid != old_tid:
            entry.day_index = _day_index_for(db, new_tid, entry.draw or "main")
        applied.append(
            {
                "entryId": entry.id,
                "userId": entry.user_id,
                "from": plan.from_tournament_id,
                "to": entry.tournament_id,
                "draw": entry.draw,
                "reason": plan.reason,
                "rank": plan.rank,
                "acceptReassign": plan.accept_reassign,
            }
        )
    return applied


def allocation_summary(result: SlotAllocationResult, tours: Sequence[Tournament]) -> dict:
    reason_counts = Counter(p.reason for p in result.plans)
    draw_counts = Counter(p.draw for p in result.plans)
    reassigned = [
        p
        for p in result.plans
        if p.to_tournament_id != p.from_tournament_id and p.draw == "main"
    ]
    qual_plans = [p for p in result.plans if p.draw == "qual"]
    by_station: Dict[str, dict] = {}
    for t in tours:
        main_n = sum(
            1 for p in result.plans if p.to_tournament_id == t.id and p.draw == "main"
        )
        qual_n = sum(
            1 for p in result.plans if p.to_tournament_id == t.id and p.draw == "qual"
        )
        by_station[t.id] = {
            "name": t.name,
            "level": t.level,
            "capacity": t.capacity,
            "candidateCapacity": result.capacities.get(t.id, 0),
            "main": main_n,
            "qual": qual_n,
            "status": t.status,
        }
    return {
        "n": result.n,
        "m": result.m,
        "capacities": result.capacities,
        "drawCounts": dict(draw_counts),
        "reasonCounts": dict(reason_counts),
        "reassignedN": len(reassigned),
        "qualifyingN": len(qual_plans),
        "triggeredReassign": len(reassigned) > 0,
        "triggeredQualifying": len(qual_plans) > 0,
        "byStation": by_station,
        "reassigned": reassigned,
        "qualPlans": qual_plans,
    }


def allocate_and_apply_slot(
    db: Session,
    *,
    slot_id: str,
    tour_line: str,
    tours: Sequence[Tournament],
    users: Sequence[User],
    rng: random.Random,
    primary: Optional[Tournament] = None,
    accept_reassign_ratio: float = 0.7,
    rank_base: float = 10_000.0,
    open_tournaments: bool = False,
    entry_id_prefix: str = "sim-reg",
) -> dict:
    """把 users 堆到热门站 → allocate → 落库。返回统计摘要。"""
    if not tours or not users:
        return {
            "slotId": slot_id,
            "tour": tour_line,
            "applicants": 0,
            "reassignedN": 0,
            "qualifyingN": 0,
        }

    tour_u = (tour_line or "ATP").upper()
    ratio = min(0.95, max(0.05, float(accept_reassign_ratio)))
    primary = primary or pick_primary_tournament(tours)
    tours_list = list(tours)
    tour_ids = [t.id for t in tours_list]
    already = set(
        db.scalars(
            select(Entry.user_id).where(Entry.tournament_id.in_(tour_ids))
        )
    )
    users = [u for u in users if u.id not in already]
    if not users:
        return {
            "slotId": slot_id,
            "tour": tour_line,
            "applicants": 0,
            "reassignedN": 0,
            "qualifyingN": 0,
            "skippedExisting": len(already),
        }

    if open_tournaments:
        for t in tours_list:
            if (t.status or "") in ("closed", "finished", ""):
                t.status = "open"

    other_main_seats = sum(int(t.capacity or 0) for t in tours_list if t.id != primary.id)
    applicants: List[Applicant] = []
    users_n = len(users)
    for i, user in enumerate(users):
        accept = rng.random() < ratio
        if i >= int(users_n * 0.7) and rng.random() < 0.45:
            accept = False
        entry = Entry(
            id=f"{entry_id_prefix}-{uuid.uuid4().hex[:10]}",
            user_id=user.id,
            tournament_id=primary.id,
            draw="main",
            status="alive",
            day_index=_day_index_for(db, primary.id),
            revive_used=False,
            accept_reassign=accept,
            tournament_points=0.0,
            prize_eligible=True,
            original_tournament_id=primary.id,
            registered_at_ms=int(time.time() * 1000) - i * 1000,
        )
        db.add(entry)
        applicants.append(
            Applicant(
                entry_id=entry.id,
                user_id=user.id,
                nickname=user.nickname or f"用户{user.id}",
                registered_tournament_id=primary.id,
                accept_reassign=accept,
                rank_points=float(rank_base - i * 10),
                user_id_tiebreak=user.id,
            )
        )
        primary.entry_count = int(primary.entry_count or 0) + 1

    primary_cap = int(primary.capacity or 0)
    overflow = applicants[primary_cap:]
    accept_n = sum(1 for a in overflow if a.accept_reassign)
    need = min(len(overflow), other_main_seats)
    if accept_n < need:
        for a in overflow:
            if accept_n >= need:
                break
            if not a.accept_reassign:
                a.accept_reassign = True
                accept_n += 1

    db.flush()
    for a in applicants:
        e = db.get(Entry, a.entry_id)
        if e:
            e.accept_reassign = a.accept_reassign

    db.flush()
    specs = _specs(tours_list)
    result = allocate_slot_entries(
        slot_id=slot_id,
        tour_line=tour_u,
        tours=specs,
        applicants=applicants,
    )
    apply_allocation_plans(db, tours_list, result)
    summary = allocation_summary(result, tours_list)
    return {
        "slotId": slot_id,
        "tour": tour_u,
        "primaryTournamentId": primary.id,
        "primaryName": primary.name,
        "applicants": len(applicants),
        "reassignedN": summary["reassignedN"],
        "qualifyingN": summary["qualifyingN"],
        "drawCounts": summary["drawCounts"],
        "reasonCounts": summary["reasonCounts"],
        "byStation": summary["byStation"],
    }


def simulate_registration_reassign(
    db: Session,
    *,
    tour: str = "ATP",
    users: int = 120,
    seed: int = 2026,
    accept_reassign_ratio: float = 0.65,
    primary_tournament_id: Optional[str] = None,
    slot_id: Optional[str] = None,
    open_tournaments: bool = True,
) -> dict:
    """堆玩家到热门站 → allocate → 返回调剂/资格赛统计。"""
    rng = random.Random(seed)
    tour_u = (tour or "ATP").upper()
    users_n = max(20, min(int(users), USERS_MAX))
    ratio = min(0.95, max(0.05, float(accept_reassign_ratio)))

    sim_users = ensure_sim_users(db, users_n, rng=rng)

    if slot_id:
        tours = list(
            db.scalars(
                select(Tournament)
                .where(Tournament.slot_id == slot_id, Tournament.tour == tour_u)
                .order_by(Tournament.start_date.asc(), Tournament.id.asc())
            )
        )
        if len(tours) < 2:
            raise ValueError(f"slot {slot_id} 在 {tour_u} 线不足两站")
        sid = slot_id
    else:
        sid, tours = pick_reassign_slot(db, tour=tour_u, prefer_open=True)

    tour_ids = [t.id for t in tours]
    primary = None
    if primary_tournament_id:
        primary = next((t for t in tours if t.id == primary_tournament_id), None)
    if primary is None:
        primary = pick_primary_tournament(tours)

    cleared = _clear_slot_sim_entries(db, tour_ids)

    if open_tournaments:
        for t in tours:
            if (t.status or "") in ("closed", "finished", ""):
                t.status = "open"

    # 与 allocate_and_apply_slot 相同路径，但保留完整 plans 供 samples
    other_main_seats = sum(int(t.capacity or 0) for t in tours if t.id != primary.id)
    applicants: List[Applicant] = []
    for i, user in enumerate(sim_users):
        accept = rng.random() < ratio
        if i >= int(users_n * 0.7) and rng.random() < 0.45:
            accept = False
        entry = Entry(
            id=f"sim-reg-{uuid.uuid4().hex[:10]}",
            user_id=user.id,
            tournament_id=primary.id,
            draw="main",
            status="alive",
            day_index=_day_index_for(db, primary.id),
            revive_used=False,
            accept_reassign=accept,
            tournament_points=0.0,
            prize_eligible=True,
            original_tournament_id=primary.id,
            registered_at_ms=int(time.time() * 1000) - i * 1000,
        )
        db.add(entry)
        applicants.append(
            Applicant(
                entry_id=entry.id,
                user_id=user.id,
                nickname=user.nickname or f"用户{user.id}",
                registered_tournament_id=primary.id,
                accept_reassign=accept,
                rank_points=float(10_000 - i * 10),
                user_id_tiebreak=user.id,
            )
        )
        primary.entry_count = int(primary.entry_count or 0) + 1

    primary_cap = int(primary.capacity or 0)
    overflow = applicants[primary_cap:]
    accept_n = sum(1 for a in overflow if a.accept_reassign)
    need = min(len(overflow), other_main_seats)
    if accept_n < need:
        for a in overflow:
            if accept_n >= need:
                break
            if not a.accept_reassign:
                a.accept_reassign = True
                accept_n += 1

    db.flush()
    for a in applicants:
        e = db.get(Entry, a.entry_id)
        if e:
            e.accept_reassign = a.accept_reassign
    db.flush()

    result = allocate_slot_entries(
        slot_id=sid,
        tour_line=tour_u,
        tours=_specs(tours),
        applicants=applicants,
    )
    applied = apply_allocation_plans(db, tours, result)
    db.commit()

    summary = allocation_summary(result, tours)
    reassigned = summary.pop("reassigned")
    qual_plans = summary.pop("qualPlans")
    payload = _result_payload(result, applied=applied, dry_run=False)
    payload.update(
        {
            "scenario": {
                "slotId": sid,
                "tour": tour_u,
                "primaryTournamentId": primary.id,
                "primaryName": primary.name,
                "users": len(sim_users),
                "clearedAliveEntries": cleared,
                "acceptReassignRatio": ratio,
                "tournaments": [
                    {
                        "id": t.id,
                        "name": t.name,
                        "level": t.level,
                        "capacity": t.capacity,
                    }
                    for t in tours
                ],
            },
            "summary": summary,
            "samples": {
                "reassigned": [
                    {
                        "nickname": p.nickname,
                        "from": p.from_tournament_id,
                        "to": p.to_tournament_id,
                        "reason": p.reason,
                        "rank": p.rank,
                    }
                    for p in reassigned[:8]
                ],
                "qualifying": [
                    {
                        "nickname": p.nickname,
                        "tournamentId": p.to_tournament_id,
                        "reason": p.reason,
                        "rank": p.rank,
                        "acceptReassign": p.accept_reassign,
                    }
                    for p in qual_plans[:8]
                ],
            },
        }
    )
    return payload
