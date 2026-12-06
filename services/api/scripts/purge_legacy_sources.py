#!/usr/bin/env python3
"""清除库内与缓存 JSON 中的遗留第三方来源痕迹，并强制丘网来源。"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from sqlalchemy import select, text

from app.core.db import SessionLocal
from app.crawl.source_policy import EVENT_SOURCE, MATCH_SOURCE, scrub_event_raw, scrub_event_raw_json
from app.models import SeasonEvent

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MP_MANIFEST = ROOT.parents[1] / "apps" / "miniprogram" / "assets" / "players" / "manifest.json"
MANIFEST = DATA / "players_manifest.json"

_FORBIDDEN = re.compile(r"espn|wtaofficial|wtatennis|espncdn", re.I)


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
    photo = str(out.get("photo") or "")
    if "espn" in photo.lower():
        code = str(out.get("qiuCode") or "").strip()
        if code:
            out["photo"] = f"/assets/players/qiu-{code}.png"
            out["photoUrl"] = f"/static/players/qiu-{code}.png"
    return out


def _keep_manifest_key(k: str) -> bool:
    if str(k).startswith("qiu-") or str(k).startswith("p-"):
        return True
    return str(k).isdigit()


def purge_manifest(*, dry_run: bool = False) -> dict:
    if not MANIFEST.is_file():
        return {"manifest": "missing"}
    raw = json.loads(MANIFEST.read_text(encoding="utf-8"))
    players: dict = dict(raw.get("players") or {})
    merged = 0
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
            merged += 1

    cleaned = {
        k: _scrub_player_row(v)
        for k, v in players.items()
        if _keep_manifest_key(str(k))
    }
    payload = {
        k: v
        for k, v in raw.items()
        if k != "players" and not _FORBIDDEN.search(str(k))
    }
    payload.update(
        {
            "source": EVENT_SOURCE,
            "note": "球员头像仅来自丘网 pic/ts 与本地落盘。",
            "count": len(cleaned),
            "withPhoto": sum(1 for p in cleaned.values() if p.get("hasPhoto")),
            "players": cleaned,
        }
    )
    if not dry_run:
        MANIFEST.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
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
            for k, v in cleaned.items()
        }
        MP_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MP_MANIFEST.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"manifestMerged": merged, "manifestPlayers": len(cleaned)}


def purge_season_json(*, dry_run: bool = False) -> dict:
    fixed_files = []
    for path in sorted(DATA.glob("season_*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        if isinstance(raw.get("sources"), dict):
            raw["sources"] = {k: EVENT_SOURCE for k in raw["sources"]}
            changed = True
        for key in list(raw.keys()):
            if _FORBIDDEN.search(str(key)):
                raw.pop(key, None)
                changed = True
        events = raw.get("events") or raw.get("tournaments") or []
        for ev in events:
            if ev.get("source") != EVENT_SOURCE:
                ev["source"] = EVENT_SOURCE
                changed = True
            if ev.get("raw"):
                cleaned = scrub_event_raw(ev["raw"])
                if cleaned != ev["raw"]:
                    ev["raw"] = cleaned
                    changed = True
        if changed:
            fixed_files.append(path.name)
            if not dry_run:
                path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"seasonFiles": fixed_files}


def purge_db(*, dry_run: bool = False) -> dict:
    db = SessionLocal()
    try:
        events = list(db.scalars(select(SeasonEvent)))
        ev_src = 0
        ev_raw = 0
        for ev in events:
            if (ev.source or "") != EVENT_SOURCE:
                ev_src += 1
                if not dry_run:
                    ev.source = EVENT_SOURCE
            cleaned = scrub_event_raw_json(ev.raw_json or "{}")
            if cleaned != (ev.raw_json or "{}"):
                ev_raw += 1
                if not dry_run:
                    ev.raw_json = cleaned

        match_n = db.scalar(
            text("SELECT COUNT(*) FROM matches WHERE source NOT IN ('live_tennis')")
        )
        if match_n and not dry_run:
            db.execute(
                text("UPDATE matches SET source = :src WHERE source NOT IN ('live_tennis')"),
                {"src": MATCH_SOURCE},
            )

        if not dry_run:
            db.commit()
        return {
            "eventsSourceFixed": ev_src,
            "eventsRawScrubbed": ev_raw,
            "matchesSourceFixed": int(match_n or 0),
        }
    finally:
        db.close()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    out = {
        "dryRun": args.dry_run,
        "db": purge_db(dry_run=args.dry_run),
        "manifest": purge_manifest(dry_run=args.dry_run),
        "seasonJson": purge_season_json(dry_run=args.dry_run),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
