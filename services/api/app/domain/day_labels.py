"""比赛日展示标签：正赛第一天为 D1，资格赛单独标记。

内部 TournamentDay.t / Match.day_index 仍为全站连续序号（含资格赛）；
对外展示用 dayLabel，避免把资格赛日叫成 D1。
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Union

from app.domain.official_ladder import is_qual_round_label
from app.models import TournamentDay

DayLike = Union[TournamentDay, Mapping]


def _round_of(day: DayLike) -> str:
    if isinstance(day, Mapping):
        return str(day.get("round_label") or day.get("roundLabel") or "")
    return str(getattr(day, "round_label", "") or "")


def _t_of(day: DayLike) -> int:
    if isinstance(day, Mapping):
        return int(day.get("t") or day.get("dayIndex") or 0)
    return int(getattr(day, "t", 0) or 0)


def is_qual_day(day: DayLike) -> bool:
    return is_qual_round_label(_round_of(day))


def build_day_label_map(days: Sequence[DayLike]) -> Dict[int, str]:
    """t -> 展示标签。资格赛：资格赛Q1 / 资格赛1；正赛：D1、D2…"""
    ordered = sorted(days, key=_t_of)
    labels: Dict[int, str] = {}
    main_n = 0
    qual_n = 0
    for day in ordered:
        t = _t_of(day)
        if t <= 0:
            continue
        lab = (_round_of(day) or "").strip().upper()
        if is_qual_round_label(lab):
            qual_n += 1
            if lab in ("Q1", "Q2", "Q3", "Q4"):
                labels[t] = f"资格赛{lab}"
            elif lab in ("QUALIFY", "QUAL"):
                labels[t] = "资格赛晋级轮"
            else:
                labels[t] = f"资格赛{qual_n}"
        else:
            main_n += 1
            labels[t] = f"D{main_n}"
    return labels


def day_label_for(days: Sequence[DayLike], t: int) -> str:
    return build_day_label_map(days).get(int(t), f"D{int(t)}")


def annotate_day_rows(days: Sequence[DayLike]) -> List[dict]:
    """给日序列加上 dayLabel / isQualifying / mainDayIndex。"""
    labels = build_day_label_map(days)
    ordered = sorted(days, key=_t_of)
    main_n = 0
    out: List[dict] = []
    for day in ordered:
        t = _t_of(day)
        qual = is_qual_day(day)
        main_idx = None
        if not qual:
            main_n += 1
            main_idx = main_n
        out.append(
            {
                "t": t,
                "dayIndex": t,
                "dayLabel": labels.get(t, f"D{t}"),
                "isQualifying": qual,
                "mainDayIndex": main_idx,
                "roundLabel": _round_of(day),
            }
        )
    return out
