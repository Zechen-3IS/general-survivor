from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.domain.revive import (
    ensure_starter_inventory,
    list_user_cards,
    revive_eligibility,
    use_revive_card,
)
from app.domain.shop import list_shop_catalog, purchase_revive_card
from app.models import Entry, User

router = APIRouter(tags=["revive"])


class ReviveBody(BaseModel):
    cardId: Optional[str] = None


class BuyCardBody(BaseModel):
    skuId: str


@router.get("/me/inventory")
def my_inventory(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ensure_starter_inventory(db, user)
    db.refresh(user)
    cards = list_user_cards(db, user.id)
    return {
        "wallet": float(user.wallet or 0),
        "reviveCards": cards,
        "availableCount": len([c for c in cards if c["status"] == "available"]),
    }


@router.get("/shop/revive-cards")
def shop_catalog(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ensure_starter_inventory(db, user)
    db.refresh(user)
    return list_shop_catalog(float(user.wallet or 0), db=db, user_id=user.id)


@router.post("/shop/revive-cards/purchase")
def shop_buy(
    body: BuyCardBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_starter_inventory(db, user)
    db.refresh(user)
    return purchase_revive_card(db, user, body.skuId)


@router.get("/entries/{entry_id}/revive-eligibility")
def get_revive_eligibility(
    entry_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_starter_inventory(db, user)
    entry = db.get(Entry, entry_id)
    if not entry or entry.user_id != user.id:
        raise HTTPException(status_code=404, detail="对局不存在")
    return revive_eligibility(db, entry, user)


@router.post("/entries/{entry_id}/revive")
def revive_entry(
    entry_id: str,
    body: ReviveBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_starter_inventory(db, user)
    return use_revive_card(db, user, entry_id, body.cardId)
