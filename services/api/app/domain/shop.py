"""复活卡商店：用虚拟币购买不同级别复活卡。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.card_display import REVIVE_ETA, card_kind, card_title_zh, enrich_card_dict
from app.domain.revive import card_label, grant_revive_card
from app.models import ReviveCard, User

# 五种级别，折扣统一 0.8（不在货架展示）
SHOP_SKUS: List[Dict[str, Any]] = [
    {
        "id": "sku-qual-q2",
        "level": 250,
        "maxRound": "Q2",
        "price": 5000,
    },
    {
        "id": "sku-250-qf",
        "level": 250,
        "maxRound": "QF",
        "price": 10000,
    },
    {
        "id": "sku-500-qf",
        "level": 500,
        "maxRound": "QF",
        "price": 20000,
    },
    {
        "id": "sku-1000-qf",
        "level": 1000,
        "maxRound": "QF",
        "price": 50000,
    },
    {
        "id": "sku-gs-qf",
        "level": 2000,
        "maxRound": "QF",
        "price": 100000,
    },
]

# 每年商店购买上限（夺冠发放不计）
ANNUAL_PURCHASE_LIMITS: Dict[str, int] = {
    "gs": 1,
    "masters": 2,
    "500": 2,
    "250": 2,
    "qual": 2,
}


def _year_ms_bounds(year: int) -> Tuple[int, int]:
    start = datetime(year, 1, 1, tzinfo=timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def sku_kind(sku: Dict[str, Any]) -> str:
    return card_kind(int(sku.get("level") or 0), str(sku.get("maxRound") or "QF"))


def annual_purchase_count(
    db: Session, user_id: int, kind: str, *, year: Optional[int] = None
) -> int:
    """统计该用户本自然年商店购买张数（origin=purchase）。"""
    y = int(year or date.today().year)
    start_ms, end_ms = _year_ms_bounds(y)
    cards = list(
        db.scalars(
            select(ReviveCard).where(
                ReviveCard.user_id == user_id,
                ReviveCard.origin == "purchase",
                ReviveCard.created_at_ms >= start_ms,
                ReviveCard.created_at_ms < end_ms,
            )
        )
    )
    n = 0
    for c in cards:
        if card_kind(int(c.level or 0), str(c.max_round or "QF")) == kind:
            n += 1
    return n


def purchase_quota_for_sku(
    db: Session, user_id: int, sku: Dict[str, Any], *, year: Optional[int] = None
) -> Dict[str, Any]:
    kind = sku_kind(sku)
    limit = int(ANNUAL_PURCHASE_LIMITS.get(kind, 0))
    used = annual_purchase_count(db, user_id, kind, year=year)
    remaining = max(0, limit - used)
    return {
        "kind": kind,
        "year": int(year or date.today().year),
        "limit": limit,
        "purchased": used,
        "remaining": remaining,
    }


def _sku_payload(sku: Dict[str, Any], quota: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base = {
        "id": sku["id"],
        "skuId": sku["id"],
        "level": sku["level"],
        "maxRound": sku["maxRound"],
        "eta": REVIVE_ETA,
        "price": sku["price"],
        "label": card_label(sku["level"], sku["maxRound"]),
        "status": "for_sale",
    }
    row = enrich_card_dict(base)
    if quota:
        row["annualLimit"] = quota["limit"]
        row["annualPurchased"] = quota["purchased"]
        row["annualRemaining"] = quota["remaining"]
        row["purchaseYear"] = quota["year"]
    else:
        kind = sku_kind(sku)
        row["annualLimit"] = int(ANNUAL_PURCHASE_LIMITS.get(kind, 0))
        row["annualPurchased"] = 0
        row["annualRemaining"] = row["annualLimit"]
        row["purchaseYear"] = date.today().year
    return row


def list_shop_catalog(
    wallet: float = 0,
    *,
    db: Optional[Session] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    items = []
    for sku in SHOP_SKUS:
        quota = None
        if db is not None and user_id is not None:
            quota = purchase_quota_for_sku(db, user_id, sku)
        row = _sku_payload(sku, quota)
        remaining = int(row.get("annualRemaining") or 0)
        row["affordable"] = float(wallet) >= float(sku["price"]) and remaining > 0
        row["soldOut"] = remaining <= 0
        items.append(row)
    return {
        "wallet": float(wallet or 0),
        "currency": "虚拟币",
        "year": date.today().year,
        "note": "每年购买上限：大满贯 1 张；大师赛 / 500 / 250 / 资格赛各 2 张。夺冠发放不计入购买次数。",
        "items": items,
    }


def get_sku(sku_id: str) -> Optional[Dict[str, Any]]:
    return next((s for s in SHOP_SKUS if s["id"] == sku_id), None)


def purchase_revive_card(db: Session, user: User, sku_id: str) -> Dict[str, Any]:
    sku = get_sku(sku_id)
    if not sku:
        raise HTTPException(status_code=404, detail="商品不存在")
    quota = purchase_quota_for_sku(db, user.id, sku)
    if quota["remaining"] <= 0:
        title = card_title_zh(int(sku["level"]), str(sku["maxRound"]))
        raise HTTPException(
            status_code=400,
            detail=(
                f"本年度「{title}」购买次数已用完"
                f"（上限 {quota['limit']} 张，{quota['year']} 年）"
            ),
        )
    price = float(sku["price"])
    wallet = float(user.wallet or 0)
    if wallet < price:
        raise HTTPException(
            status_code=400,
            detail=f"虚拟币不足（需要 {int(price)}，当前 {int(wallet)}）",
        )
    user.wallet = wallet - price
    card = grant_revive_card(
        db,
        user.id,
        level=int(sku["level"]),
        max_round=str(sku["maxRound"]),
        origin="purchase",
    )
    db.refresh(user)
    db.refresh(card)
    title = card_title_zh(int(card.level), str(card.max_round or "QF"))
    enriched = enrich_card_dict(
        {
            "id": card.id,
            "label": card.label,
            "level": card.level,
            "maxRound": card.max_round,
            "eta": card.eta,
            "status": card.status,
        }
    )
    left = purchase_quota_for_sku(db, user.id, sku)
    return {
        "ok": True,
        "message": (
            f"已购买 {title}，花费 {int(price)} 虚拟币"
            f"（本年度还可买 {left['remaining']} 张）"
        ),
        "wallet": float(user.wallet or 0),
        "card": enriched,
        "spent": price,
        "annualRemaining": left["remaining"],
        "annualLimit": left["limit"],
    }
