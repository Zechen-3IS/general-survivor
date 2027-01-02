"""双打跨站排名：个人榜与组合榜（与单打分榜）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.season_total import WEEKS, is_grand_slam, is_year_end
from app.models import DoublesEntry, DoublesPair, Tournament, User

ATP_INDIV_BEST = 18
ATP_TEAM_BEST = 19
WTA_INDIV_BEST = 12
WTA_TEAM_BEST = 12


@dataclass
class DoublesResultRow:
    tournament_id: str
    name: str
    tour: str
    level: str
    start_date: date
    end_date: date
    points: float
    user_id: Optional[int] = None
    pair_id: Optional[str] = None
    partner_user_id: Optional[int] = None
    is_year_end: bool = False
    is_gs: bool = False


@dataclass
class DoublesSeasonTotal:
    tour: str
    mode: str  # individual | team
    total: float
    counted: List[DoublesResultRow] = field(default_factory=list)
    dropped: List[DoublesResultRow] = field(default_factory=list)
    best_n: int = 0


def _tour_meta(t: Tournament) -> Tuple[bool, bool]:
    return (
        is_grand_slam(t.name, t.city or "", t.level or ""),
        is_year_end(t.name, t.city or "", t.level or ""),
    )


def _in_window(end_date: date, *, today: date, weeks: int = WEEKS) -> bool:
    return end_date >= (today - timedelta(weeks=weeks))


def collect_individual_results(
    db: Session, user_id: int, *, tour: str, today: Optional[date] = None
) -> List[DoublesResultRow]:
    today = today or date.today()
    tour_u = (tour or "ATP").upper()
    entries = list(
        db.scalars(
            select(DoublesEntry).where(
                DoublesEntry.user_id == user_id,
                DoublesEntry.status == "paired",
            )
        )
    )
    out: List[DoublesResultRow] = []
    for e in entries:
        t = db.get(Tournament, e.tournament_id)
        if not t or (t.tour or "").upper() != tour_u:
            continue
        if not _in_window(t.end_date, today=today):
            continue
        is_gs, is_ye = _tour_meta(t)
        out.append(
            DoublesResultRow(
                tournament_id=t.id,
                name=t.name,
                tour=tour_u,
                level=t.level or "",
                start_date=t.start_date,
                end_date=t.end_date,
                points=float(e.personal_points or 0),
                user_id=user_id,
                pair_id=e.pair_id,
                partner_user_id=e.partner_user_id,
                is_year_end=is_ye,
                is_gs=is_gs,
            )
        )
    return out


def collect_team_results(
    db: Session,
    user_a_id: int,
    user_b_id: int,
    *,
    tour: str,
    today: Optional[date] = None,
    calendar_year_only: bool = False,
    race_year: bool = False,
) -> List[DoublesResultRow]:
    """组合成绩。ATP：自然年；WTA Race：与单打冠军榜同口径（当年 1/1→as_of）。"""
    today = today or date.today()
    tour_u = (tour or "ATP").upper()
    lo, hi = sorted((int(user_a_id), int(user_b_id)))
    pairs = list(
        db.scalars(
            select(DoublesPair).where(
                DoublesPair.user_a_id == lo,
                DoublesPair.user_b_id == hi,
            )
        )
    )
    out: List[DoublesResultRow] = []
    for p in pairs:
        t = db.get(Tournament, p.tournament_id)
        if not t or (t.tour or "").upper() != tour_u:
            continue
        if calendar_year_only and t.end_date.year != today.year:
            continue
        if race_year:
            # Race Year = 冠军年：完赛站 end_date 落在 [1/1, as_of]；进行中站 start 同年且未结束
            start = t.start_date or t.end_date
            end = t.end_date
            if not end or start > today:
                continue
            if start.year > today.year:
                continue
            live = bool(start and start <= today <= end)
            if live:
                if not (start.year == today.year):
                    continue
            else:
                if not (end.year == today.year and end <= today):
                    continue
            lv = (t.level or "").upper()
            if lv in ("125", "CHALLENGER"):
                continue
        elif not calendar_year_only and not _in_window(t.end_date, today=today):
            continue
        is_gs, is_ye = _tour_meta(t)
        out.append(
            DoublesResultRow(
                tournament_id=t.id,
                name=t.name,
                tour=tour_u,
                level=t.level or "",
                start_date=t.start_date,
                end_date=t.end_date,
                points=float(p.team_points or 0),
                pair_id=p.id,
                is_year_end=is_ye,
                is_gs=is_gs,
            )
        )
    return out


def _pick_best(rows: Sequence[DoublesResultRow], n: int) -> Tuple[List[DoublesResultRow], List[DoublesResultRow]]:
    ranked = sorted(rows, key=lambda r: (-float(r.points), r.end_date, r.tournament_id))
    counted = ranked[:n]
    dropped = ranked[n:]
    return counted, dropped


def compute_individual_doubles_total(
    db: Session, user_id: int, *, tour: str = "ATP", today: Optional[date] = None
) -> DoublesSeasonTotal:
    tour_u = (tour or "ATP").upper()
    best_n = ATP_INDIV_BEST if tour_u == "ATP" else WTA_INDIV_BEST
    rows = collect_individual_results(db, user_id, tour=tour_u, today=today)
    counted, dropped = _pick_best(rows, best_n)
    return DoublesSeasonTotal(
        tour=tour_u,
        mode="individual",
        total=float(sum(r.points for r in counted)),
        counted=counted,
        dropped=dropped,
        best_n=best_n,
    )


def compute_team_doubles_total(
    db: Session,
    user_a_id: int,
    user_b_id: int,
    *,
    tour: str = "ATP",
    today: Optional[date] = None,
) -> DoublesSeasonTotal:
    tour_u = (tour or "ATP").upper()
    if tour_u == "ATP":
        best_n = ATP_TEAM_BEST
        rows = collect_team_results(
            db, user_a_id, user_b_id, tour=tour_u, today=today, calendar_year_only=True
        )
    else:
        best_n = WTA_TEAM_BEST
        rows = collect_team_results(
            db, user_a_id, user_b_id, tour=tour_u, today=today, race_year=True
        )
    counted, dropped = _pick_best(rows, best_n)
    return DoublesSeasonTotal(
        tour=tour_u,
        mode="team",
        total=float(sum(r.points for r in counted)),
        counted=counted,
        dropped=dropped,
        best_n=best_n,
    )


def doubles_individual_leaderboard(
    db: Session, *, tour: str = "ATP", limit: int = 100, today: Optional[date] = None
) -> List[dict]:
    tour_u = (tour or "ATP").upper()
    user_ids = {
        r
        for (r,) in db.execute(
            select(DoublesEntry.user_id)
            .join(Tournament, Tournament.id == DoublesEntry.tournament_id)
            .where(DoublesEntry.status == "paired", Tournament.tour == tour_u)
        ).all()
    }
    board = []
    for uid in user_ids:
        total = compute_individual_doubles_total(db, uid, tour=tour_u, today=today)
        user = db.get(User, uid)
        board.append(
            {
                "userId": uid,
                "nickname": user.nickname if user else f"用户{uid}",
                "total": total.total,
                "counted": len(total.counted),
                "bestN": total.best_n,
            }
        )
    board.sort(key=lambda x: (-x["total"], x["userId"]))
    return board[:limit]
