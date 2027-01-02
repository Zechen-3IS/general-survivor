"""赛事当地时区：选人日按比赛地日历，不按中国日历。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, Optional, Sequence
from zoneinfo import ZoneInfo

# 巡回赛城市 → IANA 时区。丘网赛程页按比赛地时区分组，这里与之对齐。
CITY_TZ: Dict[str, str] = {
    "布里斯班": "Australia/Brisbane",
    "brisbane": "Australia/Brisbane",
    "奥克兰": "Pacific/Auckland",
    "auckland": "Pacific/Auckland",
    "香港": "Asia/Hong_Kong",
    "hong kong": "Asia/Hong_Kong",
    "hongkong": "Asia/Hong_Kong",
    "阿德莱德": "Australia/Adelaide",
    "adelaide": "Australia/Adelaide",
    "霍巴特": "Australia/Hobart",
    "hobart": "Australia/Hobart",
    "悉尼": "Australia/Sydney",
    "sydney": "Australia/Sydney",
    "墨尔本": "Australia/Melbourne",
    "melbourne": "Australia/Melbourne",
    "澳网": "Australia/Melbourne",
    "珀斯": "Australia/Perth",
    "perth": "Australia/Perth",
    "东京": "Asia/Tokyo",
    "tokyo": "Asia/Tokyo",
    "大阪": "Asia/Tokyo",
    "osaka": "Asia/Tokyo",
    "北京": "Asia/Shanghai",
    "上海": "Asia/Shanghai",
    "广州": "Asia/Shanghai",
    "深圳": "Asia/Shanghai",
    "成都": "Asia/Shanghai",
    "杭州": "Asia/Shanghai",
    "武汉": "Asia/Shanghai",
    "宁波": "Asia/Shanghai",
    "珠海": "Asia/Shanghai",
    "首尔": "Asia/Seoul",
    "seoul": "Asia/Seoul",
    "新加坡": "Asia/Singapore",
    "singapore": "Asia/Singapore",
    "清奈": "Asia/Kolkata",
    "chennai": "Asia/Kolkata",
    "浦那": "Asia/Kolkata",
    "迪拜": "Asia/Dubai",
    "dubai": "Asia/Dubai",
    "阿布扎比": "Asia/Dubai",
    "abu dhabi": "Asia/Dubai",
    "多哈": "Asia/Qatar",
    "doha": "Asia/Qatar",
    "阿拉木图": "Asia/Almaty",
    "almaty": "Asia/Almaty",
    "伦敦": "Europe/London",
    "london": "Europe/London",
    "温网": "Europe/London",
    "伊斯特本": "Europe/London",
    "eastbourne": "Europe/London",
    "诺丁汉": "Europe/London",
    "nottingham": "Europe/London",
    "巴黎": "Europe/Paris",
    "paris": "Europe/Paris",
    "法网": "Europe/Paris",
    "里昂": "Europe/Paris",
    "lyon": "Europe/Paris",
    "斯特拉斯堡": "Europe/Paris",
    "strasbourg": "Europe/Paris",
    "蒙彼利埃": "Europe/Paris",
    "montpellier": "Europe/Paris",
    "梅斯": "Europe/Paris",
    "鲁昂": "Europe/Paris",
    "罗马": "Europe/Rome",
    "rome": "Europe/Rome",
    "都灵": "Europe/Rome",
    "turin": "Europe/Rome",
    "佛罗伦萨": "Europe/Rome",
    "马德里": "Europe/Madrid",
    "madrid": "Europe/Madrid",
    "巴塞罗那": "Europe/Madrid",
    "barcelona": "Europe/Madrid",
    "马洛卡": "Europe/Madrid",
    "mallorca": "Europe/Madrid",
    "马拉加": "Europe/Madrid",
    "慕尼黑": "Europe/Berlin",
    "munich": "Europe/Berlin",
    "汉堡": "Europe/Berlin",
    "hamburg": "Europe/Berlin",
    "柏林": "Europe/Berlin",
    "berlin": "Europe/Berlin",
    "斯图加特": "Europe/Berlin",
    "stuttgart": "Europe/Berlin",
    "哈雷": "Europe/Berlin",
    "巴特洪堡": "Europe/Berlin",
    "bad homburg": "Europe/Berlin",
    "乌马格": "Europe/Zagreb",
    "umag": "Europe/Zagreb",
    "夏洛特": "America/New_York",
    "马尼拉": "Asia/Manila",
    "manila": "Asia/Manila",
    "halle": "Europe/Berlin",
    "维也纳": "Europe/Vienna",
    "vienna": "Europe/Vienna",
    "基茨比厄尔": "Europe/Vienna",
    "kitzbuhel": "Europe/Vienna",
    "林茨": "Europe/Vienna",
    "linz": "Europe/Vienna",
    "日内瓦": "Europe/Zurich",
    "geneva": "Europe/Zurich",
    "巴塞尔": "Europe/Zurich",
    "basel": "Europe/Zurich",
    "格施塔德": "Europe/Zurich",
    "gstaad": "Europe/Zurich",
    "苏黎世": "Europe/Zurich",
    "鹿特丹": "Europe/Amsterdam",
    "rotterdam": "Europe/Amsterdam",
    "斯海尔托亨博斯": "Europe/Amsterdam",
    "hertogenbosch": "Europe/Amsterdam",
    "布鲁塞尔": "Europe/Brussels",
    "brussels": "Europe/Brussels",
    "安特卫普": "Europe/Brussels",
    "斯德哥尔摩": "Europe/Stockholm",
    "stockholm": "Europe/Stockholm",
    "巴斯塔德": "Europe/Stockholm",
    "bastad": "Europe/Stockholm",
    "雅典": "Europe/Athens",
    "athens": "Europe/Athens",
    "布加勒斯特": "Europe/Bucharest",
    "bucharest": "Europe/Bucharest",
    "克卢日-纳波卡": "Europe/Bucharest",
    "雅西": "Europe/Bucharest",
    "布拉格": "Europe/Prague",
    "prague": "Europe/Prague",
    "俄斯特拉发": "Europe/Prague",
    "ostrava": "Europe/Prague",
    "蒙特卡洛": "Europe/Monaco",
    "monte carlo": "Europe/Monaco",
    "monte-carlo": "Europe/Monaco",
    "里斯本": "Europe/Lisbon",
    "埃斯托利尔": "Europe/Lisbon",
    "estoril": "Europe/Lisbon",
    "马拉喀什": "Africa/Casablanca",
    "marrakech": "Africa/Casablanca",
    "marrakesh": "Africa/Casablanca",
    "拉巴特": "Africa/Casablanca",
    "rabat": "Africa/Casablanca",
    "突尼斯": "Africa/Tunis",
    "莫纳斯提尔": "Africa/Tunis",
    "纽约": "America/New_York",
    "美网": "America/New_York",
    "华盛顿": "America/New_York",
    "washington": "America/New_York",
    "迈阿密": "America/New_York",
    "miami": "America/New_York",
    "辛辛那提": "America/New_York",
    "cincinnati": "America/New_York",
    "温斯顿塞勒姆": "America/New_York",
    "winston-salem": "America/New_York",
    "德拉海滩": "America/New_York",
    "delray beach": "America/New_York",
    "查尔斯顿": "America/New_York",
    "charleston": "America/New_York",
    "亚特兰大": "America/New_York",
    "atlanta": "America/New_York",
    "多伦多": "America/Toronto",
    "toronto": "America/Toronto",
    "蒙特利尔": "America/Toronto",
    "montreal": "America/Toronto",
    "芝加哥": "America/Chicago",
    "休斯顿": "America/Chicago",
    "houston": "America/Chicago",
    "达拉斯": "America/Chicago",
    "dallas": "America/Chicago",
    "奥斯汀": "America/Chicago",
    "austin": "America/Chicago",
    "孟菲斯": "America/Chicago",
    "memphis": "America/Chicago",
    "印第安维尔斯": "America/Los_Angeles",
    "indian wells": "America/Los_Angeles",
    "洛杉矶": "America/Los_Angeles",
    "圣地亚哥": "America/Los_Angeles",
    "san diego": "America/Los_Angeles",
    "圣何塞": "America/Los_Angeles",
    "阿卡普尔科": "America/Mexico_City",
    "acapulco": "America/Mexico_City",
    "墨西哥城": "America/Mexico_City",
    "蒙特雷": "America/Monterrey",
    "monterrey": "America/Monterrey",
    "洛斯卡沃斯": "America/Mazatlan",
    "los cabos": "America/Mazatlan",
    "瓜达拉哈拉": "America/Mexico_City",
    "guadalajara": "America/Mexico_City",
    "梅里达": "America/Merida",
    "merida": "America/Merida",
    "波哥大": "America/Bogota",
    "bogota": "America/Bogota",
    "布宜诺斯艾利斯": "America/Argentina/Buenos_Aires",
    "buenos aires": "America/Argentina/Buenos_Aires",
    "里约热内卢": "America/Sao_Paulo",
    "rio de janeiro": "America/Sao_Paulo",
    "圣保罗": "America/Sao_Paulo",
    "sao paulo": "America/Sao_Paulo",
    "圣地亚哥智利": "America/Santiago",
    "santiago": "America/Santiago",
    "基多": "America/Guayaquil",
    "利马": "America/Lima",
}

_TZ_CACHE: Dict[str, ZoneInfo] = {}
_SCHEDULE_DATES: Dict[str, Dict[int, date]] = {}


def _norm(text: str) -> str:
    return " ".join((text or "").strip().lower().replace("_", " ").split())


def lookup_city_tz_name(*parts: str) -> Optional[str]:
    for raw in parts:
        key = (raw or "").strip()
        if not key:
            continue
        if key in CITY_TZ:
            return CITY_TZ[key]
        low = _norm(key)
        if low in CITY_TZ:
            return CITY_TZ[low]
        for city, tz_name in CITY_TZ.items():
            if city and city in key:
                return tz_name
            if city and _norm(city) and _norm(city) in low:
                return tz_name
    return None


def venue_tz_for(*parts: str) -> Optional[ZoneInfo]:
    name = lookup_city_tz_name(*parts)
    if not name:
        return None
    return ZoneInfo(name)


def venue_tz_for_tournament(t: object) -> Optional[ZoneInfo]:
    if t is None:
        return None
    return venue_tz_for(
        str(getattr(t, "city", "") or ""),
        str(getattr(t, "name", "") or ""),
        str(getattr(t, "name_zh", "") or ""),
    )


def remember_tournament_tz(t: object) -> Optional[ZoneInfo]:
    tid = str(getattr(t, "id", "") or "")
    tz = venue_tz_for_tournament(t)
    if tid and tz is not None:
        _TZ_CACHE[tid] = tz
    return tz


def remember_schedule_dates(tournament_id: str, unix_to_date: Dict[int, date]) -> None:
    if tournament_id and unix_to_date:
        _SCHEDULE_DATES[str(tournament_id)] = dict(unix_to_date)


def schedule_date_for(tournament_id: str, unix: object) -> Optional[date]:
    try:
        key = int(unix or 0)
    except (TypeError, ValueError):
        return None
    if key <= 0:
        return None
    table = _SCHEDULE_DATES.get(str(tournament_id) or "")
    if not table:
        return None
    return table.get(key)


def tz_for_tournament_id(tournament_id: str) -> Optional[ZoneInfo]:
    tid = str(tournament_id or "")
    if not tid:
        return None
    cached = _TZ_CACHE.get(tid)
    if cached is not None:
        return cached
    try:
        from app.core.db import SessionLocal
        from app.models import Tournament

        db = SessionLocal()
        try:
            t = db.get(Tournament, tid)
            if t is None:
                return None
            return remember_tournament_tz(t)
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        return None


def tz_for_match(m: object) -> Optional[ZoneInfo]:
    attached = getattr(m, "venue_tz", None)
    if isinstance(attached, ZoneInfo):
        return attached
    if isinstance(attached, str) and attached:
        try:
            return ZoneInfo(attached)
        except Exception:  # noqa: BLE001
            pass
    city_tz = venue_tz_for(
        str(getattr(m, "city", "") or ""),
        str(getattr(m, "tournament_name", "") or ""),
    )
    if city_tz is not None:
        return city_tz
    return tz_for_tournament_id(str(getattr(m, "tournament_id", "") or ""))


def derive_tz_from_local_dates(rows: Sequence[tuple[int, date]]) -> Optional[ZoneInfo]:
    """用丘网赛程页的当地日期反推时区：开赛时刻应落在当地白天。"""
    votes: Dict[int, int] = {}
    for unix, local in rows:
        try:
            u = int(unix)
        except (TypeError, ValueError):
            continue
        if u <= 0 or not isinstance(local, date):
            continue
        utc = datetime.fromtimestamp(u, tz=timezone.utc)
        for offset in range(-12, 15):
            local_dt = utc + timedelta(hours=offset)
            if local_dt.date() == local and 8 <= local_dt.hour <= 22:
                votes[offset] = votes.get(offset, 0) + 1
    if not votes:
        return None
    best = max(votes.items(), key=lambda kv: (kv[1], -abs(kv[0])))
    return timezone(timedelta(hours=best[0]))  # type: ignore[return-value]


def attach_venue_tz(rows: Iterable[object], tz: Optional[ZoneInfo]) -> None:
    if tz is None:
        return
    for row in rows:
        try:
            setattr(row, "venue_tz", tz)
        except Exception:  # noqa: BLE001
            continue
