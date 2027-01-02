"""报名/调剂的 DB 组装与落库。"""

from __future__ import annotations

import time
import uuid
from typing import List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.ranking import compute_user_season_total
from app.domain.registration import (
    Applicant,
    SlotAllocationResult,
    TourSpec,
    allocate_slot_entries,
    compute_candidate_capacities,
    compute_slot_capacities,
    provisional_draw_for_register,
)
from app.models import CalendarSlot, Entry, Match, Tournament, User


def _is_gs_or_1000_level(level: str) -> bool:
    from app.domain.registration import normalize_level

    return normalize_level(level) in ("GS", "1000")


OPEN_PLAY_HINT = "本站不开放报名，全民可参赛：首日选人即视为参赛"


def _now_ms() -> int:
    return int(time.time() * 1000)


def line_registration_is_closed(
    slot: Optional[CalendarSlot],
    tour_line: str,
    *,
    now_ms: Optional[int] = None,
) -> bool:
    """本线报名是否已截止。整周 registration_closed 对 ATP/WTA 都生效。"""
    if slot is None:
        return False
    if bool(getattr(slot, "registration_closed", False)):
        return True
    line = (tour_line or "").upper()
    now = _now_ms() if now_ms is None else int(now_ms)
    if line == "WTA":
        if bool(getattr(slot, "wta_registration_closed", False)):
            return True
        close_at = int(getattr(slot, "wta_registration_close_at_ms", 0) or 0)
        if close_at and now >= close_at:
            return True
    return False


def registration_policy_closed(
    tour: Tournament, *, db: Session | None = None
) -> tuple[bool, str]:
    """政策层是否不开放正式报名（与管理员截止、赛程状态无关）。

    大满贯 / 1000、以及同周同性别仅一站时，不开放报名；
    此类站点改为「开放选人」：首日选人即参赛。
    """
    if not tour:
        return True, "赛事不存在"
    if _is_gs_or_1000_level(tour.level or ""):
        return True, "大满贯与 1000 赛不开放报名"
    if db is not None and tour.slot_id and tour.tour:
        peers = tours_in_slot_line(db, tour.slot_id, (tour.tour or "").upper())
        if len(peers) < 2:
            return True, "同周同性别仅一站时不开放报名"
    elif db is None:
        # 无 DB 时无法判断并行场次，保守视为政策关闭
        return True, "同周同性别仅一站时不开放报名"
    return False, ""


def tournament_is_open_play(
    tour: Tournament,
    *,
    today=None,
    db: Session | None = None,
) -> tuple[bool, str]:
    """不开放正式报名的站：是否仍允许凭首日选人参赛。"""
    from datetime import date as _date

    today = today or _date.today()
    if not tour:
        return False, "赛事不存在"
    if tour.end_date and tour.end_date < today:
        return False, "赛事已结束"
    closed, reason = registration_policy_closed(tour, db=db)
    if not closed:
        return False, ""
    return True, reason or OPEN_PLAY_HINT


def _open_play_first_day_window_open(db: Session, tournament: Tournament) -> bool:
    """首日选人窗口是否仍开放：尚无更后比赛日、或首日仍有未完赛场次。"""
    day_index = _day_index_for(db, tournament.id, "main")
    matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tournament.id))
        if (m.discipline or "singles").lower() != "doubles"
    ]
    if not matches:
        # 赛程未到：允许预选，待有场次再选
        return True
    first_day = [m for m in matches if int(m.day_index) == int(day_index)]
    later = [m for m in matches if int(m.day_index) > int(day_index)]
    if not first_day:
        return True
    first_open = any((m.status or "") != "finished" for m in first_day)
    if first_open:
        return True
    # 首日全部完赛且已有后续日 → 错过参赛窗口
    return not later


def ensure_open_play_entry(
    db: Session,
    *,
    user: User,
    tournament: Tournament,
    today=None,
) -> Entry:
    """开放选人站：若尚无存活对局，则创建正赛 entry（首日选人即参赛）。"""
    from datetime import date as _date

    today = today or _date.today()
    ok, reason = tournament_is_open_play(tournament, today=today, db=db)
    if not ok:
        raise ValueError(reason or "本站不可凭选人参赛")

    existing = db.scalar(
        select(Entry).where(
            Entry.user_id == user.id,
            Entry.tournament_id == tournament.id,
            Entry.status == "alive",
        )
    )
    if existing:
        return existing

    if tournament.start_date and tournament.start_date > today:
        raise ValueError("尚未开赛，请于本站首日选人参赛")

    if not _open_play_first_day_window_open(db, tournament):
        raise ValueError("已过首日选人窗口，本站未参赛")

    block = same_week_same_tour_block_reason(
        db, user_id=user.id, tournament=tournament
    )
    if block:
        raise ValueError(block)

    now = int(time.time() * 1000)
    day_index = _day_index_for(db, tournament.id, "main")
    entry = Entry(
        id=f"entry-{uuid.uuid4().hex[:12]}",
        user_id=user.id,
        tournament_id=tournament.id,
        draw="main",
        status="alive",
        day_index=day_index,
        revive_used=False,
        accept_reassign=False,
        original_tournament_id=tournament.id,
        registered_at_ms=now,
    )
    db.add(entry)
    tournament.entry_count = int(tournament.entry_count or 0) + 1
    db.flush()
    try:
        from app.domain.doubles_entry_ops import ensure_doubles_seat_for_singles_entry

        ensure_doubles_seat_for_singles_entry(db, entry, tournament=tournament)
    except Exception:
        pass
    return entry


def tournament_accepts_registration(
    tour: Tournament,
    *,
    today=None,
    db: Session | None = None,
    ignore_registration_closed: bool = False,
) -> tuple[bool, str]:
    """未开赛 / 进行中可报名；已结束、管理员截止、政策不允许或未知状态不可。

    政策：大满贯与 1000 赛不开放报名；同周同性别线仅一站时亦不开放；
    仅当同周同性别有多站并行时，非 GS/1000 的站点可报名。
    不开放报名 ≠ 不可参赛：见 tournament_is_open_play / ensure_open_play_entry。
    """
    from datetime import date as _date

    today = today or _date.today()
    if not tour:
        return False, "赛事不存在"
    if tour.end_date and tour.end_date < today:
        return False, "赛事已结束，不可报名"
    if not ignore_registration_closed:
        slot = getattr(tour, "slot", None)
        if slot is None and db is not None and tour.slot_id:
            slot = db.get(CalendarSlot, tour.slot_id)
        if slot is not None and line_registration_is_closed(slot, tour.tour or ""):
            line = (tour.tour or "").upper()
            if line == "WTA" and not bool(getattr(slot, "registration_closed", False)):
                return False, "本周 WTA 报名已截止"
            return False, "本时段报名已截止"

    policy_closed, policy_reason = registration_policy_closed(tour, db=db)
    if policy_closed:
        return False, policy_reason

    if tour.start_date and tour.start_date <= today and tour.end_date and today <= tour.end_date:
        return True, ""
    if (tour.status or "") in ("open", "upcoming", "live"):
        # 未开赛允许提前报名
        if tour.start_date and tour.start_date > today:
            return True, ""
        if (tour.status or "") == "open":
            return True, ""
    if tour.start_date and tour.start_date > today:
        return True, ""
    return False, "该站当前不可报名"


def same_week_same_tour_conflict(
    db: Session, *, user_id: int, tournament: Tournament
) -> Optional[Tournament]:
    """同周（同一 slot）同性别线（ATP/WTA）已有存活报名时，返回已报赛事；否则 None。

    规则：同周同性别只允许一站；ATP 与 WTA 互不占用。
    """
    if not tournament or not tournament.slot_id:
        return None
    tour_line = (tournament.tour or "").upper()
    alive = list(
        db.scalars(select(Entry).where(Entry.user_id == user_id, Entry.status == "alive"))
    )
    for e in alive:
        if e.tournament_id == tournament.id:
            continue
        other = db.get(Tournament, e.tournament_id)
        if not other:
            continue
        if other.slot_id == tournament.slot_id and (other.tour or "").upper() == tour_line:
            return other
    return None


def same_week_same_tour_block_reason(
    db: Session, *, user_id: int, tournament: Tournament
) -> str:
    other = same_week_same_tour_conflict(db, user_id=user_id, tournament=tournament)
    if not other:
        return ""
    line = (tournament.tour or "").upper() or "本"
    return f"同周{line}只能报名一站，你已报名「{other.name}」"


def entry_board_publish_state(
    db: Session, tournament: Tournament, *, today=None, days_before: int = 1
) -> tuple[bool, str]:
    """报名名单是否可公示。

    报名截止（与调剂窗口起点一致：开赛前 days_before 天）之前不展示；
    同周同性别线仍有 pending（待分签）时不展示；
    两者都满足后，统一公示本站正赛与资格赛名单。

    开放选人站（不开放正式报名）无调剂：名单随首日选人即时公示。
    """
    from datetime import date as _date, timedelta

    today = today or _date.today()
    if not tournament:
        return False, "赛事不存在"

    open_play, _ = tournament_is_open_play(tournament, today=today, db=db)
    if open_play or registration_policy_closed(tournament, db=db)[0]:
        # 政策不开放报名的站无调剂窗口；已结束站也直接公示历史名单
        return True, ""

    line = (tournament.tour or "").upper()
    tours = (
        tours_in_slot_line(db, tournament.slot_id, line)
        if tournament.slot_id
        else [tournament]
    )
    if not tours:
        tours = [tournament]
    ids = [t.id for t in tours]
    start = slot_earliest_start(tours) or tournament.start_date

    pending_n = int(
        db.scalar(
            select(func.count())
            .select_from(Entry)
            .where(
                Entry.tournament_id.in_(ids),
                Entry.status == "alive",
                Entry.draw == "pending",
            )
        )
        or 0
    )
    if pending_n > 0:
        return False, "调剂尚未完成，正赛与资格赛名单将在调剂完成后公布"

    slot = tournament.slot if getattr(tournament, "slot", None) is not None else None
    if slot is None and tournament.slot_id:
        slot = db.get(CalendarSlot, tournament.slot_id)
    line_closed = line_registration_is_closed(slot, tournament.tour or "")
    if line_closed:
        return True, ""

    if start and today < start - timedelta(days=days_before):
        return False, "报名尚未截止，名单将在调剂完成后公布"

    return True, ""


def slot_earliest_start(tours: List[Tournament]):
    dates = [t.start_date for t in tours if t.start_date]
    return min(dates) if dates else None


def slot_can_allocate(tours: List[Tournament], *, today=None) -> tuple[bool, str]:
    """调剂仅在开赛前执行。"""
    from datetime import date as _date

    today = today or _date.today()
    if not tours:
        return False, "该时段无线路赛事"
    start = slot_earliest_start(tours)
    if not start:
        return False, "赛事缺少开赛日期"
    if today >= start:
        return False, f"已开赛（{start.isoformat()}），不可再调剂"
    return True, ""


def allocation_window_started(
    db: Session,
    tournament: Tournament,
    *,
    today=None,
    days_before: int = 1,
) -> bool:
    """调剂窗口是否已开始（与 ensure_allocations_due / 报名截止一致：开赛前 days_before 天起）。

    开始前不向玩家展示单站报名人数，只展示本线报名总人数。
    """
    from datetime import date as _date, timedelta

    today = today or _date.today()
    if not tournament:
        return False
    # 不开放正式报名的站无调剂，单站参赛人数可直接展示
    if registration_policy_closed(tournament, db=db)[0]:
        return True
    line = (tournament.tour or "").upper()
    tours = (
        tours_in_slot_line(db, tournament.slot_id, line)
        if tournament.slot_id
        else [tournament]
    )
    if not tours:
        tours = [tournament]
    start = slot_earliest_start(tours) or tournament.start_date
    slot = tournament.slot if getattr(tournament, "slot", None) is not None else None
    if slot is None and tournament.slot_id:
        slot = db.get(CalendarSlot, tournament.slot_id)
    if line_registration_is_closed(slot, tournament.tour or ""):
        return True
    if not start:
        return False
    return today >= start - timedelta(days=days_before)


def register_draw_for_tournament(tour: Tournament, *, today=None) -> tuple[str, str]:
    """未开赛报名暂记 pending；已开赛再按临时入围规则。"""
    from datetime import date as _date

    today = today or _date.today()
    if tour.start_date and tour.start_date > today:
        return "pending", "early_register_pending_allocate"
    return "", ""  # caller falls back to provisional



def tours_in_slot_line(db: Session, slot_id: str, tour_line: str) -> List[Tournament]:
    return list(
        db.scalars(
            select(Tournament)
            .where(Tournament.slot_id == slot_id, Tournament.tour == tour_line)
            .order_by(Tournament.start_date.asc(), Tournament.id.asc())
        )
    )


def _specs(tours: List[Tournament]) -> List[TourSpec]:
    return [
        TourSpec(
            id=t.id,
            name=t.name,
            level=t.level or "",
            capacity=int(t.capacity or 0),
        )
        for t in tours
    ]


def live_candidate_capacity_for_tournament(
    db: Session, tour: Tournament
) -> tuple[int, int, float, int, int]:
    """按当前本线存活报名人数即时计算本站正赛/资格赛候选容量。

    返回 (正赛候选 c_i, 本线报名总数 n, α_i, 资格赛候选 d_i, 本线站数 k)。
    t_i=max{⌊α_i n⌋, M_i}；人少时 c_i=m_i、d_i=q_i。
    """
    from app.domain.registration import compute_slot_capacities

    if not tour or not tour.slot_id or not tour.tour:
        return (
            int(tour.candidate_capacity or 0),
            int(tour.entry_count or 0),
            0.0,
            0,
            1,
        )
    line = tours_in_slot_line(db, tour.slot_id, (tour.tour or "").upper())
    if not line:
        line = [tour]
    specs = _specs(line)
    n = 0
    for t in line:
        n += int(
            db.scalar(
                select(func.count())
                .select_from(Entry)
                .where(Entry.tournament_id == t.id, Entry.status == "alive")
            )
            or 0
        )
    c_map, d_map, alpha, _m, _t = compute_slot_capacities(specs, n)
    c = int(c_map.get(tour.id, tour.capacity or tour.candidate_capacity or 0))
    d = int(d_map.get(tour.id, 0))
    a = float(alpha.get(tour.id, 0.0))
    return c, int(n), a, d, len(line)


def _rank_points(db: Session, user_id: int, *, tour: str = "ATP") -> float:
    try:
        return float(compute_user_season_total(db, user_id, tour=tour).total)
    except Exception:
        return 0.0


def _day_index_for(db: Session, tournament_id: str, draw: str = "main") -> int:
    from app.domain.match_schedule import first_day_index_for_draw

    return first_day_index_for_draw(db, tournament_id, draw=draw)


def build_applicants(db: Session, tours: List[Tournament]) -> List[Applicant]:
    ids = [t.id for t in tours]
    if not ids:
        return []
    tour_line = (tours[0].tour or "ATP").upper()
    entries = list(
        db.scalars(
            select(Entry).where(Entry.tournament_id.in_(ids), Entry.status == "alive")
        )
    )
    # 若已调剂，registered 以 original_tournament_id 为准
    out: List[Applicant] = []
    for e in entries:
        user = db.get(User, e.user_id)
        origin = getattr(e, "original_tournament_id", None) or e.tournament_id
        out.append(
            Applicant(
                entry_id=e.id,
                user_id=e.user_id,
                nickname=user.nickname if user else f"用户{e.user_id}",
                registered_tournament_id=origin,
                accept_reassign=bool(getattr(e, "accept_reassign", True)),
                rank_points=_rank_points(db, e.user_id, tour=tour_line),
                user_id_tiebreak=e.user_id,
                start_from_qual=bool(getattr(e, "start_from_qual", False)),
            )
        )
    return out


def preview_allocation(
    db: Session, slot_id: str, tour_line: str
) -> SlotAllocationResult:
    tours = tours_in_slot_line(db, slot_id, tour_line.upper())
    applicants = build_applicants(db, tours)
    return allocate_slot_entries(
        slot_id=slot_id,
        tour_line=tour_line.upper(),
        tours=_specs(tours),
        applicants=applicants,
    )


def apply_allocation(
    db: Session, slot_id: str, tour_line: str, *, dry_run: bool = False, force: bool = False
) -> dict:
    tours_list = tours_in_slot_line(db, slot_id, tour_line.upper())
    if not force:
        ok, reason = slot_can_allocate(tours_list)
        if not ok:
            raise ValueError(reason)

    result = preview_allocation(db, slot_id, tour_line)
    tours = {t.id: t for t in tours_list}

    applied = []
    if dry_run:
        return _result_payload(result, applied=[], dry_run=True)

    # 同步候选容量到赛事表
    for tid, c in result.capacities.items():
        t = tours.get(tid)
        if t:
            t.candidate_capacity = int(c)

    for plan in result.plans:
        entry = db.get(Entry, plan.entry_id)
        if not entry or entry.status != "alive":
            continue
        if not getattr(entry, "original_tournament_id", None):
            entry.original_tournament_id = entry.tournament_id

        old_tid = entry.tournament_id
        new_tid = plan.to_tournament_id
        if new_tid != old_tid:
            # 目标站是否已有该用户 alive
            clash = db.scalar(
                select(Entry).where(
                    Entry.user_id == entry.user_id,
                    Entry.tournament_id == new_tid,
                    Entry.status == "alive",
                    Entry.id != entry.id,
                )
            )
            if clash:
                # 无法迁站：留在原站资格赛
                entry.draw = "qual"
                applied.append(
                    {
                        "entryId": entry.id,
                        "error": "target_occupied",
                        "draw": "qual",
                        "tournamentId": old_tid,
                    }
                )
                continue
            old_t = tours.get(old_tid)
            new_t = tours.get(new_tid)
            if old_t and old_t.entry_count > 0:
                old_t.entry_count -= 1
            if new_t:
                new_t.entry_count = int(new_t.entry_count or 0) + 1
            entry.tournament_id = new_tid

        entry.draw = plan.draw
        entry.day_index = _day_index_for(db, entry.tournament_id, entry.draw or "main")
        applied.append(
            {
                "entryId": entry.id,
                "userId": entry.user_id,
                "from": plan.from_tournament_id,
                "to": entry.tournament_id,
                "draw": entry.draw,
                "reason": plan.reason,
                "rank": plan.rank,
            }
        )

    db.commit()
    # 调剂完成后：为本线各站存活单打发放双打席，并按排名发放首日轮空
    try:
        from app.domain.bye_ops import grant_singles_day1_byes
        from app.domain.doubles_entry_ops import grant_doubles_seats_for_tournament

        rank_by_tour: dict = {}
        for plan in result.plans:
            tid = plan.to_tournament_id
            rank_by_tour.setdefault(tid, {})[plan.entry_id] = int(plan.rank or 10**9)
        for tid in {p.to_tournament_id for p in result.plans}:
            grant_doubles_seats_for_tournament(db, tid)
            grant_singles_day1_byes(
                db, tid, rank_hint=rank_by_tour.get(tid)
            )
        db.commit()
    except Exception:
        db.rollback()
    return _result_payload(result, applied=applied, dry_run=False)


def _result_payload(
    result: SlotAllocationResult, *, applied: list, dry_run: bool
) -> dict:
    return {
        "dryRun": dry_run,
        "slotId": result.slot_id,
        "tour": result.tour,
        "n": result.n,
        "m": result.m,
        "soloAutoMain": result.solo_auto_main,
        "capacities": result.capacities,
        "alpha": result.alpha,
        "notes": result.notes,
        "plans": [
            {
                "entryId": p.entry_id,
                "userId": p.user_id,
                "nickname": p.nickname,
                "fromTournamentId": p.from_tournament_id,
                "toTournamentId": p.to_tournament_id,
                "draw": p.draw,
                "reason": p.reason,
                "rank": p.rank,
                "acceptReassign": p.accept_reassign,
                "startFromQual": bool(getattr(p, "start_from_qual", False)),
                "rankPoints": p.rank_points,
            }
            for p in result.plans
        ],
        "applied": applied,
    }


def registration_board(db: Session, slot_id: str, tour_line: str) -> dict:
    slot = db.get(CalendarSlot, slot_id)
    tours = tours_in_slot_line(db, slot_id, tour_line.upper())
    specs = _specs(tours)
    applicants = build_applicants(db, tours)
    n = len(applicants)
    c_map, d_map, alpha, m, _t_map = compute_slot_capacities(specs, n)
    preview = allocate_slot_entries(
        slot_id=slot_id,
        tour_line=tour_line.upper(),
        tours=specs,
        applicants=applicants,
    )
    plan_by_entry = {p.entry_id: p for p in preview.plans}

    tour_rows = []
    for t in tours:
        alive_n = db.scalar(
            select(func.count())
            .select_from(Entry)
            .where(Entry.tournament_id == t.id, Entry.status == "alive")
        ) or 0
        main_n = db.scalar(
            select(func.count())
            .select_from(Entry)
            .where(
                Entry.tournament_id == t.id,
                Entry.status == "alive",
                Entry.draw == "main",
            )
        ) or 0
        qual_n = db.scalar(
            select(func.count())
            .select_from(Entry)
            .where(
                Entry.tournament_id == t.id,
                Entry.status == "alive",
                Entry.draw == "qual",
            )
        ) or 0
        tour_rows.append(
            {
                "id": t.id,
                "name": t.name,
                "level": t.level,
                "capacity": t.capacity,
                "candidateCapacity": c_map.get(t.id, t.candidate_capacity),
                "qualCandidateCapacity": d_map.get(t.id, 0),
                "alpha": alpha.get(t.id, 0),
                "alive": int(alive_n),
                "main": int(main_n),
                "qual": int(qual_n),
                "status": t.status,
            }
        )

    entry_rows = []
    for a in sorted(applicants, key=lambda x: (-x.rank_points, x.user_id)):
        e = db.get(Entry, a.entry_id)
        plan = plan_by_entry.get(a.entry_id)
        entry_rows.append(
            {
                "entryId": a.entry_id,
                "userId": a.user_id,
                "nickname": a.nickname,
                "registeredTournamentId": a.registered_tournament_id,
                "currentTournamentId": e.tournament_id if e else a.registered_tournament_id,
                "draw": e.draw if e else "",
                "acceptReassign": a.accept_reassign,
                "startFromQual": bool(a.start_from_qual),
                "rankPoints": a.rank_points,
                "proposed": {
                    "toTournamentId": plan.to_tournament_id,
                    "draw": plan.draw,
                    "reason": plan.reason,
                    "rank": plan.rank,
                }
                if plan
                else None,
            }
        )

    return {
        "slot": {
            "id": slot_id,
            "label": slot.label if slot else slot_id,
            "note": slot.note if slot else "",
            "registrationClosed": line_registration_is_closed(slot, tour_line) if slot else False,
        },
        "tour": tour_line.upper(),
        "n": n,
        "m": m,
        "soloAutoMain": preview.solo_auto_main,
        "notes": preview.notes,
        "tournaments": tour_rows,
        "entries": entry_rows,
    }


def admin_register_user(
    db: Session,
    *,
    user_id: int,
    tournament_id: str,
    accept_reassign: bool = True,
    start_from_qual: bool = False,
) -> Tuple[Entry, str]:
    from datetime import date as _date

    today = _date.today()
    user = db.get(User, user_id)
    if not user:
        raise ValueError("用户不存在")
    tour = db.get(Tournament, tournament_id)
    if not tour:
        raise ValueError("赛事不存在")
    ok, reason = tournament_accepts_registration(
        tour, today=today, db=db, ignore_registration_closed=True
    )
    if not ok:
        raise ValueError(reason)

    existing = db.scalar(
        select(Entry).where(
            Entry.user_id == user_id,
            Entry.tournament_id == tournament_id,
            Entry.status == "alive",
        )
    )
    if existing:
        raise ValueError("该用户已报名本站")

    block = same_week_same_tour_block_reason(db, user_id=user_id, tournament=tour)
    if block:
        raise ValueError(block)

    line = tours_in_slot_line(db, tour.slot_id, tour.tour)
    specs = _specs(line)
    early_draw, early_reason = register_draw_for_tournament(tour, today=today)
    if early_draw:
        draw, reason = early_draw, early_reason
    else:
        target_before = db.scalar(
            select(func.count())
            .select_from(Entry)
            .where(Entry.tournament_id == tournament_id, Entry.status == "alive")
        ) or 0
        line_before = 0
        for t in line:
            line_before += db.scalar(
                select(func.count())
                .select_from(Entry)
                .where(Entry.tournament_id == t.id, Entry.status == "alive")
            ) or 0

        draw, reason = provisional_draw_for_register(
            tours_same_line=specs,
            target=TourSpec(tour.id, tour.name, tour.level or "", int(tour.capacity or 0)),
            line_alive_count_after=line_before + 1,
            target_alive_before=int(target_before),
            start_from_qual=bool(start_from_qual),
        )

    now = int(time.time() * 1000)
    entry = Entry(
        id=f"entry-{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        tournament_id=tournament_id,
        draw=draw,
        status="alive",
        day_index=_day_index_for(db, tournament_id, "main" if draw == "pending" else draw),
        revive_used=False,
        accept_reassign=False if start_from_qual else accept_reassign,
        start_from_qual=bool(start_from_qual),
        original_tournament_id=tournament_id,
        registered_at_ms=now,
    )
    db.add(entry)
    tour.entry_count = int(tour.entry_count or 0) + 1
    # 刷新候选容量展示（提前报名仅作预估）
    line_n = sum(
        int(
            db.scalar(
                select(func.count())
                .select_from(Entry)
                .where(Entry.tournament_id == t.id, Entry.status == "alive")
            )
            or 0
        )
        for t in line
    ) + 1
    c_map, _, _ = compute_candidate_capacities(specs, line_n)
    if tournament_id in c_map:
        tour.candidate_capacity = c_map[tournament_id]
    db.commit()
    db.refresh(entry)
    if draw == "pending":
        msg = "报名成功（提前报名 · 开赛前统一调剂正赛/资格赛）"
    else:
        msg = f"报名成功（{('正赛' if draw == 'main' else '资格赛')} · {reason}）"
    return entry, msg


def ensure_scheduled_wta_close_and_allocate(db: Session) -> list[dict]:
    """WTA 定时截止到达后：关闭本线报名，并对仍 pending 的报名强制调剂。"""
    now = _now_ms()
    slots = list(db.scalars(select(CalendarSlot)))
    out: list[dict] = []
    for slot in slots:
        close_at = int(getattr(slot, "wta_registration_close_at_ms", 0) or 0)
        already = bool(getattr(slot, "wta_registration_closed", False))
        if not already and not (close_at and now >= close_at):
            continue
        if close_at and now < close_at and not already:
            continue
        if not already:
            slot.wta_registration_closed = True
            db.commit()
        tours = tours_in_slot_line(db, slot.id, "WTA")
        if not tours:
            out.append({"slotId": slot.id, "tour": "WTA", "ok": True, "closed": True, "n": 0})
            continue
        pending_n = int(
            db.scalar(
                select(func.count())
                .select_from(Entry)
                .where(
                    Entry.tournament_id.in_([t.id for t in tours]),
                    Entry.status == "alive",
                    Entry.draw == "pending",
                )
            )
            or 0
        )
        if pending_n <= 0:
            out.append(
                {
                    "slotId": slot.id,
                    "tour": "WTA",
                    "ok": True,
                    "closed": True,
                    "allocated": False,
                    "pending": 0,
                }
            )
            continue
        try:
            payload = apply_allocation(db, slot.id, "WTA", dry_run=False, force=True)
            out.append(
                {
                    "slotId": slot.id,
                    "tour": "WTA",
                    "ok": True,
                    "closed": True,
                    "allocated": True,
                    "n": payload.get("n"),
                }
            )
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            out.append(
                {"slotId": slot.id, "tour": "WTA", "ok": False, "reason": str(exc)}
            )
    return out


def ensure_allocations_due(
    db: Session, *, today=None, days_before: int = 1
) -> list[dict]:
    """临近开赛（默认开赛前 1 天起、开赛日前）对仍有 pending 报名的时段执行调剂。"""
    from datetime import date as _date, timedelta

    today = today or _date.today()
    # 找有 pending 报名的赛事所属 slot
    pending_entries = list(
        db.scalars(select(Entry).where(Entry.status == "alive", Entry.draw == "pending"))
    )
    slot_tours: dict[str, set[str]] = {}
    for e in pending_entries:
        t = db.get(Tournament, e.tournament_id)
        if not t or not t.slot_id:
            continue
        slot_tours.setdefault(t.slot_id, set()).add((t.tour or "ATP").upper())

    out = []
    for slot_id, tours_set in slot_tours.items():
        tours_all = list(
            db.scalars(select(Tournament).where(Tournament.slot_id == slot_id))
        )
        start = slot_earliest_start(tours_all)
        if not start:
            continue
        # 开赛前窗口：today <= start-1 ... today < start → 即 start-days_before <= today < start
        if not (start - timedelta(days=days_before) <= today < start):
            continue
        ok, reason = slot_can_allocate(tours_all, today=today)
        if not ok:
            out.append({"slotId": slot_id, "ok": False, "reason": reason})
            continue
        for tour_line in sorted(tours_set):
            try:
                payload = apply_allocation(db, slot_id, tour_line, dry_run=False)
                out.append({"slotId": slot_id, "tour": tour_line, "ok": True, "n": payload.get("n")})
            except Exception as exc:  # noqa: BLE001
                out.append({"slotId": slot_id, "tour": tour_line, "ok": False, "reason": str(exc)})
    return out


def materialize_season_events(
    db: Session,
    *,
    season: int = 2026,
    as_of=None,
    opened_only: bool = False,
    create_sim_users: bool = False,
) -> dict:
    """把 SeasonEvent 物化为 Tournament（默认含未开赛全年站）。"""
    from datetime import date as _date
    import random

    from app.domain.sim_season import (
        LEVEL_PROFILE,
        _materialize_event,
        _norm_level,
        ensure_sim_users,
    )
    from app.domain.united_cup import is_excluded_team_event
    from app.models import SeasonEvent

    as_of = as_of or _date.today()
    events = list(
        db.scalars(
            select(SeasonEvent)
            .where(SeasonEvent.season == season)
            .order_by(SeasonEvent.start_date.asc())
        )
    )
    if opened_only:
        events = [e for e in events if e.start_date and e.start_date <= as_of]
    events = [
        e
        for e in events
        if not is_excluded_team_event(
            e.name,
            name_zh=e.name_zh or "",
            city=e.city or "",
            level=e.level or "",
            external_id=e.external_id or "",
        )
        and (
            _norm_level(e.level) in LEVEL_PROFILE
            or "FINAL" in (e.level or "").upper()
        )
        and _norm_level(e.level) != "UNITED CUP"
    ]
    rng = random.Random(season)
    pap_cache = {}
    draw_refs = None
    try:
        from app.domain.sync_official_ladders import attach_draw_ids, load_draw_refs

        attach_draw_ids(db, season=season, prefer_live=True)
        draw_refs = load_draw_refs(season, prefer_live=True)
    except Exception:
        draw_refs = None

    n = 0
    for ev in events:
        _materialize_event(
            db, ev, as_of=as_of, rng=rng, pap_cache=pap_cache, draw_refs=draw_refs
        )
        n += 1
        if n % 20 == 0:
            db.commit()
    db.commit()
    if create_sim_users:
        ensure_sim_users(db, 400, rng=rng)
    return {
        "ok": True,
        "season": season,
        "materialized": n,
        "openedOnly": opened_only,
        "asOf": as_of.isoformat(),
        "simUsers": bool(create_sim_users),
    }


def list_slots(db: Session) -> List[dict]:
    slots = list(db.scalars(select(CalendarSlot).order_by(CalendarSlot.id.asc())))
    out = []
    for s in slots:
        tours = list(db.scalars(select(Tournament).where(Tournament.slot_id == s.id)))
        out.append(
            {
                "id": s.id,
                "label": s.label,
                "note": s.note,
                "registrationClosed": bool(getattr(s, "registration_closed", False)),
                "wtaRegistrationClosed": line_registration_is_closed(s, "WTA"),
                "wtaRegistrationCloseAtMs": int(
                    getattr(s, "wta_registration_close_at_ms", 0) or 0
                ),
                "tournaments": [
                    {"id": t.id, "name": t.name, "tour": t.tour, "level": t.level}
                    for t in tours
                ],
            }
        )
    return out
