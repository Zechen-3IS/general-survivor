"""双打选人按轮次切段：可打场次超过 8 才拆成上半区、下半区。"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.crawl.live_tennis_draw import ROUND_ORDER

_SLOT_RE = re.compile(r"-(Q\d+|R\d+|QF|SF|F)-(\d+)$", re.I)
_ROUND_IN_ID = re.compile(r"-(Q\d+|R\d+|QF|SF|F)-", re.I)
_BYE_NAMES = {"轮空", "BYE"}
_STATUS_HINTS = {"未开赛", "即将开始", "进行中", "已完赛", "已结束", "比赛中"}

ROUND_ZH = {
    "QF": "四分之一决赛",
    "SF": "半决赛",
    "F": "决赛",
}
_CN_ORDINAL = ("", "一", "二", "三", "四", "五", "六", "七")

DRAW_SIZE_FROM_ROUND = {
    "R128": 128,
    "R64": 64,
    "R32": 32,
    "R16": 16,
    "QF": 8,
    "SF": 4,
    "F": 2,
}


def _name_is_bye(name: object) -> bool:
    text = str(name or "").strip()
    return text in _BYE_NAMES or text.lower() == "bye"


def match_is_bye(m: object) -> bool:
    names = [
        getattr(m, "player_a_name", None),
        getattr(m, "player_b_name", None),
        getattr(m, "player_a_name_en", None),
        getattr(m, "player_b_name_en", None),
        getattr(m, "player_a2_name", None),
        getattr(m, "player_b2_name", None),
    ]
    return any(_name_is_bye(n) for n in names if n)


def match_id_of(m: object) -> str:
    return str(
        getattr(m, "competition_id", None)
        or getattr(m, "id", None)
        or ""
    )


def match_round_of(m: object) -> str:
    for raw in (
        getattr(m, "round_abbr", None),
        getattr(m, "start_hint", None),
        getattr(m, "round_label", None),
    ):
        lab = str(raw or "").strip().upper()
        if lab in ROUND_ORDER or lab in DRAW_SIZE_FROM_ROUND:
            return lab
        if lab and lab not in {s.upper() for s in _STATUS_HINTS}:
            if re.fullmatch(r"R\d+|QF|SF|F|Q\d+", lab):
                return lab
    mid = match_id_of(m)
    hit = _ROUND_IN_ID.search(mid)
    if hit:
        return hit.group(1).upper()
    return ""


def match_slot_of(m: object) -> int:
    raw = getattr(m, "slot", None)
    if raw is not None and str(raw).strip() != "":
        try:
            slot = int(raw)
            if slot >= 100000:
                slot = slot % 1000
            return slot
        except (TypeError, ValueError):
            pass
    hit = _SLOT_RE.search(match_id_of(m))
    if not hit:
        return 0
    slot = int(hit.group(2))
    if slot >= 100000:
        slot = slot % 1000
    return slot


def _round_sort_key(lab: str) -> Tuple[int, str]:
    up = (lab or "").upper()
    if up in ROUND_ORDER:
        return (0, f"{ROUND_ORDER.index(up):02d}")
    return (1, up)


def infer_doubles_draw_size(matches: Sequence[object]) -> int:
    rows = list(matches or [])
    if not rows:
        return 0
    rounds = [match_round_of(m) for m in rows if match_round_of(m)]
    first = ""
    for lab in ROUND_ORDER:
        if lab in rounds:
            first = lab
            break
    if not first and rounds:
        first = sorted(set(rounds), key=_round_sort_key)[0]
    sized = DRAW_SIZE_FROM_ROUND.get(first, 0)
    if sized:
        return sized
    first_rows = [m for m in rows if match_round_of(m) == first] if first else rows
    return max(2 * len(first_rows), 2)


def _opening_rounds(draw_size: int) -> List[str]:
    size = int(draw_size or 0)
    start = {
        128: "R128",
        64: "R64",
        32: "R32",
        16: "R16",
        8: "QF",
        4: "SF",
        2: "F",
    }.get(size)
    if start and start in ROUND_ORDER:
        return ROUND_ORDER[ROUND_ORDER.index(start) :]
    return list(ROUND_ORDER)


def round_display_name(round_label: str, *, draw_size: int = 0) -> str:
    lab = (round_label or "").strip().upper()
    if lab in ROUND_ZH:
        return ROUND_ZH[lab]
    opening = _opening_rounds(draw_size)
    if lab in opening:
        idx = opening.index(lab) + 1
        if 1 <= idx < len(_CN_ORDINAL):
            return f"第{_CN_ORDINAL[idx]}轮"
    return lab or "本轮"


def assign_doubles_segments(matches: Sequence[object]) -> Dict[str, int]:
    """返回 match-id → 选人段序号（从 1 起）。轮空场不进入选人池，但仍可用于判断签表。"""
    rows = [m for m in (matches or []) if match_id_of(m)]
    if not rows:
        return {}
    draw_size = infer_doubles_draw_size(rows)
    by_round: Dict[str, List[object]] = {}
    for m in rows:
        lab = match_round_of(m) or "R32"
        by_round.setdefault(lab, []).append(m)
    ordered_rounds = sorted(by_round, key=_round_sort_key)
    out: Dict[str, int] = {}
    day = 1
    half = max(int(draw_size) // 2, 1)
    for lab in ordered_rounds:
        group = by_round[lab]
        playable = [m for m in group if not match_is_bye(m)]
        if len(playable) > 8:
            upper = [m for m in playable if match_slot_of(m) < half]
            lower = [m for m in playable if match_slot_of(m) >= half]
            # 槽位缺失时按签表顺序对半切，仍先上后下
            if not upper or not lower:
                ordered = sorted(playable, key=lambda m: (match_slot_of(m), match_id_of(m)))
                mid = (len(ordered) + 1) // 2
                upper, lower = ordered[:mid], ordered[mid:]
            for m in upper:
                out[match_id_of(m)] = day
            day += 1
            for m in lower:
                out[match_id_of(m)] = day
            day += 1
        else:
            for m in playable:
                out[match_id_of(m)] = day
            day += 1
    return out


def segment_label_for_matches(
    segment_matches: Sequence[object],
    *,
    all_matches: Optional[Sequence[object]] = None,
) -> str:
    rows = list(segment_matches or [])
    if not rows:
        return ""
    pool = list(all_matches or rows)
    draw_size = infer_doubles_draw_size(pool)
    rnd = match_round_of(rows[0])
    name = round_display_name(rnd, draw_size=draw_size)
    same_round = [m for m in pool if match_round_of(m) == rnd and not match_is_bye(m)]
    if len(same_round) <= 8:
        return name
    half = max(draw_size // 2, 1)
    slots = [match_slot_of(m) for m in rows]
    if slots and max(slots) < half:
        return f"{name}上半区"
    if slots and min(slots) >= half:
        return f"{name}下半区"
    return name


def playable_matches(matches: Iterable[object]) -> List[object]:
    return [m for m in matches if not match_is_bye(m)]


def rebuild_doubles_segment_ladders(db, tournament_id: str) -> None:
    """按当前选人段重写双打积分/奖金梯；同一轮拆成两段时线性插值。"""
    import json

    from sqlalchemy import select

    from app.crawl.live_tennis_pap import RoundPrize
    from app.domain.official_ladder import build_day_ladder
    from app.domain.prize_pool import _pap_sections_from_event, event_for_tournament
    from app.models import Match, Tournament

    t = db.get(Tournament, tournament_id)
    if not t:
        return
    matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id))
        if (m.discipline or "").lower() == "doubles"
    ]
    if not matches:
        return
    by_day: Dict[int, List[object]] = {}
    for m in matches:
        by_day.setdefault(int(m.day_index or 0), []).append(m)
    days = [d for d in sorted(by_day) if d > 0]
    if not days:
        return
    day_rounds = []
    for d in days:
        rnd = match_round_of(by_day[d][0]) or "R32"
        local = None
        for m in by_day[d]:
            raw = getattr(m, "play_date", None)
            if raw:
                local = raw
                break
        day_rounds.append((rnd, local))

    ev = event_for_tournament(db, tournament_id)
    rows: List[RoundPrize] = []
    if ev:
        sections = _pap_sections_from_event(ev)
        key = "男双" if (t.tour or "").upper() == "ATP" else "女双"
        for row in sections.get(key) or []:
            if isinstance(row, dict):
                rows.append(
                    RoundPrize(
                        round=str(row.get("round") or ""),
                        points=float(row.get("points") or 0),
                        prize=float(row.get("prize") or 0),
                    )
                )
            else:
                rows.append(
                    RoundPrize(
                        round=str(getattr(row, "round", "") or ""),
                        points=float(getattr(row, "points", 0) or 0),
                        prize=float(getattr(row, "prize", 0) or 0),
                    )
                )
    if not rows:
        return
    start = t.start_date
    end = t.end_date or start
    try:
        ladder = build_day_ladder(
            rows,
            start_date=start,
            end_date=end,
            day_rounds=day_rounds,
        )
    except Exception:
        return
    t.doubles_score_ladder_json = json.dumps(ladder.score_ladder)
    t.doubles_prize_ladder_json = json.dumps(ladder.prize_ladder)
