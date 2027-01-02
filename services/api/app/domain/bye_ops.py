"""签表首日玩家轮空：按官方轮空比例折算，澳网及以前不实施。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawl.live_tennis_draw import QUAL_ROUND_ORDER, ROUND_ORDER
from app.models import DoublesEntry, Entry, Tournament, User

_BYE_NAMES = {"轮空", "BYE"}
_PLACEHOLDER_NAMES = {"", "即将开始", "待定", "TBD", "BYE?", "未知"}


def _name_is_bye(name: object) -> bool:
    text = str(name or "").strip()
    return text in _BYE_NAMES or text.lower() == "bye"


def qiu_match_is_bye(match: object) -> bool:
    names = [
        getattr(match, "player_a_name", None),
        getattr(match, "player_b_name", None),
        getattr(match, "player_a_name_en", None),
        getattr(match, "player_b_name_en", None),
        getattr(match, "player_a2_name", None),
        getattr(match, "player_b2_name", None),
    ]
    return any(_name_is_bye(n) for n in names if n)


def _qiu_is_qual(match: object) -> bool:
    if bool(getattr(match, "is_qualifying", False)):
        return True
    section = str(getattr(match, "section", "") or "").upper()
    if section in ("QS", "PS"):
        return True
    rnd = str(getattr(match, "round_abbr", "") or "").upper()
    return rnd in QUAL_ROUND_ORDER or rnd.startswith("Q")


def _round_of(match: object) -> str:
    return str(getattr(match, "round_abbr", "") or "").upper()


def _first_round(matches: Sequence[object], order: Sequence[str]) -> str:
    present = {_round_of(m) for m in matches if _round_of(m)}
    for label in order:
        if label in present:
            return label
    return next(iter(sorted(present)), "")


def _match_looks_drawn(match: object) -> bool:
    if qiu_match_is_bye(match):
        return True
    names = [
        str(getattr(match, "player_a_name", "") or "").strip(),
        str(getattr(match, "player_b_name", "") or "").strip(),
    ]
    if any(n in _PLACEHOLDER_NAMES or n.startswith("模拟") for n in names):
        return False
    return bool(names[0] and names[1])


def count_first_round_byes(
    matches: Sequence[object],
    *,
    qualifying: Optional[bool] = None,
) -> int:
    """统计某一张签表第一轮的轮空场次数。签表未成形时返回 0。"""
    rows = list(matches or [])
    if qualifying is True:
        rows = [m for m in rows if _qiu_is_qual(m)]
        order = list(QUAL_ROUND_ORDER) + list(ROUND_ORDER)
    elif qualifying is False:
        rows = [m for m in rows if not _qiu_is_qual(m)]
        order = list(ROUND_ORDER)
    else:
        order = list(ROUND_ORDER)
    if not rows:
        return 0
    first = _first_round(rows, order)
    if not first:
        return 0
    first_rows = [m for m in rows if _round_of(m) == first]
    if not any(_match_looks_drawn(m) for m in first_rows):
        return 0
    return sum(1 for m in first_rows if qiu_match_is_bye(m))


def count_first_round_slots(
    matches: Sequence[object],
    *,
    qualifying: Optional[bool] = None,
) -> int:
    """某一张签表第一轮的签位数（含轮空场）。签表未成形时返回 0。"""
    rows = list(matches or [])
    if qualifying is True:
        rows = [m for m in rows if _qiu_is_qual(m)]
        order = list(QUAL_ROUND_ORDER) + list(ROUND_ORDER)
    elif qualifying is False:
        rows = [m for m in rows if not _qiu_is_qual(m)]
        order = list(ROUND_ORDER)
    else:
        order = list(ROUND_ORDER)
    if not rows:
        return 0
    first = _first_round(rows, order)
    if not first:
        return 0
    first_rows = [m for m in rows if _round_of(m) == first]
    if not any(_match_looks_drawn(m) for m in first_rows):
        return 0
    return len(first_rows)


def player_bye_quota(*, entrants: int, official_byes: int, draw_size: int) -> int:
    """N = floor(报名人数 × 官方第一轮轮空 / 签表容量)。"""
    p = int(entrants or 0)
    official = int(official_byes or 0)
    size = int(draw_size or 0)
    if p <= 0 or official <= 0 or size <= 0:
        return 0
    return (p * official) // size


def _is_australian_open(tour: Tournament) -> bool:
    name = (tour.name or "").strip()
    tid = (tour.id or "").upper()
    return name in ("澳网", "澳大利亚网球公开赛") or "-AO-" in tid or tid.endswith("-AO")


def australian_open_cutoff(db: Session, *, year: Optional[int] = None) -> Optional[date]:
    """澳网结束日（含）。库内大满贯若只写了一周，按开赛日起 14 天补齐。"""
    aos = [t for t in db.scalars(select(Tournament)) if _is_australian_open(t)]
    if year is not None:
        aos = [t for t in aos if t.start_date and t.start_date.year == int(year)]
    if not aos:
        return None
    ends: List[date] = []
    for t in aos:
        start = t.start_date
        end = t.end_date or start
        if start and end and (end - start).days < 10:
            end = start + timedelta(days=13)
        if end:
            ends.append(end)
    return max(ends) if ends else None


def player_byes_enabled(db: Session, tour: Optional[Tournament]) -> bool:
    """澳网之后的赛事才实施玩家首日轮空。"""
    if not tour or not tour.start_date:
        return False
    cutoff = australian_open_cutoff(db, year=tour.start_date.year)
    if cutoff is None:
        return True
    if _is_australian_open(tour):
        return False
    return tour.start_date > cutoff


def apply_draw_bye_counts(
    db: Session,
    tour: Tournament,
    *,
    singles: Optional[Sequence[object]] = None,
    doubles: Optional[Sequence[object]] = None,
) -> dict:
    """按已公布签表写入官方第一轮轮空与签表容量；未实施则玩家轮空关闭。"""
    if not player_byes_enabled(db, tour):
        tour.bye_n = 0
        tour.doubles_bye_n = 0
        if hasattr(tour, "qual_bye_n"):
            tour.qual_bye_n = 0
        return {"enabled": False, "byeN": 0, "qualByeN": 0, "doublesByeN": 0}

    changed = False
    if singles is not None:
        main_n = count_first_round_byes(singles, qualifying=False)
        qual_n = count_first_round_byes(singles, qualifying=True)
        main_slots = count_first_round_slots(singles, qualifying=False)
        qual_slots = count_first_round_slots(singles, qualifying=True)
        main_rows = [m for m in singles if not _qiu_is_qual(m)]
        qual_rows = [m for m in singles if _qiu_is_qual(m)]
        if main_rows and any(_match_looks_drawn(m) for m in main_rows):
            tour.bye_n = int(main_n)
            if hasattr(tour, "main_draw_size") and main_slots:
                tour.main_draw_size = int(main_slots) * 2
            changed = True
        if hasattr(tour, "qual_bye_n") and qual_rows and any(
            _match_looks_drawn(m) for m in qual_rows
        ):
            tour.qual_bye_n = int(qual_n)
            if hasattr(tour, "qual_draw_size") and qual_slots:
                tour.qual_draw_size = int(qual_slots) * 2
            changed = True
        elif hasattr(tour, "qual_bye_n") and not qual_rows:
            tour.qual_bye_n = 0
            if hasattr(tour, "qual_draw_size"):
                tour.qual_draw_size = 0
            changed = True
    if doubles is not None:
        dbl_rows = list(doubles)
        if dbl_rows and any(_match_looks_drawn(m) for m in dbl_rows):
            tour.doubles_bye_n = int(count_first_round_byes(dbl_rows, qualifying=False))
            slots = count_first_round_slots(dbl_rows, qualifying=False)
            if hasattr(tour, "doubles_draw_size") and slots:
                tour.doubles_draw_size = int(slots) * 2
            changed = True
    return {
        "enabled": True,
        "changed": changed,
        "byeN": int(tour.bye_n or 0),
        "qualByeN": int(getattr(tour, "qual_bye_n", 0) or 0),
        "doublesByeN": int(getattr(tour, "doubles_bye_n", 0) or 0),
        "mainDrawSize": int(getattr(tour, "main_draw_size", 0) or 0),
        "qualDrawSize": int(getattr(tour, "qual_draw_size", 0) or 0),
        "doublesDrawSize": int(getattr(tour, "doubles_draw_size", 0) or 0),
    }


def enforce_player_bye_policy(db: Session) -> int:
    """澳网及以前清零轮空；已发放标记一并收回。"""
    cleared = 0
    tours = list(db.scalars(select(Tournament)))
    disabled_ids = [t.id for t in tours if not player_byes_enabled(db, t)]
    for t in tours:
        if t.id not in disabled_ids:
            continue
        if int(t.bye_n or 0) or int(getattr(t, "doubles_bye_n", 0) or 0) or int(
            getattr(t, "qual_bye_n", 0) or 0
        ):
            cleared += 1
        t.bye_n = 0
        t.doubles_bye_n = 0
        if hasattr(t, "qual_bye_n"):
            t.qual_bye_n = 0
    if disabled_ids:
        for e in db.scalars(select(Entry).where(Entry.tournament_id.in_(disabled_ids))):
            if bool(getattr(e, "has_day1_bye", False)):
                e.has_day1_bye = False
                cleared += 1
        for e in db.scalars(
            select(DoublesEntry).where(DoublesEntry.tournament_id.in_(disabled_ids))
        ):
            if bool(getattr(e, "has_day1_bye", False)):
                e.has_day1_bye = False
                cleared += 1
    return cleared


def _rank_key_singles(db: Session, user_id: int, tour: str) -> float:
    try:
        from app.domain.season_total import compute_season_total

        total = compute_season_total(db, user_id, tour=tour)
        return float(getattr(total, "total", 0) or 0)
    except Exception:
        return 0.0


def _rank_key_doubles(db: Session, user_id: int, tour: str) -> float:
    try:
        from app.domain.doubles_season_total import compute_individual_doubles_total

        total = compute_individual_doubles_total(db, user_id, tour=tour)
        return float(getattr(total, "total", 0) or 0)
    except Exception:
        return 0.0


def _official_n_for_draw(tour: Tournament, draw: str) -> int:
    if (draw or "main").lower() == "qual":
        return int(getattr(tour, "qual_bye_n", 0) or 0)
    return int(tour.bye_n or 0)


def _draw_size_for(tour: Tournament, draw: str) -> int:
    kind = (draw or "main").lower()
    if kind == "qual":
        stored = int(getattr(tour, "qual_draw_size", 0) or 0)
        return stored
    if kind == "doubles":
        stored = int(getattr(tour, "doubles_draw_size", 0) or 0)
        return stored
    stored = int(getattr(tour, "main_draw_size", 0) or 0)
    if stored:
        return stored
    return int(tour.capacity or 0)


def _singles_entrant_count(db: Session, tournament_id: str, draw: str) -> int:
    return len(
        list(
            db.scalars(
                select(Entry).where(
                    Entry.tournament_id == tournament_id,
                    Entry.draw == (draw or "main"),
                )
            )
        )
    )


def _doubles_entrant_count(db: Session, tournament_id: str) -> int:
    return len(
        list(
            db.scalars(
                select(DoublesEntry).where(
                    DoublesEntry.tournament_id == tournament_id,
                    DoublesEntry.status == "paired",
                    DoublesEntry.play_status == "alive",
                )
            )
        )
    )


def computed_player_bye_counts(db: Session, tour: Tournament) -> dict:
    """面向玩家展示的首日轮空人数（按当前报名折算）。"""
    if not tour or not player_byes_enabled(db, tour):
        return {
            "byeN": 0,
            "qualByeN": 0,
            "doublesByeN": 0,
            "officialByeN": int(getattr(tour, "bye_n", 0) or 0) if tour else 0,
            "officialQualByeN": int(getattr(tour, "qual_bye_n", 0) or 0) if tour else 0,
            "officialDoublesByeN": int(getattr(tour, "doubles_bye_n", 0) or 0) if tour else 0,
        }
    main_n = player_bye_quota(
        entrants=_singles_entrant_count(db, tour.id, "main"),
        official_byes=_official_n_for_draw(tour, "main"),
        draw_size=_draw_size_for(tour, "main"),
    )
    qual_n = player_bye_quota(
        entrants=_singles_entrant_count(db, tour.id, "qual"),
        official_byes=_official_n_for_draw(tour, "qual"),
        draw_size=_draw_size_for(tour, "qual"),
    )
    dbl_n = player_bye_quota(
        entrants=_doubles_entrant_count(db, tour.id),
        official_byes=int(getattr(tour, "doubles_bye_n", 0) or 0),
        draw_size=_draw_size_for(tour, "doubles"),
    )
    return {
        "byeN": main_n,
        "qualByeN": qual_n,
        "doublesByeN": dbl_n,
        "officialByeN": int(tour.bye_n or 0),
        "officialQualByeN": int(getattr(tour, "qual_bye_n", 0) or 0),
        "officialDoublesByeN": int(getattr(tour, "doubles_bye_n", 0) or 0),
    }


def attach_player_bye_counts(db: Session, payload: dict, tour: Tournament) -> dict:
    payload.update(computed_player_bye_counts(db, tour))
    payload["playerByesEnabled"] = player_byes_enabled(db, tour)
    return payload


def ensure_open_play_bye_entries(db: Session, tournament_id: str) -> int:
    """开放选人站：首日窗口内按排名为前 N 名自动建正赛席，以便发放轮空。"""
    tour = db.get(Tournament, tournament_id)
    if not tour or not player_byes_enabled(db, tour):
        return 0
    official = int(tour.bye_n or 0)
    size = _draw_size_for(tour, "main")
    if official <= 0 or size <= 0:
        return 0
    from datetime import date as _date

    from app.domain.entry_ops import (
        ensure_open_play_entry,
        tournament_is_open_play,
    )

    ok, _ = tournament_is_open_play(tour, today=_date.today(), db=db)
    if not ok:
        return 0
    if tour.start_date and tour.start_date > _date.today():
        return 0

    users = [
        u
        for u in db.scalars(select(User).where(User.role == "player"))
        if (u.nickname or "").strip()
    ]
    ordered = sorted(
        users,
        key=lambda u: (-_rank_key_singles(db, u.id, tour.tour or "ATP"), u.id),
    )
    created = 0
    for _ in range(len(ordered) + 1):
        current = _singles_entrant_count(db, tournament_id, "main")
        n = player_bye_quota(entrants=current, official_byes=official, draw_size=size)
        if n <= 0:
            break
        seated = 0
        added = 0
        for user in ordered:
            if seated >= n:
                break
            existing = db.scalar(
                select(Entry).where(
                    Entry.user_id == user.id,
                    Entry.tournament_id == tournament_id,
                    Entry.status == "alive",
                )
            )
            if existing:
                seated += 1
                continue
            try:
                ensure_open_play_entry(db, user=user, tournament=tour)
                created += 1
                seated += 1
                added += 1
            except ValueError:
                continue
        if not added:
            break
    return created


def grant_singles_day1_byes(
    db: Session,
    tournament_id: str,
    *,
    rank_hint: Optional[Dict[str, int]] = None,
) -> int:
    """按签表（main/qual 分别）给前 N 名发放首日轮空。幂等：已有轮空则跳过该签表。"""
    tour = db.get(Tournament, tournament_id)
    if not tour or not player_byes_enabled(db, tour):
        return 0
    try:
        ensure_open_play_bye_entries(db, tournament_id)
    except Exception:
        pass
    granted = 0
    for draw in ("main", "qual"):
        official = _official_n_for_draw(tour, draw)
        size = _draw_size_for(tour, draw)
        entries = list(
            db.scalars(
                select(Entry).where(
                    Entry.tournament_id == tournament_id,
                    Entry.status == "alive",
                    Entry.draw == draw,
                )
            )
        )
        if not entries:
            continue
        n = player_bye_quota(
            entrants=len(entries), official_byes=official, draw_size=size
        )
        if n <= 0:
            continue
        if any(bool(getattr(e, "has_day1_bye", False)) for e in entries):
            continue
        if rank_hint:
            ordered = sorted(
                entries, key=lambda e: (rank_hint.get(e.id, 10**9), e.id)
            )
        else:
            ordered = sorted(
                entries,
                key=lambda e: (
                    -_rank_key_singles(db, e.user_id, tour.tour or "ATP"),
                    e.id,
                ),
            )
        for e in ordered[:n]:
            e.has_day1_bye = True
            granted += 1
    return granted


def grant_doubles_day1_byes(db: Session, tournament_id: str) -> int:
    """已配对双打席：按个人双打积分前 N 名发首日轮空。N 按比例折算。"""
    tour = db.get(Tournament, tournament_id)
    if not tour or not player_byes_enabled(db, tour):
        return 0
    official = int(getattr(tour, "doubles_bye_n", 0) or 0)
    size = _draw_size_for(tour, "doubles")
    entries = list(
        db.scalars(
            select(DoublesEntry).where(
                DoublesEntry.tournament_id == tournament_id,
                DoublesEntry.status == "paired",
                DoublesEntry.play_status == "alive",
            )
        )
    )
    if not entries:
        return 0
    n = player_bye_quota(entrants=len(entries), official_byes=official, draw_size=size)
    if n <= 0:
        return 0
    if any(bool(getattr(e, "has_day1_bye", False)) for e in entries):
        return 0
    ordered = sorted(
        entries,
        key=lambda e: (
            -_rank_key_doubles(db, e.user_id, tour.tour or "ATP"),
            e.id,
        ),
    )
    granted = 0
    for e in ordered[:n]:
        e.has_day1_bye = True
        granted += 1
    return granted


def sync_and_grant_day1_byes(
    db: Session,
    tour: Tournament,
    *,
    singles: Optional[Sequence[object]] = None,
    doubles: Optional[Sequence[object]] = None,
    rank_hint: Optional[Dict[str, int]] = None,
) -> dict:
    counts = apply_draw_bye_counts(db, tour, singles=singles, doubles=doubles)
    granted_s = grant_singles_day1_byes(db, tour.id, rank_hint=rank_hint)
    granted_d = grant_doubles_day1_byes(db, tour.id)
    counts["grantedSingles"] = granted_s
    counts["grantedDoubles"] = granted_d
    return counts
