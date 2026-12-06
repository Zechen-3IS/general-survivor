"""联合大师赛 / 同周合办：ATP+WTA 正赛起止日对齐。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Dict, List, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SeasonEvent

_PAIR_MAX_GAP_DAYS = 21


def _norm_level(level: str) -> str:
    lv = (level or "").strip().upper().replace("WTA ", "").replace("ATP ", "")
    if "1000" in lv:
        return "1000"
    return lv


def _pair_joint_events(
    atp: List[SeasonEvent], wta: List[SeasonEvent]
) -> List[Tuple[SeasonEvent, SeasonEvent]]:
    """同名 1000 赛按开赛日就近配对（避免印第安维尔斯正赛 vs 年终总决赛）。"""
    pairs: List[Tuple[SeasonEvent, SeasonEvent]] = []
    used_wta: set[int] = set()
    for a in sorted(atp, key=lambda e: e.start_date or date.min):
        best: SeasonEvent | None = None
        best_gap = _PAIR_MAX_GAP_DAYS + 1
        for w in wta:
            if id(w) in used_wta or not a.start_date or not w.start_date:
                continue
            gap = abs((a.start_date - w.start_date).days)
            if gap < best_gap:
                best_gap = gap
                best = w
        if best is not None and best_gap <= _PAIR_MAX_GAP_DAYS:
            used_wta.add(id(best))
            pairs.append((a, best))
    return pairs


def align_joint_masters_dates(db: Session, *, season: int = 2026) -> dict:
    """同名 1000 赛若 ATP/WTA 成对出现，则统一正赛 start/end（如辛辛那提）。"""
    events = list(db.scalars(select(SeasonEvent).where(SeasonEvent.season == season)))
    by_zh: Dict[str, List[SeasonEvent]] = defaultdict(list)
    for ev in events:
        zh = (ev.name_zh or "").strip()
        if zh and _norm_level(ev.level) == "1000":
            by_zh[zh].append(ev)

    updated: List[dict] = []
    for zh, group in sorted(by_zh.items()):
        atp = [e for e in group if (e.tour or "").upper() == "ATP"]
        wta = [e for e in group if (e.tour or "").upper() == "WTA"]
        if not atp or not wta:
            continue
        for a, w in _pair_joint_events(atp, wta):
            start = max(a.start_date, w.start_date)
            end = max(a.end_date, w.end_date)
            if not start or not end:
                continue
            for ev in (a, w):
                old = (ev.start_date, ev.end_date)
                if ev.start_date != start or ev.end_date != end:
                    ev.start_date = start
                    ev.end_date = end
                    updated.append(
                        {
                            "nameZh": zh,
                            "tour": ev.tour,
                            "was": [old[0].isoformat(), old[1].isoformat()],
                            "now": [start.isoformat(), end.isoformat()],
                        }
                    )
    if updated:
        db.commit()
    return {"season": season, "updated": len(updated), "samples": updated[:20]}
