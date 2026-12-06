"""丘网 calendar_list 赛事级别（主权威）。

权威来源：https://www.live-tennis.cn/zh/calendar_list/{year}
level_logo 如 ATP-500-2026.png / WTA-1000-2025.png / GS-AO.png
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.crawl.live_tennis_pap import QiuCalendarWeekTour, fetch_calendar_list_weeks


def parse_level_hint(hint: str) -> str:
    """丘网 level_logo 文件名 → 归一级别（GS/1000/500/250/Finals/…）。"""
    h = (hint or "").strip()
    if not h:
        return ""
    base = h.rsplit("/", 1)[-1].replace(".png", "").replace(".svg", "")
    low = base.lower()
    if base.startswith("GS-") or low == "gs":
        return "GS"
    if "united" in low:
        return "United Cup"
    if "nextgen" in low or "next-gen" in low:
        return "NextGen"
    # 拉沃尔杯 logo ATP-LVR.png（勿与女王杯 queen 混为 500）
    if "lvr" in low or "laver" in low:
        return "Laver Cup"
    if "davis" in low:
        return "Davis Cup"
    if "billie" in low or "bjk" in low:
        return "Billie Jean King Cup"
    if "final" in low:
        return "Finals"
    # 伦敦草场女王杯等特殊 logo
    if "queen" in low:
        return "500"
    m = re.search(r"(?:ATP|WTA)-(\d+)", base, re.I)
    if m:
        return m.group(1)
    return ""


@dataclass(frozen=True)
class QiuLevelRef:
    tour: str
    name_zh: str
    level: str
    week_start: date
    draw_id: str
    level_hint: str


def build_qiu_level_index(year: int) -> Dict[Tuple[str, str], QiuLevelRef]:
    """(tour, name_zh) → 级别；同名多周取等级更高者。"""
    rank = {
        "GS": 0,
        "1000": 1,
        "500": 2,
        "250": 3,
        "125": 4,
        "Finals": 5,
        "United Cup": 6,
        "NextGen": 7,
        "Laver Cup": 8,
        "Davis Cup": 9,
        "Billie Jean King Cup": 10,
    }
    out: Dict[Tuple[str, str], QiuLevelRef] = {}
    for t in fetch_calendar_list_weeks(year):
        lv = parse_level_hint(t.level_hint)
        if not lv:
            continue
        name = (t.name_zh or "").strip()
        if not name:
            continue
        key = (t.tour.upper(), name)
        ref = QiuLevelRef(
            tour=t.tour.upper(),
            name_zh=name,
            level=lv,
            week_start=t.week_start,
            draw_id=t.draw_id,
            level_hint=t.level_hint,
        )
        prev = out.get(key)
        if prev is None or rank.get(lv, 50) < rank.get(prev.level, 50):
            out[key] = ref
    return out


def lookup_qiu_level(
    index: Dict[Tuple[str, str], QiuLevelRef],
    *,
    tour: str,
    name_zh: str,
    name: str = "",
) -> Optional[QiuLevelRef]:
    tour_u = (tour or "").upper()
    zh = (name_zh or "").strip()
    if zh:
        hit = index.get((tour_u, zh))
        if hit:
            return hit
        for (t, n), ref in index.items():
            if t != tour_u:
                continue
            if n == zh or n in zh or zh in n:
                return ref
    # 英文名启发式：用已解析的中文映射后再查
    if name:
        from app.crawl.zh_names import resolve_name_zh

        resolved, _ = resolve_name_zh(name=name, city="", tour=tour_u)
        if resolved:
            return lookup_qiu_level(index, tour=tour_u, name_zh=resolved, name="")
    return None


def apply_qiu_levels_to_rows(
    rows: Sequence[Any],
    *,
    year: int,
    index: Optional[Dict[Tuple[str, str], QiuLevelRef]] = None,
) -> dict:
    """就地更新 SeasonTournament / dict 的 level；返回统计。"""
    idx = index if index is not None else build_qiu_level_index(year)
    updated = 0
    checked = 0
    samples: List[dict] = []
    for r in rows:
        if isinstance(r, dict):
            tour = r.get("tour") or ""
            name_zh = r.get("name_zh") or ""
            name = r.get("name") or ""
            old = str(r.get("level") or "")
            def _set(lv: str) -> None:
                r["level"] = lv
        else:
            tour = getattr(r, "tour", "") or ""
            name_zh = getattr(r, "name_zh", "") or ""
            name = getattr(r, "name", "") or ""
            old = str(getattr(r, "level", "") or "")
            def _set(lv: str, obj=r) -> None:
                obj.level = lv

        checked += 1
        ref = lookup_qiu_level(idx, tour=tour, name_zh=name_zh, name=name)
        if not ref:
            continue
        new_lv = ref.level
        # United Cup 等特殊标签：主赛历通常已过滤；保留原值即可
        if new_lv in ("United Cup", "NextGen") and old and old != new_lv:
            continue
        if _norm_cmp(old) == _norm_cmp(new_lv):
            continue
        _set(new_lv)
        updated += 1
        if len(samples) < 40:
            samples.append(
                {
                    "tour": tour,
                    "name": name_zh or name,
                    "from": old,
                    "to": new_lv,
                    "week": ref.week_start.isoformat(),
                    "hint": ref.level_hint,
                }
            )
    return {"checked": checked, "updated": updated, "samples": samples, "qiuStations": len(idx)}


def _norm_cmp(level: str) -> str:
    lv = (level or "").strip().upper().replace("WTA ", "").replace("ATP ", "")
    if lv in ("GRAND SLAM", "GS"):
        return "GS"
    if "FINAL" in lv:
        return "FINALS"
    if "1000" in lv:
        return "1000"
    if "500" in lv:
        return "500"
    if "250" in lv:
        return "250"
    if "125" in lv:
        return "125"
    return lv
