"""球员头像：仅丘网 CDN 与本地落盘。"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Optional, Tuple

from app.crawl.live_tennis_photos import portrait_url

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

_ROOT = Path(__file__).resolve().parents[2]
_MANIFEST = _ROOT / "data" / "players_manifest.json"
_STATIC = _ROOT / "static" / "players"

_QIU_LETTER_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")


@lru_cache(maxsize=1)
def _manifest() -> Dict[str, dict]:
    if not _MANIFEST.is_file():
        return {}
    raw = json.loads(_MANIFEST.read_text(encoding="utf-8"))
    return raw.get("players") or {}


def _rank_quality(meta: dict) -> tuple:
    r = int(meta.get("rank") or 0)
    has_rank = 1 if r > 0 else 0
    has_photo = 1 if meta.get("hasPhoto") or meta.get("photoUrl") or meta.get("photo") else 0
    return (has_rank, has_photo, -r if r > 0 else 0)


def _prefer_meta(cur: Optional[dict], new: dict) -> dict:
    if not cur:
        return new
    return new if _rank_quality(new) > _rank_quality(cur) else cur


@lru_cache(maxsize=1)
def _indexes() -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """(by_external_code, by_name_lower) → manifest row。"""
    by_code: Dict[str, dict] = {}
    by_name: Dict[str, dict] = {}
    for mid, meta in _manifest().items():
        by_code[str(mid)] = _prefer_meta(by_code.get(str(mid)), meta)
        for key in ("atpId", "qiuCode"):
            val = meta.get(key)
            if val is None or val == "":
                continue
            s = str(val)
            by_code[s] = _prefer_meta(by_code.get(s), meta)
            by_code[s.upper()] = _prefer_meta(by_code.get(s.upper()), meta)
            if key == "qiuCode":
                qid = f"qiu-{s}"
                by_code[qid] = _prefer_meta(by_code.get(qid), meta)
                by_code[qid.upper()] = _prefer_meta(by_code.get(qid.upper()), meta)
        for nk in ("nameZh", "name"):
            nm = (meta.get(nk) or "").strip().lower()
            if nm:
                by_name[nm] = _prefer_meta(by_name.get(nm), meta)
    return by_code, by_name


def _resolve_meta(player_id: str, name: str = "") -> dict:
    pid = (player_id or "").strip()
    by_code, by_name = _indexes()
    if pid:
        meta = by_code.get(pid) or by_code.get(pid.upper()) or {}
        if meta:
            return meta
        if pid.startswith("qiu-"):
            code = pid[4:]
            meta = by_code.get(code) or by_code.get(code.upper()) or {}
            if meta:
                return meta
    nm = (name or "").strip().lower()
    if nm:
        return by_name.get(nm) or {}
    return {}


def player_world_rank(player_id: str, name: str = "") -> int:
    return int((_resolve_meta(player_id, name) or {}).get("rank") or 0)


def _qiu_code_for(player_id: str, meta: dict) -> str:
    if meta.get("qiuCode"):
        return str(meta["qiuCode"]).strip()
    pid = (player_id or "").strip()
    if pid.startswith("qiu-"):
        return pid[4:].strip()
    return ""


def _local_file(stem: str) -> Optional[Path]:
    if not stem:
        return None
    p = _STATIC / f"{stem}.png"
    return p if p.is_file() else None


def player_photo(player_id: str, name: str = "") -> dict:
    """丘网本地落盘 → 丘网 CDN → placeholder。"""
    pid = (player_id or "").strip()
    meta = _resolve_meta(pid, name)
    qiu_code = _qiu_code_for(pid, meta)

    if qiu_code:
        local_qiu = _local_file(f"qiu-{qiu_code}") or _local_file(qiu_code)
        if local_qiu:
            stem = local_qiu.stem
            return {
                "photo": f"/assets/players/{stem}.png",
                "photoUrl": f"/static/players/{stem}.png",
                "photoSource": "live_tennis_local",
            }

    if qiu_code and _QIU_LETTER_CODE.match(qiu_code):
        remote = portrait_url(qiu_code)
        return {
            "photo": f"/assets/players/qiu-{qiu_code}.png",
            "photoUrl": remote,
            "photoSource": "live_tennis",
        }

    candidates = []
    if meta.get("id"):
        candidates.append(str(meta["id"]))
    if meta.get("photo"):
        ph = str(meta["photo"])
        if "/" in ph:
            stem = ph.rsplit("/", 1)[-1].replace(".png", "")
            if stem:
                candidates.append(stem)
    if pid:
        candidates.append(pid)

    seen = set()
    for c in candidates:
        if not c or c in seen:
            continue
        seen.add(c)
        hit = _local_file(c)
        if hit:
            return {
                "photo": f"/assets/players/{hit.stem}.png",
                "photoUrl": f"/static/players/{hit.stem}.png",
                "photoSource": str(meta.get("photoSource") or "live_tennis_local"),
            }

    return {
        "photo": "/assets/players/placeholder.png",
        "photoUrl": "/static/players/placeholder.png",
        "photoSource": "placeholder",
    }


def enrich_player(player_id: str, name: str, rank: int = 0) -> dict:
    photos = player_photo(player_id, name)
    resolved = int(rank or 0) or player_world_rank(player_id, name)
    return {
        "id": player_id,
        "name": name,
        "rank": resolved,
        "photo": photos["photo"],
        "photoUrl": photos["photoUrl"],
        "photoSource": photos.get("photoSource") or "",
    }
