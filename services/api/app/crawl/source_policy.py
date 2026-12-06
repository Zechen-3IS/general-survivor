"""赛历/场次数据来源：仅允许丘网。"""

from __future__ import annotations

import json
from typing import Any, Dict

EVENT_SOURCE = "live_tennis"
MATCH_SOURCE = "live_tennis"

_RAW_DROP_KEYS = frozenset(
    {
        "espnId",
        "espnEventId",
        "wtaOfficialId",
        "wtaOfficialLevel",
        "qiuExternalId",
    }
)


def normalize_event_source(_: str | None = None) -> str:
    return EVENT_SOURCE


def scrub_event_raw(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out = dict(raw)
    for key in list(out.keys()):
        low = key.lower()
        if key in _RAW_DROP_KEYS or low.startswith("espn") or "wtaofficial" in low:
            out.pop(key, None)
    return out


def scrub_event_raw_json(raw_json: str) -> str:
    try:
        data = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        data = {}
    return json.dumps(scrub_event_raw(data), ensure_ascii=False)
