"""报名入围与调剂（rule.md §5.2 / §6.4）。

同一赛历时段 + 同一性别线（ATP/WTA）：
  α_i = m_i / m，候选容量 c_i = min(⌊α_i n⌋, m_i)
  排名 1..c_i → 本站正赛
  排名 > c_i：服从调剂 → 按等级从高到低填到同线其他未满正赛；
              同级别多站则均匀填充；不服从 → 本站资格赛
  若该线仅有一站且为 GS/1000 → 全体正赛（§6.4）
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


LEVEL_RANK: Dict[str, int] = {
    "GS": 0,
    "GRAND SLAM": 0,
    "FINALS": 1,
    "1000": 2,
    "500": 3,
    "250": 4,
    "125": 5,
}


def normalize_level(level: str) -> str:
    lv = (level or "").strip().upper().replace("WTA ", "").replace("ATP ", "")
    if lv in ("GRAND SLAM", "GS"):
        return "GS"
    if "FINAL" in lv:
        return "FINALS"
    if lv in LEVEL_RANK:
        return lv
    if "1000" in lv:
        return "1000"
    if "500" in lv:
        return "500"
    if "250" in lv:
        return "250"
    if "125" in lv:
        return "125"
    return lv or "250"


def level_sort_key(level: str) -> int:
    return LEVEL_RANK.get(normalize_level(level), 50)


@dataclass(frozen=True)
class TourSpec:
    id: str
    name: str
    level: str
    capacity: int  # m_i 正赛容量


@dataclass
class Applicant:
    entry_id: str
    user_id: int
    nickname: str
    registered_tournament_id: str
    accept_reassign: bool
    rank_points: float = 0.0  # 越高排名越靠前
    user_id_tiebreak: int = 0


@dataclass
class AllocationPlan:
    entry_id: str
    user_id: int
    nickname: str
    from_tournament_id: str
    to_tournament_id: str
    draw: str  # main | qual
    reason: str
    rank: int
    accept_reassign: bool
    rank_points: float


@dataclass
class SlotAllocationResult:
    slot_id: str
    tour: str
    n: int
    m: int
    capacities: Dict[str, int]  # tournament_id -> c_i
    alpha: Dict[str, float]
    plans: List[AllocationPlan] = field(default_factory=list)
    solo_auto_main: bool = False
    notes: List[str] = field(default_factory=list)


def compute_candidate_capacities(
    tours: Sequence[TourSpec], n: int
) -> Tuple[Dict[str, int], Dict[str, float], int]:
    """返回 (c_i map, alpha map, m)."""
    m = sum(max(0, int(t.capacity)) for t in tours)
    if m <= 0:
        return {t.id: 0 for t in tours}, {t.id: 0.0 for t in tours}, 0
    alpha = {t.id: (t.capacity / m) for t in tours}
    c = {
        t.id: int(min(math.floor(alpha[t.id] * n), t.capacity)) if n > 0 else 0
        for t in tours
    }
    return c, alpha, m


def _is_solo_auto_main(tours: Sequence[TourSpec]) -> bool:
    if len(tours) != 1:
        return False
    lv = normalize_level(tours[0].level)
    return lv in ("GS", "1000")


def allocate_slot_entries(
    *,
    slot_id: str,
    tour_line: str,
    tours: Sequence[TourSpec],
    applicants: Sequence[Applicant],
) -> SlotAllocationResult:
    """对同一 slot + 性别线的报名者计算正赛/资格赛/调剂去向。"""
    tours = list(tours)
    by_id = {t.id: t for t in tours}
    n = len(applicants)
    c_map, alpha, m = compute_candidate_capacities(tours, n)
    notes: List[str] = []

    # 报名排名：积分高者靠前；同分 user_id 小者靠前
    ranked = sorted(
        applicants,
        key=lambda a: (-float(a.rank_points), int(a.user_id_tiebreak or a.user_id), a.entry_id),
    )

    if _is_solo_auto_main(tours):
        only = tours[0]
        plans = [
            AllocationPlan(
                entry_id=a.entry_id,
                user_id=a.user_id,
                nickname=a.nickname,
                from_tournament_id=a.registered_tournament_id,
                to_tournament_id=only.id,
                draw="main",
                reason="solo_gs_or_1000",
                rank=i,
                accept_reassign=a.accept_reassign,
                rank_points=a.rank_points,
            )
            for i, a in enumerate(ranked, start=1)
        ]
        notes.append("该性别线仅一站且为大满贯/千禧：全体入围正赛（§6.4）")
        return SlotAllocationResult(
            slot_id=slot_id,
            tour=tour_line,
            n=n,
            m=m,
            capacities={only.id: n},
            alpha=alpha,
            plans=plans,
            solo_auto_main=True,
            notes=notes,
        )

    # 各站报名列表（按全局排名顺序）
    per_tour: Dict[str, List[Tuple[int, Applicant]]] = {t.id: [] for t in tours}
    for rank, a in enumerate(ranked, start=1):
        tid = a.registered_tournament_id
        if tid not in per_tour:
            # 报名站不在本线列表：忽略或挂到首站
            notes.append(f"报名站 {tid} 不在本线，跳过 entry {a.entry_id}")
            continue
        per_tour[tid].append((rank, a))

    plans: List[AllocationPlan] = []
    main_filled: Dict[str, int] = {t.id: 0 for t in tours}
    reassign_pool: List[Tuple[int, Applicant]] = []

    for tid, rows in per_tour.items():
        c_i = c_map.get(tid, 0)
        for idx, (rank, a) in enumerate(rows):
            if idx < c_i:
                plans.append(
                    AllocationPlan(
                        entry_id=a.entry_id,
                        user_id=a.user_id,
                        nickname=a.nickname,
                        from_tournament_id=a.registered_tournament_id,
                        to_tournament_id=tid,
                        draw="main",
                        reason="within_candidate_capacity",
                        rank=rank,
                        accept_reassign=a.accept_reassign,
                        rank_points=a.rank_points,
                    )
                )
                main_filled[tid] += 1
            elif a.accept_reassign:
                reassign_pool.append((rank, a))
            else:
                plans.append(
                    AllocationPlan(
                        entry_id=a.entry_id,
                        user_id=a.user_id,
                        nickname=a.nickname,
                        from_tournament_id=a.registered_tournament_id,
                        to_tournament_id=tid,
                        draw="qual",
                        reason="over_capacity_no_reassign",
                        rank=rank,
                        accept_reassign=False,
                        rank_points=a.rank_points,
                    )
                )

    # 调剂：按报名排名；先填更高级别未满正赛；同级别多站则均匀填充（优先更空的站）
    reassign_pool.sort(key=lambda x: x[0])

    for rank, a in reassign_pool:
        candidates = [
            t
            for t in tours
            if t.id != a.registered_tournament_id
            and max(0, int(t.capacity) - int(main_filled.get(t.id, 0))) > 0
        ]
        if not candidates:
            plans.append(
                AllocationPlan(
                    entry_id=a.entry_id,
                    user_id=a.user_id,
                    nickname=a.nickname,
                    from_tournament_id=a.registered_tournament_id,
                    to_tournament_id=a.registered_tournament_id,
                    draw="qual",
                    reason="reassign_failed_no_seat",
                    rank=rank,
                    accept_reassign=True,
                    rank_points=a.rank_points,
                )
            )
            continue

        # 先取当前未满站中的最高级别，再在该级别内均匀填充（已填人数少者优先）
        best_level = min(level_sort_key(t.level) for t in candidates)
        same_level = [t for t in candidates if level_sort_key(t.level) == best_level]
        same_level.sort(
            key=lambda t: (
                int(main_filled.get(t.id, 0)),
                -int(t.capacity),
                t.id,
            )
        )
        t = same_level[0]
        plans.append(
            AllocationPlan(
                entry_id=a.entry_id,
                user_id=a.user_id,
                nickname=a.nickname,
                from_tournament_id=a.registered_tournament_id,
                to_tournament_id=t.id,
                draw="main",
                reason=f"reassigned_to_{t.id}",
                rank=rank,
                accept_reassign=True,
                rank_points=a.rank_points,
            )
        )
        main_filled[t.id] = main_filled.get(t.id, 0) + 1

    plans.sort(key=lambda p: p.rank)
    return SlotAllocationResult(
        slot_id=slot_id,
        tour=tour_line,
        n=n,
        m=m,
        capacities=c_map,
        alpha=alpha,
        plans=plans,
        solo_auto_main=False,
        notes=notes,
    )


def provisional_draw_for_register(
    *,
    tours_same_line: Sequence[TourSpec],
    target: TourSpec,
    line_alive_count_after: int,
    target_alive_before: int,
) -> Tuple[str, str]:
    """报名当下的临时入围（管理员执行调剂前）。返回 (draw, reason)。"""
    if _is_solo_auto_main(tours_same_line):
        return "main", "solo_gs_or_1000"

    c_map, _, _ = compute_candidate_capacities(tours_same_line, line_alive_count_after)
    c_i = c_map.get(target.id, 0)
    # 本站已有 target_alive_before 人，本笔为第 target_alive_before+1 名（按到达顺序近似；正式排名在 allocate 时重算）
    if target_alive_before < c_i:
        return "main", "within_candidate_capacity"
    return "qual", "over_capacity_pending_reassign"
