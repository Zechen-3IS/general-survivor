"""本站名单：该选人段全部完赛前，不公示玩家选人、当段结果和当段分数。"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DayResult,
    DoublesDailyPick,
    DoublesDayResult,
    DoublesEntry,
    Entry,
    Match,
    Tournament,
    User,
)

_BYE_NAMES = {"轮空", "BYE", "bye"}


def _is_bye_match(m: Match) -> bool:
    names = [
        m.player_a_name,
        m.player_b_name,
        getattr(m, "player_a2_name", None),
        getattr(m, "player_b2_name", None),
    ]
    return any(str(n or "").strip() in _BYE_NAMES for n in names)


def segment_all_finished(matches: Sequence[Match]) -> bool:
    playable = [m for m in matches if not _is_bye_match(m)]
    if not playable:
        return False
    return all((m.status or "") == "finished" for m in playable)


def singles_finished_days(matches: Sequence[Match], day_indexes: Iterable[int]) -> Set[int]:
    by_day: Dict[int, List[Match]] = {}
    for m in matches:
        if (m.discipline or "singles").lower() == "doubles":
            continue
        by_day.setdefault(int(m.day_index or 0), []).append(m)
    done = set()
    for day in day_indexes:
        if segment_all_finished(by_day.get(int(day), [])):
            done.add(int(day))
    return done


def doubles_finished_days(matches: Sequence[Match], day_indexes: Iterable[int]) -> Set[int]:
    by_day: Dict[int, List[Match]] = {}
    for m in matches:
        if (m.discipline or "").lower() != "doubles":
            continue
        by_day.setdefault(int(m.day_index or 0), []).append(m)
    done = set()
    for day in day_indexes:
        if segment_all_finished(by_day.get(int(day), [])):
            done.add(int(day))
    return done


def redact_timeline(timeline: List[dict], finished_days: Set[int]) -> List[dict]:
    out = []
    for cell in timeline or []:
        day = int(cell.get("dayIndex") or 0)
        item = dict(cell)
        revealed = day in finished_days
        item["picksRevealed"] = revealed
        if not revealed:
            item["pick"] = None
            item["result"] = None
        out.append(item)
    return out


def public_singles_view(
    entry: Entry,
    results: Sequence[DayResult],
    finished_days: Set[int],
) -> dict:
    status = (entry.status or "").lower()
    if status == "withdrawn":
        return {
            "status": "withdrawn",
            "points": float(entry.tournament_points or 0),
            "dayIndex": int(entry.day_index or 0),
        }
    revealed = [r for r in results if int(r.day_index) in finished_days]
    revealed.sort(key=lambda r: int(r.day_index))
    last = revealed[-1] if revealed else None
    public_status = "alive"
    points = 0.0
    day_index = int(entry.day_index or 0)
    if last:
        points = float(last.points or 0)
        day_index = int(last.day_index)
        if (last.outcome or "") in ("eliminated", "withdrawn"):
            public_status = "eliminated" if last.outcome == "eliminated" else "withdrawn"
        elif (last.outcome or "") in ("survived", "revived"):
            public_status = "alive"
    return {"status": public_status, "points": points, "dayIndex": day_index}


def public_doubles_view(
    entry: DoublesEntry,
    results: Sequence[DoublesDayResult],
    finished_days: Set[int],
) -> dict:
    status = (entry.status or "").lower()
    play = (entry.play_status or "alive").lower()
    if status == "withdrawn":
        return {
            "status": "withdrawn",
            "playStatus": play,
            "points": float(entry.personal_points or 0),
            "dayIndex": int(entry.day_index or 0),
        }
    revealed = [r for r in results if int(r.day_index) in finished_days]
    revealed.sort(key=lambda r: int(r.day_index))
    last = revealed[-1] if revealed else None
    public_play = "alive" if status == "paired" else play
    points = 0.0
    day_index = int(entry.day_index or 1)
    if last:
        points = float(last.personal_points or 0)
        day_index = int(last.day_index)
        if (last.outcome or "") in ("eliminated", "withdrawn"):
            public_play = "eliminated" if last.outcome == "eliminated" else play
        elif (last.outcome or "") in ("survived", "revived"):
            public_play = "alive"
    return {
        "status": status,
        "playStatus": public_play,
        "points": points,
        "dayIndex": day_index,
    }


def build_doubles_tournament_board(db: Session, tournament_id: str) -> dict:
    from app.domain.entry_ops import entry_board_publish_state

    t = db.get(Tournament, tournament_id)
    if not t:
        raise ValueError("赛事不存在")
    published, publish_reason = entry_board_publish_state(db, t)
    matches = [
        m
        for m in db.scalars(select(Match).where(Match.tournament_id == tournament_id))
        if (m.discipline or "").lower() == "doubles"
    ]
    entries = [
        e
        for e in db.scalars(select(DoublesEntry).where(DoublesEntry.tournament_id == tournament_id))
        if (e.status or "").lower() != "withdrawn" or (e.pair_id or e.partner_user_id)
    ]
    if not published:
        entries = []
    day_indexes = sorted({int(m.day_index or 0) for m in matches if int(m.day_index or 0) > 0})
    if not day_indexes:
        day_indexes = sorted({int(e.day_index or 1) for e in entries} or {1})
    finished_days = doubles_finished_days(matches, day_indexes)
    board = []
    for e in entries:
        user = db.get(User, e.user_id)
        partner = db.get(User, e.partner_user_id) if e.partner_user_id else None
        picks = list(
            db.scalars(
                select(DoublesDailyPick)
                .where(DoublesDailyPick.doubles_entry_id == e.id)
                .order_by(DoublesDailyPick.day_index.asc())
            )
        )
        results = list(
            db.scalars(
                select(DoublesDayResult)
                .where(DoublesDayResult.doubles_entry_id == e.id)
                .order_by(DoublesDayResult.day_index.asc())
            )
        )
        by_day = {}
        for p in picks:
            team_name = ""
            match = db.get(Match, p.main_match_id) if p.main_match_id else None
            if match:
                if p.main_team_id and p.main_team_id == match.team_a_id:
                    team_name = " / ".join(
                        x for x in (match.player_a_name, match.player_a2_name) if x
                    )
                elif p.main_team_id and p.main_team_id == match.team_b_id:
                    team_name = " / ".join(
                        x for x in (match.player_b_name, match.player_b2_name) if x
                    )
            by_day.setdefault(int(p.day_index), {})["pick"] = {
                "teamId": p.main_team_id,
                "matchId": p.main_match_id,
                "playerName": team_name or p.main_team_id,
            }
        for r in results:
            by_day.setdefault(int(r.day_index), {})["result"] = {
                "outcome": r.outcome,
                "playerName": r.effective_team_name,
                "points": r.personal_points,
                "message": r.message,
            }
            if "pick" in by_day[int(r.day_index)] and r.effective_team_name:
                by_day[int(r.day_index)]["pick"]["playerName"] = r.effective_team_name
        timeline = []
        for day in day_indexes:
            cell = by_day.get(int(day)) or {}
            timeline.append(
                {
                    "dayIndex": int(day),
                    "dayLabel": f"双打第{int(day)}段",
                    "pick": cell.get("pick"),
                    "result": cell.get("result"),
                }
            )
        public = public_doubles_view(e, results, finished_days)
        status = public["playStatus"] if (e.status or "") == "paired" else (e.status or "")
        if public["status"] == "withdrawn":
            status = "withdrawn"
        board.append(
            {
                "entryId": e.id,
                "userId": e.user_id,
                "nickname": user.nickname if user else f"用户{e.user_id}",
                "partnerNickname": partner.nickname if partner else "",
                "status": status,
                "draw": "doubles",
                "points": public["points"],
                "dayIndex": public["dayIndex"],
                "timeline": redact_timeline(timeline, finished_days),
            }
        )
    board.sort(
        key=lambda row: (
            1 if (row.get("status") or "") == "withdrawn" else 0,
            -float(row.get("points") or 0),
            row.get("nickname") or "",
        )
    )
    for i, row in enumerate(board, start=1):
        row["rank"] = i
    return {
        "tournament": {"id": t.id, "name": t.name, "tour": t.tour, "level": t.level},
        "board": board,
        "boardPublished": published,
        "boardPublishReason": publish_reason if not published else "",
        "entryTotal": len(board) if published else 0,
    }
