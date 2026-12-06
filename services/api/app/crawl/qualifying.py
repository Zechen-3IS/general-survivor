"""资格赛轮次判定（签表解析共用）。"""

from __future__ import annotations


def is_qualifying_round(abbr: str, desc: str = "") -> bool:
    """判断是否资格赛轮次。八强缩写 QF 不能按 Q 前缀误判。"""
    a = (abbr or "").upper().strip()
    d = (desc or "").lower()
    if "qualif" in d:
        return True
    if a in ("QF", "QTR"):
        return False
    return a.startswith("Q")
