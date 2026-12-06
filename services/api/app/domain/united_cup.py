"""团体赛判定（与常规 ATP/WTA 单打巡回赛分离）。

联合杯 / 拉沃尔杯 / 戴维斯杯 / 比利·简·金杯 的签表、积分与报名规则
都不同于常规站。主流程（赛历 / 幸存者正赛 / 52 周总榜 / 官方 S·P 同步）暂不纳入。
后续团体赛规则在此模块扩展，勿散落在各处字符串判断。
"""

from __future__ import annotations

from typing import Iterable, List, TypeVar

# 主巡回赛暂不纳入上述团体赛
INCLUDE_TEAM_CUPS_IN_MAIN_CIRCUIT = False
# 兼容旧开关名
INCLUDE_UNITED_CUP_IN_MAIN_CIRCUIT = INCLUDE_TEAM_CUPS_IN_MAIN_CIRCUIT

_UNITED_CUP_KEYS = (
    "united cup",
    "unitedcup",
    "联合杯",
)

_LAVER_CUP_KEYS = (
    "laver cup",
    "lavercup",
    "拉沃尔杯",
    "拉沃尔",
)

_DAVIS_CUP_KEYS = (
    "davis cup",
    "daviscup",
    "戴维斯杯",
    "戴维斯",
)

_BJK_CUP_KEYS = (
    "billie jean king",
    "billie jean king cup",
    "bjk cup",
    "bjkcup",
    "比利简金杯",
    "比利·简·金杯",
    "比利简金",
    "比利·简·金",
)

# 丘网拉沃尔杯 drawId（历年稳定；勿与女王杯等伦敦 500 混淆）
_LAVER_CUP_DRAW_IDS = frozenset({"29210"})

T = TypeVar("T")


def _norm_blob(*parts: str) -> str:
    blob = " ".join(str(p or "") for p in parts).lower()
    return blob.replace("-", " ").replace("_", " ").replace("·", "")


def _draw_id_from_external(external_id: str) -> str:
    """从 external_id 抽出丘网 drawId（如 29210-2025 / wta-29210-2025 / sim-…-29210-2025）。"""
    ext = (external_id or "").strip()
    if not ext:
        return ""
    parts = ext.replace("_", "-").split("-")
    digit_parts = [p for p in parts if p.isdigit()]
    # 优先命中已知拉沃尔 drawId，避免被年份 2025 抢先
    for p in digit_parts:
        if p in _LAVER_CUP_DRAW_IDS:
            return p
    # 其余：取不像赛季年的较长数字（丘网 drawId 通常 ≥5 位，或非 19xx/20xx）
    for p in digit_parts:
        if len(p) >= 5:
            return p
        if len(p) == 4 and not (1900 <= int(p) <= 2100):
            return p
    return ""


def is_united_cup(
    name: str = "",
    *,
    name_zh: str = "",
    city: str = "",
    level: str = "",
    external_id: str = "",
) -> bool:
    """是否为联合杯（United Cup）。"""
    lv = _norm_blob(level)
    if lv in ("united cup", "unitedcup") or "united cup" in lv:
        return True
    blob = _norm_blob(name, name_zh, city, external_id)
    return any(k in blob for k in _UNITED_CUP_KEYS)


def is_laver_cup(
    name: str = "",
    *,
    name_zh: str = "",
    city: str = "",
    level: str = "",
    external_id: str = "",
) -> bool:
    """是否为拉沃尔杯（Laver Cup）。

    丘网常把举办地写成「旧金山」「伦敦」，级别 logo 为 ATP-LVR；
    勿仅凭城市名判断（伦敦还有女王杯等正规 500）。
    """
    lv = _norm_blob(level)
    if "laver" in lv or lv in ("laver cup", "lvr"):
        return True
    if _draw_id_from_external(external_id) in _LAVER_CUP_DRAW_IDS:
        return True
    blob = _norm_blob(name, name_zh, city)
    return any(k in blob for k in _LAVER_CUP_KEYS)


def is_davis_cup(
    name: str = "",
    *,
    name_zh: str = "",
    city: str = "",
    level: str = "",
    external_id: str = "",
) -> bool:
    """是否为戴维斯杯（含 Junior Finals 等变体）。"""
    lv = _norm_blob(level)
    if "davis" in lv:
        return True
    blob = _norm_blob(name, name_zh, city, external_id)
    return any(k in blob for k in _DAVIS_CUP_KEYS)


def is_bjk_cup(
    name: str = "",
    *,
    name_zh: str = "",
    city: str = "",
    level: str = "",
    external_id: str = "",
) -> bool:
    """是否为比利·简·金杯（Billie Jean King Cup）。"""
    lv = _norm_blob(level)
    if "billie" in lv or "bjk" in lv:
        return True
    blob = _norm_blob(name, name_zh, city, external_id)
    return any(k in blob for k in _BJK_CUP_KEYS)


def is_excluded_team_event(
    name: str = "",
    *,
    name_zh: str = "",
    city: str = "",
    level: str = "",
    external_id: str = "",
) -> bool:
    """主赛历 / 模拟选人应排除的团体赛。"""
    kwargs = dict(
        name_zh=name_zh, city=city, level=level, external_id=external_id
    )
    return (
        is_united_cup(name, **kwargs)
        or is_laver_cup(name, **kwargs)
        or is_davis_cup(name, **kwargs)
        or is_bjk_cup(name, **kwargs)
    )


def should_include_in_main_circuit(
    name: str = "",
    *,
    name_zh: str = "",
    city: str = "",
    level: str = "",
    external_id: str = "",
) -> bool:
    """主流程是否纳入该站。团体赛在开关关闭时返回 False。"""
    if not INCLUDE_TEAM_CUPS_IN_MAIN_CIRCUIT and is_excluded_team_event(
        name,
        name_zh=name_zh,
        city=city,
        level=level,
        external_id=external_id,
    ):
        return False
    return True


def filter_out_united_cup(
    rows: Iterable[T],
    *,
    name_attr: str = "name",
    name_zh_attr: str = "name_zh",
    city_attr: str = "city",
    level_attr: str = "level",
    external_id_attr: str = "external_id",
) -> List[T]:
    """从对象列表中去掉团体赛（函数名保留兼容；含联合杯/拉沃尔/戴维斯/BJK）。"""
    if INCLUDE_TEAM_CUPS_IN_MAIN_CIRCUIT:
        return list(rows)
    out: List[T] = []
    for row in rows:
        if isinstance(row, dict):
            name = str(row.get("name") or row.get("nameZh") or "")
            name_zh = str(row.get("name_zh") or row.get("nameZh") or "")
            city = str(row.get("city") or "")
            level = str(row.get("level") or "")
            ext = str(row.get("external_id") or row.get("externalId") or "")
        else:
            name = str(getattr(row, name_attr, "") or "")
            name_zh = str(getattr(row, name_zh_attr, "") or getattr(row, "nameZh", "") or "")
            city = str(getattr(row, city_attr, "") or "")
            level = str(getattr(row, level_attr, "") or "")
            ext = str(getattr(row, external_id_attr, "") or "")
        if is_excluded_team_event(
            name, name_zh=name_zh, city=city, level=level, external_id=ext
        ):
            continue
        out.append(row)
    return out
