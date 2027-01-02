"""为 SeasonEvent / Tournament 写入丘网官方积分·奖金梯。"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawl.live_tennis_pap import (
    QiuDrawRef,
    fetch_calendar_draw_refs,
    fetch_pap,
    match_draw_ref,
    pap_to_dict,
    parse_calendar_draw_refs,
)
from app.domain.official_ladder import OfficialLadder, build_ladder_for_tour
from app.models import SeasonEvent, Tournament, TournamentDay

log = logging.getLogger(__name__)

_CAL_CACHE_HTML = Path(__file__).resolve().parents[2] / "data" / "_qiu_cal_2026.html"


def load_draw_refs(season: int, *, prefer_live: bool = True) -> List[QiuDrawRef]:
    if prefer_live:
        try:
            return fetch_calendar_draw_refs(season)
        except Exception as exc:  # noqa: BLE001
            log.warning("丘网赛历在线拉取失败，改用本地缓存: %s", exc)
    if season == 2026 and _CAL_CACHE_HTML.exists():
        html = _CAL_CACHE_HTML.read_text(encoding="utf-8", errors="ignore")
        return parse_calendar_draw_refs(html, year=season)
    return fetch_calendar_draw_refs(season)


def _merge_raw(raw_json: str, patch: dict) -> str:
    try:
        raw = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    raw.update(patch)
    return json.dumps(raw, ensure_ascii=False)


def attach_draw_ids(
    db: Session,
    *,
    season: int,
    prefer_live: bool = True,
) -> dict:
    """给 SeasonEvent 写入 liveTennisDrawId。"""
    from app.crawl.live_tennis_pap import fetch_calendar_list_weeks

    refs = load_draw_refs(season, prefer_live=prefer_live)
    weeks = []
    try:
        weeks = fetch_calendar_list_weeks(season) if prefer_live else []
    except Exception as exc:  # noqa: BLE001
        log.warning("拉取丘网 calendar_list 周次失败，draw 匹配降级: %s", exc)
        weeks = []

    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    hit = miss = 0
    changed = []
    for ev in events:
        ref = match_draw_ref(
            refs,
            name_zh=ev.name_zh or "",
            tour=ev.tour,
            city=ev.city or "",
            event_start=ev.start_date,
            weeks=weeks or None,
        )
        if not ref:
            miss += 1
            continue
        try:
            raw = json.loads(ev.raw_json or "{}")
        except json.JSONDecodeError:
            raw = {}
        old = str(raw.get("liveTennisDrawId") or "").strip()
        ev.raw_json = _merge_raw(
            ev.raw_json,
            {
                "liveTennisDrawId": ref.draw_id,
                "liveTennisYear": ref.year,
                "liveTennisTourHint": ref.tour,
            },
        )
        hit += 1
        if old != ref.draw_id:
            changed.append(
                {
                    "name": ev.name_zh or ev.name,
                    "tour": ev.tour,
                    "start": ev.start_date.isoformat() if ev.start_date else "",
                    "from": old,
                    "to": ref.draw_id,
                }
            )
    db.commit()
    return {
        "season": season,
        "matched": hit,
        "missed": miss,
        "refs": len(refs),
        "weeks": len(weeks),
        "changed": changed,
    }


def _draw_id_from_event(ev: SeasonEvent) -> Tuple[str, int]:
    try:
        raw = json.loads(ev.raw_json or "{}")
    except json.JSONDecodeError:
        raw = {}
    did = str(raw.get("liveTennisDrawId") or "").strip()
    year = int(raw.get("liveTennisYear") or ev.season or date.today().year)
    return did, year


def ladder_for_event(
    ev: SeasonEvent,
    *,
    pap_cache: Optional[Dict[str, Any]] = None,
    draw_refs: Optional[List[QiuDrawRef]] = None,
    use_survivor_schedule: bool = True,
) -> OfficialLadder:
    """为单站生成官方 S/P 日梯。"""
    from app.crawl.live_tennis_pap import PapTable, RoundPrize

    did, year = _draw_id_from_event(ev)
    if not did and draw_refs is not None:
        weeks = None
        try:
            from app.crawl.live_tennis_pap import fetch_calendar_list_weeks

            weeks = fetch_calendar_list_weeks(int(ev.season or year))
        except Exception:  # noqa: BLE001
            weeks = None
        ref = match_draw_ref(
            draw_refs,
            name_zh=ev.name_zh or "",
            tour=ev.tour,
            city=ev.city or "",
            event_start=ev.start_date,
            weeks=weeks,
        )
        if ref:
            did, year = ref.draw_id, ref.year
    if not did:
        raise ValueError(f"无丘网 drawId：{ev.name_zh or ev.name} ({ev.tour})")

    cache_key = f"{did}:{year}"
    pap_cache = pap_cache if pap_cache is not None else {}

    def _pap_from_raw() -> Optional[PapTable]:
        try:
            raw = json.loads(ev.raw_json or "{}")
        except json.JSONDecodeError:
            return None
        blob = raw.get("pap") if isinstance(raw, dict) else None
        if not isinstance(blob, dict):
            return None
        if str(blob.get("prizeCurrency") or "").upper() != "USD":
            return None
        sections = {}
        for k, rows in (blob.get("sections") or {}).items():
            sections[k] = [
                RoundPrize(
                    round=str(x.get("round") or ""),
                    points=float(x.get("points") or 0),
                    prize=float(x.get("prize") or 0),
                )
                for x in rows
            ]
        if not sections:
            return None
        return PapTable(
            draw_id=str(blob.get("drawId") or did),
            year=int(blob.get("year") or year),
            tour_name=str(blob.get("tourName") or ""),
            sections=sections,
        )

    if cache_key not in pap_cache:
        cached = _pap_from_raw()
        if cached is not None:
            pap_cache[cache_key] = cached
        else:
            pap_cache[cache_key] = fetch_pap(did, year)
    pap = pap_cache[cache_key]

    ladder = build_ladder_for_tour(
        pap.sections,
        tour=ev.tour,
        start_date=ev.start_date,
        end_date=ev.end_date,
        draw_id=did,
        year=year,
        use_survivor_schedule=use_survivor_schedule,
        discipline="singles",
    )
    doubles_ladder = None
    try:
        doubles_ladder = build_ladder_for_tour(
            pap.sections,
            tour=ev.tour,
            start_date=ev.start_date,
            end_date=ev.end_date,
            draw_id=did,
            year=year,
            use_survivor_schedule=False,
            discipline="doubles",
        )
    except Exception as exc:  # noqa: BLE001
        log.info("双打梯跳过 %s: %s", ev.name_zh or ev.name, exc)
    ev.raw_json = _merge_raw(
        ev.raw_json,
        {
            "liveTennisDrawId": did,
            "liveTennisYear": year,
            "pap": pap_to_dict(pap),
            "officialLadderSource": ladder.source,
            "doublesLadderSource": doubles_ladder.source if doubles_ladder else "",
        },
    )
    # 附带双打梯，供 apply 写入 tournament
    ladder.doubles_ladder = doubles_ladder  # type: ignore[attr-defined]
    return ladder


def apply_doubles_ladder_to_tournament(t: Tournament, ladder: OfficialLadder) -> None:
    t.doubles_score_ladder_json = json.dumps(ladder.score_ladder)
    t.doubles_prize_ladder_json = json.dumps(ladder.prize_ladder)


def apply_ladder_to_tournament(
    db: Session,
    t: Tournament,
    ladder: OfficialLadder,
    *,
    replace_days: bool = True,
    doubles_ladder: Optional[OfficialLadder] = None,
) -> None:
    from sqlalchemy import delete

    t.days = len(ladder.days)
    t.score_ladder_json = json.dumps(ladder.score_ladder)
    t.prize_ladder_json = json.dumps(ladder.prize_ladder)
    if doubles_ladder is not None:
        apply_doubles_ladder_to_tournament(t, doubles_ladder)
    if replace_days:
        stale = list(
            db.scalars(
                select(TournamentDay).where(TournamentDay.tournament_id == t.id)
            )
        )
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
        for row in ladder.days:
            db.add(
                TournamentDay(
                    tournament_id=t.id,
                    t=row.t,
                    local_date=row.local_date,
                    round_label=row.round_label,
                    s_points=row.s_points,
                    p_prize=row.p_prize,
                    note=row.note,
                )
            )
        db.flush()
        from app.domain.singles_segments import rebuild_singles_segment_schedule

        rebuild_singles_segment_schedule(db, t.id)


def sync_season_official_ladders(
    db: Session,
    *,
    season: int = 2026,
    prefer_live_calendar: bool = True,
    use_survivor_schedule: bool = True,
    limit: Optional[int] = None,
) -> dict:
    """匹配 drawId → 拉 PAP → 写回已物化 Tournament（sim-* 与 seed）。"""
    attach = attach_draw_ids(db, season=season, prefer_live=prefer_live_calendar)
    refs = load_draw_refs(season, prefer_live=prefer_live_calendar)
    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    pap_cache: Dict[str, Any] = {}
    updated = []
    errors = []
    skipped_united = 0
    n = 0
    from app.domain.united_cup import is_excluded_team_event

    for ev in events:
        if is_excluded_team_event(
            ev.name,
            name_zh=ev.name_zh or "",
            city=ev.city or "",
            level=ev.level or "",
            external_id=ev.external_id or "",
        ):
            skipped_united += 1
            continue
        if limit is not None and n >= limit:
            break
        try:
            ladder = ladder_for_event(
                ev,
                pap_cache=pap_cache,
                draw_refs=refs,
                use_survivor_schedule=use_survivor_schedule,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append({"event": ev.name_zh or ev.name, "tour": ev.tour, "error": str(exc)})
            continue
        # 找到对应 tournament：sim 与可能的手工站
        from app.domain.sim_season import sim_tournament_id

        tid = sim_tournament_id(ev.season, ev.tour, ev.external_id)
        t = db.get(Tournament, tid)
        if t:
            dbl = getattr(ladder, "doubles_ladder", None)
            apply_ladder_to_tournament(db, t, ladder, doubles_ladder=dbl)
            updated.append(
                {
                    "tournamentId": tid,
                    "days": len(ladder.days),
                    "S_R": ladder.score_ladder[-1],
                    "doublesDays": len(dbl.days) if dbl else 0,
                }
            )
            n += 1
        else:
            # 仅缓存 PAP 到 SeasonEvent
            n += 1
            updated.append(
                {
                    "tournamentId": None,
                    "event": ev.name_zh or ev.name,
                    "days": len(ladder.days),
                    "note": "仅写入 SeasonEvent.raw pap",
                }
            )
    db.commit()
    return {
        "attach": attach,
        "updated": len(updated),
        "skippedUnitedCup": skipped_united,
        "errors": errors[:30],
        "errorCount": len(errors),
        "samples": updated[:8],
    }


def _pap_rows_for_tour(pap, tour: str):
    tour_u = (tour or "ATP").upper()
    key = "男单" if tour_u == "ATP" else "女单"
    qkey = "男单Q" if tour_u == "ATP" else "女单Q"
    return list(pap.sections.get(key) or []) + list(pap.sections.get(qkey) or [])


def _apply_usd_prizes_inplace(db: Session, t: Tournament, pap, tour: str) -> str:
    """按已折美元的 PAP 重写每日 P，不改比赛日结构。"""
    from app.domain.official_ladder import build_day_ladder
    from app.domain.settlement import recompute_tournament_prizes

    days = list(
        db.scalars(
            select(TournamentDay)
            .where(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
    )
    rows = _pap_rows_for_tour(pap, tour)
    if not days or not rows:
        return "skip"
    ladder = build_day_ladder(
        rows,
        start_date=t.start_date,
        end_date=t.end_date,
        day_rounds=[(d.round_label, d.local_date) for d in days],
    )
    if len(ladder.days) != len(days):
        return "mismatch"
    changed = False
    for d, row in zip(days, ladder.days):
        new_p = float(row.p_prize)
        if float(d.p_prize or 0) != new_p:
            d.p_prize = new_p
            changed = True
    new_json = json.dumps(ladder.prize_ladder)
    if (t.prize_ladder_json or "") != new_json:
        t.prize_ladder_json = new_json
        changed = True
    if changed:
        recompute_tournament_prizes(db, t.id)
        return "updated"
    return "unchanged"


def refresh_pap_prizes_to_usd(
    db: Session,
    *,
    season: int = 2026,
) -> dict:
    """重拉丘网 PAP，把非美元奖金折成美元后写回每日奖池（不重建比赛日）。"""
    from app.crawl.live_tennis_pap import fetch_pap, pap_to_dict
    from app.domain.sim_season import sim_tournament_id
    from app.domain.united_cup import is_excluded_team_event

    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    pap_cache: Dict[str, Any] = {}
    updated = []
    unchanged = 0
    skipped = 0
    errors = []
    for ev in events:
        if is_excluded_team_event(
            ev.name,
            name_zh=ev.name_zh or "",
            city=ev.city or "",
            level=ev.level or "",
            external_id=ev.external_id or "",
        ):
            skipped += 1
            continue
        try:
            did, year = _draw_id_from_event(ev)
        except Exception as exc:  # noqa: BLE001
            errors.append({"event": ev.name_zh or ev.name, "error": str(exc)})
            continue
        if not did:
            skipped += 1
            continue
        cache_key = f"{did}:{year}"
        if cache_key not in pap_cache:
            try:
                pap_cache[cache_key] = fetch_pap(did, year)
            except Exception as exc:  # noqa: BLE001
                errors.append({"event": ev.name_zh or ev.name, "drawId": did, "error": str(exc)})
                continue
        pap = pap_cache[cache_key]
        ev.raw_json = _merge_raw(
            ev.raw_json,
            {
                "liveTennisDrawId": did,
                "liveTennisYear": year,
                "pap": pap_to_dict(pap),
            },
        )
        tid = sim_tournament_id(ev.season, ev.tour, ev.external_id)
        t = db.get(Tournament, tid)
        if not t:
            skipped += 1
            db.commit()
            continue
        try:
            status = _apply_usd_prizes_inplace(db, t, pap, ev.tour)
        except Exception as exc:  # noqa: BLE001
            errors.append({"event": ev.name_zh or ev.name, "tournamentId": tid, "error": str(exc)})
            db.rollback()
            continue
        db.commit()
        if status == "updated":
            updated.append(
                {
                    "tournamentId": tid,
                    "name": ev.name_zh or ev.name,
                    "tour": ev.tour,
                }
            )
        elif status == "unchanged":
            unchanged += 1
        else:
            skipped += 1
    return {
        "season": season,
        "updated": len(updated),
        "unchanged": unchanged,
        "skipped": skipped,
        "errors": errors[:30],
        "errorCount": len(errors),
        "samples": updated[:12],
    }
