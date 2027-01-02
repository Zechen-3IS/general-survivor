"""进行中赛事：按丘网签表刷新比分/开赛态，不重放模拟选人。"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawl.live_tennis_draw import (
    QiuMatch,
    doubles_section_for_tour,
    fetch_doubles_matches,
    fetch_draw_html,
    fetch_singles_matches,
    format_qiu_score,
    is_placeholder_name,
    resolve_live_status,
    section_for_tour,
)
from app.domain.match_pick_lock import match_scoreboard_moved
from app.domain.settlement import settle_finished_matches
from app.domain.players import player_world_rank
from app.models import Entry, Match, Tournament, TournamentDay

logger = logging.getLogger(__name__)

_THROTTLE: Dict[str, float] = {}
_THROTTLE_LOCK = threading.Lock()

STATUS_LABEL = {
    "scheduled": "未开赛",
    "in_progress": "比赛中",
    "finished": "完赛",
}

# 本地 Seed 示意站，不作为「本周正在比」的首页/选人默认
SEED_TOURNAMENT_IDS = frozenset(
    {
        "t-montreal-1000",
        "t-toronto-1000",
        "t-washington-500",
    }
)


def format_start_texts(unix: Optional[int], tz: Optional[object] = None) -> dict:
    if not unix:
        return {"startAtText": "", "startAtLocal": ""}
    from app.domain.play_day import _zone

    et = datetime.fromtimestamp(int(unix), tz=ZoneInfo("America/New_York"))
    local = datetime.fromtimestamp(int(unix), tz=_zone(tz))
    return {
        "startAtText": f"{et.month}/{et.day} {et:%H:%M} 美东",
        "startAtLocal": f"{local.month}/{local.day} {local:%H:%M}",
    }


def format_cn_date(value: Optional[date]) -> str:
    if not value:
        return ""
    return f"{value.month}月{value.day}日"


def match_local_date(m: Match) -> Optional[date]:
    from app.domain.play_day import match_play_date

    return match_play_date(m)


def pick_date_label(matches: Sequence[Match], fallback: Optional[date] = None) -> tuple[str, str]:
    dates = sorted({d for d in (match_local_date(m) for m in matches) if d})
    if not dates and fallback:
        dates = [fallback]
    if not dates:
        return "", ""
    labels = [format_cn_date(d) for d in dates]
    if len(labels) == 1:
        text = labels[0]
    elif len(labels) == 2:
        text = f"{labels[0]}、{labels[1]}"
    else:
        text = f"{labels[0]}–{labels[-1]}"
    return text, dates[0].isoformat()


def _unfinished_match_count(db: Session, tournament_id: str) -> int:
    matches = list(db.scalars(select(Match).where(Match.tournament_id == tournament_id)))
    return sum(
        1
        for m in matches
        if is_displayable_match(m) and (m.status or "") != "finished"
    )


def tournament_has_started_play(db: Session, tournament_id: str) -> bool:
    """资格赛可能早于赛历 start_date 开打。比分板动过即可结算。"""
    for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id)):
        if (m.discipline or "singles").lower() == "doubles":
            continue
        if (m.status or "") in ("in_progress", "finished"):
            return True
        if (m.score_text or "").strip() or m.winner_player_id:
            return True
    return False


def tournament_should_settle(db: Session, t: Optional[Tournament]) -> bool:
    if not t:
        return False
    if tournament_is_live(t):
        return True
    return tournament_has_started_play(db, t.id)


def tournament_is_live(t: Tournament, *, today: Optional[date] = None) -> bool:
    today = today or date.today()
    if t.start_date and t.start_date > today:
        return False
    if t.end_date and today <= t.end_date:
        return True
    if t.end_date and today <= t.end_date + timedelta(days=4):
        return True
    if t.end_date and today > t.end_date + timedelta(days=4):
        return False
    return (t.status or "") in ("open", "live")


def tournament_is_finished(
    db: Session,
    t: Tournament,
    *,
    today: Optional[date] = None,
) -> bool:
    """赛事是否已真正结束（用于「完赛」列表，避免未结束站提前出现）。"""
    today = today or date.today()
    if not t:
        return False
    # 赛历未开赛：即使模拟赛季误标 closed 也不算完赛
    if t.start_date and t.start_date > today:
        return False
    end = t.end_date
    if not end:
        return False
    matches = list(db.scalars(select(Match).where(Match.tournament_id == t.id)))
    live = [m for m in matches if is_displayable_match(m)]
    if live and any((m.status or "") != "finished" for m in live):
        return False
    if end < today:
        return True
    if end > today:
        return False
    if not live:
        return False
    return all((m.status or "") == "finished" for m in live)


def tournament_has_started(t: Tournament, *, today: Optional[date] = None) -> bool:
    today = today or date.today()
    if not t or not t.start_date:
        return True
    return t.start_date <= today


def sync_tournament_status(db: Session, t: Tournament, *, today: Optional[date] = None) -> bool:
    """根据赛历/比分将 tournament 标记为 closed；未开赛则纠正误标的 closed。"""
    today = today or date.today()
    if t.start_date and t.start_date > today:
        if (t.status or "") == "closed":
            t.status = "upcoming"
            t.status_label = "未开赛"
            db.flush()
        return False
    if tournament_is_finished(db, t, today=today):
        if (t.status or "") != "closed":
            t.status = "closed"
            t.status_label = "已结束"
            db.flush()
        return True
    if (t.status or "") == "closed":
        if t.end_date and t.end_date >= today:
            t.status = "open"
            t.status_label = "进行中"
            db.flush()
    return False


def refresh_user_tournament_live(
    db: Session,
    tournament_ids: Sequence[str],
    *,
    min_interval_sec: float = 25,
) -> None:
    """刷新用户相关进行中站的丘网签表/结算。"""
    seen: set[str] = set()
    for tid in tournament_ids:
        if not tid or tid in seen:
            continue
        seen.add(tid)
        t = db.get(Tournament, tid)
        if not t or t.id in SEED_TOURNAMENT_IDS:
            continue
        if tournament_is_finished(db, t):
            sync_tournament_status(db, t)
            continue
        if not tournament_is_live(t):
            continue
        try:
            refresh_tournament_live(db, t.id, min_interval_sec=min_interval_sec, settle=True)
            db.refresh(t)
            sync_tournament_status(db, t)
        except Exception as exc:  # noqa: BLE001
            logger.warning("refresh user tournament %s failed: %s", tid, exc)


def catch_up_user_entries(db: Session, user_id: int, *, seed: int = 2026) -> None:
    """打开「我的」时：仅结算卡住的 alive 站 + 拉进行中站实时比分（不全量重放）。"""
    from app.domain.tournament_replay import sync_and_replay_tournament

    today = date.today()
    entries = list(db.scalars(select(Entry).where(Entry.user_id == user_id)))
    replay_ids: List[str] = []
    live_ids: List[str] = []
    for e in entries:
        t = db.get(Tournament, e.tournament_id)
        if not t or t.id in SEED_TOURNAMENT_IDS:
            continue
        if t.start_date and t.start_date > today:
            continue
        if tournament_is_live(t, today=today):
            live_ids.append(t.id)
            continue
        if (
            e.status == "alive"
            and t.end_date
            and t.end_date < today
        ):
            replay_ids.append(t.id)

    if live_ids:
        refresh_user_tournament_live(db, live_ids, min_interval_sec=20)

    for tid in sorted(set(replay_ids)):
        t = db.get(Tournament, tid)
        if not t:
            continue
        try:
            sync_and_replay_tournament(
                db,
                tid,
                include_qualifying=True,
                seed=seed,
                max_entries=0,
            )
            sync_tournament_status(db, t)
        except Exception as exc:  # noqa: BLE001
            logger.warning("catch up replay %s failed: %s", tid, exc)
    if replay_ids or live_ids:
        try:
            db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("catch up commit failed: %s", exc)
            db.rollback()


def live_match_payload(m: Match, *, round_label: str = "") -> dict:
    from app.domain.players import enrich_player

    unix = int((getattr(m, "start_at_ms", 0) or 0) / 1000) or None
    from app.domain.venue_tz import tz_for_match

    times = format_start_texts(unix, tz_for_match(m))
    status = m.status or "scheduled"
    score = format_qiu_score(m.score_text or "") or (m.score_text or "")
    return {
        "id": m.id,
        "dayIndex": m.day_index,
        "court": m.court or "",
        "status": status,
        "statusText": STATUS_LABEL.get(status, status),
        "startHint": m.start_hint or "",
        "scoreText": score,
        "winnerPlayerId": m.winner_player_id,
        "pickClosed": match_scoreboard_moved(m),
        "source": m.source or "",
        "lastSyncedAt": m.last_synced_at_ms or 0,
        "startAtMs": getattr(m, "start_at_ms", 0) or 0,
        "roundLabel": round_label,
        **times,
        "players": [
            enrich_player(m.player_a_id, m.player_a_name, m.player_a_rank),
            enrich_player(m.player_b_id, m.player_b_name, m.player_b_rank),
        ],
    }


def live_doubles_match_payload(m: Match, *, round_label: str = "") -> dict:
    unix = int((getattr(m, "start_at_ms", 0) or 0) / 1000) or None
    from app.domain.venue_tz import tz_for_match

    times = format_start_texts(unix, tz_for_match(m))
    status = m.status or "scheduled"
    score = format_qiu_score(m.score_text or "") or (m.score_text or "")

    def side(p1_id, p1_name, p1_rank, p2_id, p2_name, team_id):
        return {
            "teamId": team_id or "",
            "player1": {"id": p1_id, "name": p1_name, "rank": p1_rank},
            "player2": {"id": p2_id or "", "name": p2_name or ""} if p2_id or p2_name else None,
            "label": f"{p1_name}" + (f" / {p2_name}" if p2_name else ""),
        }

    team_a = side(
        m.player_a_id,
        m.player_a_name,
        m.player_a_rank,
        m.player_a2_id,
        m.player_a2_name,
        m.team_a_id,
    )
    team_b = side(
        m.player_b_id,
        m.player_b_name,
        m.player_b_rank,
        m.player_b2_id,
        m.player_b2_name,
        m.team_b_id,
    )
    return {
        "id": m.id,
        "dayIndex": m.day_index,
        "court": m.court or "",
        "status": status,
        "statusText": STATUS_LABEL.get(status, status),
        "startHint": m.start_hint or "",
        "scoreText": score,
        "winnerTeamId": m.winner_team_id,
        "winnerPlayerId": m.winner_team_id,
        "pickClosed": match_scoreboard_moved(m),
        "discipline": "doubles",
        "source": m.source or "",
        "lastSyncedAt": m.last_synced_at_ms or 0,
        "startAtMs": getattr(m, "start_at_ms", 0) or 0,
        "roundLabel": round_label,
        **times,
        "teamA": team_a,
        "teamB": team_b,
        "players": [
            {"id": team_a["teamId"] or m.player_a_id, "name": team_a["label"]},
            {"id": team_b["teamId"] or m.player_b_id, "name": team_b["label"]},
        ],
    }


def _pair_key(a: str, b: str) -> Tuple[str, str]:
    x, y = (a or ""), (b or "")
    return (x, y) if x <= y else (y, x)


def _team_pair_key(a: str, b: str) -> Tuple[str, str]:
    return _pair_key(a or "", b or "")


def apply_live_qiu_matches(
    db: Session,
    t: Tournament,
    qiu_matches: Sequence[QiuMatch],
    *,
    discipline: Optional[str] = None,
) -> dict:
    """按球员/组合对更新已有场次的状态/比分；必要时补入新对阵。不删除、不重放。"""
    from app.domain.tournament_replay import (
        REAL_MATCH_SOURCE,
        _assign_day_indices,
        _assign_doubles_day_indices,
    )

    disc = (discipline or "").lower()
    if not disc and qiu_matches:
        disc = (getattr(qiu_matches[0], "discipline", None) or "singles").lower()
    if not disc:
        disc = "singles"

    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    existing = list(db.scalars(select(Match).where(Match.tournament_id == t.id)))
    if disc == "doubles":
        existing = [m for m in existing if (m.discipline or "") == "doubles"]
    else:
        existing = [m for m in existing if (m.discipline or "singles") != "doubles"]
    by_id = {m.id: m for m in existing}
    by_pair: Dict[Tuple[str, str], Match] = {}
    for m in existing:
        if disc == "doubles":
            by_pair[_team_pair_key(m.team_a_id or "", m.team_b_id or "")] = m
        else:
            by_pair[_pair_key(m.player_a_id, m.player_b_id)] = m

    if disc == "doubles":
        day_map = _assign_doubles_day_indices(qiu_matches)
    else:
        day_map = _assign_day_indices(days, qiu_matches, level=t.level or "250")
    now = int(time.time() * 1000)
    now_unix = time.time()
    updated = inserted = 0
    from app.domain.match_sync import _lock_picks_for_match

    for qm in qiu_matches:
        if (qm.player_b_name or "") in ("轮空", "BYE") or (qm.player_a_name or "") in (
            "轮空",
            "BYE",
        ):
            continue
        if is_placeholder_name(qm.player_a_name) or is_placeholder_name(qm.player_b_name):
            continue
        status = resolve_live_status(
            winner_id=qm.winner_player_id or getattr(qm, "winner_team_id", None),
            tennis_score=qm.score_text or "",
            start_unix=qm.start_at_unix,
            now_ts=now_unix,
        )
        mid = f"{t.id}-qiu-{qm.competition_id}"
        lookup = (
            _team_pair_key(getattr(qm, "team_a_id", "") or "", getattr(qm, "team_b_id", "") or "")
            if disc == "doubles"
            else _pair_key(qm.player_a_id, qm.player_b_id)
        )
        row = by_id.get(mid) or by_pair.get(lookup)
        start_ms = int(qm.start_at_unix * 1000) if qm.start_at_unix else 0
        score = format_qiu_score(qm.score_text or "") or (qm.score_text or "")
        if row is None:
            day_i = int(day_map.get(qm.competition_id, days[-1].t if days and disc != "doubles" else 1))
            row = Match(
                id=mid,
                tournament_id=t.id,
                day_index=day_i,
                court=qm.court or "",
                status=status,
                start_hint=qm.round_abbr or "",
                discipline=disc,
                player_a_id=qm.player_a_id,
                player_a_name=qm.player_a_name,
                player_a_rank=player_world_rank(qm.player_a_id, qm.player_a_name),
                player_b_id=qm.player_b_id,
                player_b_name=qm.player_b_name,
                player_b_rank=player_world_rank(qm.player_b_id, qm.player_b_name),
                player_a2_id=(getattr(qm, "player_a2_id", None) or None) or None,
                player_a2_name=(getattr(qm, "player_a2_name", None) or None) or None,
                player_b2_id=(getattr(qm, "player_b2_id", None) or None) or None,
                player_b2_name=(getattr(qm, "player_b2_name", None) or None) or None,
                team_a_id=(getattr(qm, "team_a_id", None) or None) or None,
                team_b_id=(getattr(qm, "team_b_id", None) or None) or None,
                winner_player_id=qm.winner_player_id if status == "finished" else None,
                winner_team_id=(
                    getattr(qm, "winner_team_id", None) if status == "finished" and disc == "doubles" else None
                ),
                score_text=score,
                source=REAL_MATCH_SOURCE,
                last_synced_at_ms=now,
                admin_override=False,
                start_at_ms=start_ms,
            )
            db.add(row)
            by_id[mid] = row
            by_pair[lookup] = row
            inserted += 1
        else:
            row.status = status
            row.score_text = score
            row.discipline = disc
            row.winner_player_id = qm.winner_player_id if status == "finished" else None
            if disc == "doubles":
                row.winner_team_id = getattr(qm, "winner_team_id", None) if status == "finished" else None
                if getattr(qm, "player_a2_id", None):
                    row.player_a2_id = qm.player_a2_id
                    row.player_a2_name = qm.player_a2_name or row.player_a2_name
                if getattr(qm, "player_b2_id", None):
                    row.player_b2_id = qm.player_b2_id
                    row.player_b2_name = qm.player_b2_name or row.player_b2_name
                if getattr(qm, "team_a_id", None):
                    row.team_a_id = qm.team_a_id
                if getattr(qm, "team_b_id", None):
                    row.team_b_id = qm.team_b_id
            if qm.court:
                row.court = qm.court
            if start_ms:
                row.start_at_ms = start_ms
            mapped_day = day_map.get(qm.competition_id)
            if mapped_day:
                row.day_index = int(mapped_day)
            if qm.round_abbr:
                row.start_hint = qm.round_abbr
            if qm.player_a_name and not is_placeholder_name(qm.player_a_name):
                row.player_a_name = qm.player_a_name
            if qm.player_b_name and not is_placeholder_name(qm.player_b_name):
                row.player_b_name = qm.player_b_name
            if not int(row.player_a_rank or 0):
                row.player_a_rank = player_world_rank(row.player_a_id, row.player_a_name)
            if not int(row.player_b_rank or 0):
                row.player_b_rank = player_world_rank(row.player_b_id, row.player_b_name)
            row.source = REAL_MATCH_SOURCE
            row.last_synced_at_ms = now
            updated += 1
        if match_scoreboard_moved(row) or status in ("in_progress", "finished"):
            _lock_picks_for_match(db, row.id)

    db.flush()
    from app.domain.play_day import align_calendar_days

    align_calendar_days(db, t.id)

    unfinished = False
    live_rows = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == t.id))
        if is_displayable_match(m)
    ]
    if live_rows:
        unfinished = any((m.status or "") != "finished" for m in live_rows)
    if unfinished:
        t.status = "open"
        t.status_label = "进行中"

    return {
        "updated": updated,
        "inserted": inserted,
        "unfinished": unfinished,
        "discipline": disc,
    }


def refresh_tournament_live(
    db: Session,
    tournament_id: str,
    *,
    min_interval_sec: float = 20,
    settle: bool = True,
) -> dict:
    with _THROTTLE_LOCK:
        last = _THROTTLE.get(tournament_id, 0.0)
        now = time.time()
        if now - last < min_interval_sec:
            return {
                "ok": True,
                "skipped": "throttled",
                "tournamentId": tournament_id,
            }
        _THROTTLE[tournament_id] = now

    t = db.get(Tournament, tournament_id)
    if not t:
        return {"ok": False, "error": "赛事不存在", "tournamentId": tournament_id}
    from app.domain.venue_tz import remember_schedule_dates, remember_tournament_tz

    remember_tournament_tz(t)

    from app.domain.tournament_replay import find_season_event_for_tournament, resolve_qiu_draw_id

    ev = find_season_event_for_tournament(db, t)
    draw_id, year = resolve_qiu_draw_id(db, ev, t)
    if not draw_id:
        return {"ok": False, "error": "无丘网 drawId", "tournamentId": tournament_id}

    try:
        html = fetch_draw_html(draw_id, year)
        qiu = fetch_singles_matches(
            draw_id,
            year,
            tour=t.tour or "ATP",
            section=section_for_tour(t.tour or "ATP"),
            include_qualifying=True,
            html=html,
            city=t.city or "",
            tournament_name=t.name or "",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("live fetch failed %s: %s", tournament_id, exc)
        return {"ok": False, "error": str(exc), "tournamentId": tournament_id}

    doubles: list = []
    try:
        doubles = fetch_doubles_matches(
            draw_id,
            year,
            tour=t.tour or "ATP",
            section=doubles_section_for_tour(t.tour or "ATP"),
            html=html,
            city=t.city or "",
            tournament_name=t.name or "",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("live doubles fetch failed %s: %s", tournament_id, exc)

    raw_qiu = list(qiu)
    raw_doubles = list(doubles)
    qiu = [m for m in qiu if qiu_match_is_ready(m)]
    doubles = [m for m in doubles if qiu_match_is_ready(m)]
    try:
        from app.domain.bye_ops import sync_and_grant_day1_byes

        sync_and_grant_day1_byes(db, t, singles=raw_qiu, doubles=raw_doubles)
    except Exception:
        logger.exception("day1 bye sync failed %s", tournament_id)
    remember_schedule_dates(
        t.id,
        {
            int(m.start_at_unix): m.match_date
            for m in list(qiu) + list(doubles)
            if m.start_at_unix and m.match_date
        },
    )
    if not qiu and not doubles:
        db.commit()
        return {
            "ok": True,
            "skipped": "draw_not_ready",
            "tournamentId": t.id,
            "drawId": draw_id,
            "fetched": 0,
            "fetchedDoubles": 0,
        }

    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    from app.domain.match_schedule import schedule_needs_qual_realign
    from app.domain.play_day import align_calendar_days
    from app.domain.tournament_replay import realign_schedule_from_qiu_matches, upsert_matches_from_qiu

    existing = list(db.scalars(select(Match).where(Match.tournament_id == t.id)))
    has_real_singles = any(
        is_displayable_match(m) and (m.discipline or "singles").lower() != "doubles"
        for m in existing
    )
    applied: dict = {"updated": 0, "inserted": 0}
    if qiu:
        needs_realign = schedule_needs_qual_realign(days, qiu)
        # 已有真实签表时只补资格赛日，避免整表替换冲掉进行中的选人
        if needs_realign and not has_real_singles:
            realign_schedule_from_qiu_matches(
                db,
                t,
                qiu,
                season_event=ev,
                draw_id=draw_id,
                year=year,
            )
        if (needs_realign and not has_real_singles) or not has_real_singles:
            applied = upsert_matches_from_qiu(db, t, qiu, replace=True, discipline="singles")
        else:
            applied = apply_live_qiu_matches(db, t, qiu, discipline="singles")

    doubles_applied: dict = {"updated": 0, "inserted": 0}
    if doubles:
        doubles_applied = apply_live_qiu_matches(db, t, doubles, discipline="doubles")
    align_calendar_days(db, t.id)
    settled: list = []
    live_now = tournament_is_live(t)
    if settle and (live_now or tournament_has_started_play(db, t.id)):
        settled = settle_finished_matches(db, tournament_id=t.id)
    else:
        db.commit()
    return {
        "ok": True,
        "tournamentId": t.id,
        "drawId": draw_id,
        "fetched": len(qiu),
        "fetchedDoubles": len(doubles),
        "applied": applied,
        "doublesApplied": doubles_applied,
        "settled": len(settled) if isinstance(settled, list) else 0,
    }


DRAW_WATCH_DAYS_BEFORE = 5


def tournament_in_draw_watch(t: Tournament, *, today: Optional[date] = None) -> bool:
    """正赛开赛前 5 天开始盯签表。"""
    today = today or date.today()
    if not t or t.id in SEED_TOURNAMENT_IDS:
        return False
    if not t.start_date:
        return False
    if t.end_date and today > t.end_date + timedelta(days=4):
        return False
    watch_from = t.start_date - timedelta(days=DRAW_WATCH_DAYS_BEFORE)
    watch_until = t.end_date or t.start_date
    return watch_from <= today <= watch_until


def list_draw_watch_tournaments(db: Session, *, today: Optional[date] = None) -> List[Tournament]:
    today = today or date.today()
    return [
        t
        for t in db.scalars(select(Tournament))
        if tournament_in_draw_watch(t, today=today)
    ]


def list_poll_tournaments(db: Session, *, today: Optional[date] = None) -> List[Tournament]:
    today = today or date.today()
    seen: set[str] = set()
    out: List[Tournament] = []
    for t in list_live_tournaments(db, today=today) + list_draw_watch_tournaments(db, today=today):
        if t.id in seen:
            continue
        seen.add(t.id)
        out.append(t)
    return out


def list_live_tournaments(db: Session, *, today: Optional[date] = None) -> List[Tournament]:
    today = today or date.today()
    out: List[Tournament] = []
    for t in db.scalars(select(Tournament)):
        if t.id in SEED_TOURNAMENT_IDS:
            continue
        if t.start_date and t.start_date > today:
            continue
        if _unfinished_match_count(db, t.id) > 0:
            out.append(t)
            continue
        if not tournament_is_live(t, today=today):
            continue
        if t.end_date and today <= t.end_date:
            out.append(t)
    return out


def current_week_tournaments(db: Session, *, today: Optional[date] = None) -> List[Tournament]:
    """首页/选人默认：当前正在进行的巡回赛周（同 slot 的 ATP+WTA）。"""
    today = today or date.today()
    live = list_live_tournaments(db, today=today)
    if not live:
        return []

    def _rank(t: Tournament) -> tuple:
        return (
            _unfinished_match_count(db, t.id),
            t.end_date or date.min,
            t.start_date or date.min,
            t.id,
        )

    best = max(live, key=_rank)
    if not best.slot_id:
        return [best]
    return list(
        db.scalars(
            select(Tournament)
            .where(Tournament.slot_id == best.slot_id)
            .order_by(Tournament.tour.asc(), Tournament.start_date.asc())
        )
    )


def current_week_id_set(db: Session, *, today: Optional[date] = None) -> set:
    return {t.id for t in current_week_tournaments(db, today=today)}


def refresh_all_live(db: Session) -> dict:
    rows = []
    for t in list_poll_tournaments(db):
        live_now = tournament_is_live(t)
        try:
            rows.append(
                refresh_tournament_live(
                    db,
                    t.id,
                    min_interval_sec=15 if live_now else 45,
                    settle=tournament_should_settle(db, t),
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("live refresh failed %s", t.id)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            rows.append({"ok": False, "tournamentId": t.id, "error": str(exc)})
    return {"ok": True, "n": len(rows), "results": rows}


def _is_sim_player_name(name: str) -> bool:
    n = (name or "").strip()
    return n.startswith("模拟") or n.lower().startswith("sim-")


def qiu_match_is_ready(m: object) -> bool:
    names = [
        getattr(m, "player_a_name", None),
        getattr(m, "player_b_name", None),
        getattr(m, "player_a2_name", None),
        getattr(m, "player_b2_name", None),
    ]
    if any(is_placeholder_name(n) or _is_sim_player_name(n) for n in names if n):
        return False
    if not (getattr(m, "player_a_name", None) and getattr(m, "player_b_name", None)):
        return False
    if (getattr(m, "player_a_name", "") or "") in ("轮空", "BYE") or (
        getattr(m, "player_b_name", "") or ""
    ) in ("轮空", "BYE"):
        return False
    return True


def is_displayable_match(m: Match) -> bool:
    if (getattr(m, "source", None) or "").lower() == "sim":
        return False
    names = [
        m.player_a_name,
        m.player_b_name,
        getattr(m, "player_a2_name", None),
        getattr(m, "player_b2_name", None),
    ]
    if any(is_placeholder_name(n) or _is_sim_player_name(n) for n in names):
        return False
    if (m.player_a_name or "") in ("轮空", "BYE") or (m.player_b_name or "") in ("轮空", "BYE"):
        return False
    return True


def _qual_day_ids(days: Sequence[TournamentDay]) -> set:
    from app.domain.day_labels import is_qual_day

    return {int(d.t) for d in days if is_qual_day(d)}


def _displayable_singles(matches: List[Match]) -> List[Match]:
    return [
        m
        for m in matches
        if is_displayable_match(m)
        and (getattr(m, "discipline", None) or "singles").lower() != "doubles"
    ]


def _displayable_doubles(matches: List[Match]) -> List[Match]:
    return [
        m
        for m in matches
        if is_displayable_match(m)
        and (getattr(m, "discipline", None) or "").lower() == "doubles"
    ]


def _day_payload(days: List[TournamentDay], day_row: Optional[TournamentDay]) -> dict:
    from app.domain.day_labels import day_label_for

    round_label = day_row.round_label if day_row else ""
    return {
        "dayIndex": int(day_row.t) if day_row else 0,
        "dayLabel": day_label_for(days, int(day_row.t)) if day_row else "",
        "localDate": day_row.local_date.isoformat() if day_row and day_row.local_date else "",
        "roundLabel": round_label or "",
    }


def _is_qual_pool_match(m: Match, qual_ids: set) -> bool:
    from app.domain.match_schedule import is_qual_match_row

    return is_qual_match_row(m) or int(m.day_index or 0) in qual_ids


def _pool_for_live(matches: List[Match], days: List[TournamentDay]) -> List[Match]:
    from app.domain.match_schedule import is_qual_match_row

    rows = _displayable_singles(matches)
    qual_ids = _qual_day_ids(days)
    qual = [m for m in rows if _is_qual_pool_match(m, qual_ids)]
    # 资格赛尚未打完时，观众看到的当前签表也是资格赛
    if qual and any((m.status or "") != "finished" for m in qual):
        return qual
    main = [
        m
        for m in rows
        if not is_qual_match_row(m) and int(m.day_index or 0) not in qual_ids
    ]
    if main:
        return main
    non_qual = [m for m in rows if not is_qual_match_row(m)]
    return non_qual or rows


def qualifying_unfinished(matches: List[Match], days: List[TournamentDay]) -> bool:
    rows = _displayable_singles(matches)
    qual_ids = _qual_day_ids(days)
    qual = [m for m in rows if _is_qual_pool_match(m, qual_ids)]
    return bool(qual) and any((m.status or "") != "finished" for m in qual)


def matches_for_entry_draw(
    matches: List[Match],
    days: List[TournamentDay],
    *,
    entry_draw: str,
) -> List[Match]:
    """按报名签位取可选场次池：资格赛未结束只给资格赛；结束后资格赛选手转入正赛。"""
    rows = _displayable_singles(matches)
    qual_ids = _qual_day_ids(days)
    qual = [m for m in rows if _is_qual_pool_match(m, qual_ids)]
    main = [m for m in rows if not _is_qual_pool_match(m, qual_ids)]
    draw = (entry_draw or "main").lower()
    unfinished_qual = bool(qual) and any((m.status or "") != "finished" for m in qual)
    if draw == "qual":
        if unfinished_qual:
            return qual
        return main or qual
    return main


def _round_slate(
    matches: List[Match], days: List[TournamentDay], focus: Match
) -> Tuple[List[Match], Optional[TournamentDay]]:
    from app.domain.play_day import current_play_slate

    return current_play_slate(matches, days, focus)


def current_round_matches(
    matches: List[Match],
    days: List[TournamentDay],
    *,
    pool: Optional[List[Match]] = None,
) -> Tuple[List[Match], Optional[TournamentDay]]:
    """当前未完成的选人段场次。"""
    from app.domain.play_day import day_row_for_slate

    rows = pool if pool is not None else _pool_for_live(matches, days)
    displayable = [m for m in rows if is_displayable_match(m)]
    if not displayable:
        return [], None
    unfinished = [m for m in displayable if (m.status or "") != "finished"]
    focus_pool = unfinished or displayable
    day_index = min(int(m.day_index or 0) for m in focus_pool if int(m.day_index or 0) > 0) if focus_pool else 0
    slate = [m for m in displayable if int(m.day_index or 0) == int(day_index)]
    if not slate:
        slate = focus_pool
    day_row = next((d for d in days if int(d.t) == int(day_index)), None)
    if day_row is None and slate:
        day_row = day_row_for_slate(days, slate, slate[0])
    return slate, day_row


def current_round_matches_for_draw(
    matches: List[Match],
    days: List[TournamentDay],
    *,
    entry_draw: str,
) -> Tuple[List[Match], Optional[TournamentDay]]:
    pool = matches_for_entry_draw(matches, days, entry_draw=entry_draw)
    return current_round_matches(matches, days, pool=pool)


def build_live_board(db: Session, tournament_id: str, *, refresh: bool = True) -> dict:
    t = db.get(Tournament, tournament_id)
    if not t:
        raise ValueError("赛事不存在")
    from app.domain.venue_tz import remember_tournament_tz

    remember_tournament_tz(t)
    sync_info: dict = {}
    if refresh and (tournament_is_live(t) or tournament_in_draw_watch(t)):
        live_now = tournament_is_live(t)
        sync_info = refresh_tournament_live(
            db,
            tournament_id,
            min_interval_sec=20 if live_now else 45,
            settle=tournament_should_settle(db, t),
        )
        db.refresh(t)
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    matches = list(
        db.scalars(select(Match).where(Match.tournament_id == tournament_id))
    )
    slate, day_row = current_round_matches(matches, days)
    doubles_pool = _displayable_doubles(matches)
    doubles_slate, doubles_day = current_round_matches(
        matches, days, pool=doubles_pool
    )

    last_sync = max((int(m.last_synced_at_ms or 0) for m in matches), default=0)
    round_label = day_row.round_label if day_row else ""
    doubles_round = doubles_day.round_label if doubles_day else ""
    return {
        "tournamentId": t.id,
        "name": t.name,
        "tour": t.tour,
        "live": tournament_is_live(t),
        "pollIntervalMs": 20000,
        "lastSyncedAt": last_sync,
        "sync": {k: sync_info.get(k) for k in ("ok", "skipped", "error", "fetched") if k in sync_info},
        "currentDay": _day_payload(days, day_row),
        "matches": [live_match_payload(m, round_label=round_label) for m in slate],
        "inProgress": sum(1 for m in slate if m.status == "in_progress"),
        "finished": sum(1 for m in slate if m.status == "finished"),
        "scheduled": sum(1 for m in slate if m.status == "scheduled"),
        "doublesDay": _day_payload(days, doubles_day),
        "doublesMatches": [
            live_doubles_match_payload(m, round_label=doubles_round) for m in doubles_slate
        ],
    }
