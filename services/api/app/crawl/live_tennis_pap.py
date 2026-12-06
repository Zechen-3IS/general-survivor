"""丘网签表「赛事积分与奖金」(PAP) 抓取。

数据源：https://www.live-tennis.cn/zh/draw/{drawId}/{year}
实际内容在 AJAX：/zh/draw/ajax/{drawId}/{year}/device/pc/horizontal/true
"""

from __future__ import annotations

import html as html_lib
import math
import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

import httpx

try:
    from curl_cffi import requests as cf_requests
except Exception:  # noqa: BLE001
    cf_requests = None


PAP_SECTION_TO_DRAW = {
    "男单": "MS",
    "女单": "WS",
    "男双": "MD",
    "女双": "WD",
    "男单Q": "QS",
    "女单Q": "PS",
}

DRAW_TO_PAP_SECTION = {v: k for k, v in PAP_SECTION_TO_DRAW.items()}


# 丘网 PAP 奖金原币 → 美元。固定汇率，换算后向下取整，保证赛季内可复现。
FX_TO_USD = {
    "USD": 1.0,
    "EUR": 1.10,
    "GBP": 1.27,
    "AUD": 0.66,
    "CAD": 0.73,
    "NZD": 0.58,
    "HKD": 0.13,
}
_FULLWIDTH_POUND = "\uffe1"  # ￡，丘网温网用这个而不是 £


@dataclass
class RoundPrize:
    round: str
    points: float
    prize: float  # 已折美元、向下取整


@dataclass
class PapTable:
    draw_id: str
    year: int
    tour_name: str
    sections: Dict[str, List[RoundPrize]]  # 男单 / 女单 / ...

    def section_for_tour(self, tour: str, *, qual: bool = False) -> List[RoundPrize]:
        tour_u = (tour or "").upper()
        if qual:
            key = "男单Q" if tour_u == "ATP" else "女单Q"
        else:
            key = "男单" if tour_u == "ATP" else "女单"
        return list(self.sections.get(key) or [])


@dataclass
class QiuDrawRef:
    draw_id: str
    year: int
    tour: str  # ATP | WTA | COMBINED | BOTH
    name_zh: str


@dataclass
class QiuCalendarWeekTour:
    """丘网 calendar_list 一周内的一站。"""

    week_start: date  # 巡回赛周周一
    name_zh: str
    tour: str  # ATP | WTA
    draw_id: str
    year: int
    level_hint: str = ""  # 如 ATP-500-2026


def _get_text(url: str, *, referer: str = "") -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "text/html,application/xhtml+xml",
    }
    if referer:
        headers["Referer"] = referer
    if cf_requests is not None:
        resp = cf_requests.get(url, impersonate="chrome131", timeout=45, headers=headers)
        resp.raise_for_status()
        return resp.text
    with httpx.Client(timeout=45.0, follow_redirects=True) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.text


def detect_prize_currency(raw: str) -> str:
    """识别丘网奖金单元格币种。A$ 必须先于 $。"""
    s = html_lib.unescape(raw or "")
    compact = s.replace("\xa0", "").replace(" ", "").replace(",", "")
    upper = compact.upper()
    if compact.startswith("A$") or upper.startswith("AU$") or "AUD" in upper:
        return "AUD"
    if compact.startswith("C$") or "CAD" in upper:
        return "CAD"
    if compact.startswith("NZ$") or "NZD" in upper:
        return "NZD"
    if compact.startswith("HK$") or "HKD" in upper:
        return "HKD"
    if "€" in compact or "EUR" in upper:
        return "EUR"
    if "£" in compact or _FULLWIDTH_POUND in compact or "GBP" in upper:
        return "GBP"
    if "$" in compact or "USD" in upper or upper.startswith("US$"):
        return "USD"
    return "USD"


def money_to_usd(raw: str) -> float:
    """奖金原文字 → 美元整数（向下取整）。无币种符号时按美元。"""
    cur = detect_prize_currency(raw)
    s = html_lib.unescape(raw or "")
    s = s.replace("\xa0", "").replace(" ", "").replace(",", "")
    s = re.sub(r"[^\d.]", "", s)
    if not s:
        return 0.0
    usd = float(s) * float(FX_TO_USD.get(cur, 1.0))
    return float(math.floor(usd + 1e-9))


def _parse_money(raw: str) -> float:
    return money_to_usd(raw)


def _parse_pap_chunk(chunk: str) -> Dict[str, List[RoundPrize]]:
    out: Dict[str, List[RoundPrize]] = {}
    tables = re.findall(r"<table[\s\S]*?</table>", chunk)
    for table in tables:
        rows = re.findall(r"<tr[\s\S]*?</tr>", table)
        if not rows:
            continue
        title_cells = re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", rows[0])
        title = re.sub(r"<[^>]+>", "", title_cells[0] if title_cells else "").strip()
        if title not in PAP_SECTION_TO_DRAW:
            # 有的表第一行就是「轮次|积分|奖金」
            flat = re.sub(r"<[^>]+>", " ", table)
            if "轮次" not in flat or "奖金" not in flat:
                continue
            title = ""
        entries: List[RoundPrize] = []
        start_i = 1
        if title:
            # row0=title, row1=header
            start_i = 2 if len(rows) > 1 else 1
        for tr in rows[start_i:]:
            cells = [
                re.sub(r"<[^>]+>", "", c).replace("&nbsp;", " ").strip()
                for c in re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", tr)
            ]
            cells = [c for c in cells if c]
            if len(cells) < 3:
                continue
            if cells[0] in ("轮次",):
                continue
            rnd, pts, money = cells[0], cells[1], cells[2]
            try:
                points = float(re.sub(r"[^\d.]", "", pts) or 0)
            except ValueError:
                continue
            entries.append(RoundPrize(round=rnd, points=points, prize=_parse_money(money)))
        if not title:
            # 无法识别分区时跳过
            continue
        if entries:
            out[title] = entries
    return out


def fetch_pap(draw_id: str, year: int) -> PapTable:
    """拉取并解析签表页 PAP 表。"""
    draw_id = str(draw_id).strip()
    year = int(year)
    ajax = (
        f"https://www.live-tennis.cn/zh/draw/ajax/{draw_id}/{year}"
        f"/device/pc/horizontal/true"
    )
    html = _get_text(
        ajax, referer=f"https://www.live-tennis.cn/zh/draw/{draw_id}/{year}"
    )
    m = re.search(
        r'<div class="cDrawPart[^"]*"\s+data-id="PAP"[^>]*>([\s\S]*?)(?=<div class="cDrawPart[^"]*"\s+data-id=")',
        html,
    )
    if not m:
        # 兜底：整页搜奖金表
        chunk = html
    else:
        chunk = m.group(1)
    sections = _parse_pap_chunk(chunk)
    name = ""
    nm = re.search(r"id=['\"]iDrawTourName['\"][\s\S]*?<span>([^<]+)</span>", html)
    if nm:
        name = nm.group(1).strip()
    if not sections:
        raise ValueError(f"PAP 为空：draw={draw_id} year={year}")
    return PapTable(draw_id=draw_id, year=year, tour_name=name, sections=sections)


def parse_calendar_draw_refs(html: str, *, year: Optional[int] = None) -> List[QiuDrawRef]:
    """从丘网巡回赛历 HTML 解析 draw_id ↔ 中文名。"""
    pat = re.compile(
        r'<div class="cNewCalendarTour" href="https://www\.live-tennis\.cn/zh/draw/([^"/]+)/(\d+)"[^>]*>\s*'
        r"([\s\S]*?)</div>",
        re.M,
    )
    out: List[QiuDrawRef] = []
    for m in pat.finditer(html):
        draw_id, y, body = m.group(1), int(m.group(2)), m.group(3)
        if year is not None and y != int(year):
            continue
        logos = re.findall(r"level_logo/([^\"/]+)", body)
        name = re.sub(r"<[^>]+>", "", body)
        name = re.sub(r"\s+", " ", name).strip()
        if not name:
            continue
        # 跳过 ITF / 青少年等杂项
        if "(" in name and any(k in name for k in ("M15", "M25", "W15", "W35", "J200", "J100")):
            continue
        has_atp = any(x.startswith("ATP") for x in logos)
        has_wta = any(x.startswith("WTA") for x in logos)
        if has_atp and has_wta:
            tour = "COMBINED"
        elif has_atp:
            tour = "ATP"
        elif has_wta:
            tour = "WTA"
        else:
            tour = "BOTH"
        out.append(QiuDrawRef(draw_id=draw_id, year=y, tour=tour, name_zh=name))
    return out


def fetch_calendar_draw_refs(year: int) -> List[QiuDrawRef]:
    html = _get_text(f"https://www.live-tennis.cn/zh/calendar/{year}")
    return parse_calendar_draw_refs(html, year=year)


def parse_calendar_list_weeks(html: str, *, year: Optional[int] = None) -> List[QiuCalendarWeekTour]:
    """解析 https://www.live-tennis.cn/zh/calendar_list/{year}

    每行是一个巡回赛周（周一日期），单元格内为该周 ATP/WTA 正赛站。
    这是归周的权威来源（迪拜 2/23 周 ≠ 印第安维尔斯 3/02 周）。
    """
    out: List[QiuCalendarWeekTour] = []
    # 主表行：<tr><td>YYYY-MM-DD</td><td>...tours...</td></tr>
    row_pat = re.compile(
        r"<tr>\s*<td>(\d{4}-\d{2}-\d{2})</td>\s*<td>([\s\S]*?)</td>\s*</tr>",
        re.I,
    )
    tour_pat = re.compile(
        r'<div class="cCalendarTour\s+(cCalendarTour(?:MW|M|W))"[^>]*href="https://www\.live-tennis\.cn/zh/draw/([^"/]+)/(\d+)"[^>]*>([\s\S]*?)</div>',
        re.I,
    )
    for rm in row_pat.finditer(html or ""):
        week_s, body = rm.group(1), rm.group(2)
        try:
            week_start = date.fromisoformat(week_s)
        except ValueError:
            continue
        if year is not None and week_start.year not in (int(year), int(year) - 1):
            # 允许跨年周（如 12 月末）
            if week_start.year != int(year) and not (
                week_start.year == int(year) - 1 and week_start.month == 12
            ):
                continue
        for tm in tour_pat.finditer(body):
            gender, draw_id, y, inner = tm.group(1), tm.group(2), int(tm.group(3)), tm.group(4)
            g = gender.upper()
            if g.endswith("MW"):
                tours = ["ATP", "WTA"]  # 大满贯等合办
            elif g.endswith("M"):
                tours = ["ATP"]
            else:
                tours = ["WTA"]
            logos = re.findall(r"level_logo/([^\"/]+)", inner)
            level_hint = logos[0] if logos else ""
            # 过滤挑战赛 / ITF / 青少年
            blob = " ".join(logos) + " " + re.sub(r"<[^>]+>", " ", inner)
            if any(
                k in blob
                for k in (
                    "ATP-100-",
                    "ATP-75-",
                    "ATP-50-",
                    "ATP-175-",
                    "ATP-125-",
                    "CH100",
                    "CH75",
                    "CH50",
                    "CH125",
                    "WTA-125",
                    "WTA125",
                    "ITF-",
                    "ITF-junior",
                    "JGS",
                    "M15",
                    "M25",
                    "W15",
                    "W35",
                    "J200",
                    "J100",
                    "J60",
                    "J30",
                )
            ):
                continue
            name = re.sub(r"<[^>]+>", "", inner)
            name = re.sub(r"\s+", " ", name).strip()
            if not name or name.startswith("J"):
                continue
            for tour in tours:
                out.append(
                    QiuCalendarWeekTour(
                        week_start=week_start,
                        name_zh=name,
                        tour=tour,
                        draw_id=draw_id,
                        year=y,
                        level_hint=level_hint,
                    )
                )
    return out


def fetch_calendar_list_weeks(year: int) -> List[QiuCalendarWeekTour]:
    url = f"https://www.live-tennis.cn/zh/calendar_list/{year}"
    html = _get_text(url, referer=url)
    return parse_calendar_list_weeks(html, year=year)


def match_draw_ref(
    refs: Sequence[QiuDrawRef],
    *,
    name_zh: str,
    tour: str,
    city: str = "",
    event_start: Optional[date] = None,
    weeks: Optional[Sequence[QiuCalendarWeekTour]] = None,
) -> Optional[QiuDrawRef]:
    """用中文名 + 性别线匹配丘网 draw。

    同名多站（印第安维尔斯正赛 vs 年终、伦敦女王杯 vs 拉沃尔杯）时，
    优先用 calendar_list 周次 + 开赛日就近匹配，避免绑错 drawId。
    """
    name = (name_zh or "").strip()
    city_n = (city or "").strip()
    tour_u = (tour or "").upper()
    if not name and not city_n:
        return None

    if weeks:
        tour_weeks = [w for w in weeks if (w.tour or "").upper() == tour_u]
        pool_name = name or city_n

        def _week_score(w: QiuCalendarWeekTour) -> tuple:
            # 名称越贴、周次越靠近开赛日越好
            nm = (w.name_zh or "").strip()
            exact = 0 if nm == pool_name else 1
            if event_start is not None and w.week_start:
                dist = abs((w.week_start - event_start).days)
            else:
                dist = 10_000
            return (exact, dist)

        named = [
            w
            for w in tour_weeks
            if pool_name
            and (w.name_zh == pool_name or pool_name in w.name_zh or w.name_zh in pool_name)
            and (w.draw_id or "").strip()
        ]
        if named:
            named.sort(key=_week_score)
            best = named[0]
            # 开赛日与周次相差过大则不采用（避免误绑另一季/另一站）
            if event_start is None or abs((best.week_start - event_start).days) <= 45:
                return QiuDrawRef(
                    draw_id=best.draw_id,
                    year=int(best.year or (event_start.year if event_start else 2026)),
                    tour=best.tour,
                    name_zh=best.name_zh,
                )

    def _ok_tour(r: QiuDrawRef) -> bool:
        if r.tour in ("COMBINED", "BOTH"):
            return True
        return r.tour == tour_u

    candidates = [r for r in refs if _ok_tour(r)]
    exact = [r for r in candidates if name and r.name_zh == name]
    fuzzy = [
        r
        for r in candidates
        if name and r not in exact and (name in r.name_zh or r.name_zh in name)
    ]
    city_hits = [
        r
        for r in candidates
        if city_n and (city_n in r.name_zh or r.name_zh in city_n)
    ]

    # 多候选时：若有 weeks，用 draw_id 反查周次再按开赛日挑
    def _pick_among(pool: List[QiuDrawRef]) -> Optional[QiuDrawRef]:
        if not pool:
            return None
        if len(pool) == 1 or event_start is None or not weeks:
            return pool[0]
        scored: List[Tuple[int, QiuDrawRef]] = []
        for r in pool:
            wks = [
                w
                for w in weeks
                if (w.draw_id or "").strip() == r.draw_id
                and (w.tour or "").upper() == tour_u
            ]
            if not wks:
                scored.append((10_000, r))
                continue
            dist = min(abs((w.week_start - event_start).days) for w in wks)
            scored.append((dist, r))
        scored.sort(key=lambda x: x[0])
        dist0, ref0 = scored[0]
        if dist0 <= 45:
            return ref0
        return pool[0]

    hit = _pick_among(exact) or _pick_among(fuzzy) or _pick_among(city_hits)
    return hit


def pap_to_dict(pap: PapTable) -> dict:
    return {
        "drawId": pap.draw_id,
        "year": pap.year,
        "tourName": pap.tour_name,
        "prizeCurrency": "USD",
        "fxToUsd": dict(FX_TO_USD),
        "sections": {
            k: [asdict(x) for x in v] for k, v in pap.sections.items()
        },
    }
