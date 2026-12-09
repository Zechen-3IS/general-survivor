"""商店年度购买限额；夺冠发卡不计购买次数。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.shop import ANNUAL_PURCHASE_LIMITS, list_shop_catalog, purchase_revive_card
from app.domain.revive import grant_champion_revive_card, grant_revive_card
from app.models import CalendarSlot, Entry, ReviveCard, Tournament, User


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_gs_purchase_limit_two_per_year():
    db = _db()
    user = User(openid="u-limit", nickname="限额", wallet=1_000_000)
    db.add(user)
    db.commit()
    db.refresh(user)

    r1 = purchase_revive_card(db, user, "sku-gs-qf")
    assert r1["ok"] is True
    assert r1["annualRemaining"] == 1
    r2 = purchase_revive_card(db, user, "sku-gs-qf")
    assert r2["annualRemaining"] == 0

    try:
        purchase_revive_card(db, user, "sku-gs-qf")
        assert False, "should block third GS purchase"
    except Exception as exc:  # HTTPException
        assert "购买次数" in str(exc.detail)

    catalog = list_shop_catalog(float(user.wallet), db=db, user_id=user.id)
    gs = next(i for i in catalog["items"] if i["skuId"] == "sku-gs-qf")
    assert gs["soldOut"] is True
    assert gs["annualLimit"] == ANNUAL_PURCHASE_LIMITS["gs"] == 2
    db.close()


def test_champion_grant_does_not_count_toward_purchase_limit():
    db = _db()
    today = date.today()
    slot = CalendarSlot(id="s1", label="s", note="", register_hint="")
    db.add(slot)
    tour = Tournament(
        id="t1",
        slot_id="s1",
        name="测试站",
        tour="ATP",
        level="1000",
        city="",
        surface="",
        capacity=32,
        status="live",
        status_label="进行中",
        start_date=today - timedelta(days=2),
        end_date=today + timedelta(days=2),
        days=5,
        bye_n=0,
        entry_count=1,
        candidate_capacity=32,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    user = User(openid="u-champ", nickname="冠军", wallet=400_000)
    db.add(tour)
    db.add(user)
    db.commit()
    db.refresh(user)
    entry = Entry(
        id="e-champ",
        user_id=user.id,
        tournament_id=tour.id,
        draw="main",
        status="alive",
        day_index=5,
    )
    db.add(entry)
    db.commit()

    card = grant_champion_revive_card(db, entry)
    db.commit()
    assert card is not None
    assert card.origin == "champion"

    # 仍可买满大师赛购买额度 4 张
    for _ in range(4):
        purchase_revive_card(db, user, "sku-1000-qf")
    purchased = (
        db.query(ReviveCard)
        .filter(ReviveCard.user_id == user.id, ReviveCard.origin == "purchase")
        .count()
    )
    assert purchased == 4
    champ_n = (
        db.query(ReviveCard)
        .filter(ReviveCard.user_id == user.id, ReviveCard.origin == "champion")
        .count()
    )
    assert champ_n == 1
    db.close()


def test_grant_revive_card_sets_purchase_origin():
    db = _db()
    user = User(openid="u-origin", nickname="o", wallet=0)
    db.add(user)
    db.commit()
    db.refresh(user)
    card = grant_revive_card(db, user.id, level=250, max_round="QF", origin="purchase")
    assert card.origin == "purchase"
    assert card.created_at_ms > 0
    assert (card.discipline or "singles") == "singles"
    db.close()


def test_singles_and_doubles_purchase_quotas_are_separate():
    db = _db()
    user = User(openid="u-split", nickname="分轨", wallet=2_000_000)
    db.add(user)
    db.commit()
    db.refresh(user)

    for _ in range(2):
        purchase_revive_card(db, user, "sku-gs-qf")
    try:
        purchase_revive_card(db, user, "sku-gs-qf")
        assert False, "singles GS should be sold out"
    except Exception as exc:
        assert "购买次数" in str(exc.detail)

    # 双打额度独立，仍可买满 2 张
    d1 = purchase_revive_card(db, user, "sku-d-gs-qf")
    assert d1["discipline"] == "doubles"
    assert d1["annualRemaining"] == 1
    d2 = purchase_revive_card(db, user, "sku-d-gs-qf")
    assert d2["annualRemaining"] == 0

    catalog = list_shop_catalog(float(user.wallet), db=db, user_id=user.id)
    assert len(catalog["sections"]) == 2
    singles_gs = next(i for i in catalog["items"] if i["skuId"] == "sku-gs-qf")
    doubles_gs = next(i for i in catalog["items"] if i["skuId"] == "sku-d-gs-qf")
    assert singles_gs["soldOut"] is True
    assert doubles_gs["soldOut"] is True
    assert singles_gs["discipline"] == "singles"
    assert doubles_gs["discipline"] == "doubles"
    assert "单打" in singles_gs["title"] and "双打" in doubles_gs["title"]
    db.close()
