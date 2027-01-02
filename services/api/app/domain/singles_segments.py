"""单打按轮次切段：正赛按规划天数自适应，250/500 资格赛每轮固定一段。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.crawl.live_tennis_draw import QUAL_ROUND_ORDER, ROUND_ORDER
from app.domain.doubles_segments import (
    DRAW_SIZE_FROM_ROUND,
    infer_doubles_draw_size,
    match_id_of,
    match_is_bye,
    match_round_of,
    match_slot_of,
    round_display_name,
)
from app.domain.match_schedule import is_qual_match_row
from app.domain.official_ladder import is_qual_round_label
from app.domain.registration import normalize_level

_MAIN_ORDER = list(ROUND_ORDER)
_QUAL_ORDER = list(QUAL_ROUND_ORDER)


def opens_qualifying(level: str) -> bool:
    return normalize_level(level) not in {"GS", "1000", "FINALS"}


def _round_key(lab: str) -> Tuple[int, str]:
    up = (lab or "").upper()
    if up in _QUAL_ORDER:
        return (0, f"{_QUAL_ORDER.index(up):02d}")
    if up in _MAIN_ORDER:
        return (1, f"{_MAIN_ORDER.index(up):02d}")
    return (2, up)


def infer_singles_draw_size(matches: Sequence[object]) -> int:
    rows = list(matches or [])
    if not rows:
        return 0
    rounds = [match_round_of(m) for m in rows if match_round_of(m)]
    first = ""
    for lab in _MAIN_ORDER:
        if lab in rounds:
            first = lab
            break
    sized = DRAW_SIZE_FROM_ROUND.get(first, 0)
    if sized:
        return sized
    return infer_doubles_draw_size(rows)


def _play_date(m: object) -> Optional[date]:
    from app.domain.play_day import match_play_date, qiu_play_date

    raw = getattr(m, "match_date", None)
    if isinstance(raw, date):
        return raw
    played = qiu_play_date(m)
    if played:
        return played
    return match_play_date(m)


def _first_main_round(draw_size: int) -> str:
    size = int(draw_size or 0)
    if size >= 128:
        return "R128"
    if size >= 64:
        return "R64"
    if size >= 32:
        return "R32"
    if size >= 16:
        return "R16"
    return "R32"


def match_round_label(m: object, *, draw_size: int = 0) -> str:
    lab = match_round_of(m)
    if lab:
        return lab
    from app.domain.match_schedule import infer_match_round_label

    inferred = infer_match_round_label(m, "")  # type: ignore[arg-type]
    up = (inferred or "").strip().upper()
    if up in _QUAL_ORDER or up in _MAIN_ORDER:
        return up
    hint = str(getattr(m, "start_hint", "") or getattr(m, "round_abbr", "") or "")
    first = _first_main_round(draw_size)
    second = {"R128": "R64", "R64": "R32", "R32": "R16", "R16": "QF"}.get(first, "R16")
    mapping = {
        "第一轮": first,
        "第二轮": second,
        "第三轮": second if first in {"R128", "R64"} else "QF",
        "第四轮": "R16" if first == "R128" else "QF",
        "资格赛第一轮": "Q1",
        "资格赛第1轮": "Q1",
        "资格赛第二轮": "Q2",
        "资格赛第2轮": "Q2",
        "资格赛第三轮": "Q3",
        "资格赛第3轮": "Q3",
    }
    if hint in mapping:
        return mapping[hint]
    if "¼" in hint or "1/4" in hint:
        return "QF"
    if "半决赛" in hint:
        return "SF"
    if hint == "决赛":
        return "F"
    return up


def _is_qual(m: object) -> bool:
    if bool(getattr(m, "is_qualifying", False)):
        return True
    rnd = match_round_of(m)
    if is_qual_round_label(rnd):
        return True
    try:
        return is_qual_match_row(m)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001
        return False


def _next_round(lab: str, rounds: Sequence[str]) -> str:
    if lab not in rounds:
        return ""
    i = list(rounds).index(lab)
    return rounds[i + 1] if i + 1 < len(rounds) else ""


def planned_days_for_round(
    round_matches: Sequence[object],
    *,
    next_round_matches: Sequence[object] = (),
    lock_one: bool = False,
) -> int:
    """规划比赛日数。首日只排 1–2 场仍算一天；末日 1–2 场且已开始下一轮算延期零头。"""
    if lock_one:
        return 1
    by_date: Dict[date, int] = defaultdict(int)
    undated = 0
    for m in round_matches:
        if match_is_bye(m):
            continue
        d = _play_date(m)
        if d is None:
            undated += 1
            continue
        by_date[d] += 1
    if not by_date or undated:
        return 0
    days = sorted(by_date)
    if len(days) >= 2 and next_round_matches:
        last = days[-1]
        last_n = by_date[last]
        next_on_last = any(_play_date(m) == last for m in next_round_matches if not match_is_bye(m))
        if last_n <= 2 and next_on_last:
            days = days[:-1]
    return max(len(days), 1)


def fallback_main_segments(draw_size: int, round_label: str, *, level: str) -> int:
    lab = (round_label or "").upper()
    lv = normalize_level(level)
    size = int(draw_size or 0)
    if lab in {"SF", "F"}:
        return 1
    if lv == "GS":
        if lab == "R128":
            return 3
        if lab in {"R64", "R32", "R16", "QF"}:
            return 2
        return 1
    if size >= 128:
        if lab in {"R128", "R64", "R32"}:
            return 2
        return 1
    if size >= 64:
        if lab in {"R64", "R32"}:
            return 2
        return 1
    if lab in {"R32", "R16"}:
        return 2
    return 1


def segment_count_for_round(
    *,
    level: str,
    round_label: str,
    planned_days: int,
    draw_size: int,
    qualifying: bool,
) -> int:
    lab = (round_label or "").upper()
    if qualifying:
        return 1
    if lab in {"SF", "F"}:
        return 1
    planned = int(planned_days or 0)
    if planned <= 0:
        n = fallback_main_segments(draw_size, lab, level=level)
    else:
        n = 1 if planned <= 1 else planned
    cap = 3 if normalize_level(level) == "GS" and lab == "R128" else 2
    return max(1, min(n, cap))


def _split_groups(playable: Sequence[object], n: int) -> List[List[object]]:
    ordered = sorted(playable, key=lambda m: (match_slot_of(m), match_id_of(m)))
    count = len(ordered)
    segs = max(1, min(int(n or 1), count or 1))
    if segs <= 1 or count <= 1:
        return [list(ordered)]
    base, extra = divmod(count, segs)
    groups: List[List[object]] = []
    i = 0
    for s in range(segs):
        take = base + (1 if s < extra else 0)
        groups.append(ordered[i : i + take])
        i += take
    return [g for g in groups if g]


def assign_singles_segments(
    matches: Sequence[object],
    *,
    level: str = "250",
    include_qualifying: Optional[bool] = None,
) -> Dict[str, int]:
    """返回 match-id → 选人段序号（从 1 起）。资格赛在前，正赛在后。"""
    rows = [m for m in (matches or []) if match_id_of(m)]
    if not rows:
        return {}
    use_qual = opens_qualifying(level) if include_qualifying is None else bool(include_qualifying)
    qual_rows = [m for m in rows if _is_qual(m)]
    main_rows = [m for m in rows if not _is_qual(m)]
    out: Dict[str, int] = {}
    day = 1
    if use_qual and qual_rows:
        day = _assign_track(qual_rows, out, day, level=level, qualifying=True)
    if main_rows:
        _assign_track(main_rows, out, day, level=level, qualifying=False)
    return out


def _assign_track(
    rows: Sequence[object],
    out: Dict[str, int],
    start_day: int,
    *,
    level: str,
    qualifying: bool,
) -> int:
    draw_size = infer_singles_draw_size(rows)
    by_round: Dict[str, List[object]] = defaultdict(list)
    for m in rows:
        lab = match_round_label(m, draw_size=draw_size) or ("Q1" if qualifying else "R32")
        by_round[lab].append(m)
    ordered = sorted(by_round, key=_round_key)
    day = int(start_day)
    for i, lab in enumerate(ordered):
        group = by_round[lab]
        playable = [m for m in group if not match_is_bye(m)]
        nxt = ordered[i + 1] if i + 1 < len(ordered) else ""
        next_matches = by_round.get(nxt, [])
        planned = planned_days_for_round(
            playable,
            next_round_matches=next_matches,
            lock_one=qualifying or lab in {"SF", "F"},
        )
        n = segment_count_for_round(
            level=level,
            round_label=lab,
            planned_days=planned,
            draw_size=draw_size,
            qualifying=qualifying,
        )
        groups = _split_groups(playable, n) if playable else []
        if not groups:
            continue
        for chunk in groups:
            for m in chunk:
                out[match_id_of(m)] = day
            day += 1
        for m in group:
            if match_id_of(m) not in out:
                out[match_id_of(m)] = max(day - 1, start_day)
    return day


def segment_label_for_matches(
    segment_matches: Sequence[object],
    *,
    all_matches: Optional[Sequence[object]] = None,
    level: str = "250",
) -> str:
    rows = list(segment_matches or [])
    if not rows:
        return ""
    pool = list(all_matches or rows)
    qualifying = _is_qual(rows[0])
    draw_size = infer_singles_draw_size([m for m in pool if _is_qual(m) == qualifying] or pool)
    rnd = match_round_label(rows[0], draw_size=draw_size)
    name = round_display_name(rnd, draw_size=draw_size)
    if qualifying:
        qn = rnd[1:] if rnd.startswith("Q") and rnd[1:].isdigit() else ""
        name = f"资格赛第{qn}轮" if qn else "资格赛"
        return name
    same = [
        m
        for m in pool
        if match_round_label(m, draw_size=draw_size) == rnd and not match_is_bye(m) and not _is_qual(m)
    ]
    day_ids = sorted({int(getattr(m, "day_index", 0) or 0) for m in same if getattr(m, "day_index", None)})
    if len(day_ids) <= 1:
        return name
    this_day = int(getattr(rows[0], "day_index", 0) or 0)
    if this_day and this_day in day_ids:
        idx = day_ids.index(this_day) + 1
        if len(day_ids) == 2:
            return f"{name}{'上半区' if idx == 1 else '下半区'}"
        return f"{name}第{idx}段"
    return name


def segment_open_date(matches: Sequence[object]) -> Optional[date]:
    dates = sorted({d for d in (_play_date(m) for m in matches) if d})
    return dates[0] if dates else None


def first_main_day_index(day_map: Dict[str, int], matches: Sequence[object]) -> int:
    vals = [
        int(day_map[match_id_of(m)])
        for m in matches
        if match_id_of(m) in day_map and not _is_qual(m)
    ]
    return min(vals) if vals else 1


def rebuild_singles_segment_schedule(db, tournament_id: str) -> None:
    """按当前选人段重写单打开赛日、积分梯与奖金梯。"""
    import json

    from sqlalchemy import delete, select

    from app.crawl.live_tennis_pap import RoundPrize
    from app.domain.official_ladder import build_day_ladder
    from app.domain.prize_pool import _pap_sections_from_event, event_for_tournament
    from app.models import Match, Tournament, TournamentDay

    t = db.get(Tournament, tournament_id)
    if not t:
        return
    matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id))
        if (m.discipline or "singles").lower() != "doubles"
    ]
    if not matches:
        return
    stale_before = list(db.scalars(select(TournamentDay).where(TournamentDay.tournament_id == t.id)))
    prev_dates = [d.local_date for d in sorted(stale_before, key=lambda row: int(row.t))]

    day_map = assign_singles_segments(matches, level=t.level or "250")
    use_qual = opens_qualifying(t.level or "")
    for m in matches:
        nxt = day_map.get(m.id)
        if nxt:
            m.day_index = int(nxt)
        elif not use_qual and _is_qual(m):
            m.day_index = 0
    db.flush()

    by_day: Dict[int, List[object]] = defaultdict(list)
    for m in matches:
        if int(m.day_index or 0) > 0:
            by_day[int(m.day_index)].append(m)
    days = [d for d in sorted(by_day) if d > 0]
    if not days:
        return

    day_rounds = []
    notes = {}
    last_local = None
    for i, d in enumerate(days):
        group = by_day[d]
        rnd = match_round_label(group[0], draw_size=infer_singles_draw_size(matches)) or "R32"
        local = segment_open_date(group)
        if local is None:
            if i < len(prev_dates):
                local = prev_dates[i]
            if local is None and prev_dates:
                local = prev_dates[-1]
            if local is None:
                local = t.start_date
            if last_local and local and local < last_local:
                local = last_local
        last_local = local or last_local
        day_rounds.append((rnd, local))
        notes[d] = segment_label_for_matches(group, all_matches=matches, level=t.level or "250")

    ev = event_for_tournament(db, tournament_id)
    rows: List[RoundPrize] = []
    if ev:
        sections = _pap_sections_from_event(ev)
        tour_u = (t.tour or "").upper()
        keys = ["男单", "男单Q"] if tour_u == "ATP" else ["女单", "女单Q"]
        if not opens_qualifying(t.level or ""):
            keys = keys[:1]
        for key in keys:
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

    ladder_days = []
    score_ladder = [0.0]
    prize_ladder = [0.0]
    if rows:
        try:
            ladder = build_day_ladder(
                rows,
                start_date=t.start_date,
                end_date=t.end_date or t.start_date,
                day_rounds=day_rounds,
            )
            if len(ladder.days) == len(days):
                ladder_days = list(ladder.days)
                score_ladder = list(ladder.score_ladder)
                prize_ladder = list(ladder.prize_ladder)
        except Exception:
            ladder_days = []

    stale = list(db.scalars(select(TournamentDay).where(TournamentDay.tournament_id == t.id)))
    stale_scores = [
        (int(d.t), float(d.s_points or 0), float(d.p_prize or 0), d.note or "")
        for d in sorted(stale, key=lambda row: int(row.t))
    ]
    db.execute(delete(TournamentDay).where(TournamentDay.tournament_id == t.id))
    db.flush()
    for row in stale:
        try:
            db.expunge(row)
        except Exception:  # noqa: BLE001
            pass
    try:
        t.day_rows.clear()
    except Exception:  # noqa: BLE001
        db.expire(t, ["day_rows"])

    for i, d in enumerate(days):
        rnd, local = day_rounds[i]
        if ladder_days:
            s_points = float(ladder_days[i].s_points)
            p_prize = float(ladder_days[i].p_prize)
            note = notes.get(d, "") or ladder_days[i].note
        elif len(stale_scores) == len(days):
            s_points = stale_scores[i][1]
            p_prize = stale_scores[i][2]
            note = notes.get(d, "") or stale_scores[i][3]
            score_ladder.append(s_points)
            prize_ladder.append(p_prize)
        else:
            s_points = float(i + 1)
            p_prize = float(i + 1)
            note = notes.get(d, "")
            score_ladder.append(s_points)
            prize_ladder.append(p_prize)
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=d,
                local_date=local or t.start_date,
                round_label=rnd,
                s_points=s_points,
                p_prize=p_prize,
                note=note or notes.get(d, ""),
            )
        )
    t.days = len(days)
    t.score_ladder_json = json.dumps(score_ladder)
    t.prize_ladder_json = json.dumps(prize_ladder)
    db.flush()
