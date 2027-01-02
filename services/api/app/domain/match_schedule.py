"""比赛日序号：资格赛与正赛分轨，避免正赛第一天被标成 D3。"""

from __future__ import annotations

from typing import List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.day_labels import is_qual_day
from app.domain.official_ladder import is_qual_round_label
from app.models import Match, TournamentDay


def is_qual_match_row(m: Match) -> bool:
    hint = (getattr(m, "start_hint", None) or "").strip()
    if hint.startswith("资格赛"):
        return True
    if is_qual_round_label(hint):
        return True
    mid = (getattr(m, "id", None) or "").upper()
    return "-QS-" in mid or "-PS-" in mid


_QUAL_HINT_ROUNDS = {
    "资格赛第一轮": "Q1",
    "资格赛第1轮": "Q1",
    "资格赛第二轮": "Q2",
    "资格赛第2轮": "Q2",
    "资格赛第三轮": "Q3",
    "资格赛第3轮": "Q3",
    "资格赛第四轮": "Q4",
    "资格赛第4轮": "Q4",
}


def infer_match_round_label(m: Match, fallback: str = "") -> str:
    hint = (getattr(m, "start_hint", None) or "").strip()
    if hint in _QUAL_HINT_ROUNDS:
        return _QUAL_HINT_ROUNDS[hint]
    up = hint.upper()
    if up in ("Q1", "Q2", "Q3", "Q4"):
        return up
    if is_qual_round_label(hint):
        return up or "Q1"
    fb = (fallback or "").strip()
    if fb and not fb.upper().startswith("D"):
        return fb
    if hint and hint not in ("未开赛", "即将开始"):
        return hint
    return fb


def entry_can_pick_match(entry_draw: str, match: Match, *, day_is_qual: bool = False) -> bool:
    """资格赛场次仅资格赛选手可选用；正赛场次正赛与晋级资格赛选手均可选。"""
    draw = (entry_draw or "main").lower()
    is_q = is_qual_match_row(match) or bool(day_is_qual)
    if is_q:
        return draw == "qual"
    return draw in ("main", "qual", "")


def filter_pick_matches_for_draw(
    matches: Sequence[Match],
    *,
    entry_draw: str,
    day_is_qual: bool = False,
) -> List[Match]:
    return [
        m
        for m in matches
        if entry_can_pick_match(entry_draw, m, day_is_qual=day_is_qual)
    ]


def qualifying_matches_unfinished(matches: Sequence[Match]) -> bool:
    quals = [m for m in matches if is_qual_match_row(m)]
    return bool(quals) and any((getattr(m, "status", None) or "") != "finished" for m in quals)


def matches_for_entry_on_day(
    matches: Sequence[Match],
    *,
    entry_draw: str,
    day_index: int,
    day_is_qual: bool = False,
) -> List[Match]:
    """同一比赛日里，正赛与资格赛场次分给对应签位。

    资格赛未结束时，资格赛选手只看当天资格赛；正赛选手只看当天正赛。
    资格赛全部结束后，资格赛签位改看当天正赛。
    """
    rows = [
        m
        for m in matches
        if int(getattr(m, "day_index", 0) or 0) == int(day_index)
        and (getattr(m, "discipline", None) or "singles").lower() != "doubles"
    ]
    draw = (entry_draw or "main").lower()
    qual_on_day = [m for m in rows if is_qual_match_row(m) or bool(day_is_qual)]
    main_on_day = [m for m in rows if m not in qual_on_day]
    if draw != "qual":
        return main_on_day
    if qual_on_day:
        return qual_on_day
    if qualifying_matches_unfinished(matches):
        return []
    return main_on_day


def _matches_for_tournament(db: Session, tournament_id: str) -> List[Match]:
    rows = list(db.scalars(select(Match).where(Match.tournament_id == tournament_id)))
    # 单打日池：排除双打场次
    return [m for m in rows if (m.discipline or "singles").lower() != "doubles"]


def _days_for_tournament(db: Session, tournament_id: str) -> List[TournamentDay]:
    return list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )


def day_has_draw_pool(
    db: Session,
    tournament_id: str,
    day_index: int,
    *,
    draw: str = "main",
) -> bool:
    """该日是否有对应签表（资格赛/正赛）可选场次。"""
    draw_u = (draw or "main").lower()
    matches = [m for m in _matches_for_tournament(db, tournament_id) if int(m.day_index) == int(day_index)]
    if not matches:
        return False
    day_row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == tournament_id,
            TournamentDay.t == day_index,
        )
    )
    day_is_qual = bool(day_row and is_qual_day(day_row))
    has_qual = any(is_qual_match_row(m) for m in matches)
    has_main = any(not is_qual_match_row(m) for m in matches)
    if draw_u == "qual":
        return day_is_qual or has_qual
    # main：跳过纯资格赛日
    if day_is_qual and has_qual and not has_main:
        return False
    return has_main or (not day_is_qual and bool(matches))


def first_day_index_for_draw(
    db: Session,
    tournament_id: str,
    *,
    draw: str = "main",
) -> int:
    """报名/重放起点：正赛从第一个正赛日（展示 D1）起算。"""
    days = _days_for_tournament(db, tournament_id)
    draw_u = (draw or "main").lower()
    for d in days:
        if draw_u == "qual" and is_qual_day(d):
            return int(d.t)
        if draw_u != "qual" and not is_qual_day(d):
            return int(d.t)

    match_days = sorted(
        {int(m.day_index) for m in _matches_for_tournament(db, tournament_id) if m.day_index}
    )
    for di in match_days:
        if day_has_draw_pool(db, tournament_id, di, draw=draw_u):
            return di
    # 正赛日尚未生成时，不要把正赛签落到资格赛日
    if draw_u != "qual" and days:
        return max(int(d.t) for d in days) + 1
    return match_days[0] if match_days else 1


def next_day_index_for_draw(
    db: Session,
    tournament_id: str,
    after_day: int,
    *,
    draw: str = "main",
) -> Optional[int]:
    """推进到下一可选日（正赛跳过纯资格赛日）。"""
    match_days = sorted(
        {
            int(m.day_index)
            for m in _matches_for_tournament(db, tournament_id)
            if m.day_index and int(m.day_index) > int(after_day)
        }
    )
    for di in match_days:
        if day_has_draw_pool(db, tournament_id, di, draw=draw):
            return di
    return None


def schedule_needs_qual_realign(
    days: Sequence[TournamentDay],
    qiu_matches: Sequence[object],
) -> bool:
    """签表含资格赛但 tournament_days 未单独列出 Q 轮时需重建日程。"""
    has_qual_match = any(getattr(m, "is_qualifying", False) for m in qiu_matches)
    if not has_qual_match:
        return False
    has_qual_day = any(is_qual_round_label(d.round_label or "") for d in days)
    return not has_qual_day
