"""将丘网真实签表/赛果写入 Tournament.Match，并按真结果重放模拟选人结算。"""

from __future__ import annotations

import json
import random
import re
import time
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.crawl.live_tennis_draw import (
    ALL_ROUND_ORDER as QIU_ROUND_ORDER,
    QiuMatch,
    doubles_section_for_tour,
    fetch_doubles_matches,
    fetch_draw_html,
    fetch_singles_matches,
    section_for_tour,
)
from app.domain.settlement import (
    _same_track_two_prev,
    forced_suicide_track_score,
    recompute_tournament_prizes,
)
from app.domain.players import player_world_rank
from app.domain.player_zh import (
    fetch_draw_zh_map,
    player_name_zh,
    round_label_zh,
    round_label_zh_relative,
    save_zh_cache,
)

REAL_MATCH_SOURCE = "live_tennis"
REAL_MATCH_SOURCE = "live_tennis"
LEGACY_REAL_SOURCES = ("live_tennis",)
from app.models import (
    ConsumedPlayer,
    DailyPick,
    DayResult,
    Entry,
    Match,
    SeasonEvent,
    Tournament,
    TournamentDay,
    User,
)
from app.domain.sim_season import sim_tournament_id


def resolve_qiu_draw_id(
    db: Session,
    ev: Optional[SeasonEvent],
    t: Tournament,
) -> Tuple[str, int]:
    """解析丘网 drawId + year；必要时按赛历名补写。"""
    year = int(getattr(ev, "season", None) or (t.start_date.year if t.start_date else 2026))
    if ev is not None:
        try:
            raw = json.loads(ev.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        did = str(raw.get("liveTennisDrawId") or "").strip()
        year = int(raw.get("liveTennisYear") or year)
        if did:
            return did, year
        try:
            from app.crawl.live_tennis_pap import fetch_calendar_list_weeks
            from app.domain.sync_official_ladders import load_draw_refs, match_draw_ref

            refs = load_draw_refs(int(ev.season or year), prefer_live=True)
            weeks = []
            try:
                weeks = fetch_calendar_list_weeks(int(ev.season or year))
            except Exception:  # noqa: BLE001
                weeks = []
            ref = match_draw_ref(
                refs,
                name_zh=ev.name_zh or t.name or "",
                tour=ev.tour or t.tour or "",
                city=ev.city or "",
                event_start=ev.start_date or t.start_date,
                weeks=weeks or None,
            )
            if ref:
                raw["liveTennisDrawId"] = ref.draw_id
                raw["liveTennisYear"] = ref.year
                ev.raw_json = json.dumps(raw, ensure_ascii=False)
                db.add(ev)
                db.flush()
                return ref.draw_id, int(ref.year)
        except Exception:  # noqa: BLE001
            pass
    return "", year


def find_season_event_for_tournament(db: Session, t: Tournament) -> Optional[SeasonEvent]:
    """从 sim tournament id 或名称反查 SeasonEvent。"""
    tid = t.id or ""
    if tid.startswith("sim-"):
        # sim-2026-atp-154-2026 / sim-2026-wta-wta-609-...
        parts = tid.split("-", 3)
        if len(parts) >= 4:
            ext = parts[3]
            # 可能带 tour 前缀重复
            row = db.scalar(
                select(SeasonEvent).where(
                    SeasonEvent.season == int(parts[1]),
                    SeasonEvent.tour == t.tour,
                    SeasonEvent.external_id == ext,
                )
            )
            if row:
                return row
    # 名称兜底
    return db.scalar(
        select(SeasonEvent).where(
            SeasonEvent.tour == t.tour,
            SeasonEvent.name_zh == t.name,
        )
    )


def _available_rounds(days: List[TournamentDay]) -> List[str]:
    order = list(QIU_ROUND_ORDER)
    return sorted(
        {(d.round_label or "").upper() for d in days if d.round_label},
        key=lambda r: order.index(r) if r in order else 99,
    )


def _assign_day_indices(
    days: List[TournamentDay],
    matches: Sequence[QiuMatch],
    *,
    level: str = "250",
) -> Dict[str, int]:
    """把签表场次映射到单打选人段。"""
    from app.domain.singles_segments import assign_singles_segments

    mapped = assign_singles_segments(matches, level=level)
    if mapped:
        return mapped
    if not days:
        return {m.competition_id: 1 for m in matches}
    return {m.competition_id: 1 for m in matches}


def _assign_doubles_day_indices(matches: Sequence[QiuMatch]) -> Dict[str, int]:
    """双打：按轮次切段；可打场次超过 8 时先上半区、再下半区。"""
    from app.domain.doubles_segments import assign_doubles_segments

    return assign_doubles_segments(matches)


def upsert_matches_from_qiu(
    db: Session,
    t: Tournament,
    matches: Sequence[QiuMatch],
    *,
    replace: bool = True,
    zh_overlay: Optional[Dict[str, str]] = None,
    discipline: Optional[str] = None,
) -> dict:
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    disc = (discipline or "").lower()
    if not disc and matches:
        disc = (getattr(matches[0], "discipline", None) or "singles").lower()
    if not disc:
        disc = "singles"

    if replace:
        if disc == "doubles":
            stale_q = select(Match).where(
                Match.tournament_id == t.id,
                Match.discipline == "doubles",
            )
            del_q = delete(Match).where(
                Match.tournament_id == t.id,
                Match.discipline == "doubles",
            )
        else:
            # 单打：含历史未写 discipline 的行
            from sqlalchemy import or_

            stale_q = select(Match).where(
                Match.tournament_id == t.id,
                or_(Match.discipline == "singles", Match.discipline.is_(None), Match.discipline == ""),
            )
            del_q = delete(Match).where(
                Match.tournament_id == t.id,
                or_(Match.discipline == "singles", Match.discipline.is_(None), Match.discipline == ""),
            )
        stale = list(db.scalars(stale_q))
        db.execute(del_q)
        db.flush()
        for row in stale:
            try:
                db.expunge(row)
            except Exception:  # noqa: BLE001
                pass

    overlay = zh_overlay or {}
    if disc == "doubles":
        day_map = _assign_doubles_day_indices(matches)
    else:
        day_map = _assign_day_indices(days, matches, level=t.level or "250")
    n = 0
    by_day: Dict[int, int] = defaultdict(int)
    for m in matches:
        # 轮空占位不进选人池
        if (m.player_b_name or "") in ("轮空", "BYE") or (m.player_a_name or "") in (
            "轮空",
            "BYE",
        ):
            continue
        day_i = day_map.get(m.competition_id, 1)
        mid = f"{t.id}-qiu-{m.competition_id}"
        a_zh = player_name_zh(m.player_a_name_en or m.player_a_name, overlay=overlay) or m.player_a_name
        b_zh = player_name_zh(m.player_b_name_en or m.player_b_name, overlay=overlay) or m.player_b_name
        # 丘网正文已是中文时优先保留
        if m.player_a_name and m.player_a_name != m.player_a_name_en:
            a_zh = m.player_a_name
        if m.player_b_name and m.player_b_name != m.player_b_name_en:
            b_zh = m.player_b_name
        a2_zh = getattr(m, "player_a2_name", "") or ""
        b2_zh = getattr(m, "player_b2_name", "") or ""
        if disc == "doubles":
            hint = round_label_zh(m.round_abbr) or m.round_abbr
        else:
            hint = (
                round_label_zh_relative(m.round_abbr, [d.round_label for d in days])
                or round_label_zh(m.round_abbr)
                or m.round_abbr
            )
        row = Match(
            id=mid,
            tournament_id=t.id,
            day_index=day_i,
            court=m.court or "",
            status=m.status,
            start_hint=hint,
            discipline=disc,
            player_a_id=m.player_a_id,
            player_a_name=a_zh,
            player_a_rank=player_world_rank(m.player_a_id, a_zh),
            player_b_id=m.player_b_id,
            player_b_name=b_zh,
            player_b_rank=player_world_rank(m.player_b_id, b_zh),
            player_a2_id=(getattr(m, "player_a2_id", None) or None) or None,
            player_a2_name=a2_zh or None,
            player_b2_id=(getattr(m, "player_b2_id", None) or None) or None,
            player_b2_name=b2_zh or None,
            team_a_id=(getattr(m, "team_a_id", None) or None) or None,
            team_b_id=(getattr(m, "team_b_id", None) or None) or None,
            winner_player_id=m.winner_player_id if m.status == "finished" else None,
            winner_team_id=(
                getattr(m, "winner_team_id", None) if m.status == "finished" and disc == "doubles" else None
            ),
            score_text=m.score_text or "",
            source=REAL_MATCH_SOURCE,
            last_synced_at_ms=int(time.time() * 1000),
            admin_override=False,
            start_at_ms=int(m.start_at_unix * 1000) if getattr(m, "start_at_unix", None) else 0,
        )
        db.merge(row)
        n += 1
        by_day[day_i] += 1
    db.commit()
    return {
        "matches": n,
        "byDay": dict(by_day),
        "finished": sum(1 for m in matches if m.status == "finished"),
        "zhMapped": len(overlay),
        "source": REAL_MATCH_SOURCE,
        "discipline": disc,
    }


def _points_for_day(db: Session, tournament_id: str, day_index: int) -> float:
    row = db.scalar(
        select(TournamentDay).where(
            TournamentDay.tournament_id == tournament_id,
            TournamentDay.t == day_index,
        )
    )
    return float(row.s_points) if row else 0.0


def _is_qual_match_row(m: Match) -> bool:
    from app.domain.match_schedule import is_qual_match_row

    return is_qual_match_row(m)


def _day_is_qualifying(day: TournamentDay) -> bool:
    from app.domain.official_ladder import is_qual_round_label

    return is_qual_round_label(day.round_label or "")


def replay_sim_entries_with_real_matches(
    db: Session,
    t: Tournament,
    *,
    seed: int = 2026,
    max_entries: int = 0,
) -> dict:
    """用真实完赛 Match 重放/生成模拟玩家选人与 DayResult。

    - 清理本站旧 picks/results/consumed（仅 sim 用户）
    - max_entries<=0：处理全部 sim Entry；>0 时截断并在不足时补报名
    - entry.draw=qual：先走资格赛日，晋级后继续正赛日；main：仅正赛日
    """
    rng = random.Random(seed ^ hash(t.id) & 0xFFFFFFFF)
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    if not days:
        raise ValueError("无比赛日设定")

    day_qual: Dict[int, bool] = {int(d.t): _day_is_qualifying(d) for d in days}

    matches = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == t.id,
                Match.source.in_(LEGACY_REAL_SOURCES),
            )
        )
    )
    matches = [m for m in matches if (m.discipline or "singles").lower() != "doubles"]
    if not matches:
        raise ValueError("无丘网真实对阵：请先同步赛程（不能用示意场次选人）")
    by_day: Dict[int, List[Match]] = defaultdict(list)
    by_day_qual: Dict[int, List[Match]] = defaultdict(list)
    by_day_main: Dict[int, List[Match]] = defaultdict(list)
    for m in matches:
        if m.status == "finished" and m.winner_player_id:
            if (m.player_a_name or "") in ("轮空", "BYE") or (m.player_b_name or "") in (
                "轮空",
                "BYE",
            ):
                continue
            di = int(m.day_index)
            by_day[di].append(m)
            is_q = day_qual.get(di, False) or _is_qual_match_row(m)
            if is_q:
                by_day_qual[di].append(m)
            else:
                by_day_main[di].append(m)
    if not by_day:
        raise ValueError("真实对阵尚未完赛，无法按赛果结算")

    entries = list(db.scalars(select(Entry).where(Entry.tournament_id == t.id)))
    sim_entries = []
    for e in entries:
        u = db.get(User, e.user_id)
        if u and (u.openid or "").startswith("sim-player-"):
            sim_entries.append(e)

    # 兼容旧调用：显式上限时截断/补人
    if max_entries and max_entries > 0:
        if len(sim_entries) > max_entries:
            sim_entries = sim_entries[:max_entries]
        if len(sim_entries) < min(8, max_entries):
            need = min(max_entries, 16) - len(sim_entries)
            existing_users = list(
                db.scalars(select(User).where(User.openid.like("sim-player-%")).limit(80))
            )
            rng.shuffle(existing_users)
            used_uids = {e.user_id for e in sim_entries}
            for u in existing_users:
                if need <= 0:
                    break
                if u.id in used_uids:
                    continue
                e = Entry(
                    id=f"e-replay-{t.id[-12:]}-{u.id}-{uuid.uuid4().hex[:6]}",
                    user_id=u.id,
                    tournament_id=t.id,
                    draw="main",
                    status="alive",
                    day_index=1,
                    revive_used=False,
                    accept_reassign=True,
                    tournament_points=0,
                    tournament_prize=0,
                    prize_eligible=True,
                    registered_at_ms=int(time.time() * 1000),
                )
                db.add(e)
                sim_entries.append(e)
                used_uids.add(u.id)
                need -= 1
            db.flush()

    if not sim_entries:
        raise ValueError("本站无模拟报名可重放")

    eids = [e.id for e in sim_entries]
    db.execute(delete(ConsumedPlayer).where(ConsumedPlayer.entry_id.in_(eids)))
    db.execute(delete(DailyPick).where(DailyPick.entry_id.in_(eids)))
    db.execute(delete(DayResult).where(DayResult.entry_id.in_(eids)))
    db.flush()

    def _pool_for_entry(draw: str, day_i: int) -> List[Match]:
        draw_u = (draw or "main").lower()
        if draw_u == "qual":
            # 资格赛日用 qual 池；晋级后正赛日用 main 池
            if day_qual.get(day_i, False) or by_day_qual.get(day_i):
                return list(by_day_qual.get(day_i) or by_day.get(day_i) or [])
            return list(by_day_main.get(day_i) or by_day.get(day_i) or [])
        # main：跳过纯资格赛日
        if day_qual.get(day_i, False) and by_day_qual.get(day_i) and not by_day_main.get(day_i):
            return []
        return list(by_day_main.get(day_i) or by_day.get(day_i) or [])

    picks_n = results_n = 0
    from app.domain.day_labels import build_day_label_map, day_label_for

    label_map = build_day_label_map(days)

    def _mark(day_i: int) -> str:
        return label_map.get(int(day_i), f"D{day_i}")

    for e in sim_entries:
        e.status = "alive"
        from app.domain.match_schedule import first_day_index_for_draw

        e.day_index = first_day_index_for_draw(db, t.id, draw=e.draw or "main")
        e.tournament_points = 0
        e.revive_used = False
        e.prize_eligible = True
        consumed: set[str] = set()
        qual_pts = 0.0
        main_pts = 0.0
        prev_was_qual: Optional[bool] = None
        active_days = sorted(by_day.keys())
        if (e.draw or "main").lower() == "main":
            # 正赛报名：跳过仅有资格赛场次的比赛日
            filtered = []
            for d in active_days:
                if _pool_for_entry("main", d):
                    filtered.append(d)
            active_days = filtered or active_days

        for day_i in active_days:
            is_q_day = bool(day_qual.get(day_i, False))
            # 资格赛闯正赛：消耗池清空（rule §6.3）
            if prev_was_qual is True and not is_q_day:
                consumed.clear()
                old_cons = list(
                    db.scalars(
                        select(ConsumedPlayer).where(ConsumedPlayer.entry_id == e.id)
                    )
                )
                for row in old_cons:
                    db.delete(row)
                db.flush()
            prev_was_qual = is_q_day

            day_matches = _pool_for_entry(e.draw or "main", day_i)
            if not day_matches:
                continue
            pool = [
                m
                for m in day_matches
                if m.player_a_id not in consumed and m.player_b_id not in consumed
            ]
            if not pool:
                pool = [
                    m
                    for m in day_matches
                    if m.player_a_id not in consumed or m.player_b_id not in consumed
                ]
            if not pool:
                # 无人可选：第 n 日被迫自杀，本签表得 0.2 S_{n-2} + 0.8 S_{n-1}
                s_n2, s_n1 = _same_track_two_prev(
                    db, t.id, day_i, want_qual=is_q_day
                )
                track = forced_suicide_track_score(s_n2, s_n1)
                if is_q_day:
                    qual_pts = track
                else:
                    main_pts = track
                total = qual_pts + main_pts
                db.add(
                    DayResult(
                        entry_id=e.id,
                        day_index=day_i,
                        outcome="eliminated",
                        effective_match_id="",
                        effective_player_id="",
                        effective_player_name="",
                        points=total,
                        message=(
                            f"{_mark(day_i)} 无人可选，出局"
                            f"（折算 0.2×{s_n2:g}+0.8×{s_n1:g}"
                            f"={'资格赛' if is_q_day else '正赛'} {track:g}，"
                            f"本站 {total:g}=资格赛{qual_pts:g}+正赛{main_pts:g}）"
                        ),
                        settled_at_ms=int(time.time() * 1000),
                        source="live_tennis-replay",
                    )
                )
                results_n += 1
                e.status = "eliminated"
                e.day_index = day_i
                e.tournament_points = total
                break

            m = rng.choice(pool)
            candidates = [
                pid for pid in (m.player_a_id, m.player_b_id) if pid not in consumed
            ]
            if not candidates:
                candidates = [m.player_a_id, m.player_b_id]
            if rng.random() < 0.55 and m.winner_player_id and m.winner_player_id in candidates:
                pick_id = m.winner_player_id
            else:
                pick_id = rng.choice(candidates)
            pick_name = m.player_a_name if pick_id == m.player_a_id else m.player_b_name
            db.add(
                DailyPick(
                    entry_id=e.id,
                    day_index=day_i,
                    main_match_id=m.id,
                    main_player_id=pick_id,
                    locked=True,
                    submitted_at_ms=int(time.time() * 1000),
                )
            )
            picks_n += 1
            if pick_id not in consumed:
                consumed.add(pick_id)
                already_cp = db.scalar(
                    select(ConsumedPlayer).where(
                        ConsumedPlayer.entry_id == e.id,
                        ConsumedPlayer.player_id == pick_id,
                    )
                )
                if not already_cp:
                    db.add(
                        ConsumedPlayer(
                            entry_id=e.id,
                            player_id=pick_id,
                            player_name=pick_name,
                            note=f"{_mark(day_i)}",
                        )
                    )

            won = pick_id == m.winner_player_id
            day_s = _points_for_day(db, t.id, day_i)
            if won:
                if is_q_day:
                    qual_pts = day_s
                else:
                    main_pts = day_s
                total = qual_pts + main_pts
                db.add(
                    DayResult(
                        entry_id=e.id,
                        day_index=day_i,
                        outcome="survived",
                        effective_match_id=m.id,
                        effective_player_id=pick_id,
                        effective_player_name=pick_name,
                        points=day_s,
                        message=(
                            f"{_mark(day_i)} 选中 {pick_name} 获胜"
                            f"（{'资格赛' if is_q_day else '正赛'} {day_s:g}，本站合计 {total:g}）"
                        ),
                        settled_at_ms=int(time.time() * 1000),
                        source="live_tennis-replay",
                    )
                )
                results_n += 1
                e.day_index = day_i + 1
                e.tournament_points = total
            else:
                # 出局：保留已拿到的另一签表分数 + 本签表上一存活日分
                if is_q_day:
                    # 资格赛出局，正赛分为 0
                    total = _prev_track_points(
                        db, t.id, day_i, active_days, day_qual, want_qual=True
                    )
                    qual_pts = total
                    main_pts = 0.0
                else:
                    prev_main = _prev_track_points(
                        db, t.id, day_i, active_days, day_qual, want_qual=False
                    )
                    main_pts = prev_main
                    total = qual_pts + main_pts
                db.add(
                    DayResult(
                        entry_id=e.id,
                        day_index=day_i,
                        outcome="eliminated",
                        effective_match_id=m.id,
                        effective_player_id=pick_id,
                        effective_player_name=pick_name,
                        points=total,
                        message=(
                            f"{_mark(day_i)} 选中 {pick_name} 告负出局"
                            f"（本站 {total:g}=资格赛{qual_pts:g}+正赛{main_pts:g}）"
                        ),
                        settled_at_ms=int(time.time() * 1000),
                        source="live_tennis-replay",
                    )
                )
                results_n += 1
                e.status = "eliminated"
                e.day_index = day_i
                e.tournament_points = total
                break
        else:
            e.status = "alive"
            e.tournament_points = qual_pts + main_pts
            if active_days:
                e.day_index = active_days[-1]

    recompute_tournament_prizes(db, t.id)
    db.commit()
    return {
        "entries": len(sim_entries),
        "picks": picks_n,
        "results": results_n,
        "matchDays": sorted(by_day.keys()),
    }


def _parse_day_s0(note: str) -> Optional[float]:
    """从 TournamentDay.note 中的「S0=…」读取签表首日出局分。"""
    m = re.search(r"S0=(\d+(?:\.\d+)?)", note or "")
    if not m:
        return None
    return float(m.group(1))


def _prev_track_points(
    db: Session,
    tournament_id: str,
    day_i: int,
    active_days: Sequence[int],
    day_qual: Dict[int, bool],
    *,
    want_qual: bool,
) -> float:
    """本签表（资格赛或正赛）在 day_i 之前最后一日的 S；无上一存活日则取该签表 S0。"""
    prev = [
        d
        for d in active_days
        if d < day_i and bool(day_qual.get(d, False)) == want_qual
    ]
    if prev:
        return _points_for_day(db, tournament_id, prev[-1])

    # 签表首日出局 → S0（PAP 该签表首轮基线，如布里斯班女单资格赛 Q1=1）
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    track_first = next(
        (d for d in days if bool(day_qual.get(int(d.t), False)) == want_qual),
        None,
    )
    if track_first is not None:
        parsed = _parse_day_s0(track_first.note or "")
        if parsed is not None:
            return parsed
    # 兼容旧数据：无 S0 标注时，首段用 score_ladder[0]
    if days and track_first is not None and int(track_first.t) == int(days[0].t):
        t = db.get(Tournament, tournament_id)
        if t:
            try:
                ladder = json.loads(t.score_ladder_json or "[]")
            except json.JSONDecodeError:
                ladder = []
            if ladder:
                return float(ladder[0] or 0)
    return 0.0


def _is_grand_slam_level(level: str) -> bool:
    lv = (level or "").strip().upper()
    return lv in ("GS", "GRAND SLAM") or "GRAND SLAM" in lv


def _match_date_span(
    matches: Sequence[QiuMatch],
    *,
    season_event: Optional[SeasonEvent],
    tournament: Tournament,
) -> Tuple[date, date]:
    dated = [m.match_date for m in matches if m.match_date]
    if dated:
        return min(dated), max(dated)
    if season_event is not None:
        try:
            raw = json.loads(season_event.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        md_s = str(raw.get("mainDrawStart") or "").strip()
        md_e = str(raw.get("mainDrawEnd") or "").strip()
        if md_s and md_e:
            try:
                return date.fromisoformat(md_s), date.fromisoformat(md_e)
            except ValueError:
                pass
        if season_event.start_date and season_event.end_date:
            return season_event.start_date, season_event.end_date
    if tournament.start_date and tournament.end_date:
        return tournament.start_date, tournament.end_date
    today = date.today()
    return today, today


def _day_rounds_from_play_dates(
    matches: Sequence[QiuMatch],
) -> List[Tuple[str, Optional[date]]]:
    """有官方开赛日时，按日历日生成选人日；无日期的轮次仍按轮次占位。"""
    from app.domain.play_day import qiu_play_date

    def _track(rows: Sequence[QiuMatch]) -> List[Tuple[str, Optional[date]]]:
        by_date: Dict[date, str] = {}
        undated: List[str] = []
        for m in rows:
            lab = (m.round_abbr or "").upper() or "R32"
            played = qiu_play_date(m)
            if played:
                by_date.setdefault(played, lab)
            elif lab not in undated:
                undated.append(lab)
        out: List[Tuple[str, Optional[date]]] = [
            (by_date[d], d) for d in sorted(by_date)
        ]
        dated_labs = set(by_date.values())
        for lab in undated:
            if lab not in dated_labs:
                out.append((lab, None))
        return out

    quals = [m for m in matches if m.is_qualifying]
    main = [m for m in matches if not m.is_qualifying]
    rows = _track(quals) + _track(main)
    if any(dt is not None for _, dt in rows):
        return rows
    return []


def realign_schedule_from_qiu_matches(
    db: Session,
    t: Tournament,
    matches: Sequence[QiuMatch],
    *,
    season_event: Optional[SeasonEvent] = None,
    draw_id: str = "",
    year: int = 2026,
) -> dict:
    """按丘网签表轮次 + 幸存者日程（若有）重建选人日。

    含资格赛时：Q1/Q2/… 排在正赛日前；赛历周仍优先保留丘网 tourWeekStart。
    """
    main = [m for m in matches if not m.is_qualifying]
    quals = [m for m in matches if m.is_qualifying]
    if not main and not quals:
        raise ValueError("无对阵可对齐赛程")
    if not main:
        main = list(quals)

    start_d, end_d = _match_date_span(main, season_event=season_event, tournament=t)
    from app.domain.play_day import qiu_play_date

    dated_all = [qiu_play_date(m) for m in matches if qiu_play_date(m)]
    if dated_all:
        start_d = min(start_d, min(dated_all))
        end_d = max(end_d, max(dated_all))
    # 有资格赛时，选人日起点尽量覆盖资格赛周（赛历 start / 正赛前推）
    if quals and season_event is not None and season_event.start_date:
        if season_event.start_date < start_d:
            start_d = season_event.start_date
    elif quals:
        nq = len({(m.round_abbr or "").upper() for m in quals})
        start_d = start_d - timedelta(days=max(nq, 1))

    rounds_main = sorted(
        {(m.round_abbr or "").upper() for m in main if not m.is_qualifying}
        or {(m.round_abbr or "").upper() for m in main},
        key=lambda r: QIU_ROUND_ORDER.index(r) if r in QIU_ROUND_ORDER else 99,
    )
    rounds_qual = sorted(
        {(m.round_abbr or "").upper() for m in quals},
        key=lambda r: QIU_ROUND_ORDER.index(r) if r in QIU_ROUND_ORDER else 99,
    )

    day_rounds: List[Tuple[str, Optional[date]]] = []
    if draw_id:
        try:
            from app.domain.official_ladder import (
                _survivor_round_to_played,
                fetch_survivor_day_rounds,
            )

            raw_days = list(
                fetch_survivor_day_rounds(draw_id, year, tour=t.tour or "ATP")
            )
            from app.domain.official_ladder import is_qual_round_label

            # 幸存者 R1/R2 只按正赛深度映射，避免合并 Q 档后 R1→Q1
            for lab, dt in raw_days:
                up = (lab or "").upper()
                if is_qual_round_label(up):
                    day_rounds.append((up if up != "QUALIFY" else "Qualify", dt))
                else:
                    day_rounds.append(
                        (_survivor_round_to_played(lab, rounds_main), dt)
                    )
        except Exception:  # noqa: BLE001
            day_rounds = []
    if not day_rounds:
        day_rounds = [(r, None) for r in rounds_main]
    # 资格赛轮次插到最前（幸存者日程通常只有正赛）
    if rounds_qual:
        existing = {(lab or "").upper() for lab, _ in day_rounds}
        prefix = [(r, None) for r in rounds_qual if r not in existing]
        day_rounds = prefix + list(day_rounds)
    dated_rounds = _day_rounds_from_play_dates(matches)
    if dated_rounds:
        day_rounds = dated_rounds

    ladder = None
    if season_event is not None:
        try:
            from app.crawl.live_tennis_pap import RoundPrize
            from app.domain.official_ladder import build_day_ladder
            from app.domain.sync_official_ladders import ladder_for_event

            _ = ladder_for_event(season_event, pap_cache={}, use_survivor_schedule=False)
            raw = json.loads(season_event.raw_json or "{}")
            pap = raw.get("pap") or {}
            sections = pap.get("sections") or {}
            tour_u = (t.tour or "").upper()
            tour_key = "男单" if tour_u == "ATP" else "女单"
            qual_key = "男单Q" if tour_u == "ATP" else "女单Q"
            rows = [
                RoundPrize(
                    round=str(x.get("round") or ""),
                    points=float(x.get("points") or 0),
                    prize=float(x.get("prize") or 0),
                )
                for x in (sections.get(tour_key) or [])
            ]
            # 合并资格赛 PAP，供 Q1/Q2/Q3 日积分
            for x in sections.get(qual_key) or []:
                rows.append(
                    RoundPrize(
                        round=str(x.get("round") or ""),
                        points=float(x.get("points") or 0),
                        prize=float(x.get("prize") or 0),
                    )
                )
            if rows:
                ladder = build_day_ladder(
                    rows,
                    start_date=start_d,
                    end_date=end_d,
                    day_rounds=day_rounds,
                )
        except Exception:  # noqa: BLE001
            ladder = None

    stale_days = list(
        db.scalars(select(TournamentDay).where(TournamentDay.tournament_id == t.id))
    )
    db.execute(delete(TournamentDay).where(TournamentDay.tournament_id == t.id))
    db.flush()
    for row in stale_days:
        try:
            db.expunge(row)
        except Exception:  # noqa: BLE001
            pass
    try:
        t.day_rows.clear()
    except Exception:  # noqa: BLE001
        db.expire(t, ["day_rows"])

    rounds_present = rounds_qual + rounds_main
    resolved_rounds: List[Tuple[str, date]] = []
    if ladder:
        for row in ladder.days:
            db.add(
                TournamentDay(
                    tournament_id=t.id,
                    t=row.t,
                    local_date=row.local_date,
                    round_label=row.round_label,
                    s_points=float(row.s_points),
                    p_prize=float(row.p_prize),
                    note=row.note or "丘网签表日",
                )
            )
            resolved_rounds.append((row.round_label, row.local_date))
        t.days = len(ladder.days)
        t.score_ladder_json = json.dumps(ladder.score_ladder)
        t.prize_ladder_json = json.dumps(ladder.prize_ladder)
    else:
        span_days = max(0, (end_d - start_d).days)
        n = len(day_rounds) or 1
        for i, (lab, dt) in enumerate(day_rounds, start=1):
            if dt is not None:
                local = dt
            elif n <= 1:
                local = start_d
            else:
                off = round((i - 1) * span_days / (n - 1))
                local = start_d + timedelta(days=off)
                if local > end_d:
                    local = end_d
            played = lab
            up = (lab or "").upper()
            from app.domain.official_ladder import is_qual_round_label

            if is_qual_round_label(up):
                played = up if up != "QUALIFY" else "Qualify"
            elif up.startswith("R") and up not in QIU_ROUND_ORDER:
                from app.domain.official_ladder import _survivor_round_to_played

                played = _survivor_round_to_played(lab, rounds_present)
            db.add(
                TournamentDay(
                    tournament_id=t.id,
                    t=i,
                    local_date=local,
                    round_label=played,
                    s_points=float(i * 10),
                    p_prize=float(i * 100),
                    note="丘网签表日",
                )
            )
            resolved_rounds.append((played, local))
        t.days = len(day_rounds)

    t.start_date = start_d
    if resolved_rounds:
        last_d = max(d for _, d in resolved_rounds)
        if last_d > end_d:
            end_d = last_d
    t.end_date = end_d

    if season_event is not None:
        try:
            raw = json.loads(season_event.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        main_only = [m for m in matches if not m.is_qualifying] or list(matches)
        md_s, md_e = _match_date_span(
            main_only, season_event=season_event, tournament=t
        )
        raw["mainDrawStart"] = md_s.isoformat()
        raw["mainDrawEnd"] = md_e.isoformat()
        if not str(raw.get("calendarStart") or "").strip():
            raw["calendarStart"] = start_d.isoformat()
            raw["calendarEnd"] = end_d.isoformat()
        raw["scheduleSource"] = "live-tennis-draw"
        raw["hasQualifying"] = bool(quals)
        season_event.raw_json = json.dumps(raw, ensure_ascii=False)

    db.commit()
    return {
        "startDate": start_d.isoformat(),
        "endDate": end_d.isoformat(),
        "days": t.days,
        "rounds": [r for r, _ in resolved_rounds],
        "qualRounds": rounds_qual,
        "source": REAL_MATCH_SOURCE,
    }


def apply_grand_slam_calendar_weeks(
    db: Session,
    *,
    season: int = 2026,
    fetch_qiu_if_needed: bool = False,
) -> dict:
    from app.domain.sim_season import sim_tournament_id

    rows = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    updated = []
    for ev in rows:
        if not _is_grand_slam_level(ev.level or ""):
            continue
        try:
            raw = json.loads(ev.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        md_s = str(raw.get("mainDrawStart") or "").strip()
        md_e = str(raw.get("mainDrawEnd") or "").strip()
        start_d = end_d = None
        if md_s and md_e:
            try:
                start_d, end_d = date.fromisoformat(md_s), date.fromisoformat(md_e)
            except ValueError:
                start_d = end_d = None
        if start_d is None and fetch_qiu_if_needed:
            # 兼容旧参数：尝试丘网签表推算日期跨度（无逐场日期时回退赛历）
            did = str(raw.get("liveTennisDrawId") or "").strip()
            year = int(raw.get("liveTennisYear") or ev.season or season)
            if did:
                try:
                    ms = fetch_singles_matches(
                        did,
                        year,
                        tour=ev.tour or "ATP",
                        city=getattr(ev, "city", "") or "",
                        tournament_name=getattr(ev, "name", "") or getattr(ev, "name_zh", "") or "",
                    )
                    dated = [m.match_date for m in ms if m.match_date]
                    if dated:
                        start_d, end_d = min(dated), max(dated)
                except Exception:  # noqa: BLE001
                    start_d = end_d = None
        if start_d is None:
            start_d = ev.start_date + timedelta(days=7)
            end_d = ev.end_date
            if start_d > end_d:
                start_d = ev.start_date
        if ev.start_date == start_d and ev.end_date == end_d:
            if not md_s:
                raw["mainDrawStart"] = start_d.isoformat()
                raw["mainDrawEnd"] = end_d.isoformat()
                ev.raw_json = json.dumps(raw, ensure_ascii=False)
            continue
        ev.start_date = start_d
        ev.end_date = end_d
        raw["mainDrawStart"] = start_d.isoformat()
        raw["mainDrawEnd"] = end_d.isoformat()
        raw["scheduleSource"] = "live-tennis-draw"
        ev.raw_json = json.dumps(raw, ensure_ascii=False)
        tid = sim_tournament_id(ev.season, ev.tour, ev.external_id)
        t = db.get(Tournament, tid)
        if t:
            t.start_date = start_d
            t.end_date = end_d
        updated.append(
            {
                "name": ev.name_zh or ev.name,
                "startDate": start_d.isoformat(),
                "endDate": end_d.isoformat(),
                "isoWeek": start_d.isocalendar()[1],
            }
        )
    db.commit()
    return {"updated": updated, "n": len(updated)}


def sync_and_replay_tournament(
    db: Session,
    tournament_id: str,
    *,
    include_qualifying: bool = True,
    seed: int = 2026,
    max_entries: int = 0,
) -> dict:
    t = db.get(Tournament, tournament_id)
    if not t:
        raise ValueError("赛事不存在")
    ev = find_season_event_for_tournament(db, t)
    draw_id, year = resolve_qiu_draw_id(db, ev, t)
    if not draw_id:
        raise ValueError("找不到丘网 drawId，无法同步签表（请先同步丘网赛历/PAP）")

    zh_overlay: Dict[str, str] = {}
    try:
        zh_overlay = fetch_draw_zh_map(draw_id, year)
        if zh_overlay:
            save_zh_cache(zh_overlay)
    except Exception:  # noqa: BLE001
        zh_overlay = {}

    html = fetch_draw_html(draw_id, year)
    matches = fetch_singles_matches(
        draw_id,
        year,
        tour=t.tour or "ATP",
        section=section_for_tour(t.tour or "ATP"),
        include_qualifying=include_qualifying,
        html=html,
        city=t.city or "",
        tournament_name=t.name or "",
    )
    if not matches:
        raise ValueError(f"丘网签表未返回单打对阵（{draw_id}/{year}/{t.tour}）")

    schedule_info = realign_schedule_from_qiu_matches(
        db,
        t,
        matches,
        season_event=ev,
        draw_id=draw_id,
        year=year,
    )
    sync_info = upsert_matches_from_qiu(
        db, t, matches, replace=True, zh_overlay=zh_overlay, discipline="singles"
    )
    doubles_sync: dict = {"matches": 0}
    doubles = []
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
        if doubles:
            doubles_sync = upsert_matches_from_qiu(
                db,
                t,
                doubles,
                replace=True,
                zh_overlay=zh_overlay,
                discipline="doubles",
            )
    except Exception:  # noqa: BLE001
        doubles = []
        doubles_sync = {"matches": 0, "error": "doubles sync skipped"}
    try:
        from app.domain.bye_ops import sync_and_grant_day1_byes

        sync_and_grant_day1_byes(db, t, singles=matches, doubles=doubles)
    except Exception:  # noqa: BLE001
        pass
    replay_info = replay_sim_entries_with_real_matches(
        db, t, seed=seed, max_entries=max_entries
    )
    n_qual = sum(1 for m in matches if m.is_qualifying)
    return {
        "tournamentId": t.id,
        "drawId": draw_id,
        "year": year,
        "section": section_for_tour(t.tour or "ATP"),
        "doublesSection": doubles_section_for_tour(t.tour or "ATP"),
        "qualifyingMatches": n_qual,
        "schedule": schedule_info,
        "sync": sync_info,
        "doublesSync": doubles_sync,
        "replay": replay_info,
        "pickMode": "sim-users-pick-from-qiu-draw-settle-by-real-winners",
    }


def build_tournament_board(db: Session, tournament_id: str, *, limit: int = 0) -> dict:
    """本站选人榜 / 正赛·资格赛名单。

    limit=0 表示返回全部报名（完结站需能看到资格赛出局等低分行）；
    正数时按本站积分截断前 N。
    报名截止前或调剂未完成时不返回选手名单（boardPublished=false）。
    """
    from app.domain.entry_ops import entry_board_publish_state

    t = db.get(Tournament, tournament_id)
    if not t:
        raise ValueError("赛事不存在")
    published, publish_reason = entry_board_publish_state(db, t)
    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == tournament_id)
            .order_by(TournamentDay.t.asc())
        )
    )
    matches = [
        m
        for m in db.scalars(
            select(Match)
            .where(Match.tournament_id == tournament_id)
            .order_by(Match.day_index.asc())
        )
        if (m.discipline or "singles").lower() != "doubles"
    ]
    entries = []
    for e in db.scalars(select(Entry).where(Entry.tournament_id == tournament_id)):
        st = (e.status or "").lower()
        draw = (e.draw or "").lower()
        # 未分签退赛不占名单；资格赛/正赛退赛要公示为「已退赛」
        if st == "withdrawn" and draw not in ("qual", "main"):
            continue
        entries.append(e)
    # 公示名单：正赛在前，资格赛随后；同分按积分；退赛排在该签表末尾
    def _entry_sort_key(e: Entry):
        draw = (e.draw or "").lower()
        draw_rank = 0 if draw == "main" else 1 if draw == "qual" else 2
        withdrawn_rank = 1 if (e.status or "").lower() == "withdrawn" else 0
        return (draw_rank, withdrawn_rank, -float(e.tournament_points or 0), e.id)

    entries.sort(key=_entry_sort_key)
    entry_total = len(entries)
    if not published:
        entries = []
    elif limit and limit > 0:
        entries = entries[:limit]

    board = []
    for i, e in enumerate(entries, start=1):
        user = db.get(User, e.user_id)
        picks = list(
            db.scalars(
                select(DailyPick)
                .where(DailyPick.entry_id == e.id)
                .order_by(DailyPick.day_index.asc())
            )
        )
        results = list(
            db.scalars(
                select(DayResult)
                .where(DayResult.entry_id == e.id)
                .order_by(DayResult.day_index.asc())
            )
        )
        by_day = {}
        for p in picks:
            by_day.setdefault(p.day_index, {})["pick"] = {
                "playerId": p.main_player_id,
                "matchId": p.main_match_id,
            }
        for r in results:
            by_day.setdefault(r.day_index, {})["result"] = {
                "outcome": r.outcome,
                "playerName": r.effective_player_name,
                "points": r.points,
                "message": r.message,
            }
            # 补球员名到 pick
            if "pick" in by_day[r.day_index] and r.effective_player_name:
                by_day[r.day_index]["pick"]["playerName"] = r.effective_player_name
        # 补 match 球员名
        for d, cell in by_day.items():
            pk = cell.get("pick") or {}
            mid = pk.get("matchId")
            if mid and not pk.get("playerName"):
                m = db.get(Match, mid)
                if m:
                    pk["playerName"] = (
                        m.player_a_name if pk.get("playerId") == m.player_a_id else m.player_b_name
                    )
                    cell["pick"] = pk
        timeline = []
        present_rounds = [(d.round_label or "") for d in days]
        from app.domain.board_privacy import public_singles_view, redact_timeline, singles_finished_days
        from app.domain.day_labels import build_day_label_map, is_qual_day

        label_map = build_day_label_map(days)
        finished_days = singles_finished_days(matches, [d.t for d in days])
        for d in days:
            cell = by_day.get(d.t) or {}
            timeline.append(
                {
                    "dayIndex": d.t,
                    "dayLabel": label_map.get(d.t, f"D{d.t}"),
                    "isQualifying": is_qual_day(d),
                    "roundLabel": round_label_zh_relative(d.round_label, present_rounds)
                    or round_label_zh(d.round_label)
                    or d.round_label,
                    "localDate": d.local_date.isoformat() if d.local_date else "",
                    "pick": cell.get("pick"),
                    "result": cell.get("result"),
                }
            )
        public = public_singles_view(e, results, finished_days)
        board.append(
            {
                "rank": i,
                "entryId": e.id,
                "userId": e.user_id,
                "nickname": user.nickname if user else f"用户{e.user_id}",
                "status": public["status"],
                "draw": e.draw or "main",
                "points": public["points"],
                "prize": int(float(getattr(e, "tournament_prize", 0) or 0)),
                "dayIndex": public["dayIndex"],
                "dayLabel": label_map.get(int(public["dayIndex"] or 0), f"D{public['dayIndex']}"),
                "timeline": redact_timeline(timeline, finished_days),
            }
        )

    def _public_sort_key(row: dict):
        draw = (row.get("draw") or "").lower()
        draw_rank = 0 if draw == "main" else 1 if draw == "qual" else 2
        withdrawn_rank = 1 if (row.get("status") or "").lower() == "withdrawn" else 0
        return (draw_rank, withdrawn_rank, -float(row.get("points") or 0), row.get("entryId") or "")

    board.sort(key=_public_sort_key)
    for i, row in enumerate(board, start=1):
        row["rank"] = i

    def _is_qual_match(m: Match) -> bool:
        from app.domain.official_ladder import is_qual_round_label

        hint = (m.start_hint or "").strip()
        if hint.startswith("资格赛"):
            return True
        if is_qual_round_label(hint):
            return True
        mid = m.id or ""
        return "-QS-" in mid or "-PS-" in mid

    real_matches = [m for m in matches if m.source in LEGACY_REAL_SOURCES]
    from app.domain.day_labels import build_day_label_map

    label_map = build_day_label_map(days)
    match_rows = [
        {
            "id": m.id,
            "dayIndex": m.day_index,
            "dayLabel": label_map.get(int(m.day_index or 0), f"D{m.day_index}"),
            "status": m.status,
            "roundHint": m.start_hint,
            "playerA": m.player_a_name,
            "playerB": m.player_b_name,
            "winner": (
                m.player_a_name
                if m.winner_player_id == m.player_a_id
                else m.player_b_name
                if m.winner_player_id == m.player_b_id
                else ""
            ),
            "scoreText": m.score_text,
            "source": m.source,
            "isQualifying": _is_qual_match(m),
        }
        for m in real_matches
    ]

    has_real = bool(real_matches)
    present_rounds = [(d.round_label or "") for d in days]
    from app.domain.day_labels import is_qual_day as _is_qual_day_row

    main_n = 0
    day_rows_out = []
    for d in days:
        qual = _is_qual_day_row(d)
        main_idx = None
        if not qual:
            main_n += 1
            main_idx = main_n
        day_rows_out.append(
            {
                "t": d.t,
                "dayLabel": label_map.get(d.t, f"D{d.t}"),
                "isQualifying": qual,
                "mainDayIndex": main_idx,
                "roundLabel": round_label_zh_relative(d.round_label, present_rounds)
                or round_label_zh(d.round_label)
                or d.round_label,
                "localDate": d.local_date.isoformat() if d.local_date else "",
                "sPoints": d.s_points,
                "pPrize": d.p_prize,
            }
        )
    main_count = sum(1 for e in board if (e.get("draw") or "").lower() == "main")
    qual_count = sum(1 for e in board if (e.get("draw") or "").lower() == "qual")
    from app.domain.entry_ops import allocation_window_started

    show_station = allocation_window_started(db, t)
    return {
        "tournament": {
            "id": t.id,
            "name": t.name,
            "tour": t.tour,
            "level": t.level,
            "status": t.status,
            "startDate": t.start_date.isoformat() if t.start_date else "",
            "endDate": t.end_date.isoformat() if t.end_date else "",
            "finished": bool(t.end_date and t.end_date < date.today()),
        },
        "days": day_rows_out,
        "matches": match_rows,
        "hasQualifying": any(r["isQualifying"] for r in match_rows)
        or any((e.get("draw") or "").lower() == "qual" for e in board),
        "board": board,
        "boardPublished": published,
        "boardPublishReason": publish_reason if not published else "",
        "entryTotal": entry_total if published else 0,
        # 调剂开始前不暴露单站报名人数
        "registeredCount": entry_total if show_station else None,
        "showStationEntryCount": show_station,
        "mainCount": main_count if published else None,
        "qualCount": qual_count if published else None,
        "boardTruncated": bool(published and limit and limit > 0 and entry_total > len(board)),
        "needsSync": not has_real,
        "note": "",
    }

