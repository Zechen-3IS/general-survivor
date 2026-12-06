"""丘网球员头像。

签表 ENTRY / pname 使用同一套球员码，例如：
  https://static.live-tennis.cn/pic/ts/S0AG  → 辛纳
局内球员 id：`qiu-{code}`（与 live_tennis_draw 一致）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from app.crawl.live_tennis_pap import _get_text, fetch_calendar_list_weeks
from app.crawl.qiu_levels import parse_level_hint

PLACEHOLDER_MD5 = "308363bf6f720bc58c1678a9482e9c27"


@dataclass(frozen=True)
class QiuPortrait:
    code: str
    name_zh: str
    name_en: str = ""
    draw_id: str = ""
    tour: str = ""

    @property
    def player_id(self) -> str:
        return f"qiu-{self.code}"

    @property
    def url(self) -> str:
        return portrait_url(self.code)


def portrait_url(code: str) -> str:
    c = (code or "").strip()
    if c.lower().startswith("qiu-"):
        c = c[4:]
    return f"https://static.live-tennis.cn/pic/ts/{c}"


def is_placeholder_bytes(raw: bytes) -> bool:
    if not raw or len(raw) < 1000:
        return True
    return hashlib.md5(raw).hexdigest() == PLACEHOLDER_MD5


def parse_portraits_from_draw_html(html: str) -> Dict[str, QiuPortrait]:
    """从签表 HTML 解析 球员码 → 中文名（优先 ENTRY 肖像块；兼收集 pname）。"""
    out: Dict[str, QiuPortrait] = {}

    for m in re.finditer(
        r'data-original="https://static\.live-tennis\.cn/pic/ts/([A-Z0-9]+)"'
        r'[\s\S]{0,500}?cDrawEntryPlayer"?>[\s\S]*?/>\s*([^<\n]+)',
        html or "",
    ):
        code = m.group(1).strip()
        zh = re.sub(r"\s+", " ", m.group(2)).strip()
        zh = re.sub(r"^\d+\s*", "", zh)  # 去掉签位序号前缀「2辛纳」
        if code and zh:
            out[code] = QiuPortrait(code=code, name_zh=zh)

    for m in re.finditer(
        r'<pname data-id="([^"]*)" alt="([^"]*)">([\s\S]*?)</pname>',
        html or "",
        flags=re.I,
    ):
        code = (m.group(1) or "").strip()
        en = (m.group(2) or "").strip()
        zh = re.sub(r"<[^>]+>", "", m.group(3) or "")
        zh = re.sub(r"\s+", " ", zh).strip()
        if not code or code.lower() == "bye":
            continue
        if en.lower() == "bye" or zh in ("轮空", "BYE"):
            continue
        prev = out.get(code)
        out[code] = QiuPortrait(
            code=code,
            name_zh=(zh or (prev.name_zh if prev else "") or en),
            name_en=en or (prev.name_en if prev else ""),
        )
    return out


def fetch_draw_portraits(draw_id: str, year: int) -> Dict[str, QiuPortrait]:
    url = f"https://www.live-tennis.cn/zh/draw/ajax/{draw_id}/{year}/device/pc/horizontal/true"
    html = _get_text(url, referer=f"https://www.live-tennis.cn/zh/draw/{draw_id}/{year}")
    portraits = parse_portraits_from_draw_html(html)
    return {
        code: QiuPortrait(
            code=p.code,
            name_zh=p.name_zh,
            name_en=p.name_en,
            draw_id=draw_id,
            tour=p.tour,
        )
        for code, p in portraits.items()
    }


def harvest_portraits_from_calendar(
    season: int = 2026,
    *,
    tours: Iterable[str] = ("ATP", "WTA"),
    levels: Iterable[str] = ("GS", "1000", "500", "250"),
    limit_draws: int = 40,
) -> Dict[str, QiuPortrait]:
    """扫丘网赛历签表，汇总球员码（后扫覆盖前扫，大站优先）。"""
    tour_set = {t.upper() for t in tours}
    level_set = set(levels)
    weeks = [
        w
        for w in fetch_calendar_list_weeks(season)
        if w.tour in tour_set and parse_level_hint(w.level_hint) in level_set
    ]
    # 大级别、开赛早的优先（头像更全）
    rank = {"GS": 0, "1000": 1, "500": 2, "250": 3}
    weeks.sort(
        key=lambda w: (
            rank.get(parse_level_hint(w.level_hint), 9),
            w.week_start.isoformat(),
        )
    )
    merged: Dict[str, QiuPortrait] = {}
    for i, w in enumerate(weeks[: max(1, limit_draws)]):
        try:
            got = fetch_draw_portraits(w.draw_id, w.year)
        except Exception:  # noqa: BLE001
            continue
        for code, p in got.items():
            merged[code] = QiuPortrait(
                code=code,
                name_zh=p.name_zh,
                name_en=p.name_en,
                draw_id=w.draw_id,
                tour=w.tour,
            )
    return merged


def download_portrait_bytes(code: str) -> Tuple[Optional[bytes], str]:
    """下载头像字节；失败或占位图返回 (None, reason)。"""
    url = portrait_url(code)
    try:
        try:
            from curl_cffi import requests as cf_requests
        except Exception:  # noqa: BLE001
            cf_requests = None
        import httpx

        if cf_requests is not None:
            resp = cf_requests.get(
                url,
                impersonate="chrome131",
                timeout=30,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://www.live-tennis.cn/",
                },
            )
            resp.raise_for_status()
            raw = resp.content
        else:
            with httpx.Client(timeout=30.0, follow_redirects=True) as client:
                r = client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                raw = r.content
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)
    if is_placeholder_bytes(raw):
        return None, "placeholder"
    return raw, "ok"
