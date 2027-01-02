"""双打规则纯函数：每日系数、组合均分、配对判定。"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple


COEFF_DIFF_MATCH = 1.5
COEFF_SAME_TEAM = 1.0
COEFF_OPPOSITE_TEAM = 0.5
# 首日选队友：partner_user_id = -1 表示加入随机匹配池
RANDOM_PARTNER_ID = -1


@dataclass(frozen=True)
class DoublesMainPick:
    """用于判定系数的主选快照。"""

    user_id: int
    match_id: str
    team_id: str
    alive: bool = True


def daily_pair_coeff(
    a: Optional[DoublesMainPick],
    b: Optional[DoublesMainPick],
) -> float:
    """双方都在场且都有主选时，按主选判系数；否则为 1。

    - 不同场 → 1.5
    - 同场同组合 → 1
    - 同场对阵双方 → 0.5
    """
    if a is None or b is None:
        return COEFF_SAME_TEAM
    if not a.alive or not b.alive:
        return COEFF_SAME_TEAM
    if not a.match_id or not b.match_id or not a.team_id or not b.team_id:
        return COEFF_SAME_TEAM
    if a.match_id != b.match_id:
        return COEFF_DIFF_MATCH
    if a.team_id == b.team_id:
        return COEFF_SAME_TEAM
    return COEFF_OPPOSITE_TEAM


def apply_day_points(base_s: float, coeff: float) -> float:
    """带系数的当日分（向下取整到 0.01 的稳健做法：先乘再 floor）。"""
    return float(math.floor(float(base_s) * float(coeff) + 1e-9))


def team_station_points(coeff_points_a: float, coeff_points_b: float) -> float:
    """组合本站分 = 两人带系数最终分之平均（向下取整）。"""
    return float(math.floor((float(coeff_points_a) + float(coeff_points_b)) / 2.0 + 1e-9))


def ordered_pair_user_ids(user_a: int, user_b: int) -> Tuple[int, int]:
    lo, hi = sorted((int(user_a), int(user_b)))
    return lo, hi


def resolve_mutual_pairs(
    intentions: Sequence[Tuple[int, int]],
) -> Tuple[list[Tuple[int, int]], list[int]]:
    """根据首日意向 (user_id, partner_user_id) 解析互选成功对与失败者。

    intentions 中每人至多一条；A→B 且 B→A 则配对成功。
    不含随机匹配（partner_user_id == RANDOM_PARTNER_ID）。
    返回 (成功对列表[(lo,hi), ...]，失败的 user_id 列表)。
    """
    want = {
        int(u): int(p)
        for u, p in intentions
        if u and p and int(p) > 0 and int(u) != int(p)
    }
    paired: set[Tuple[int, int]] = set()
    success_users: set[int] = set()
    for u, p in want.items():
        if want.get(p) == u:
            key = ordered_pair_user_ids(u, p)
            paired.add(key)
            success_users.add(u)
            success_users.add(p)
    failed = sorted(u for u in want if u not in success_users)
    # 有意向但对方未指向自己的已在 failed；完全没有意向的不在此列表
    return sorted(paired), failed


def resolve_random_pairs(
    user_ids: Sequence[int],
    *,
    seed: Optional[int] = None,
) -> Tuple[list[Tuple[int, int]], list[int]]:
    """将选择随机匹配的玩家两两配对；奇数人留下等待。

    返回 (成功对[(lo,hi), ...]，未配上的 user_id 列表)。
    """
    ids = sorted({int(u) for u in user_ids if u})
    if len(ids) < 2:
        return [], ids
    rng = random.Random(seed)
    shuffled = list(ids)
    rng.shuffle(shuffled)
    pairs: list[Tuple[int, int]] = []
    for i in range(0, len(shuffled) - 1, 2):
        pairs.append(ordered_pair_user_ids(shuffled[i], shuffled[i + 1]))
    leftover = [shuffled[-1]] if len(shuffled) % 2 == 1 else []
    return pairs, leftover


def make_team_id(player_id_1: str, player_id_2: str) -> str:
    a, b = sorted([(player_id_1 or "").strip(), (player_id_2 or "").strip()])
    return f"{a}+{b}"
