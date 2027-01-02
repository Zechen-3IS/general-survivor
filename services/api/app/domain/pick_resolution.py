"""主选/备选生效判定：退赛、第一盘退赛、换对手。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

from app.models import DailyPick, DoublesDailyPick, Match


_WO_RE = re.compile(r"\b(w\s*/\s*o|wo|walkover)\b", re.I)
_RET_RE = re.compile(r"(ret(?:irement|ired)?|退赛|退)", re.I)
_SET_SCORE_RE = re.compile(r"(\d+)\s*[-–]\s*(\d+)")


def score_is_walkover(score_text: str) -> bool:
    return bool(_WO_RE.search(score_text or ""))


def score_has_retirement(score_text: str) -> bool:
    s = score_text or ""
    if score_is_walkover(s):
        return False
    return bool(_RET_RE.search(s))


def completed_sets_before_stop(score_text: str) -> int:
    """退赛/未完赛前已完整结束的盘数（两边都 ≥6 且差 ≥2，或抢七 7-6）。"""
    s = score_text or ""
    s = _RET_RE.sub(" ", s)
    s = _WO_RE.sub(" ", s)
    n = 0
    for a_s, b_s in _SET_SCORE_RE.findall(s):
        a, b = int(a_s), int(b_s)
        hi, lo = max(a, b), min(a, b)
        if hi >= 6 and (hi - lo >= 2 or (hi == 7 and lo == 6)):
            n += 1
        else:
            # 未完成的盘（如 2-0 ret）不计入
            break
    return n


def opponent_player_id(match: Match, my_player_id: str) -> Optional[str]:
    if not match or not my_player_id:
        return None
    if match.player_a_id == my_player_id:
        return match.player_b_id or None
    if match.player_b_id == my_player_id:
        return match.player_a_id or None
    return None


def opponent_team_id(match: Match, my_team_id: str) -> Optional[str]:
    if not match or not my_team_id:
        return None
    if match.team_a_id == my_team_id:
        return match.team_b_id or None
    if match.team_b_id == my_team_id:
        return match.team_a_id or None
    return None


def player_in_match(match: Match, player_id: str) -> bool:
    if not match or not player_id:
        return False
    return player_id in (
        match.player_a_id,
        match.player_b_id,
        match.player_a2_id or "",
        match.player_b2_id or "",
    )


def team_in_match(match: Match, team_id: str) -> bool:
    if not match or not team_id:
        return False
    return team_id in (match.team_a_id or "", match.team_b_id or "")


@dataclass(frozen=True)
class EffectiveSinglesPick:
    match: Match
    player_id: str
    used_alt: bool
    reason: str


@dataclass(frozen=True)
class EffectiveDoublesPick:
    match: Match
    team_id: str
    used_alt: bool
    reason: str


def _main_retired_early(match: Match, main_player_id: str) -> bool:
    """主选赛前退赛 / 第一盘内退赛 → 应启动备选。"""
    if not match or match.status != "finished":
        return False
    winner = match.winner_player_id or ""
    if winner == main_player_id:
        return False
    score = match.score_text or ""
    # 对手 walkover 晋级 = 主选未打或弃权给对手 → 视为主选赛前退出
    if score_is_walkover(score) and winner and winner != main_player_id:
        return True
    if score_has_retirement(score):
        # 有退赛标记：若主选不是胜者，且完成盘数 < 1，视为第一盘内退赛
        if completed_sets_before_stop(score) < 1:
            return True
    # 无比分但已完赛且主选落败：无法区分正常输球，不当退赛
    return False


def _main_team_retired_early(match: Match, main_team_id: str) -> bool:
    if not match or match.status != "finished":
        return False
    winner = match.winner_team_id or ""
    if not winner and match.winner_player_id:
        wid = match.winner_player_id
        if wid in (match.player_a_id, match.player_a2_id):
            winner = match.team_a_id or ""
        elif wid in (match.player_b_id, match.player_b2_id):
            winner = match.team_b_id or ""
    if winner == main_team_id:
        return False
    score = match.score_text or ""
    if score_is_walkover(score) and winner and winner != main_team_id:
        return True
    if score_has_retirement(score) and completed_sets_before_stop(score) < 1:
        return True
    return False


def resolve_singles_effective(
    pick: DailyPick,
    main_match: Match,
    alt_match: Optional[Match],
) -> Tuple[Optional[EffectiveSinglesPick], Optional[str]]:
    """返回 (生效选择, pending 原因)。pending 时第一项为 None。"""
    if not main_match:
        return None, "主选场次不存在"
    main_pid = pick.main_player_id
    alt_pid = pick.alt_player_id
    has_alt = bool(alt_pid and pick.alt_match_id and alt_match)

    opp_changed = False
    snap = getattr(pick, "main_opponent_id", None)
    if snap:
        cur = opponent_player_id(main_match, main_pid)
        if cur and cur != snap:
            opp_changed = True

    use_alt = False
    reason = "主选"

    if opp_changed and pick.use_alt_on_opponent_change and has_alt:
        use_alt = True
        reason = "对手更换，启用备选"
    elif main_match.status == "finished" and _main_retired_early(main_match, main_pid):
        if has_alt:
            use_alt = True
            reason = "主选退赛/第一盘退赛，启用备选"
        else:
            # 无备选：按主选落败结算（等主选场完赛信号已具备）
            pass

    if use_alt:
        if not alt_match:
            return None, "备选场次不存在"
        if alt_match.status != "finished" or not alt_match.winner_player_id:
            return None, "备选比赛尚未完赛"
        if not player_in_match(alt_match, alt_pid or ""):
            return None, "备选球员不在场次中"
        return (
            EffectiveSinglesPick(
                match=alt_match, player_id=alt_pid or "", used_alt=True, reason=reason
            ),
            None,
        )

    if main_match.status != "finished" or not main_match.winner_player_id:
        return None, "主选比赛尚未完赛"
    return (
        EffectiveSinglesPick(
            match=main_match, player_id=main_pid, used_alt=False, reason=reason
        ),
        None,
    )


def resolve_doubles_effective(
    pick: DoublesDailyPick,
    main_match: Match,
    alt_match: Optional[Match],
) -> Tuple[Optional[EffectiveDoublesPick], Optional[str]]:
    if not main_match:
        return None, "主选双打场次不存在"
    main_tid = pick.main_team_id
    alt_tid = pick.alt_team_id
    has_alt = bool(alt_tid and pick.alt_match_id and alt_match)

    opp_changed = False
    snap = getattr(pick, "main_opponent_team_id", None)
    if snap:
        cur = opponent_team_id(main_match, main_tid)
        if cur and cur != snap:
            opp_changed = True

    use_alt = False
    reason = "主选"

    if opp_changed and pick.use_alt_on_opponent_change and has_alt:
        use_alt = True
        reason = "对手更换，启用备选"
    elif main_match.status == "finished" and _main_team_retired_early(main_match, main_tid):
        if has_alt:
            use_alt = True
            reason = "主选退赛/第一盘退赛，启用备选"

    if use_alt:
        if not alt_match:
            return None, "备选场次不存在"
        winner = alt_match.winner_team_id or ""
        if alt_match.status != "finished" or not (winner or alt_match.winner_player_id):
            return None, "备选双打尚未完赛"
        if not team_in_match(alt_match, alt_tid or ""):
            return None, "备选组合不在场次中"
        return (
            EffectiveDoublesPick(
                match=alt_match, team_id=alt_tid or "", used_alt=True, reason=reason
            ),
            None,
        )

    winner = main_match.winner_team_id or ""
    if main_match.status != "finished" or not (winner or main_match.winner_player_id):
        return None, "主选双打尚未完赛"
    return (
        EffectiveDoublesPick(
            match=main_match, team_id=main_tid, used_alt=False, reason=reason
        ),
        None,
    )
