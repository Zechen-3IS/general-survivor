from app.domain.card_display import REVIVE_ETA, card_title_zh, enrich_card_dict


def test_revive_card_titles():
    assert card_title_zh(2000, "QF") == "大满贯复活卡"
    assert card_title_zh(1000, "QF") == "大师赛复活卡"
    assert card_title_zh(500, "R16") == "500赛复活卡"
    assert card_title_zh(250, "QF") == "250赛复活卡"
    assert card_title_zh(1000, "Q1") == "资格赛复活卡"


def test_enrich_card_level_only():
    row = enrich_card_dict({"level": 1000, "maxRound": "QF", "eta": 0.9})
    assert row["title"] == "大师赛复活卡"
    assert row["eta"] == REVIVE_ETA
    assert row["imageUrl"] == "/assets/revive-cards/revive-masters.png"
    assert "discountLabel" not in row
    assert "subtitle" not in row
