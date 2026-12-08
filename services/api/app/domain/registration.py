"""报名入围与调剂（rule.md 报名规则）。

同一赛历时段 + 同一性别线（ATP/WTA）：
  正赛容量 m_i、资格赛容量 q_i；M_i = m_i + q_i。
  α_i = M_i / Σ M_j；t_i = max{⌊α_i n⌋, M_i}；
  c_i = ⌊t_i · m_i / M_i⌋；d_i = t_i − c_i。

  自愿从某站资格赛打起：直接进该站资格赛，不看排名，不占 d_i。
  其余按报名站排名：落入 c_i → 本站正赛；
  超出：
    服从调剂 → 先补他站未满正赛（按 c_j）→ 再本站资格赛（占 d_i，按排名）
              → 本站资满再调他站资格赛（占对方 d_j）；
    不服从 → 本站资格赛（占 d_i）。
  若该线仅有一站且为 GS/1000 → 全体正赛。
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


def default_qual_capacity(level: str, main_capacity: int) -> int:
    """未单独配置时，资格赛容量默认约为正赛一半（至少 8，125 至少 4）。"""
    lv = normalize_level(level)
    m = max(0, int(main_capacity or 0))
    if lv in ("GS", "1000", "FINALS"):
        return 0
    if lv == "125":
        return max(4, m // 2)
    return max(8, m // 2)


@dataclass(frozen=True)
class TourSpec:
    id: str
    name: str
    level: str
    capacity: int  # m_i 正赛容量
    qual_capacity: int = -1  # q_i；<0 表示按级别默认

    @property
    def main_capacity(self) -> int:
        return max(0, int(self.capacity or 0))

    @property
    def q_capacity(self) -> int:
        if self.qual_capacity is not None and int(self.qual_capacity) >= 0:
            return int(self.qual_capacity)
        return default_qual_capacity(self.level, self.main_capacity)

    @property
    def total_capacity(self) -> int:
        return self.main_capacity + self.q_capacity


@dataclass
class Applicant:
    entry_id: str
    user_id: int
    nickname: str
    registered_tournament_id: str
    accept_reassign: bool
    rank_points: float = 0.0  # 越高排名越靠前
    user_id_tiebreak: int = 0
    start_from_qual: bool = False  # 自愿从报名站资格赛打起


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
    start_from_qual: bool = False


@dataclass
class SlotAllocationResult:
    slot_id: str
    tour: str
    n: int
    m: int
    capacities: Dict[str, int]  # tournament_id -> 正赛候选 c_i
    qual_capacities: Dict[str, int] = field(default_factory=dict)  # 资格赛候选 d_i
    alpha: Dict[str, float] = field(default_factory=dict)
    totals: Dict[str, int] = field(default_factory=dict)  # t_i
    plans: List[AllocationPlan] = field(default_factory=list)
    solo_auto_main: bool = False
    notes: List[str] = field(default_factory=list)


def compute_slot_capacities(
    tours: Sequence[TourSpec], n: int
) -> Tuple[Dict[str, int], Dict[str, int], Dict[str, float], int, Dict[str, int]]:
    """返回 (c_i, d_i, alpha, 正赛总容量 m, t_i)。

    t_i = max{⌊α_i n⌋, M_i}；c_i = ⌊t_i · m_i / M_i⌋；d_i = t_i − c_i。
    人少时 t_i = M_i，故 c_i = m_i、d_i = q_i（不收缩）。
    """
    tours = list(tours)
    m = sum(t.main_capacity for t in tours)
    big_m = sum(t.total_capacity for t in tours)
    if big_m <= 0 or n <= 0:
        zero_i = {t.id: 0 for t in tours}
        zero_a = {t.id: 0.0 for t in tours}
        return zero_i, dict(zero_i), zero_a, m, dict(zero_i)

    alpha = {t.id: (t.total_capacity / big_m) for t in tours}
    c: Dict[str, int] = {}
    d: Dict[str, int] = {}
    totals: Dict[str, int] = {}
    for t in tours:
        M_i = t.total_capacity
        t_i = max(math.floor(alpha[t.id] * n), M_i)
        if M_i <= 0:
            c_i, d_i = 0, max(0, t_i)
        else:
            c_i = math.floor(t_i * t.main_capacity / M_i)
            d_i = t_i - c_i
        totals[t.id] = t_i
        c[t.id] = c_i
        d[t.id] = d_i
    return c, d, alpha, m, totals


def compute_candidate_capacities(
    tours: Sequence[TourSpec], n: int
) -> Tuple[Dict[str, int], Dict[str, float], int]:
    """兼容旧接口：返回 (正赛候选 c_i, alpha, 正赛总容量 m)。"""
    c, _d, alpha, m, _t = compute_slot_capacities(tours, n)
    return c, alpha, m


def compute_qual_candidate_capacities(
    tours: Sequence[TourSpec], n: int
) -> Dict[str, int]:
    """兼容旧接口：返回资格赛候选 d_i。"""
    _c, d, _alpha, _m, _t = compute_slot_capacities(tours, n)
    return d


def _is_solo_auto_main(tours: Sequence[TourSpec]) -> bool:
    if len(tours) != 1:
        return False
    lv = normalize_level(tours[0].level)
    return lv in ("GS", "1000")


def _plan(
    a: Applicant,
    *,
    to_id: str,
    draw: str,
    reason: str,
    rank: int,
) -> AllocationPlan:
    return AllocationPlan(
        entry_id=a.entry_id,
        user_id=a.user_id,
        nickname=a.nickname,
        from_tournament_id=a.registered_tournament_id,
        to_tournament_id=to_id,
        draw=draw,
        reason=reason,
        rank=rank,
        accept_reassign=a.accept_reassign,
        rank_points=a.rank_points,
        start_from_qual=bool(a.start_from_qual),
    )


def allocate_slot_entries(
    *,
    slot_id: str,
    tour_line: str,
    tours: Sequence[TourSpec],
    applicants: Sequence[Applicant],
) -> SlotAllocationResult:
    """对同一 slot + 性别线的报名者计算正赛/资格赛/调剂去向。"""
    tours = list(tours)
    n = len(applicants)
    c_map, d_map, alpha, m, t_map = compute_slot_capacities(tours, n)
    notes: List[str] = []

    ranked = sorted(
        applicants,
        key=lambda a: (-float(a.rank_points), int(a.user_id_tiebreak or a.user_id), a.entry_id),
    )

    if _is_solo_auto_main(tours):
        only = tours[0]
        plans = [
            _plan(a, to_id=only.id, draw="main", reason="solo_gs_or_1000", rank=i)
            for i, a in enumerate(ranked, start=1)
        ]
        notes.append("该性别线仅一站且为大满贯/千禧：全体入围正赛")
        return SlotAllocationResult(
            slot_id=slot_id,
            tour=tour_line,
            n=n,
            m=m,
            capacities={only.id: n},
            qual_capacities={only.id: 0},
            alpha=alpha,
            totals={only.id: n},
            plans=plans,
            solo_auto_main=True,
            notes=notes,
        )

    notes.append(
        "名额：t_i=max{⌊α_i n⌋, M_i}，c_i=⌊t_i·m_i/M_i⌋，d_i=t_i−c_i；"
        "自愿资不占 d_i；服从调剂先他站正赛再本站资再他站资"
    )

    plans: List[AllocationPlan] = []
    main_filled: Dict[str, int] = {t.id: 0 for t in tours}
    # 仅统计占用 d_i 的强制资格赛名额；自愿资不计入
    qual_filled: Dict[str, int] = {t.id: 0 for t in tours}
    reassign_pool: List[Tuple[int, Applicant]] = []

    per_tour: Dict[str, List[Tuple[int, Applicant]]] = {t.id: [] for t in tours}
    for rank, a in enumerate(ranked, start=1):
        tid = a.registered_tournament_id
        if tid not in per_tour:
            notes.append(f"报名站 {tid} 不在本线，跳过 entry {a.entry_id}")
            continue
        if a.start_from_qual:
            plans.append(
                _plan(
                    a,
                    to_id=tid,
                    draw="qual",
                    reason="voluntary_start_from_qual",
                    rank=rank,
                )
            )
            continue
        per_tour[tid].append((rank, a))

    for tid, rows in per_tour.items():
        c_i = c_map.get(tid, 0)
        for idx, (rank, a) in enumerate(rows):
            if idx < c_i:
                plans.append(
                    _plan(
                        a,
                        to_id=tid,
                        draw="main",
                        reason="within_candidate_capacity",
                        rank=rank,
                    )
                )
                main_filled[tid] += 1
            elif a.accept_reassign:
                reassign_pool.append((rank, a))
            else:
                plans.append(
                    _plan(
                        a,
                        to_id=tid,
                        draw="qual",
                        reason="over_capacity_no_reassign",
                        rank=rank,
                    )
                )
                qual_filled[tid] = qual_filled.get(tid, 0) + 1

    reassign_pool.sort(key=lambda x: x[0])

    def _pick_main_seat(exclude_id: str) -> Optional[str]:
        candidates = [
            t
            for t in tours
            if t.id != exclude_id
            and max(0, int(c_map.get(t.id, 0)) - int(main_filled.get(t.id, 0))) > 0
        ]
        if not candidates:
            return None
        best_level = min(level_sort_key(t.level) for t in candidates)
        same_level = [t for t in candidates if level_sort_key(t.level) == best_level]
        same_level.sort(
            key=lambda t: (
                int(main_filled.get(t.id, 0)),
                -int(c_map.get(t.id, 0)),
                t.id,
            )
        )
        return same_level[0].id

    def _pick_qual_seat(exclude_id: str) -> Optional[str]:
        candidates = [
            t
            for t in tours
            if t.id != exclude_id
            and max(0, int(d_map.get(t.id, 0)) - int(qual_filled.get(t.id, 0))) > 0
        ]
        if not candidates:
            return None
        best_level = min(level_sort_key(t.level) for t in candidates)
        same_level = [t for t in candidates if level_sort_key(t.level) == best_level]
        same_level.sort(
            key=lambda t: (
                int(qual_filled.get(t.id, 0)),
                -int(d_map.get(t.id, 0)),
                t.id,
            )
        )
        return same_level[0].id

    for rank, a in reassign_pool:
        home = a.registered_tournament_id
        dest_main = _pick_main_seat(home)
        if dest_main is not None:
            plans.append(
                _plan(
                    a,
                    to_id=dest_main,
                    draw="main",
                    reason=f"reassigned_to_{dest_main}",
                    rank=rank,
                )
            )
            main_filled[dest_main] = main_filled.get(dest_main, 0) + 1
            continue

        # 优先进报名站资格赛（占 d_i）
        if qual_filled.get(home, 0) < d_map.get(home, 0):
            plans.append(
                _plan(
                    a,
                    to_id=home,
                    draw="qual",
                    reason="reassigned_home_qual",
                    rank=rank,
                )
            )
            qual_filled[home] = qual_filled.get(home, 0) + 1
            continue

        dest_q = _pick_qual_seat(home)
        if dest_q is not None:
            plans.append(
                _plan(
                    a,
                    to_id=dest_q,
                    draw="qual",
                    reason=f"reassigned_qual_to_{dest_q}",
                    rank=rank,
                )
            )
            qual_filled[dest_q] = qual_filled.get(dest_q, 0) + 1
            continue

        plans.append(
            _plan(
                a,
                to_id=home,
                draw="qual",
                reason="reassign_failed_no_seat",
                rank=rank,
            )
        )
        qual_filled[home] = qual_filled.get(home, 0) + 1

    plans.sort(key=lambda p: p.rank)
    return SlotAllocationResult(
        slot_id=slot_id,
        tour=tour_line,
        n=n,
        m=m,
        capacities=c_map,
        qual_capacities=d_map,
        alpha=alpha,
        totals=t_map,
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
    start_from_qual: bool = False,
) -> Tuple[str, str]:
    """报名当下的临时入围（管理员执行调剂前）。返回 (draw, reason)。"""
    if start_from_qual:
        return "qual", "voluntary_start_from_qual"
    if _is_solo_auto_main(tours_same_line):
        return "main", "solo_gs_or_1000"

    c_map, _, m = compute_candidate_capacities(
        tours_same_line, line_alive_count_after
    )
    c_i = c_map.get(target.id, 0)
    if target_alive_before < c_i:
        return "main", "within_candidate_capacity"
    if line_alive_count_after <= m:
        return "qual", "over_home_main_pending_reassign"
    return "qual", "over_capacity_pending_reassign"
