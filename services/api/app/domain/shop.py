"""复活卡商店：用虚拟币购买不同级别复活卡。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.domain.card_display import REVIVE_ETA, card_title_zh, enrich_card_dict
from app.domain.revive import card_label, grant_revive_card
from app.models import User

# 五种级别，折扣统一 0.8（不在货架展示）
SHOP_SKUS: List[Dict[str, Any]] = [
    {
        "id": "sku-qual-q2",
        "level": 250,
        "maxRound": "Q2",
        "price": 60,
    },
    {
        "id": "sku-250-qf",
        "level": 250,
        "maxRound": "QF",
        "price": 80,
    },
    {
        "id": "sku-500-qf",
        "level": 500,
        "maxRound": "QF",
        "price": 150,
    },
    {
        "id": "sku-1000-qf",
        "level": 1000,
        "maxRound": "QF",
        "price": 280,
    },
    {
        "id": "sku-gs-qf",
        "level": 2000,
        "maxRound": "QF",
        "price": 420,
    },
]


def _sku_payload(sku: Dict[str, Any]) -> Dict[str, Any]:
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
    return enrich_card_dict(base)


def list_shop_catalog(wallet: float = 0) -> Dict[str, Any]:
    items = []
    for sku in SHOP_SKUS:
        row = _sku_payload(sku)
        row["affordable"] = float(wallet) >= float(sku["price"])
        items.append(row)
    return {
        "wallet": float(wallet or 0),
        "currency": "虚拟币",
        "note": "用赛事奖金兑换的虚拟币购买；按赛事级别选购，向下兼容。",
        "items": items,
    }


def get_sku(sku_id: str) -> Optional[Dict[str, Any]]:
    return next((s for s in SHOP_SKUS if s["id"] == sku_id), None)


def purchase_revive_card(db: Session, user: User, sku_id: str) -> Dict[str, Any]:
    sku = get_sku(sku_id)
    if not sku:
        raise HTTPException(status_code=404, detail="商品不存在")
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
    return {
        "ok": True,
        "message": f"已购买 {title}，花费 {int(price)} 虚拟币",
        "wallet": float(user.wallet or 0),
        "card": enriched,
        "spent": price,
    }
