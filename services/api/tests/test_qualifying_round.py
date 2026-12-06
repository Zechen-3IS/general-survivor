from app.crawl.qualifying import is_qualifying_round


def test_quarterfinal_is_not_qualifying():
    assert is_qualifying_round("QF", "Quarterfinal") is False
    assert is_qualifying_round("QTR", "Quarterfinal") is False
    assert is_qualifying_round("qf", "Quarter-final") is False


def test_qualifying_rounds_detected():
    assert is_qualifying_round("Q1ST", "Qualifying 1st Round") is True
    assert is_qualifying_round("Q2ND", "Qualifying 2nd Round") is True
    assert is_qualifying_round("QUAL", "Qualifying Final") is True
    assert is_qualifying_round("1ST", "Qualifying Round") is True


def test_main_draw_ordinals_not_qualifying():
    assert is_qualifying_round("1ST", "Round 1") is False
    assert is_qualifying_round("SF", "Semifinal") is False
    assert is_qualifying_round("F", "Final") is False
