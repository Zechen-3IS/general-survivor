"""复活卡展示元数据：按级别区分图标/配色/中文名。"""

from __future__ import annotations

from typing import Any, Dict

from app.domain.official_ladder import is_qual_round_label

REVIVE_ETA = 0.8


def card_kind(level: int, max_round: str) -> str:
    if is_qual_round_label(max_round):
        return "qual"
    if level >= 2000:
        return "gs"
    if level >= 1000:
        return "masters"
    if level >= 500:
        return "500"
    return "250"


def card_tier(level: int, max_round: str = "") -> str:
    return card_kind(level, max_round)


def card_image_path(level: int, max_round: str = "") -> str:
    kind = card_kind(level, max_round)
    return f"/assets/revive-cards/revive-{kind}.png"


def normalize_discipline(raw: Any) -> str:
    d = str(raw or "singles").strip().lower()
    return "doubles" if d == "doubles" else "singles"


def discipline_label_zh(discipline: str) -> str:
    return "双打" if normalize_discipline(discipline) == "doubles" else "单打"


def card_title_zh(level: int, max_round: str, *, discipline: str = "singles") -> str:
    base = {
        "qual": "资格赛复活卡",
        "gs": "大满贯复活卡",
        "masters": "大师赛复活卡",
        "500": "500赛复活卡",
        "250": "250赛复活卡",
    }[card_kind(level, max_round)]
    return f"{discipline_label_zh(discipline)}·{base}"


def card_accent(level: int, max_round: str = "") -> str:
    tier = card_kind(level, max_round)
    return {
        "gs": "#7c3aed",
        "masters": "#c9a227",
        "500": "#d97706",
        "250": "#0f766e",
        "qual": "#0369a1",
    }[tier]


def enrich_card_dict(card: Dict[str, Any]) -> Dict[str, Any]:
    level = int(card.get("level") or 0)
    max_round = str(card.get("maxRound") or card.get("max_round") or "QF")
    disc = normalize_discipline(card.get("discipline"))
    out = dict(card)
    kind = card_kind(level, max_round)
    out["eta"] = REVIVE_ETA
    out["tier"] = kind
    out["discipline"] = disc
    out["disciplineLabel"] = discipline_label_zh(disc)
    out["imageUrl"] = card_image_path(level, max_round)
    out["icon"] = out["imageUrl"]
    out["title"] = card_title_zh(level, max_round, discipline=disc)
    out["accent"] = card_accent(level, max_round)
    return out
