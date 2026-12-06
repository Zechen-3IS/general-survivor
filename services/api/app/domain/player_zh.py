"""球员中文名：丘网签表 pname（alt 英文 → 展示中文）。"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional

from app.crawl.live_tennis_pap import _get_text

_ROOT = Path(__file__).resolve().parents[2]
_CACHE_PATH = _ROOT / "data" / "player_zh_cache.json"

_ROUND_ZH = {
    "Q1": "资格赛第一轮",
    "Q2": "资格赛第二轮",
    "Q3": "资格赛第三轮",
    "Q4": "资格赛第四轮",
    "QUALIFY": "获正赛资格",
    "R128": "第一轮",
    "R64": "第二轮",
    "R32": "第三轮",
    "R16": "十六强",
    "QF": "八强",
    "SF": "半决赛",
    "F": "决赛",
    "W": "冠军",
}


def normalize_en_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", "", s)


def _strip_inner(html: str) -> str:
    text = re.sub(r"<[^>]+>", "", html or "").strip()
    text = re.sub(
        r"^[\/（(]*\s*(?:LL|WC|SE|PR|NG|Q|W|P)\d*\s*[\/)）]*\s*",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"^\d+\s*", "", text)
    return text.strip()


def _clean_zh(zh: str) -> str:
    text = (zh or "").strip()
    text = re.sub(
        r"^[\/（(]*\s*(?:LL|WC|SE|PR|NG|Q|W|P)\d*\s*[\/)）]*\s*",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"^\d+\s*", "", text)
    return text.strip()


def parse_pname_map(html: str) -> Dict[str, str]:
    """从丘网签表 HTML 提取英文 alt → 中文名。"""
    out: Dict[str, str] = {}
    for attrs, inner in re.findall(r"<pname([^>]*)>([\s\S]*?)</pname>", html, flags=re.I):
        m = re.search(r'alt="([^"]*)"', attrs)
        if not m:
            continue
        en = (m.group(1) or "").strip()
        zh = _strip_inner(inner)
        if not en or not zh or en.lower() == "bye" or zh in ("轮空", "BYE"):
            continue
        out[normalize_en_key(en)] = zh
        parts = re.split(r"[\s,]+", en.strip())
        parts = [p for p in parts if p]
        if len(parts) >= 2:
            # First LAST / LAST First
            out[normalize_en_key(parts[-1] + parts[0])] = zh
            out[normalize_en_key(" ".join(parts))] = zh
            # 全大写姓
            out[normalize_en_key(parts[0] + parts[-1])] = zh
    return out


def fetch_draw_zh_map(draw_id: str, year: int) -> Dict[str, str]:
    if not draw_id:
        return {}
    url = (
        f"https://www.live-tennis.cn/zh/draw/ajax/{draw_id}/{year}"
        f"/device/pc/horizontal/true"
    )
    html = _get_text(url, referer=f"https://www.live-tennis.cn/zh/draw/{draw_id}/{year}")
    return parse_pname_map(html)


@lru_cache(maxsize=1)
def load_zh_cache() -> Dict[str, str]:
    if not _CACHE_PATH.is_file():
        return {}
    try:
        raw = json.loads(_CACHE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return dict(raw.get("map") or {})


def save_zh_cache(extra: Dict[str, str]) -> None:
    cur = load_zh_cache()
    cur.update({k: v for k, v in extra.items() if k and v})
    _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _CACHE_PATH.write_text(
        json.dumps({"n": len(cur), "map": cur}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    load_zh_cache.cache_clear()


def _lookup_zh(key: str, *sources: Optional[Dict[str, str]]) -> Optional[str]:
    if not key:
        return None
    for src in sources:
        if not src:
            continue
        if key in src:
            return src[key]
    return None


def _fuzzy_zh(key: str, parts: list, *sources: Optional[Dict[str, str]]) -> Optional[str]:
    """处理 ESPN 全名 vs 丘网「姓 名」缩写（如 Chak Lam Coleman Wong → WONG Coleman）。"""
    candidates: list[str] = []
    if len(parts) >= 2:
        candidates.append(normalize_en_key(parts[-1] + parts[0]))
        candidates.append(normalize_en_key(parts[-2] + parts[-1]))  # Coleman Wong
        candidates.append(normalize_en_key(parts[-1] + parts[-2]))  # Wong Coleman
    if len(parts) >= 3:
        candidates.append(normalize_en_key("".join(parts[-3:])))
        candidates.append(normalize_en_key(parts[-1] + parts[-3] + parts[-2]))
    for c in candidates:
        hit = _lookup_zh(c, *sources)
        if hit:
            return hit
    # 最长后缀命中（避免短键误伤）
    best: Optional[tuple[int, str]] = None
    for src in sources:
        if not src:
            continue
        for ck, cv in src.items():
            if len(ck) < 8:
                continue
            if key.endswith(ck) or (ck in key and len(ck) >= len(key) // 2):
                if best is None or len(ck) > best[0]:
                    best = (len(ck), cv)
    return best[1] if best else None


def player_name_zh(english: str, *, overlay: Optional[Dict[str, str]] = None) -> str:
    """英文名转中文；找不到则原样返回。"""
    en = (english or "").strip()
    if not en:
        return en
    # 已是中文为主
    if re.search(r"[\u4e00-\u9fff]", en) and not re.search(r"[A-Za-z]{3,}", en):
        return _clean_zh(en)
    key = normalize_en_key(en)
    cache = load_zh_cache()
    hit = _lookup_zh(key, overlay, cache)
    if hit:
        return _clean_zh(hit)
    parts = [p for p in re.split(r"[\s,]+", en) if p]
    hit = _fuzzy_zh(key, parts, overlay, cache)
    if hit:
        return _clean_zh(hit)
    return en


def round_label_zh(label: str) -> str:
    lab = (label or "").upper().strip()
    return _ROUND_ZH.get(lab, label or "")


_ROUND_ORDER = ["R128", "R64", "R32", "R16", "QF", "SF", "F"]
_ROUND_ORDINAL_ZH = {
    0: "第一轮",
    1: "第二轮",
    2: "第三轮",
    3: "第四轮",
}


def round_label_zh_relative(label: str, present_rounds: Optional[list] = None) -> str:
    """按本站实际签表深度显示轮次：250 站 R32=第一轮，而非大满贯式「第三轮」。"""
    lab = (label or "").upper().strip()
    if lab in ("QF", "SF", "F", "W"):
        return _ROUND_ZH.get(lab, lab)
    from app.domain.official_ladder import is_qual_round_label

    if is_qual_round_label(lab):
        return _ROUND_ZH.get(lab, label or "")
    present = [r.upper() for r in (present_rounds or []) if r]
    mains = [r for r in _ROUND_ORDER if r in present]
    if lab in mains:
        idx = mains.index(lab)
        # 进入八强前用第 N 轮；QF/SF/F 已单独处理
        if lab in ("R128", "R64", "R32", "R16") and idx <= 3:
            return _ROUND_ORDINAL_ZH.get(idx, _ROUND_ZH.get(lab, lab))
    return _ROUND_ZH.get(lab, label or "")
