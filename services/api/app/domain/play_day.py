"""单打按轮次选人段重排比赛日；日期仍取比赛地当地日历。

正赛按该站规划天数自适应拆段，250/500 资格赛每轮固定一段。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.day_labels import is_qual_day
from app.domain.match_schedule import infer_match_round_label, is_qual_match_row
from app.domain.official_ladder import is_qual_round_label
from app.domain.venue_tz import (
    attach_venue_tz,
    remember_tournament_tz,
    schedule_date_for,
    tz_for_match,
)
from app.models import (
    DailyPick,
    DayResult,
    DoublesDailyPick,
    DoublesDayResult,
    DoublesEntry,
    Entry,
    Match,
    Tournament,
    TournamentDay,
)

# 测试里常用 start_at_ms=1/100 当排序键，不能当成真实赛程。
MIN_SCHEDULE_MS = 1_577_836_800_000  # 2020-01-01 UTC
_SHIFT_TEMP = 10_000
_QUAL_ROUND_RANK = {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4, "QUALIFY": 5, "QUAL": 5}


def schedule_ms(value: object) -> int:
    try:
        ms = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return ms if ms >= MIN_SCHEDULE_MS else 0


def _zone(tz: Optional[object]) -> timezone | ZoneInfo:
    if isinstance(tz, (ZoneInfo, timezone)):
        return tz
    if isinstance(tz, str) and tz:
        try:
            return ZoneInfo(tz)
        except Exception:  # noqa: BLE001
            pass
    return timezone.utc


def date_from_ms(value: object, tz: Optional[object] = None) -> Optional[date]:
    ms = schedule_ms(value)
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=_zone(tz)).date()


def date_from_unix(value: object, tz: Optional[object] = None) -> Optional[date]:
    try:
        unix = int(value or 0)
    except (TypeError, ValueError):
        return None
    if unix <= 0:
        return None
    # 丘网给的是秒；若误传毫秒则折算
    if unix >= MIN_SCHEDULE_MS:
        unix = unix // 1000
    if unix < MIN_SCHEDULE_MS // 1000:
        return None
    return datetime.fromtimestamp(unix, tz=_zone(tz)).date()


def match_play_date(m: object) -> Optional[date]:
    ms = schedule_ms(getattr(m, "start_at_ms", 0))
    tid = str(getattr(m, "tournament_id", "") or "")
    if ms and tid:
        scheduled = schedule_date_for(tid, ms // 1000)
        if scheduled:
            return scheduled
    raw = getattr(m, "play_date", None) or getattr(m, "match_date", None)
    if isinstance(raw, date):
        return raw
    return date_from_ms(ms, tz_for_match(m))


def qiu_play_date(m: object) -> Optional[date]:
    raw = getattr(m, "match_date", None)
    if isinstance(raw, date):
        return raw
    return date_from_unix(getattr(m, "start_at_unix", None), tz_for_match(m))


def match_is_qual(m: object) -> bool:
    if getattr(m, "is_qualifying", False):
        return True
    return is_qual_match_row(m)  # type: ignore[arg-type]


def _day_index_of(m: object) -> int:
    return int(getattr(m, "day_index", 0) or 0)


def _sort_matches(rows: Sequence) -> List:
    out = list(rows)
    out.sort(
        key=lambda m: (
            schedule_ms(getattr(m, "start_at_ms", 0)) or 10**15,
            str(getattr(m, "id", "") or ""),
        )
    )
    return out


def _qual_round_rank(label: str) -> int:
    up = (label or "").strip().upper()
    if up in _QUAL_ROUND_RANK:
        return _QUAL_ROUND_RANK[up]
    if up.startswith("Q") and len(up) >= 2 and up[1].isdigit():
        return int(up[1])
    return 9


def _stage_unique_attr(db: Session, rows: Sequence, attr: str, new_of) -> None:
    """先挪到临时序号，再写目标值，避免 SQLite 唯一约束在对调时失败。"""
    items = list(rows)
    finals = []
    changed = False
    for row in items:
        old = int(getattr(row, attr) or 0)
        new = new_of(row)
        target = old if new is None else int(new)
        finals.append((row, target))
        if old != target:
            changed = True
    if not changed:
        return
    for i, (row, _new) in enumerate(finals):
        setattr(row, attr, _SHIFT_TEMP + i + 1)
    db.flush()
    for row, new in finals:
        setattr(row, attr, new)
    db.flush()


def day_row_for_slate(
    days: Sequence[TournamentDay],
    slate: Sequence,
    focus: object,
) -> Optional[TournamentDay]:
    focus_date = match_play_date(focus)
    if focus_date:
        focus_qual = match_is_qual(focus)
        for d in days:
            if d.local_date == focus_date and is_qual_day(d) == focus_qual:
                return d
        for d in days:
            if d.local_date == focus_date:
                return d
    idx = _day_index_of(focus)
    return next((d for d in days if int(d.t) == idx), None)


def current_play_slate(
    matches: Sequence,
    days: Sequence[TournamentDay],
    focus: object,
) -> Tuple[List, Optional[TournamentDay]]:
    """当前选人表：有日期按当日，否则按单个 day_index。"""
    focus_date = match_play_date(focus)
    if focus_date:
        slate = []
        focus_day = _day_index_of(focus)
        for m in matches:
            played = match_play_date(m)
            if played == focus_date:
                slate.append(m)
            elif played is None and _day_index_of(m) == focus_day:
                slate.append(m)
    else:
        focus_day = _day_index_of(focus)
        same_day = [m for m in matches if _day_index_of(m) == focus_day]
        dated = [match_play_date(m) for m in same_day if match_play_date(m)]
        if dated:
            earliest = min(dated)
            slate = [
                m
                for m in same_day
                if match_play_date(m) in (None, earliest)
            ]
        else:
            slate = same_day
    slate = _sort_matches(slate)
    return slate, day_row_for_slate(days, slate, focus)


def focus_match_for_slate(rows: Sequence) -> Optional[object]:
    if not rows:
        return None
    unfinished = [m for m in rows if (getattr(m, "status", None) or "") != "finished"]
    pool = unfinished or list(rows)
    undated = [m for m in pool if match_play_date(m) is None]
    dated = [m for m in pool if match_play_date(m) is not None]
    if undated and dated:
        min_undated = min(_day_index_of(m) for m in undated)
        min_dated = min(_day_index_of(m) for m in dated)
        if min_undated <= min_dated:
            group = [m for m in undated if _day_index_of(m) == min_undated]
            return _sort_matches(group)[0]
    if dated:
        earliest = min(match_play_date(m) for m in dated)
        group = [m for m in dated if match_play_date(m) == earliest]
        return _sort_matches(group)[0]
    min_day = min(_day_index_of(m) for m in pool)
    group = [m for m in pool if _day_index_of(m) == min_day]
    return _sort_matches(group)[0]


def _days_for(db: Session, tournament_id: str) -> List[TournamentDay]:
    return list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )


def _singles_matches(db: Session, tournament_id: str) -> List[Match]:
    return [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id))
        if (m.discipline or "singles").lower() != "doubles"
    ]


def _doubles_matches(db: Session, tournament_id: str) -> List[Match]:
    return [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id))
        if (m.discipline or "").lower() == "doubles"
    ]


def _qual_round_of(m: Match) -> str:
    lab = infer_match_round_label(m, "")
    up = (lab or "").upper()
    if up in ("Q1", "Q2", "Q3", "Q4"):
        return up
    if is_qual_round_label(up):
        return up if up.startswith("Q") else "Q1"
    return "Q1"


def _main_round_of(m: Match, fallback: str = "R32") -> str:
    lab = infer_match_round_label(m, "")
    up = (lab or "").upper()
    if not up or is_qual_round_label(up):
        return fallback
    return up


def _shift_day_indices(db: Session, tournament_id: str, delta: int) -> None:
    if not delta:
        return
    days = _days_for(db, tournament_id)
    for d in days:
        d.t = int(d.t) + _SHIFT_TEMP
    db.flush()
    for d in days:
        d.t = int(d.t) - _SHIFT_TEMP + int(delta)

    def _bump(rows: Iterable, attr: str = "day_index") -> None:
        items = list(rows)
        for row in items:
            setattr(row, attr, int(getattr(row, attr) or 0) + _SHIFT_TEMP)
        db.flush()
        for row in items:
            setattr(row, attr, int(getattr(row, attr) or 0) - _SHIFT_TEMP + int(delta))

    _bump(db.scalars(select(Match).where(Match.tournament_id == tournament_id)))
    _bump(db.scalars(select(Entry).where(Entry.tournament_id == tournament_id)))
    entry_ids = [
        e.id for e in db.scalars(select(Entry).where(Entry.tournament_id == tournament_id))
    ]
    if entry_ids:
        _bump(db.scalars(select(DailyPick).where(DailyPick.entry_id.in_(entry_ids))))
        _bump(db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids))))
    doubles_ids = [
        e.id
        for e in db.scalars(select(DoublesEntry).where(DoublesEntry.tournament_id == tournament_id))
    ]
    if doubles_ids:
        _bump(
            db.scalars(
                select(DoublesDailyPick).where(DoublesDailyPick.doubles_entry_id.in_(doubles_ids))
            )
        )
        _bump(
            db.scalars(
                select(DoublesDayResult).where(DoublesDayResult.doubles_entry_id.in_(doubles_ids))
            )
        )
    db.flush()


def _next_points(prev_s: float, prev_p: float) -> Tuple[float, float]:
    return float(prev_s) + 1.0, float(prev_p) + 1.0


def _ensure_qual_days(db: Session, t: Tournament, matches: Sequence[Match]) -> None:
    days = _days_for(db, t.id)
    qual_matches = [m for m in matches if is_qual_match_row(m)]
    if not qual_matches:
        return
    if any(is_qual_day(d) for d in days):
        return
    rounds = sorted({_qual_round_of(m) for m in qual_matches})
    n = max(len(rounds), 1)
    if days:
        _shift_day_indices(db, t.id, n)
        days = _days_for(db, t.id)
    start = t.start_date or date.today()
    prev_s, prev_p = 0.0, 0.0
    for i, lab in enumerate(rounds, start=1):
        group = [m for m in qual_matches if _qual_round_of(m) == lab]
        dates = sorted({d for d in (match_play_date(m) for m in group) if d})
        local = dates[0] if dates else (start - timedelta(days=n - i + 1))
        prev_s, prev_p = _next_points(prev_s, prev_p)
        note = "资格赛日 · S0=0" if i == 1 else "资格赛日"
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=i,
                local_date=local,
                round_label=lab,
                s_points=prev_s,
                p_prize=prev_p,
                note=note,
            )
        )
        for m in group:
            m.day_index = i
    db.flush()
    t.days = len(_days_for(db, t.id))


def _track_days(days: Sequence[TournamentDay], *, qual: bool) -> List[TournamentDay]:
    return [d for d in days if is_qual_day(d) == bool(qual)]


def _find_track_day(
    days: Sequence[TournamentDay],
    *,
    local: date,
    qual: bool,
    round_label: str = "",
) -> Optional[TournamentDay]:
    hits = [
        d
        for d in days
        if d.local_date == local and is_qual_day(d) == bool(qual)
    ]
    if round_label:
        want = (round_label or "").upper()
        same = [
            d
            for d in hits
            if (d.round_label or "").upper() == want
            or (
                qual
                and _qual_round_rank(d.round_label) == _qual_round_rank(want)
            )
        ]
        if same:
            return same[0]
        return None
    return hits[0] if hits else None


def _sync_local_dates(days: Sequence[TournamentDay], matches: Sequence[Match]) -> None:
    by_day: Dict[int, List[Match]] = defaultdict(list)
    for m in matches:
        by_day[int(m.day_index or 0)].append(m)
    for d in days:
        group = [
            m
            for m in by_day.get(int(d.t), [])
            if is_qual_match_row(m) == is_qual_day(d)
        ]
        if is_qual_day(d):
            group = [
                m
                for m in group
                if _qual_round_rank(_qual_round_of(m)) == _qual_round_rank(d.round_label)
            ]
        dated = [match_play_date(m) for m in group if match_play_date(m)]
        uniq = sorted({x for x in dated if x})
        if len(uniq) == 1:
            d.local_date = uniq[0]


def _create_track_day(
    db: Session,
    t: Tournament,
    days: List[TournamentDay],
    *,
    local: date,
    qual: bool,
    round_label: str,
) -> TournamentDay:
    same_track = _track_days(days, qual=qual)
    insert_at = None
    for d in days:
        if d.local_date and d.local_date > local and is_qual_day(d) == bool(qual):
            insert_at = int(d.t)
            break
        if not qual and is_qual_day(d) is False and d.local_date and d.local_date > local:
            insert_at = int(d.t)
            break
    if insert_at is None:
        if qual:
            main_days = [d for d in days if not is_qual_day(d)]
            insert_at = int(main_days[0].t) if main_days else (max((int(d.t) for d in days), default=0) + 1)
        else:
            insert_at = max((int(d.t) for d in days), default=0) + 1
    # shift days at/after insert_at
    later = [d for d in days if int(d.t) >= insert_at]
    for d in later:
        d.t = int(d.t) + _SHIFT_TEMP
    db.flush()
    for d in later:
        d.t = int(d.t) - _SHIFT_TEMP + 1
    for m in db.scalars(select(Match).where(Match.tournament_id == t.id)):
        if int(m.day_index or 0) >= insert_at:
            m.day_index = int(m.day_index) + 1
    for e in db.scalars(select(Entry).where(Entry.tournament_id == t.id)):
        if int(e.day_index or 0) >= insert_at:
            e.day_index = int(e.day_index) + 1
    entry_ids = [e.id for e in db.scalars(select(Entry).where(Entry.tournament_id == t.id))]
    if entry_ids:
        picks = list(db.scalars(select(DailyPick).where(DailyPick.entry_id.in_(entry_ids))))
        results = list(db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids))))
        _stage_unique_attr(
            db,
            picks,
            "day_index",
            lambda p: int(p.day_index) + 1 if int(p.day_index or 0) >= insert_at else None,
        )
        _stage_unique_attr(
            db,
            results,
            "day_index",
            lambda r: int(r.day_index) + 1 if int(r.day_index or 0) >= insert_at else None,
        )
    prev = None
    for d in days:
        if int(d.t) < insert_at:
            prev = d
    s_points = float(prev.s_points) + 1.0 if prev else 1.0
    p_prize = float(prev.p_prize) + 1.0 if prev else 1.0
    if same_track:
        s_points = max(s_points, float(same_track[-1].s_points))
        p_prize = max(p_prize, float(same_track[-1].p_prize))
    row = TournamentDay(
        tournament_id=t.id,
        t=insert_at,
        local_date=local,
        round_label=round_label,
        s_points=s_points,
        p_prize=p_prize,
        note="日历比赛日",
    )
    db.add(row)
    db.flush()
    return row


def _reassign_dated_matches(db: Session, t: Tournament, matches: Sequence[Match]) -> None:
    days = _days_for(db, t.id)
    for m in matches:
        played = match_play_date(m)
        if not played:
            continue
        qual = is_qual_match_row(m)
        lab = _qual_round_of(m) if qual else _main_round_of(m)
        target = _find_track_day(days, local=played, qual=qual, round_label=lab)
        if target is None:
            same_round_days = []
            for d in days:
                if is_qual_day(d) != qual:
                    continue
                if qual and _qual_round_rank(d.round_label) == _qual_round_rank(lab):
                    same_round_days.append(d)
                elif (not qual) and (d.round_label or "").upper() == lab:
                    same_round_days.append(d)
            if len(same_round_days) == 1:
                cand = same_round_days[0]
                cand_dates = {
                    match_play_date(x)
                    for x in matches
                    if int(x.day_index or 0) == int(cand.t) and match_play_date(x)
                }
                if not cand_dates or cand_dates == {played}:
                    cand.local_date = played
                    target = cand
        if target is None:
            current = next((d for d in days if int(d.t) == int(m.day_index or 0)), None)
            same_day_dates = {
                match_play_date(x)
                for x in matches
                if int(x.day_index or 0) == int(m.day_index or 0) and match_play_date(x)
            }
            current_round = (current.round_label or "").upper() if current is not None else ""
            if qual:
                round_ok = (not current_round) or _qual_round_rank(current_round) == _qual_round_rank(
                    lab
                )
            else:
                round_ok = (not current_round) or current_round == lab
            if (
                current is not None
                and is_qual_day(current) == qual
                and round_ok
                and (not same_day_dates or same_day_dates == {played})
            ):
                current.local_date = played
                target = current
            else:
                lab = _qual_round_of(m) if qual else _main_round_of(m)
                target = _create_track_day(
                    db, t, days, local=played, qual=qual, round_label=lab
                )
                days = _days_for(db, t.id)
        if target is not None and int(m.day_index or 0) != int(target.t):
            m.day_index = int(target.t)
    db.flush()


def _reassign_undated_round_matches(db: Session, t: Tournament, matches: Sequence[Match]) -> None:
    """尚无开赛日的场次，若误落到其他轮次日，收回该轮唯一比赛日。"""
    days = _days_for(db, t.id)
    for m in matches:
        if match_play_date(m):
            continue
        qual = is_qual_match_row(m)
        lab = _qual_round_of(m) if qual else _main_round_of(m)
        same_round = []
        for d in days:
            if is_qual_day(d) != qual:
                continue
            if qual and _qual_round_rank(d.round_label) == _qual_round_rank(lab):
                same_round.append(d)
            elif (not qual) and (d.round_label or "").upper() == lab:
                same_round.append(d)
        if len(same_round) != 1:
            continue
        target = same_round[0]
        current = next((d for d in days if int(d.t) == int(m.day_index or 0)), None)
        wrong_day = (
            current is None
            or is_qual_day(current) != qual
            or (
                qual
                and _qual_round_rank(current.round_label) != _qual_round_rank(lab)
            )
            or ((not qual) and (current.round_label or "").upper() != lab)
        )
        if wrong_day:
            m.day_index = int(target.t)
    db.flush()


def _split_multi_date_days(db: Session, t: Tournament, matches: Sequence[Match]) -> None:
    days = _days_for(db, t.id)
    by_day: Dict[int, List[Match]] = defaultdict(list)
    for m in matches:
        by_day[int(m.day_index or 0)].append(m)
    for d in list(days):
        group = by_day.get(int(d.t), [])
        dates = sorted({match_play_date(m) for m in group if match_play_date(m)})
        if len(dates) <= 1:
            continue
        d.local_date = dates[0]
        for extra in dates[1:]:
            days = _days_for(db, t.id)
            target = _find_track_day(
                days,
                local=extra,
                qual=is_qual_day(d),
                round_label=d.round_label or "",
            )
            if target is None:
                lab = d.round_label or ("Q1" if is_qual_day(d) else "R32")
                target = _create_track_day(
                    db, t, days, local=extra, qual=is_qual_day(d), round_label=lab
                )
            for m in group:
                if match_play_date(m) == extra:
                    m.day_index = int(target.t)
        db.flush()


def _collapse_fully_dated_track(
    db: Session,
    t: Tournament,
    matches: Sequence[Match],
    *,
    qual: bool,
) -> None:
    track = [m for m in matches if is_qual_match_row(m) == bool(qual)]
    if not track or any(match_play_date(m) is None for m in track):
        return
    dates = sorted({match_play_date(m) for m in track if match_play_date(m)})
    if not dates:
        return
    days = _days_for(db, t.id)
    track_days = _track_days(days, qual=qual)
    # 按日期把该签表场次收到对应比赛日；多余的同签表日留给后续轮次或清空后删除
    for played in dates:
        days = _days_for(db, t.id)
        group = [m for m in track if match_play_date(m) == played]
        lab = (
            _qual_round_of(group[0])
            if qual
            else _main_round_of(group[0], track_days[0].round_label if track_days else "R32")
        )
        target = _find_track_day(days, local=played, qual=qual, round_label=lab)
        if target is None:
            lab = (
                _qual_round_of(group[0])
                if qual
                else _main_round_of(group[0], track_days[0].round_label if track_days else "R32")
            )
            target = _create_track_day(
                db, t, days, local=played, qual=qual, round_label=lab
            )
        else:
            rounds = sorted(
                {
                    (_qual_round_of(m) if qual else _main_round_of(m, target.round_label))
                    for m in group
                }
            )
            if rounds:
                target.round_label = rounds[0]
            target.local_date = played
        for m in group:
            m.day_index = int(target.t)
    db.flush()
    days = _days_for(db, t.id)
    used = {int(m.day_index or 0) for m in _singles_matches(db, t.id)}
    unused = [
        d
        for d in _track_days(days, qual=qual)
        if int(d.t) not in used
    ]
    if not unused:
        return
    # 从大到小删空日，并把后面的序号前移
    for d in sorted(unused, key=lambda x: int(x.t), reverse=True):
        gone = int(d.t)
        db.delete(d)
        db.flush()
        for later in _days_for(db, t.id):
            if int(later.t) > gone:
                later.t = int(later.t) + _SHIFT_TEMP
        db.flush()
        for later in _days_for(db, t.id):
            if int(later.t) > gone + _SHIFT_TEMP - 1:
                later.t = int(later.t) - _SHIFT_TEMP - 1
        for m in db.scalars(select(Match).where(Match.tournament_id == t.id)):
            if int(m.day_index or 0) > gone:
                m.day_index = int(m.day_index) - 1
        for e in db.scalars(select(Entry).where(Entry.tournament_id == t.id)):
            if int(e.day_index or 0) > gone:
                e.day_index = int(e.day_index) - 1
        entry_ids = [e.id for e in db.scalars(select(Entry).where(Entry.tournament_id == t.id))]
        if entry_ids:
            picks = list(db.scalars(select(DailyPick).where(DailyPick.entry_id.in_(entry_ids))))
            results = list(db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids))))
            _stage_unique_attr(
                db,
                picks,
                "day_index",
                lambda p: int(p.day_index) - 1 if int(p.day_index or 0) > gone else None,
            )
            _stage_unique_attr(
                db,
                results,
                "day_index",
                lambda r: int(r.day_index) - 1 if int(r.day_index or 0) > gone else None,
            )
        db.flush()
    t.days = len(_days_for(db, t.id))


def _align_doubles_days(db: Session, tournament_id: str) -> None:
    """双打按轮次/半区切段，不再按当地日历日。"""
    from app.domain.doubles_segments import assign_doubles_segments

    matches = _doubles_matches(db, tournament_id)
    if not matches:
        return
    day_map = assign_doubles_segments(matches)
    for m in matches:
        nxt = day_map.get(m.id)
        if nxt:
            m.day_index = int(nxt)
    db.flush()
    match_by_id = {m.id: m for m in matches}
    unfinished_days = sorted(
        {
            int(m.day_index)
            for m in matches
            if (m.status or "") != "finished" and m.day_index
        }
    )
    all_days = sorted({int(m.day_index) for m in matches if m.day_index})
    for de in db.scalars(select(DoublesEntry).where(DoublesEntry.tournament_id == tournament_id)):
        picks = list(
            db.scalars(
                select(DoublesDailyPick).where(DoublesDailyPick.doubles_entry_id == de.id)
            )
        )
        # 同一段若有重复选人，只保留最近一次
        by_target: Dict[int, DoublesDailyPick] = {}
        for p in picks:
            target = (
                int(match_by_id[p.main_match_id].day_index)
                if p.main_match_id in match_by_id
                else None
            )
            if target is None:
                continue
            prev = by_target.get(target)
            if prev is None or int(p.submitted_at_ms or 0) >= int(prev.submitted_at_ms or 0):
                if prev is not None:
                    db.delete(prev)
                by_target[target] = p
            else:
                db.delete(p)
        db.flush()
        picks = list(by_target.values())
        _stage_unique_attr(
            db,
            picks,
            "day_index",
            lambda p: (
                int(match_by_id[p.main_match_id].day_index)
                if p.main_match_id in match_by_id
                else None
            ),
        )
        results = list(
            db.scalars(
                select(DoublesDayResult).where(DoublesDayResult.doubles_entry_id == de.id)
            )
        )
        _stage_unique_attr(
            db,
            results,
            "day_index",
            lambda r: (
                int(match_by_id[r.effective_match_id].day_index)
                if r.effective_match_id and r.effective_match_id in match_by_id
                else None
            ),
        )
        settled = {
            int(r.day_index)
            for r in db.scalars(
                select(DoublesDayResult).where(DoublesDayResult.doubles_entry_id == de.id)
            )
            if (r.outcome or "") in ("survived", "eliminated", "revived")
        }
        if de.status == "paired" and de.play_status == "alive":
            pending_days = [d for d in (unfinished_days or all_days) if d not in settled]
            if pending_days:
                de.day_index = pending_days[0]
            elif all_days:
                de.day_index = all_days[-1]
        elif de.status != "paired":
            de.day_index = all_days[0] if all_days else 1
    from app.domain.doubles_segments import rebuild_doubles_segment_ladders

    rebuild_doubles_segment_ladders(db, tournament_id)


def _remap_singles_picks(db: Session, tournament_id: str) -> None:
    matches = {m.id: m for m in _singles_matches(db, tournament_id)}
    days = _days_for(db, tournament_id)
    day_ids = {int(d.t) for d in days}
    entries = list(db.scalars(select(Entry).where(Entry.tournament_id == tournament_id)))
    entry_ids = [e.id for e in entries]
    if entry_ids:
        all_picks = list(db.scalars(select(DailyPick).where(DailyPick.entry_id.in_(entry_ids))))
        all_results = list(db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids))))
        _stage_unique_attr(
            db,
            all_picks,
            "day_index",
            lambda p: int(matches[p.main_match_id].day_index) if p.main_match_id in matches else None,
        )
        _stage_unique_attr(
            db,
            all_results,
            "day_index",
            lambda r: (
                int(matches[r.effective_match_id].day_index)
                if r.effective_match_id and r.effective_match_id in matches
                else None
            ),
        )
    for e in entries:
        picks = list(db.scalars(select(DailyPick).where(DailyPick.entry_id == e.id)))
        results = list(db.scalars(select(DayResult).where(DayResult.entry_id == e.id)))
        if e.status != "alive":
            continue
        draw = (e.draw or "main").lower()
        pool_days = []
        for d in days:
            day_matches = [m for m in matches.values() if int(m.day_index or 0) == int(d.t)]
            if draw == "qual":
                if any(is_qual_match_row(m) for m in day_matches) or is_qual_day(d):
                    pool_days.append(int(d.t))
            else:
                if any(not is_qual_match_row(m) for m in day_matches) and not (
                    is_qual_day(d) and all(is_qual_match_row(m) for m in day_matches)
                ):
                    pool_days.append(int(d.t))
        if not pool_days:
            continue
        unfinished = [
            di
            for di in pool_days
            if any(
                int(m.day_index or 0) == di and (m.status or "") != "finished"
                for m in matches.values()
                if (draw == "qual" and is_qual_match_row(m))
                or (draw != "qual" and not is_qual_match_row(m))
            )
        ]
        settled = {int(r.day_index) for r in results}
        # 未结算的当前选人若已随场次改日，跟上
        open_picks = [p for p in picks if int(p.day_index) not in settled]
        if open_picks:
            latest = max(open_picks, key=lambda p: int(p.day_index))
            if latest.main_match_id in matches:
                e.day_index = int(matches[latest.main_match_id].day_index)
                continue
        # 当前日已不存在或不属于该签表时，才改到仍可结算的比赛日
        if int(e.day_index or 0) not in day_ids or int(e.day_index or 0) not in pool_days:
            e.day_index = unfinished[0] if unfinished else pool_days[0]
    db.flush()


def _refresh_tournament_ladders(t: Tournament, days: Sequence[TournamentDay]) -> None:
    import json
    import re

    ordered = sorted(days, key=lambda d: int(d.t))
    t.days = len(ordered)
    try:
        old_s = json.loads(t.score_ladder_json or "[]")
    except json.JSONDecodeError:
        old_s = []
    try:
        old_p = json.loads(t.prize_ladder_json or "[]")
    except json.JSONDecodeError:
        old_p = []
    s0 = float(old_s[0]) if old_s else 0.0
    p0 = float(old_p[0]) if old_p else 0.0
    if ordered:
        m = re.search(r"S0=(\d+(?:\.\d+)?)", ordered[0].note or "")
        if m:
            s0 = float(m.group(1))
    t.score_ladder_json = json.dumps([s0] + [float(d.s_points or 0) for d in ordered])
    t.prize_ladder_json = json.dumps([p0] + [float(d.p_prize or 0) for d in ordered])


def _apply_day_index_map(db: Session, tournament_id: str, mapping: Dict[int, int]) -> None:
    if not mapping or all(old == new for old, new in mapping.items()):
        return
    for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id)):
        old = int(m.day_index or 0)
        if old in mapping:
            m.day_index = mapping[old]
    for e in db.scalars(select(Entry).where(Entry.tournament_id == tournament_id)):
        old = int(e.day_index or 0)
        if old in mapping:
            e.day_index = mapping[old]
    entry_ids = [
        e.id for e in db.scalars(select(Entry).where(Entry.tournament_id == tournament_id))
    ]
    if entry_ids:
        picks = list(db.scalars(select(DailyPick).where(DailyPick.entry_id.in_(entry_ids))))
        results = list(db.scalars(select(DayResult).where(DayResult.entry_id.in_(entry_ids))))
        _stage_unique_attr(
            db,
            picks,
            "day_index",
            lambda p: mapping.get(int(p.day_index or 0)),
        )
        _stage_unique_attr(
            db,
            results,
            "day_index",
            lambda r: mapping.get(int(r.day_index or 0)),
        )
    db.flush()


def _reorder_days_for_tracks(db: Session, t: Tournament, matches: Sequence[Match]) -> None:
    """资格赛按 Q1→Q2 排在正赛前面；未出日程的正赛日保持原顺序。"""
    days = _days_for(db, t.id)
    if not days:
        return
    old_t = {id(d): int(d.t) for d in days}
    qual_days = [d for d in days if is_qual_day(d)]
    main_days = [d for d in days if not is_qual_day(d)]
    qual_days.sort(
        key=lambda d: (
            _qual_round_rank(d.round_label),
            d.local_date or date.max,
            old_t[id(d)],
        )
    )
    main_matches = [m for m in matches if not is_qual_match_row(m)]
    main_fully_dated = bool(main_matches) and all(match_play_date(m) for m in main_matches)
    if main_fully_dated:
        main_days.sort(key=lambda d: (d.local_date or date.max, old_t[id(d)]))
    else:
        main_days.sort(key=lambda d: old_t[id(d)])
    ordered = qual_days + main_days
    mapping = {old_t[id(d)]: i for i, d in enumerate(ordered, start=1)}
    if all(old_t[id(d)] == mapping[old_t[id(d)]] for d in days):
        return
    _stage_unique_attr(db, days, "t", lambda d: mapping[old_t[id(d)]])
    _apply_day_index_map(db, t.id, mapping)


def align_calendar_days(db: Session, tournament_id: str) -> dict:
    """把已有场次按单打选人段重排，并同步选人/结算序号。"""
    from app.domain.singles_segments import rebuild_singles_segment_schedule

    t = db.get(Tournament, tournament_id)
    if not t:
        return {"ok": False, "error": "赛事不存在"}
    tz = remember_tournament_tz(t)
    matches = _singles_matches(db, tournament_id)
    attach_venue_tz(matches, tz)
    attach_venue_tz(_doubles_matches(db, tournament_id), tz)
    if not matches:
        _align_doubles_days(db, tournament_id)
        return {"ok": True, "changed": False}
    rebuild_singles_segment_schedule(db, t.id)
    _remap_singles_picks(db, t.id)
    _align_doubles_days(db, t.id)
    db.flush()
    return {"ok": True, "days": t.days}
