"""赛历中文名：对齐丘网习惯，主展示举办地（澳网/法网等大满贯用简称）。

匹配优先级：
1. 赛事英文名关键词（大满贯、合赛、总决赛等特例优先）
2. city 英文字段（WTA 官网有）
3. 赛事名中嵌入的城市/别名
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, List, Optional, Tuple

# 英文城市 / 举办地 → 丘网式中文（主巡回赛）
CITY_EN_TO_ZH: dict[str, str] = {
    "BRISBANE": "布里斯班",
    "AUCKLAND": "奥克兰",
    "ADELAIDE": "阿德莱德",
    "HOBART": "霍巴特",
    "MELBOURNE": "墨尔本",
    "ABU DHABI": "阿布扎比",
    "CLUJ-NAPOCA": "克卢日-纳波卡",
    "CLUJ NAPOCA": "克卢日-纳波卡",
    "OSTRAVA": "俄斯特拉发",
    "DOHA": "多哈",
    "DUBAI": "迪拜",
    "DELRAY BEACH": "德拉海滩",
    "RIO DE JANEIRO": "里约热内卢",
    "RIO": "里约热内卢",
    "ACAPULCO": "阿卡普尔科",
    "SANTIAGO": "圣地亚哥",
    "AUSTIN": "奥斯汀",
    "MERIDA": "梅里达",
    "INDIAN WELLS": "印第安维尔斯",
    "MIAMI": "迈阿密",
    "HOUSTON": "休斯顿",
    "MARRAKECH": "马拉喀什",
    "MARRAKESH": "马拉喀什",
    "BUCHAREST": "布加勒斯特",
    "BOGOTA": "波哥大",
    "CHARLESTON": "查尔斯顿",
    "MONTE CARLO": "蒙特卡洛",
    "MONTE-CARLO": "蒙特卡洛",
    "LINZ": "林茨",
    "MUNICH": "慕尼黑",
    "BARCELONA": "巴塞罗那",
    "ROUEN": "鲁昂",
    "STUTTGART": "斯图加特",
    "MADRID": "马德里",
    "ROME": "罗马",
    "HAMBURG": "汉堡",
    "GENEVA": "日内瓦",
    "STRASBOURG": "斯特拉斯堡",
    "PARIS": "巴黎",
    "RABAT": "拉巴特",
    "STUTTGART": "斯图加特",
    "S-HERTOGENBOSCH": "斯海尔托亨博斯",
    "'S-HERTOGENBOSCH": "斯海尔托亨博斯",
    "HERTOGENBOSCH": "斯海尔托亨博斯",
    "LONDON": "伦敦",
    "QUEENS": "伦敦",
    "QUEEN'S": "伦敦",
    "HALLE": "哈雷",
    "BERLIN": "柏林",
    "NOTTINGHAM": "诺丁汉",
    "EASTBOURNE": "伊斯特本",
    "MALLORCA": "马洛卡",
    "BAD HOMBURG": "巴特洪堡",
    "WIMBLEDON": "温网",
    "BASTAD": "巴斯塔德",
    "GSTAAD": "格施塔德",
    "UMAG": "乌马格",
    "ATHENS": "雅典",
    "IASI": "雅西",
    "KITZBUHEL": "基茨比厄尔",
    "KITZBUEHEL": "基茨比厄尔",
    "ESTORIL": "埃斯托利尔",
    "PRAGUE": "布拉格",
    "LOS CABOS": "洛斯卡沃斯",
    "WASHINGTON": "华盛顿",
    "WASHINGTON DC": "华盛顿",
    "MEMPHIS": "孟菲斯",
    "MONTREAL": "蒙特利尔",
    "TORONTO": "多伦多",
    "CINCINNATI": "辛辛那提",
    "WINSTON-SALEM": "温斯顿塞勒姆",
    "WINSTON SALEM": "温斯顿塞勒姆",
    "NEW YORK": "纽约",
    "FLUSHING": "纽约",
    "BEIJING": "北京",
    "SHANGHAI": "上海",
    "TOKYO": "东京",
    "VIENNA": "维也纳",
    "BASEL": "巴塞尔",
    "PARIS": "巴黎",
    "TURIN": "都灵",
    "TORINO": "都灵",
    "JEDDAH": "吉达",
    "ROTTERDAM": "鹿特丹",
    "MONTPELLIER": "蒙彼利埃",
    "BUENOS AIRES": "布宜诺斯艾利斯",
    "HONG KONG": "香港",
    "HANGZHOU": "杭州",
    "CHENGDU": "成都",
    "ALMATY": "阿拉木图",
    "LYON": "里昂",
    "STOCKHOLM": "斯德哥尔摩",
    "BRUSSELS": "布鲁塞尔",
    "GUANGZHOU": "广州",
    "SAO PAULO": "圣保罗",
    "MONTERREY": "蒙特雷",
    "GUADALAJARA": "瓜达拉哈拉",
    "SINGAPORE": "新加坡",
    "NINGBO": "宁波",
    "SEOUL": "首尔",
    "WUHAN": "武汉",
    "OSAKA": "大阪",
    "CHENNAI": "清奈",
    "PERTH": "珀斯",
    "SYDNEY": "悉尼",
    "DALLAS": "达拉斯",
    "ACAPULCO": "阿卡普尔科",
}

# 赛事英文名关键词 → 中文（按长度优先匹配；大满贯/特例放前面）
# (needle_lower, zh, also_set_city_en optional)
NAME_KEYWORDS: List[Tuple[str, str, str]] = [
    ("australian open", "澳网", "MELBOURNE"),
    ("roland garros", "法网", "PARIS"),
    ("french open", "法网", "PARIS"),
    ("wimbledon", "温网", "WIMBLEDON"),
    ("us open", "美网", "NEW YORK"),
    ("united cup", "联合杯", "PERTH"),
    ("atp finals", "都灵", "TURIN"),
    ("nitto atp finals", "都灵", "TURIN"),
    ("wta finals", "利雅得", "RIYADH"),
    ("next gen", "吉达", "JEDDAH"),
    ("laver cup", "伦敦", "LONDON"),
    ("indian wells", "印第安维尔斯", "INDIAN WELLS"),
    ("bnp paribas open", "印第安维尔斯", "INDIAN WELLS"),
    ("miami open", "迈阿密", "MIAMI"),
    ("monte-carlo", "蒙特卡洛", "MONTE CARLO"),
    ("monte carlo", "蒙特卡洛", "MONTE CARLO"),
    ("mutua madrid", "马德里", "MADRID"),
    ("madrid open", "马德里", "MADRID"),
    ("internazionali bnl", "罗马", "ROME"),
    ("national bank open", "蒙特利尔", "MONTREAL"),
    ("rogers cup", "蒙特利尔", "MONTREAL"),
    ("cincinnati", "辛辛那提", "CINCINNATI"),
    ("rolextournament", "上海", "SHANGHAI"),  # unlikely
    ("shanghai masters", "上海", "SHANGHAI"),
    ("role x shanghai", "上海", "SHANGHAI"),
    ("shanghai", "上海", "SHANGHAI"),
    ("paris masters", "巴黎", "PARIS"),
    ("role x paris", "巴黎", "PARIS"),
    ("brisbane", "布里斯班", "BRISBANE"),
    ("asb classic", "奥克兰", "AUCKLAND"),
    ("auckland", "奥克兰", "AUCKLAND"),
    ("adelaide", "阿德莱德", "ADELAIDE"),
    ("hong kong", "香港", "HONG KONG"),
    ("open occitanie", "蒙彼利埃", "MONTPELLIER"),
    ("montpellier", "蒙彼利埃", "MONTPELLIER"),
    ("abn amro", "鹿特丹", "ROTTERDAM"),
    ("rotterdam", "鹿特丹", "ROTTERDAM"),
    ("argentina open", "布宜诺斯艾利斯", "BUENOS AIRES"),
    ("buenos aires", "布宜诺斯艾利斯", "BUENOS AIRES"),
    ("dallas open", "达拉斯", "DALLAS"),
    ("dubai duty free", "迪拜", "DUBAI"),
    ("delray beach", "德拉海滩", "DELRAY BEACH"),
    ("qatar", "多哈", "DOHA"),
    ("rio open", "里约热内卢", "RIO"),
    ("abierto mexicano", "阿卡普尔科", "ACAPULCO"),
    ("acapulco", "阿卡普尔科", "ACAPULCO"),
    ("chile open", "圣地亚哥", "SANTIAGO"),
    ("santiago", "圣地亚哥", "SANTIAGO"),
    ("u.s. men's clay", "休斯顿", "HOUSTON"),
    ("houston", "休斯顿", "HOUSTON"),
    ("hassan ii", "马拉喀什", "MARRAKECH"),
    ("marrakech", "马拉喀什", "MARRAKECH"),
    ("tiriac open", "布加勒斯特", "BUCHAREST"),
    ("bucharest", "布加勒斯特", "BUCHAREST"),
    ("bmw open", "慕尼黑", "MUNICH"),
    ("munich", "慕尼黑", "MUNICH"),
    ("barcelona open", "巴塞罗那", "BARCELONA"),
    ("hamburg open", "汉堡", "HAMBURG"),
    ("geneva open", "日内瓦", "GENEVA"),
    ("boss open", "斯图加特", "STUTTGART"),
    ("libema", "斯海尔托亨博斯", "S-HERTOGENBOSCH"),
    ("hsbc championships", "伦敦", "LONDON"),
    ("queen's", "伦敦", "LONDON"),
    ("queens club", "伦敦", "LONDON"),
    ("terra wortmann", "哈雷", "HALLE"),
    ("halle", "哈雷", "HALLE"),
    ("eastbourne", "伊斯特本", "EASTBOURNE"),
    ("mallorca", "马洛卡", "MALLORCA"),
    ("nordea open", "巴斯塔德", "BASTAD"),
    ("bastad", "巴斯塔德", "BASTAD"),
    ("swiss open gstaad", "格施塔德", "GSTAAD"),
    ("gstaad", "格施塔德", "GSTAAD"),
    ("croatia open", "乌马格", "UMAG"),
    ("umag", "乌马格", "UMAG"),
    ("generali open", "基茨比厄尔", "KITZBUHEL"),
    ("kitzbuhel", "基茨比厄尔", "KITZBUHEL"),
    ("estoril", "埃斯托利尔", "ESTORIL"),
    ("mifel", "洛斯卡沃斯", "LOS CABOS"),
    ("los cabos", "洛斯卡沃斯", "LOS CABOS"),
    ("mubadala dc", "华盛顿", "WASHINGTON"),
    ("washington", "华盛顿", "WASHINGTON"),
    ("winston-salem", "温斯顿塞勒姆", "WINSTON-SALEM"),
    ("winston salem", "温斯顿塞勒姆", "WINSTON-SALEM"),
    ("beijing", "北京", "BEIJING"),
    ("china open", "北京", "BEIJING"),
    ("tokyo", "东京", "TOKYO"),
    ("japan open", "东京", "TOKYO"),
    ("kinoshita", "东京", "TOKYO"),
    ("vienna", "维也纳", "VIENNA"),
    ("erste bank", "维也纳", "VIENNA"),
    ("basel", "巴塞尔", "BASEL"),
    ("brussels", "布鲁塞尔", "BRUSSELS"),
    ("fortis european", "布鲁塞尔", "BRUSSELS"),
    ("european open", "布鲁塞尔", "BRUSSELS"),
    ("lyon", "里昂", "LYON"),
    ("auvergne", "里昂", "LYON"),
    ("hangzhou", "杭州", "HANGZHOU"),
    ("chengdu", "成都", "CHENGDU"),
    ("almaty", "阿拉木图", "ALMATY"),
    ("stockholm", "斯德哥尔摩", "STOCKHOLM"),
    ("doha", "多哈", "DOHA"),
    ("dubai", "迪拜", "DUBAI"),
    ("charleston", "查尔斯顿", "CHARLESTON"),
    ("indian wells", "印第安维尔斯", "INDIAN WELLS"),
    ("miami", "迈阿密", "MIAMI"),
    ("madrid", "马德里", "MADRID"),
    ("rome", "罗马", "ROME"),
    ("montreal", "蒙特利尔", "MONTREAL"),
    ("toronto", "多伦多", "TORONTO"),
    ("cincinnati", "辛辛那提", "CINCINNATI"),
    ("abu dhabi", "阿布扎比", "ABU DHABI"),
    ("hobart", "霍巴特", "HOBART"),
    ("cluj", "克卢日-纳波卡", "CLUJ-NAPOCA"),
    ("ostrava", "俄斯特拉发", "OSTRAVA"),
    ("austin", "奥斯汀", "AUSTIN"),
    ("merida", "梅里达", "MERIDA"),
    ("mérida", "梅里达", "MERIDA"),
    ("bogota", "波哥大", "BOGOTA"),
    ("linz", "林茨", "LINZ"),
    ("rouen", "鲁昂", "ROUEN"),
    ("stuttgart", "斯图加特", "STUTTGART"),
    ("strasbourg", "斯特拉斯堡", "STRASBOURG"),
    ("rabat", "拉巴特", "RABAT"),
    ("berlin", "柏林", "BERLIN"),
    ("nottingham", "诺丁汉", "NOTTINGHAM"),
    ("bad homburg", "巴特洪堡", "BAD HOMBURG"),
    ("athens", "雅典", "ATHENS"),
    ("iasi", "雅西", "IASI"),
    ("prague", "布拉格", "PRAGUE"),
    ("memphis", "孟菲斯", "MEMPHIS"),
    ("hamburg", "汉堡", "HAMBURG"),
    ("lyon", "里昂", "LYON"),
    ("brussels", "布鲁塞尔", "BRUSSELS"),
]


def _strip_accents(s: str) -> str:
    nk = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in nk if not unicodedata.combining(c))


def normalize_city_key(city: str) -> str:
    c = _strip_accents(city or "").upper().strip()
    c = c.replace("'", "'")
    # PERTH + SYDNEY → take first for lookup helpers
    if "+" in c:
        c = c.split("+", 1)[0].strip()
    c = re.sub(r"\s+", " ", c)
    return c


def lookup_city_zh(city: str) -> Optional[str]:
    key = normalize_city_key(city)
    if not key:
        return None
    if key in CITY_EN_TO_ZH:
        return CITY_EN_TO_ZH[key]
    # try without punctuation
    compact = key.replace("-", " ").replace(".", "")
    compact = re.sub(r"\s+", " ", compact).strip()
    if compact in CITY_EN_TO_ZH:
        return CITY_EN_TO_ZH[compact]
    nospace = compact.replace(" ", "")
    for en, zh in CITY_EN_TO_ZH.items():
        if en.replace(" ", "").replace("-", "") == nospace:
            return zh
    return None


def lookup_name_keyword(name: str) -> Optional[Tuple[str, str]]:
    """返回 (name_zh, city_en) 若命中关键词。"""
    n = _strip_accents(name or "").lower()
    if not n:
        return None
    # 更长的 needle 优先
    ranked = sorted(NAME_KEYWORDS, key=lambda x: len(x[0]), reverse=True)
    for needle, zh, city_en in ranked:
        if needle in n:
            return zh, city_en
    return None


_SPECIAL_NAME_NEEDLES = (
    "australian open",
    "roland garros",
    "french open",
    "wimbledon",
    "us open",
    "united cup",
    "atp finals",
    "nitto atp",
    "wta finals",
    "next gen",
    "laver cup",
    "national bank open",
    "rogers cup",
)


def resolve_name_zh(
    *,
    name: str,
    city: str = "",
    tour: str = "",
) -> Tuple[str, str]:
    """解析中文展示名。

    Returns:
        (name_zh, city_en_hint) — city_en_hint 可回填空 city。
    """
    nlow = _strip_accents(name or "").lower()
    tour_u = (tour or "").upper()

    # 加拿大公开赛：优先按 tour / city，避免 WTA name=Montreal 误标
    if "national bank" in nlow or "rogers" in nlow:
        city_zh = lookup_city_zh(city)
        if city_zh in ("多伦多", "蒙特利尔"):
            return city_zh, normalize_city_key(city)
        if tour_u == "WTA":
            return "多伦多", "TORONTO"
        return "蒙特利尔", "MONTREAL"

    # 1) 大满贯 / 合赛 / 总决赛等特例（覆盖城市字面）
    if any(s in nlow for s in _SPECIAL_NAME_NEEDLES):
        hit = lookup_name_keyword(name)
        if hit:
            return hit[0], hit[1]

    # 2) 有 city 时优先举办地（丘网主展示）
    city_zh = lookup_city_zh(city)
    if city_zh:
        ck = normalize_city_key(city)
        if "australian open" in nlow:
            return "澳网", "MELBOURNE"
        if "roland" in nlow or "french open" in nlow:
            return "法网", "PARIS"
        if "wimbledon" in nlow:
            return "温网", "WIMBLEDON"
        if "us open" in nlow:
            return "美网", "NEW YORK"
        if "united cup" in nlow:
            return "联合杯", ck or "PERTH"
        # WTA 短名 Montreal + city Toronto
        if city_zh in ("多伦多", "蒙特利尔") and lookup_city_zh(name) in ("多伦多", "蒙特利尔"):
            return city_zh, ck
        return city_zh, ck

    # 3) 赛事英文全称关键词（ATP ESPN 常无 city）
    hit = lookup_name_keyword(name)
    if hit:
        return hit[0], hit[1]

    # 4) 赛事短名即城市
    short = lookup_city_zh(name)
    if short:
        return short, normalize_city_key(name)

    return "", ""


def enrich_tournaments(rows: Iterable[dict]) -> List[dict]:
    """就地/拷贝填充 name_zh，并尽量回填空 city。"""
    out: List[dict] = []
    for r in rows:
        item = dict(r)
        zh, city_hint = resolve_name_zh(
            name=str(item.get("name") or ""),
            city=str(item.get("city") or ""),
            tour=str(item.get("tour") or ""),
        )
        item["name_zh"] = zh
        if not (item.get("city") or "").strip() and city_hint:
            item["city"] = city_hint.title() if city_hint.isupper() else city_hint
        out.append(item)
    return out


def enrich_season_tournament_objects(rows: list) -> None:
    """填充 SeasonTournament.name_zh（dataclass 需有该字段）。

    若已有中文名（丘网 calendar_list）则不覆盖。
    """
    for t in rows:
        existing = (getattr(t, "name_zh", None) or "").strip()
        if existing:
            continue
        # 名称本身已是中文举办地时直接用作 name_zh
        name = (t.name or "").strip()
        if name and any("\u4e00" <= ch <= "\u9fff" for ch in name):
            t.name_zh = name
            continue
        zh, city_hint = resolve_name_zh(name=t.name, city=t.city, tour=t.tour)
        t.name_zh = zh
        if not (t.city or "").strip() and city_hint:
            t.city = city_hint.title() if city_hint.isupper() else city_hint
