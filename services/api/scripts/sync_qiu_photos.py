"""同步丘网球员头像到 API static 与小程序 assets，并更新 players_manifest。

用法（在 services/api 下）:
  env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy \\
      -u ALL_PROXY -u all_proxy .venv/bin/python -m scripts.sync_qiu_photos
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from app.crawl.live_tennis_photos import (
    QiuPortrait,
    download_portrait_bytes,
    harvest_portraits_from_calendar,
    parse_portraits_from_draw_html,
    portrait_url,
)
from app.crawl.photo_io import save_image as _save_image

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
API_PLAYERS = ROOT / "static" / "players"
MP_PLAYERS = REPO / "apps" / "miniprogram" / "assets" / "players"
MANIFEST_PATH = ROOT / "data" / "players_manifest.json"
ZH_CACHE_PATH = ROOT / "data" / "player_zh_cache.json"
DB_PATH = ROOT / "survivor_f3.db"
CACHED_DRAWS = [
    ROOT / "data" / "_ao_draw_2026.html",
    ROOT / "data" / "_dubai_draw_2026.html",
]

LETTER_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
NUMERIC_CODE = re.compile(r"^\d{4,7}$")
CJK = re.compile(r"[\u4e00-\u9fff]")


def _drop_proxies() -> None:
    for key in list(os.environ):
        if "proxy" in key.lower():
            os.environ.pop(key, None)


def strip_zh_name(zh: str) -> str:
    text = unescape(re.sub(r"<[^>]+>", "", zh or ""))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(?:LL|WC|SE|PR|NG|Q|W|P|\d+)\s*", "", text, flags=re.I)
    text = re.sub(r"^\d+\s*", "", text)
    return text.strip()


def strip_zh_initial(zh: str) -> str:
    return re.sub(r"^[A-Za-z]-?", "", strip_zh_name(zh)).strip()


def zh_keys(zh: str) -> List[str]:
    out: List[str] = []
    seen = set()
    for cand in (strip_zh_name(zh), strip_zh_initial(zh), re.sub(r"\s+", "", strip_zh_name(zh))):
        if cand and cand not in seen:
            seen.add(cand)
            out.append(cand)
    return out


def norm_en(name: str) -> str:
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("-", " ").replace(".", " ").replace(",", " ")
    return re.sub(r"\s+", " ", text).strip()


def compact_en(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", norm_en(name))


def is_downloadable_code(code: str) -> bool:
    c = (code or "").strip()
    if not c or c.lower() == "bye":
        return False
    return bool(LETTER_CODE.match(c) or NUMERIC_CODE.match(c))


def load_cached_portraits() -> Dict[str, QiuPortrait]:
    merged: Dict[str, QiuPortrait] = {}
    for path in CACHED_DRAWS:
        if not path.is_file():
            continue
        html = path.read_text(encoding="utf-8", errors="ignore")
        merged.update(parse_portraits_from_draw_html(html))
    return merged


def curl_portrait(code: str) -> Tuple[Optional[bytes], str]:
    url = portrait_url(code)
    try:
        proc = subprocess.run(
            [
                "curl",
                "-fsSL",
                "--max-time",
                "30",
                "-A",
                "Mozilla/5.0",
                "-e",
                "https://www.live-tennis.cn/",
                url,
            ],
            capture_output=True,
            timeout=35,
        )
    except Exception as exc:  # noqa: BLE001
        return None, f"curl:{exc}"
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore")[:180]
        return None, f"curl:{proc.returncode}:{err}"
    raw = proc.stdout or b""
    if not raw:
        return None, "curl:empty"
    from app.crawl.live_tennis_photos import is_placeholder_bytes

    if is_placeholder_bytes(raw):
        return None, "placeholder"
    return raw, "ok"


def fetch_bytes(code: str) -> Tuple[Optional[bytes], str]:
    raw, reason = download_portrait_bytes(code)
    if raw:
        return raw, reason
    crawled, curl_reason = curl_portrait(code)
    if crawled:
        return crawled, curl_reason
    return None, reason if reason != "ok" else curl_reason


def save_png(raw: bytes, stem: str) -> bool:
    API_PLAYERS.mkdir(parents=True, exist_ok=True)
    MP_PLAYERS.mkdir(parents=True, exist_ok=True)
    dest = API_PLAYERS / f"{stem}.png"
    if not _save_image(raw, dest):
        return False
    data = dest.read_bytes()
    (MP_PLAYERS / f"{stem}.png").write_bytes(data)
    return dest.is_file() and dest.stat().st_size > 500


def copy_stem(src_stem: str, dest_stem: str) -> bool:
    src = API_PLAYERS / f"{src_stem}.png"
    if not src.is_file():
        src = MP_PLAYERS / f"{src_stem}.png"
    if not src.is_file():
        return False
    data = src.read_bytes()
    (API_PLAYERS / f"{dest_stem}.png").write_bytes(data)
    (MP_PLAYERS / f"{dest_stem}.png").write_bytes(data)
    return True


def collect_db_qiu_players() -> Dict[str, List[str]]:
    """qiu-id → 中文名列表。"""
    out: Dict[str, List[str]] = defaultdict(list)
    if not DB_PATH.is_file():
        return out
    con = sqlite3.connect(str(DB_PATH))
    try:
        rows = con.execute(
            """
            SELECT player_a_id, player_a_name FROM matches WHERE player_a_id LIKE 'qiu-%'
            UNION
            SELECT player_b_id, player_b_name FROM matches WHERE player_b_id LIKE 'qiu-%'
            """
        ).fetchall()
    finally:
        con.close()
    for pid, name in rows:
        pid = (pid or "").strip()
        name = (name or "").strip()
        if not pid.startswith("qiu-"):
            continue
        if name and name not in out[pid]:
            out[pid].append(name)
    return dict(out)


def load_zh_cache() -> Dict[str, str]:
    if not ZH_CACHE_PATH.is_file():
        return {}
    raw = json.loads(ZH_CACHE_PATH.read_text(encoding="utf-8"))
    return dict(raw.get("map") or {})


def unique_code(codes: Iterable[str]) -> Optional[str]:
    vals = {c for c in codes if c}
    if len(vals) == 1:
        return next(iter(vals))
    letters = {c for c in vals if LETTER_CODE.match(c)}
    if len(letters) == 1:
        return next(iter(letters))
    return None


def main() -> None:
    _drop_proxies()
    API_PLAYERS.mkdir(parents=True, exist_ok=True)
    MP_PLAYERS.mkdir(parents=True, exist_ok=True)

    errors: List[str] = []
    portraits = load_cached_portraits()
    cached_n = len(portraits)
    print(f"cached draw portraits: {cached_n}", flush=True)

    harvested_n = 0
    try:
        print("harvest_portraits_from_calendar(2026, limit_draws=50)…", flush=True)
        extra = harvest_portraits_from_calendar(2026, limit_draws=50)
        harvested_n = len(extra)
        portraits.update(extra)
        print(f"  calendar harvest: {harvested_n} (merged total {len(portraits)})", flush=True)
    except Exception as exc:  # noqa: BLE001
        msg = f"harvest_portraits_from_calendar: {exc}"
        errors.append(msg)
        print(f"  SKIP {msg}", flush=True)

    downloadable = {
        code: p
        for code, p in portraits.items()
        if is_downloadable_code(code)
    }
    letter_codes = sorted(c for c in downloadable if LETTER_CODE.match(c))
    numeric_codes = sorted(c for c in downloadable if NUMERIC_CODE.match(c))
    print(
        f"downloadable letter={len(letter_codes)} numeric={len(numeric_codes)} "
        f"total={len(downloadable)}",
        flush=True,
    )

    ok = 0
    miss = 0
    by_source: Dict[str, int] = defaultdict(int)
    saved: Dict[str, QiuPortrait] = {}

    def _one(code: str) -> Tuple[str, bool, str]:
        raw, reason = fetch_bytes(code)
        if not raw:
            return code, False, reason
        if not save_png(raw, f"qiu-{code}"):
            return code, False, "save_failed"
        return code, True, "live_tennis"

    codes = letter_codes + numeric_codes
    workers = 8
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_one, code): code for code in codes}
        for fut in as_completed(futs):
            code = futs[fut]
            try:
                code, success, reason = fut.result()
            except Exception as exc:  # noqa: BLE001
                success, reason = False, str(exc)
                errors.append(f"download {code}: {exc}")
            done += 1
            if success:
                ok += 1
                saved[code] = downloadable[code]
                by_source["live_tennis"] += 1
            else:
                miss += 1
                if reason and len(errors) < 40:
                    errors.append(f"{code}: {reason}")
            if done % 25 == 0 or done == len(codes):
                print(
                    f"  download {done}/{len(codes)} ok={ok} miss={miss}",
                    flush=True,
                )

    zh_index: Dict[str, set] = defaultdict(set)
    en_index: Dict[str, set] = defaultdict(set)
    compact_index: Dict[str, set] = defaultdict(set)
    for code, p in saved.items():
        for key in zh_keys(p.name_zh):
            zh_index[key].add(code)
        en = norm_en(p.name_en)
        if en:
            en_index[en].add(code)
        compact = compact_en(p.name_en or "")
        if compact:
            compact_index[compact].add(code)

    zh_cache = load_zh_cache()
    manifest = {}
    if MANIFEST_PATH.is_file():
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    players: Dict[str, dict] = dict(manifest.get("players") or {})

    legacy_merged = 0
    for pid, meta in list(players.items()):
        if str(pid).startswith("qiu-"):
            continue
        code = str(meta.get("qiuCode") or "").strip()
        if not code:
            continue
        qid = f"qiu-{code}"
        qrow = dict(players.get(qid) or {})
        legacy_rank = int(meta.get("rank") or 0)
        legacy_pts = float(meta.get("points") or 0)
        if legacy_rank > int(qrow.get("rank") or 0):
            qrow["rank"] = legacy_rank
        if legacy_pts > float(qrow.get("points") or 0):
            qrow["points"] = legacy_pts
        for field in ("name", "nameZh", "tour"):
            if meta.get(field) and not qrow.get(field):
                qrow[field] = meta[field]
        if qrow:
            qrow.setdefault("id", qid)
            qrow.setdefault("qiuCode", code)
            players[qid] = qrow
            legacy_merged += 1

    def _scrub_player_row(row: dict) -> dict:
        out = {
            k: v
            for k, v in row.items()
            if k not in ("espnId", "wtaId", "wtaOfficialId")
            and not str(k).lower().startswith("espn")
            and "wtaofficial" not in str(k).lower()
        }
        if out.get("photoSource") not in (None, "live_tennis", "live_tennis_local"):
            out["photoSource"] = "live_tennis"
        return out

    def _keep_manifest_key(k: str) -> bool:
        if k.startswith("qiu-") or k.startswith("p-"):
            return True
        return k.isdigit()

    db_players = collect_db_qiu_players()
    numeric_aliases = 0
    for pid, names in db_players.items():
        rest = pid[4:]
        if not rest.isdigit():
            continue
        # Already downloaded this numeric portrait as its own player — do not
        # clobber it with a same-Chinese-name ATP/WTA namesake.
        if rest in saved:
            continue
        codes: set = set()
        for name in names:
            if not CJK.search(name or ""):
                continue
            for key in zh_keys(name):
                codes |= zh_index.get(key, set())
        letter = unique_code(c for c in codes if LETTER_CODE.match(c))
        if not letter or letter not in saved:
            continue
        src = saved[letter]
        # Require English names to agree when the letter portrait has one.
        db_en = {norm_en(n) for n in names if n and not CJK.search(n)}
        src_en = norm_en(src.name_en)
        if src_en and db_en and src_en not in db_en:
            continue
        if copy_stem(f"qiu-{letter}", pid):
            numeric_aliases += 1
            zh = strip_zh_name(names[0]) if names else strip_zh_name(src.name_zh)
            players[pid] = {
                **(players.get(pid) or {}),
                "id": pid,
                "qiuCode": letter,
                "name": src.name_en or zh,
                "nameZh": zh or src.name_zh,
                "tour": src.tour or (players.get(pid) or {}).get("tour") or "",
                "rank": (players.get(pid) or {}).get("rank") or 0,
                "points": (players.get(pid) or {}).get("points") or 0,
                "photo": f"/assets/players/{pid}.png",
                "photoUrl": f"/static/players/{pid}.png",
                "hasPhoto": True,
                "photoSource": "live_tennis",
            }

    for code, p in saved.items():
        pid = f"qiu-{code}"
        prev = players.get(pid) or {}
        zh = strip_zh_name(p.name_zh) or prev.get("nameZh") or p.name_en
        players[pid] = {
            **prev,
            "id": pid,
            "qiuCode": code,
            "name": p.name_en or prev.get("name") or zh,
            "nameZh": zh,
            "tour": p.tour or prev.get("tour") or "",
            "rank": prev.get("rank") or 0,
            "points": prev.get("points") or 0,
            "photo": f"/assets/players/{pid}.png",
            "photoUrl": f"/static/players/{pid}.png",
            "hasPhoto": True,
            "photoSource": "live_tennis",
        }

    players = {
        k: _scrub_player_row(v)
        for k, v in players.items()
        if _keep_manifest_key(str(k))
    }

    with_photo = sum(1 for p in players.values() if p.get("hasPhoto"))
    payload = {
        **manifest,
        "source": "live_tennis",
        "note": "球员头像仅来自丘网 pic/ts 与本地落盘。",
        "count": len(players),
        "withPhoto": with_photo,
        "downloadedOk": ok,
        "downloadedMiss": miss,
        "bySource": dict(by_source),
        "qiuPortraitCodes": len(downloadable),
        "players": players,
    }
    MANIFEST_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    slim = {
        k: {
            "id": v.get("id"),
            "name": v.get("name"),
            "nameZh": v.get("nameZh"),
            "tour": v.get("tour"),
            "rank": v.get("rank"),
            "qiuCode": v.get("qiuCode"),
            "photo": v.get("photo"),
            "hasPhoto": v.get("hasPhoto"),
            "photoSource": v.get("photoSource"),
        }
        for k, v in players.items()
    }
    (MP_PLAYERS / "manifest.json").write_text(
        json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    summary = {
        "cachedDrawPortraits": cached_n,
        "calendarHarvested": harvested_n,
        "codesHarvested": len(downloadable),
        "letterCodes": len(letter_codes),
        "numericCodes": len(numeric_codes),
        "downloadedOk": ok,
        "downloadedMiss": miss,
        "legacyMerged": legacy_merged,
        "numericAliases": numeric_aliases,
        "bySource": dict(by_source),
        "manifestCount": len(players),
        "manifestWithPhoto": with_photo,
        "errors": errors[:40],
        "errorCount": len(errors),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
