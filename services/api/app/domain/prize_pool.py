"""按丘网累计奖金的相邻档差额，计算每一轮奖池。"""

from __future__ import annotations

import json
from typing import Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.official_ladder import (
    PLAY_ORDER,
    is_qual_round_label,
    to_game_prize,
)
from app.domain.sim_season import sim_tournament_id
from app.models import DayResult, DoublesDayResult, DoublesEntry, Entry, SeasonEvent, Tournament, TournamentDay


def _norm_round(label: str) -> str:
    lab = (label or "").strip().upper()
    aliases = {
        "QUALIFY": "QUALIFY",
        "QUAL": "QUALIFY",
        "QTR": "QF",
        "R1": "",
        "R2": "",
        "R3": "",
        "R4": "",
    }
    if lab in aliases and aliases[lab]:
        return aliases[lab]
    if lab.startswith("D") and lab[1:].isdigit():
        return ""
    return lab


def pap_prize_map(sections: dict, *, tour: str, discipline: str = "singles") -> Dict[str, float]:
    tour_u = (tour or "ATP").upper()
    disc = (discipline or "singles").lower()
    if disc == "doubles":
        keys = ["男双" if tour_u == "ATP" else "女双"]
    else:
        keys = (
            ["男单", "男单Q"] if tour_u == "ATP" else ["女单", "女单Q"]
        )
    out: Dict[str, float] = {}
    for key in keys:
        for row in sections.get(key) or []:
            if isinstance(row, dict):
                rnd = _norm_round(str(row.get("round") or ""))
                prize = float(row.get("prize") or 0)
            else:
                rnd = _norm_round(str(getattr(row, "round", "") or ""))
                prize = float(getattr(row, "prize", 0) or 0)
            if rnd:
                out[rnd] = prize
    return out


def event_for_tournament(db: Session, tournament_id: str) -> Optional[SeasonEvent]:
    tid = str(tournament_id or "")
    for ev in db.scalars(select(SeasonEvent)):
        if sim_tournament_id(int(ev.season or 0), ev.tour or "", ev.external_id or "") == tid:
            return ev
    return None


def _pap_sections_from_event(ev: SeasonEvent) -> dict:
    try:
        raw = json.loads(ev.raw_json or "{}")
    except json.JSONDecodeError:
        return {}
    blob = raw.get("pap") if isinstance(raw, dict) else None
    if not isinstance(blob, dict):
        return {}
    sections = blob.get("sections") or {}
    return sections if isinstance(sections, dict) else {}


def load_pap_prizes(
    db: Session, tournament_id: str, *, discipline: str = "singles"
) -> Dict[str, float]:
    tour = db.get(Tournament, tournament_id)
    ev = event_for_tournament(db, tournament_id)
    if not tour or not ev:
        return {}
    prizes = pap_prize_map(
        _pap_sections_from_event(ev),
        tour=tour.tour or ev.tour,
        discipline=discipline,
    )
    days = list(
        db.scalars(
            select(TournamentDay).where(TournamentDay.tournament_id == tournament_id)
        )
    )
    has_qual = any(is_qual_round_label(d.round_label or "") for d in days)
    missing_qual = has_qual and discipline == "singles" and "Q1" not in prizes
    if prizes and not missing_qual:
        return prizes
    try:
        from app.crawl.live_tennis_pap import fetch_pap
        from app.domain.sync_official_ladders import _draw_id_from_event

        did, year = _draw_id_from_event(ev)
        if not did:
            return prizes
        pap = fetch_pap(did, year)
        fetched = pap_prize_map(
            pap.sections, tour=tour.tour or ev.tour, discipline=discipline
        )
        return fetched or prizes
    except Exception:  # noqa: BLE001
        return prizes


def track_days(days: Sequence[TournamentDay], *, qual: bool) -> List[TournamentDay]:
    return [d for d in days if is_qual_round_label(d.round_label or "") == qual]


def is_track_first_day(days: Sequence[TournamentDay], day_index: int) -> bool:
    row = next((d for d in days if int(d.t) == int(day_index)), None)
    if not row:
        return int(day_index) <= 1
    qual = is_qual_round_label(row.round_label or "")
    same = track_days(days, qual=qual)
    return bool(same) and int(same[0].t) == int(day_index)


def previous_track_day(days: Sequence[TournamentDay], day_index: int) -> Optional[TournamentDay]:
    row = next((d for d in days if int(d.t) == int(day_index)), None)
    if not row:
        return None
    qual = is_qual_round_label(row.round_label or "")
    prev = [d for d in track_days(days, qual=qual) if int(d.t) < int(day_index)]
    return prev[-1] if prev else None


def _played_round_for_day(
    day: TournamentDay,
    *,
    days: Sequence[TournamentDay],
    prizes: Dict[str, float],
) -> str:
    lab = _norm_round(day.round_label or "")
    if lab and lab in PLAY_ORDER:
        return lab
    qual = is_qual_round_label(day.round_label or "")
    same = track_days(days, qual=qual)
    idx = next((i for i, d in enumerate(same) if int(d.t) == int(day.t)), 0)
    available = [r for r in PLAY_ORDER if r in prizes and is_qual_round_label(r) == qual]
    if not available:
        available = [r for r in PLAY_ORDER if is_qual_round_label(r) == qual]
    if 0 <= idx < len(available):
        return available[idx]
    return available[-1] if available else lab


def unit_prize_usd(
    day: TournamentDay,
    *,
    days: Sequence[TournamentDay],
    prizes: Dict[str, float],
) -> float:
    """该比赛日对应轮次的单位奖金（美元增量）。同轮续日不再重复计增量。"""
    if not prizes:
        return 0.0
    played = _played_round_for_day(day, days=days, prizes=prizes)
    prev = previous_track_day(days, int(day.t))
    if prev is not None:
        prev_played = _played_round_for_day(prev, days=days, prizes=prizes)
        if prev_played == played:
            return 0.0
    qual = is_qual_round_label(day.round_label or "") or is_qual_round_label(played)
    if is_track_first_day(days, int(day.t)):
        return max(0.0, float(prizes.get(played) or 0.0))
    prev_played = ""
    if prev is not None:
        prev_played = _played_round_for_day(prev, days=days, prizes=prizes)
    prev_prize = float(prizes.get(prev_played) or 0.0) if prev_played else 0.0
    cur_prize = float(prizes.get(played) or 0.0)
    # 资格赛打穿档若官方记 0，不再倒扣，沿用上一档差额已在前一日发放
    if qual and cur_prize <= 0:
        return 0.0
    return max(0.0, cur_prize - prev_prize)


def _entry_on_qual_track(entry: Entry) -> bool:
    return bool(entry.start_from_qual) or (entry.draw or "") == "qual"


def singles_track_entrant_count(
    db: Session, tournament_id: str, *, qual: bool, days: Sequence[TournamentDay]
) -> int:
    entries = list(db.scalars(select(Entry).where(Entry.tournament_id == tournament_id)))
    if qual:
        return sum(1 for e in entries if _entry_on_qual_track(e))
    n = sum(1 for e in entries if not _entry_on_qual_track(e))
    qual_days = track_days(days, qual=True)
    if not qual_days:
        return n
    last_qual = int(qual_days[-1].t)
    advanced = 0
    for e in entries:
        if not _entry_on_qual_track(e):
            continue
        survived = db.scalar(
            select(DayResult).where(
                DayResult.entry_id == e.id,
                DayResult.day_index == last_qual,
                DayResult.outcome.in_(("survived", "revived")),
            )
        )
        if survived:
            advanced += 1
    return n + advanced


def previous_track_survivor_count(
    db: Session,
    tournament_id: str,
    day_index: int,
    *,
    days: Sequence[TournamentDay],
    discipline: str = "singles",
) -> int:
    prev = previous_track_day(days, day_index)
    if prev is None:
        return 0
    if discipline == "doubles":
        rows = list(
            db.scalars(
                select(DoublesDayResult).where(DoublesDayResult.day_index == int(prev.t))
            )
        )
        ids = {
            r.doubles_entry_id
            for r in rows
            if (r.outcome or "") in ("survived", "revived")
        }
        if not ids:
            return 0
        n = 0
        for did in ids:
            de = db.get(DoublesEntry, did)
            if de and de.tournament_id == tournament_id:
                n += 1
        return n
    entry_ids = {
        e.id
        for e in db.scalars(select(Entry).where(Entry.tournament_id == tournament_id))
    }
    rows = list(
        db.scalars(
            select(DayResult).where(
                DayResult.day_index == int(prev.t),
                DayResult.entry_id.in_(entry_ids or {"__none__"}),
            )
        )
    )
    return sum(1 for r in rows if (r.outcome or "") in ("survived", "revived"))


def pool_multiplier(
    db: Session,
    tournament_id: str,
    day_index: int,
    *,
    days: Sequence[TournamentDay],
    discipline: str = "singles",
) -> int:
    if is_track_first_day(days, day_index):
        if discipline == "doubles":
            return sum(
                1
                for e in db.scalars(
                    select(DoublesEntry).where(DoublesEntry.tournament_id == tournament_id)
                )
            )
        row = next((d for d in days if int(d.t) == int(day_index)), None)
        qual = bool(row and is_qual_round_label(row.round_label or ""))
        return singles_track_entrant_count(db, tournament_id, qual=qual, days=days)
    return previous_track_survivor_count(
        db, tournament_id, day_index, days=days, discipline=discipline
    )


def day_prize_pot_coins(
    db: Session,
    tournament_id: str,
    day_index: int,
    *,
    days: Optional[Sequence[TournamentDay]] = None,
    prizes: Optional[Dict[str, float]] = None,
    discipline: str = "singles",
) -> Optional[float]:
    """有官方 PAP 时返回新规则奖池（虚拟币）；否则返回 None，交给旧逻辑。"""
    day_rows = list(
        days
        if days is not None
        else db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    prize_map = prizes if prizes is not None else load_pap_prizes(
        db, tournament_id, discipline=discipline
    )
    if not prize_map:
        return None
    day = next((d for d in day_rows if int(d.t) == int(day_index)), None)
    if not day:
        return 0.0
    unit = unit_prize_usd(day, days=day_rows, prizes=prize_map)
    n = pool_multiplier(
        db, tournament_id, day_index, days=day_rows, discipline=discipline
    )
    if unit <= 0 or n <= 0:
        return 0.0
    return float(to_game_prize(unit * n))


def first_day_gets_prize(*, outcome: str) -> bool:
    return (outcome or "") in ("survived", "eliminated", "revived")


def later_day_gets_prize(*, outcome: str) -> bool:
    return (outcome or "") == "survived"


def entry_gets_day_prize(
    *,
    outcome: str,
    first_day: bool,
    revive_used: bool,
    revive_out_day: Optional[int],
    day_index: int,
) -> bool:
    if revive_used and revive_out_day is not None and int(day_index) >= int(revive_out_day):
        return False
    if first_day:
        return first_day_gets_prize(outcome=outcome)
    return later_day_gets_prize(outcome=outcome)
