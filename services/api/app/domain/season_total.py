"""跨站排名选站与计分。

两套榜（ATP / WTA 分线各自计算）：
- 世界排名（world）：滚动 52 周；同站新一届替换上一届（去年同站积分被挤掉）。
- 冠军排名（champion）：当年度日历年累加（YTD），不带上一年。

选站规则（rule.md §3.5）：
- 计入最多 18 站；年终赛事作为额外一站。
- 大满贯须强制计入；未参赛则强制计 0。
- ATP：除蒙特卡洛外 8 站强制 1000 须计入其中 5 站；有排名者若不参加某站则该站强制计 0，再从至多 8 站（含 0）中取最高 5 站。
- WTA：非合赛 1000（多哈/迪拜/武汉）计 1；合赛 1000 计 6；有排名者若不参加某站则该站强制计 0，再按配额取最高分。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

MODE_WORLD = "world"
MODE_CHAMPION = "champion"

# ---------------------------------------------------------------------------
# 赛事分类关键词（对 Tournament / SeasonEvent 的 name/city 做子串匹配）
# ---------------------------------------------------------------------------

GS_KEYS: Tuple[Tuple[str, ...], ...] = (
    ("australian open", "澳网", "melbourne"),
    ("roland garros", "french open", "法网"),
    ("wimbledon", "温网"),
    ("us open", "美网", "flushing"),
)

YEAR_END_KEYS: Tuple[str, ...] = (
    "atp finals",
    "wta finals",
    "tour finals",
    "nittis",
    "国王杯",  # 兜底
    "finals turin",
    "finals riyadh",
)

# ATP 强制 1000（不含蒙特卡洛）— 加拿大站用 montreal/canada；toronto 留给 WTA 合赛
ATP_MANDATORY_1000_KEYS: Tuple[Tuple[str, ...], ...] = (
    ("indian wells", "印第安维尔斯"),
    ("miami", "迈阿密"),
    ("madrid", "马德里"),
    ("rome", "roma", "italian open", "罗马"),
    ("montreal", "蒙特利尔", "canada masters", "national bank open"),
    ("cincinnati", "辛辛那提"),
    ("shanghai", "上海"),
    ("bnp paribas masters", "paris masters", "rolex paris", "paris-bercy", "bercy", "巴黎大师"),
)

MONTE_CARLO_KEYS: Tuple[str, ...] = ("monte carlo", "monte-carlo", "monaco", "蒙特卡洛")

WTA_NON_COMBINED_1000_KEYS: Tuple[Tuple[str, ...], ...] = (
    ("doha", "多哈"),
    ("dubai", "迪拜"),
    ("wuhan", "武汉"),
)

WTA_COMBINED_1000_KEYS: Tuple[Tuple[str, ...], ...] = (
    ("indian wells", "印第安维尔斯"),
    ("miami", "迈阿密"),
    ("madrid", "马德里"),
    ("rome", "roma", "italian open", "罗马"),
    ("toronto", "多伦多", "canada", "national bank"),
    ("cincinnati", "辛辛那提"),
    ("beijing", "china open", "北京"),
)

ATP_MANDATORY_QUOTA = 5
WTA_NON_COMBINED_QUOTA = 1
WTA_COMBINED_QUOTA = 6
BASE_SLOTS = 18
WEEKS = 52


@dataclass(frozen=True)
class ResultRow:
    """单站成绩（已含自杀/复活折扣后的本站分）。"""

    key: str  # 稳定键：tournament_id 或 season external_id
    points: float
    tour: str  # ATP | WTA | ""
    level: str
    name: str
    city: str = ""
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    category: str = ""  # 可由 classify 填充
    force_zero: bool = False
    live: bool = False  # 本周进行中、按当日存活即时计分


@dataclass
class CountedRow:
    key: str
    points: float
    name: str
    category: str
    reason: str  # gs_force | gs_zero | atp_m1000 | atp_m1000_zero | wta_nc | wta_nc_zero | wta_c | wta_c_zero | fill | year_end
    force_zero: bool = False


@dataclass
class SeasonTotalBreakdown:
    total: float
    counted: List[CountedRow] = field(default_factory=list)
    dropped: List[CountedRow] = field(default_factory=list)
    as_of: Optional[date] = None
    window_start: Optional[date] = None


def _blob(name: str, city: str = "", level: str = "") -> str:
    return f"{name} {city} {level}".lower()


def _match_any(blob: str, keys: Iterable[str]) -> bool:
    return any(k in blob for k in keys)


def _match_group(blob: str, groups: Sequence[Tuple[str, ...]]) -> Optional[int]:
    for i, keys in enumerate(groups):
        if any(k in blob for k in keys):
            return i
    return None


def is_grand_slam(name: str, city: str = "", level: str = "") -> bool:
    from app.domain.united_cup import is_excluded_team_event

    if is_excluded_team_event(name, city=city, level=level):
        return False
    lv = (level or "").upper()
    if lv in ("GS", "GRAND SLAM"):
        return True
    blob = _blob(name, city, level)
    return _match_group(blob, GS_KEYS) is not None


def gs_identity(name: str, city: str = "", level: str = "") -> Optional[str]:
    blob = _blob(name, city, level)
    idx = _match_group(blob, GS_KEYS)
    if idx is not None:
        return f"gs-{idx}"
    if is_grand_slam(name, city, level):
        return f"gs-name:{name.strip().lower()}"
    return None


def is_year_end(name: str, city: str = "", level: str = "") -> bool:
    from app.domain.united_cup import is_excluded_team_event

    if is_excluded_team_event(name, city=city, level=level):
        return False
    blob = _blob(name, city, level)
    if "next gen" in blob:
        return False
    lv = (level or "").lower()
    if "finals" in lv and "grand" not in lv:
        return True
    # 避免把普通站 finals 轮次名误判：要求名称含 finals / tour finals
    if "finals" in blob and any(
        x in blob for x in ("atp", "wta", "tour", "turin", "riyadh", "nittis", "国王")
    ):
        return True
    return _match_any(blob, YEAR_END_KEYS)


def is_monte_carlo(name: str, city: str = "") -> bool:
    return _match_any(_blob(name, city), MONTE_CARLO_KEYS)


def mandatory_1000_identity(
    name: str, city: str = "", level: str = "", tour: str = ""
) -> Optional[str]:
    """强制 1000 站的稳定身份键（用于赛历占位与成绩匹配）。"""
    if is_monte_carlo(name, city):
        return None
    if level and not _is_1000_level(level):
        return None
    tour_u = (tour or "").upper()
    blob = _blob(name, city, level)

    def _wta() -> Optional[str]:
        idx = _match_group(blob, WTA_NON_COMBINED_1000_KEYS)
        if idx is not None:
            return f"wta_nc-{idx}"
        idx = _match_group(blob, WTA_COMBINED_1000_KEYS)
        if idx is not None:
            return f"wta_c-{idx}"
        return None

    def _atp() -> Optional[str]:
        idx = _match_group(blob, ATP_MANDATORY_1000_KEYS)
        if idx is not None:
            return f"atp_m1000-{idx}"
        return None

    if tour_u == "WTA":
        return _wta()
    if tour_u == "ATP":
        return _atp()
    return _wta() or _atp()


def mandatory_1000_category_from_identity(ident: str) -> str:
    if ident.startswith("atp_m1000"):
        return "atp_m1000"
    if ident.startswith("wta_nc"):
        return "wta_nc"
    if ident.startswith("wta_c"):
        return "wta_c"
    return "other"


def _is_1000_level(level: str) -> bool:
    lv = str(level or "").upper().replace("WTA ", "").replace("ATP ", "").strip()
    return lv == "1000" or "1000" in str(level)


def classify_result(row: ResultRow) -> str:
    """返回 category 标签。"""
    from app.domain.united_cup import (
        is_bjk_cup,
        is_davis_cup,
        is_laver_cup,
        is_united_cup,
    )

    if row.force_zero:
        return row.category or "gs"
    name, city, level, tour = row.name, row.city, row.level, (row.tour or "").upper()
    if is_united_cup(name, city=city, level=level):
        return "united_cup"
    if is_laver_cup(name, city=city, level=level):
        return "laver_cup"
    if is_davis_cup(name, city=city, level=level):
        return "davis_cup"
    if is_bjk_cup(name, city=city, level=level):
        return "bjk_cup"
    if is_year_end(name, city, level):
        return "year_end"
    if is_grand_slam(name, city, level):
        return "gs"
    if is_monte_carlo(name, city):
        return "other"

    blob = _blob(name, city, level)
    if not _is_1000_level(level):
        return "other"

    if tour != "ATP" and _match_group(blob, WTA_NON_COMBINED_1000_KEYS) is not None:
        return "wta_nc"
    if tour != "ATP" and _match_group(blob, WTA_COMBINED_1000_KEYS) is not None:
        return "wta_c"
    if tour != "WTA" and _match_group(blob, ATP_MANDATORY_1000_KEYS) is not None:
        return "atp_m1000"
    # tour 未标注时再兜底
    if _match_group(blob, WTA_NON_COMBINED_1000_KEYS) is not None:
        return "wta_nc"
    if _match_group(blob, WTA_COMBINED_1000_KEYS) is not None:
        return "wta_c"
    if _match_group(blob, ATP_MANDATORY_1000_KEYS) is not None:
        return "atp_m1000"
    return "other"


def normalize_rank_mode(mode: Optional[str]) -> str:
    m = (mode or MODE_WORLD).strip().lower()
    if m in ("champion", "race", "ytd", "year", "冠军"):
        return MODE_CHAMPION
    return MODE_WORLD


def window_bounds(
    as_of: date,
    weeks: int = WEEKS,
    *,
    mode: str = MODE_WORLD,
) -> Tuple[date, date]:
    mode_u = normalize_rank_mode(mode)
    if mode_u == MODE_CHAMPION:
        return date(as_of.year, 1, 1), as_of
    start = as_of - timedelta(days=weeks * 7)
    return start, as_of


def filter_window(rows: Sequence[ResultRow], as_of: date, weeks: int = WEEKS) -> List[ResultRow]:
    return [r for r in rows if result_applicable(r, as_of, mode=MODE_WORLD)]


def filter_calendar_year(rows: Sequence[ResultRow], as_of: date) -> List[ResultRow]:
    """冠军排名：当年度完赛站 + 本周进行中站的即时分。"""
    return [r for r in rows if result_applicable(r, as_of, mode=MODE_CHAMPION)]


def result_applicable(row: ResultRow, as_of: date, *, mode: str) -> bool:
    """该站是否应计入指定榜种（含进行中即时分）。"""
    mode_u = normalize_rank_mode(mode)
    start = row.start_date or row.end_date
    end = row.end_date
    if not end:
        return False
    # 资格赛可能早于赛历开赛日；进行中即时分仍计入
    if start and start > as_of and not row.live:
        return False

    if mode_u == MODE_CHAMPION:
        anchor_year = as_of.year
        if start and start.year > anchor_year:
            return False
        if row.live:
            year_ok = (not start) or start.year == anchor_year or (
                start > as_of and as_of.year == anchor_year
            )
            return bool(year_ok and end >= as_of)
        return end.year == anchor_year and end <= as_of

    wstart, _ = window_bounds(as_of, weeks=WEEKS, mode=MODE_WORLD)
    if row.live:
        if start and start > as_of:
            return bool(end >= as_of)
        return bool(start and start > wstart and start <= as_of)
    return bool(start and wstart < end <= as_of)


def _draw_id_from_key(key: str) -> str:
    """从 tournament_id / external_id 抽出丘网 drawId（忽略年份）。"""
    parts = str(key or "").replace("_", "-").split("-")
    digit_parts = [p for p in parts if p.isdigit()]
    for p in digit_parts:
        if len(p) >= 5:
            return p
        if len(p) == 4 and not (1900 <= int(p) <= 2100):
            return p
    return ""


def event_series_key(row: ResultRow) -> str:
    """同站系列键：用于世界排名「新一届替换上一届」。"""
    tour = (row.tour or "").upper() or "X"
    gid = gs_identity(row.name, row.city, row.level)
    if gid:
        return f"gs:{tour}:{gid}"
    if is_year_end(row.name, row.city, row.level):
        return f"ye:{tour}"
    draw = _draw_id_from_key(row.key)
    if draw:
        return f"draw:{tour}:{draw}"
    name = (row.name or "").strip().lower()
    level = (row.level or "").strip().upper()
    return f"name:{tour}:{name}:{level}"


def replace_prior_editions(
    rows: Sequence[ResultRow],
) -> Tuple[List[ResultRow], List[ResultRow]]:
    """同站只保留最近一届；被替换的旧届返回第二项。"""
    best: Dict[str, ResultRow] = {}
    replaced: List[ResultRow] = []
    for r in rows:
        k = event_series_key(r)
        prev = best.get(k)
        if prev is None:
            best[k] = r
            continue
        prev_d = prev.end_date or date.min
        cur_d = r.end_date or date.min
        take_new = cur_d > prev_d or (
            cur_d == prev_d and float(r.points) > float(prev.points)
        )
        if cur_d == prev_d and getattr(r, "live", False) and not getattr(prev, "live", False):
            take_new = True
        if take_new:
            replaced.append(prev)
            best[k] = r
        else:
            replaced.append(r)
    return list(best.values()), replaced


def prepare_rank_results(
    results: Sequence[ResultRow],
    *,
    as_of: date,
    mode: str = MODE_WORLD,
) -> Tuple[List[ResultRow], List[ResultRow], date]:
    """按榜种筛窗；世界排名额外做同站替换。返回 (active, replaced, window_start)。"""
    mode_u = normalize_rank_mode(mode)
    start, _ = window_bounds(as_of, mode=mode_u)
    if mode_u == MODE_CHAMPION:
        return filter_calendar_year(results, as_of), [], start
    windowed = filter_window(results, as_of)
    active, replaced = replace_prior_editions(windowed)
    return active, replaced, start


def _take_top(pool: List[ResultRow], n: int) -> List[ResultRow]:
    return sorted(pool, key=lambda r: (-float(r.points), r.key))[: max(0, n)]


def _quota_pool_with_ranked_zeros(
    *,
    played: List[ResultRow],
    calendar: Sequence[ResultRow],
    category: str,
    ranked: bool,
) -> List[ResultRow]:
    """有排名者：赛历中缺席的强制 1000 站补 0，再与已打成绩合并成配额池。"""
    if not ranked or not calendar:
        return list(played)

    cal = [e for e in calendar if (e.category or classify_result(e)) == category]
    if not cal:
        return list(played)

    by_id: Dict[str, ResultRow] = {}
    for r in played:
        ident = mandatory_1000_identity(r.name, r.city, r.level, r.tour) or ""
        if ident:
            by_id[ident] = r

    pool: List[ResultRow] = []
    seen: set[str] = set()
    for ev in cal:
        ident = (
            mandatory_1000_identity(ev.name, ev.city, ev.level, ev.tour)
            or f"{category}-key:{ev.key}"
        )
        if ident in seen:
            continue
        seen.add(ident)
        hit = by_id.get(ident)
        if hit:
            pool.append(hit)
            continue
        pool.append(
            ResultRow(
                key=ev.key,
                points=0.0,
                tour=ev.tour or "",
                level=ev.level or "1000",
                name=ev.name,
                city=ev.city,
                end_date=ev.end_date,
                category=category,
                force_zero=True,
            )
        )
    for r in played:
        ident = mandatory_1000_identity(r.name, r.city, r.level, r.tour) or ""
        if ident and ident in seen:
            continue
        if r.key in {p.key for p in pool}:
            continue
        pool.append(r)
    return pool


def compute_season_total(
    results: Sequence[ResultRow],
    *,
    as_of: Optional[date] = None,
    gs_events: Optional[Sequence[ResultRow]] = None,
    mandatory_1000_events: Optional[Sequence[ResultRow]] = None,
    ranked: bool = True,
    base_slots: int = BASE_SLOTS,
    tour: Optional[str] = None,
    mode: str = MODE_WORLD,
) -> SeasonTotalBreakdown:
    """从本站成绩列表选出计入总榜的站并求和。

    tour: ATP | WTA。必填语义上分线计算；传入后只计该性别线成绩与对应强制规则。
    mode: world（滚动 52 周 + 同站替换）| champion（当年度）。
    gs_events: 窗口内应强制占位的大满贯赛历（仅需 key/name/end_date；无成绩则计 0）。
    mandatory_1000_events: 窗口内强制 1000 赛历；有排名者（ranked）缺席则补 0 后再按配额取最高分。
    """
    as_of = as_of or date.today()
    mode_u = normalize_rank_mode(mode)
    tour_u = (tour or "").upper() or None
    windowed, replaced_editions, start = prepare_rank_results(
        results, as_of=as_of, mode=mode_u
    )
    if tour_u:
        windowed = [r for r in windowed if (r.tour or "").upper() == tour_u]
        replaced_editions = [
            r for r in replaced_editions if (r.tour or "").upper() == tour_u
        ]

    classified: List[ResultRow] = []
    excluded_united: List[ResultRow] = []
    _TEAM_CATS = frozenset({"united_cup", "laver_cup", "davis_cup", "bjk_cup"})
    for r in windowed:
        cat = classify_result(r)
        row = ResultRow(
            key=r.key,
            points=float(r.points),
            tour=r.tour,
            level=r.level,
            name=r.name,
            city=r.city,
            end_date=r.end_date,
            category=cat,
            force_zero=r.force_zero,
        )
        if cat in _TEAM_CATS:
            excluded_united.append(row)
            continue
        classified.append(row)

    selected: List[CountedRow] = []
    used: set[str] = set()

    def _add(r: ResultRow, reason: str) -> None:
        if r.key in used:
            return
        used.add(r.key)
        eff_reason = "live" if getattr(r, "live", False) and reason == "fill" else reason
        selected.append(
            CountedRow(
                key=r.key,
                points=float(r.points),
                name=r.name,
                category=r.category or classify_result(r),
                reason=eff_reason,
                force_zero=r.force_zero,
            )
        )

    # 1) 大满贯强制计入 / 强制计 0（仅本线）
    played_gs = [r for r in classified if r.category == "gs"]
    played_by_id = {gs_identity(r.name, r.city, r.level): r for r in played_gs}
    played_by_id = {k: v for k, v in played_by_id.items() if k}

    gs_calendar = list(gs_events or [])
    if tour_u:
        gs_calendar = [g for g in gs_calendar if (g.tour or "").upper() == tour_u]
    if mode_u == MODE_WORLD:
        gs_calendar = [
            g for g in gs_calendar if g.end_date is None or (start < g.end_date <= as_of)
        ]
    else:
        gs_calendar = [
            g
            for g in gs_calendar
            if g.end_date is None
            or (g.end_date.year == as_of.year and g.end_date <= as_of)
        ]

    if not gs_calendar:
        for r in sorted(played_gs, key=lambda x: x.end_date or date.min):
            _add(r, "gs_force")
    else:
        for ev in gs_calendar:
            ident = gs_identity(ev.name, ev.city, ev.level) or f"gs-key:{ev.key}"
            hit = played_by_id.get(ident)
            if not hit:
                for r in played_gs:
                    if r.key in used:
                        continue
                    rid = gs_identity(r.name, r.city, r.level)
                    if rid and rid == ident:
                        hit = r
                        break
            if hit:
                _add(hit, "gs_force")
                played_by_id.pop(ident, None)
            else:
                zero = ResultRow(
                    key=ev.key,
                    points=0.0,
                    tour=ev.tour or tour_u or "",
                    level="GS",
                    name=ev.name,
                    city=ev.city,
                    end_date=ev.end_date,
                    category="gs",
                    force_zero=True,
                )
                _add(zero, "gs_zero")
        for r in played_gs:
            if r.key not in used:
                _add(r, "gs_force")

    # 2) 强制 1000 配额：有排名者缺席则补 0，再按配额取最高分
    m1000_cal = list(mandatory_1000_events or [])
    if tour_u:
        m1000_cal = [e for e in m1000_cal if (e.tour or "").upper() == tour_u]
    if mode_u == MODE_WORLD:
        m1000_cal = [
            e for e in m1000_cal if e.end_date is None or (start < e.end_date <= as_of)
        ]
    else:
        m1000_cal = [
            e
            for e in m1000_cal
            if e.end_date is None
            or (e.end_date.year == as_of.year and e.end_date <= as_of)
        ]

    def _lock_quota(category: str, quota: int, reason: str) -> None:
        played = [r for r in classified if r.category == category and r.key not in used]
        pool = _quota_pool_with_ranked_zeros(
            played=played,
            calendar=m1000_cal,
            category=category,
            ranked=ranked,
        )
        for r in _take_top(pool, quota):
            _add(r, f"{reason}_zero" if r.force_zero else reason)

    if tour_u != "WTA":
        _lock_quota("atp_m1000", ATP_MANDATORY_QUOTA, "atp_m1000")

    if tour_u != "ATP":
        _lock_quota("wta_nc", WTA_NON_COMBINED_QUOTA, "wta_nc")
        _lock_quota("wta_c", WTA_COMBINED_QUOTA, "wta_c")

    # 3) 年终赛先抽出，作为 18 站之外的额外一站
    year_ends = [r for r in classified if r.category == "year_end" and r.key not in used]

    # 4) 其余名额用最高分填满至 base_slots
    fill_pool = [r for r in classified if r.key not in used and r.category != "year_end"]
    remaining = max(0, base_slots - len(selected))
    for r in _take_top(fill_pool, remaining):
        _add(r, "fill")

    # 5) 年终额外一站
    for r in _take_top(year_ends, 1):
        _add(r, "year_end")

    dropped = [
        CountedRow(
            key=r.key,
            points=float(r.points),
            name=r.name,
            category=r.category,
            reason="dropped",
            force_zero=False,
        )
        for r in classified
        if r.key not in used
    ]
    dropped.extend(
        CountedRow(
            key=r.key,
            points=float(r.points),
            name=r.name,
            category=classify_result(r) if not r.category else r.category,
            reason="edition_replaced",
            force_zero=False,
        )
        for r in replaced_editions
    )
    dropped.extend(
        CountedRow(
            key=r.key,
            points=float(r.points),
            name=r.name,
            category=r.category or "united_cup",
            reason=f"{(r.category or 'united_cup')}_excluded",
            force_zero=False,
        )
        for r in excluded_united
    )
    dropped.sort(key=lambda x: -x.points)

    total = float(sum(c.points for c in selected))
    return SeasonTotalBreakdown(
        total=total,
        counted=selected,
        dropped=dropped,
        as_of=as_of,
        window_start=start,
    )


def build_results_from_entries(
    rows: Iterable[dict],
) -> List[ResultRow]:
    """将 DB/序列化行转为 ResultRow。

    期望字段：tournamentId/key, points, tour, level, name, city, endDate(ISO)。
    """
    out: List[ResultRow] = []
    for raw in rows:
        end = raw.get("endDate") or raw.get("end_date")
        if isinstance(end, str) and end:
            end_d = date.fromisoformat(end[:10])
        elif isinstance(end, date):
            end_d = end
        else:
            end_d = None
        out.append(
            ResultRow(
                key=str(raw.get("key") or raw.get("tournamentId") or raw.get("tournament_id")),
                points=float(raw.get("points") or 0),
                tour=str(raw.get("tour") or ""),
                level=str(raw.get("level") or ""),
                name=str(raw.get("name") or raw.get("tournamentName") or ""),
                city=str(raw.get("city") or ""),
                end_date=end_d,
            )
        )
    return out
