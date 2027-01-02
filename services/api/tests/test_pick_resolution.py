"""备选生效：退赛 / 第一盘退赛 / 换对手。"""

from __future__ import annotations

from types import SimpleNamespace

from app.domain.pick_resolution import (
    completed_sets_before_stop,
    resolve_singles_effective,
    score_has_retirement,
    score_is_walkover,
)


def _match(**kw):
    base = dict(
        id="m1",
        status="finished",
        player_a_id="a",
        player_b_id="b",
        player_a2_id=None,
        player_b2_id=None,
        team_a_id=None,
        team_b_id=None,
        winner_player_id="b",
        winner_team_id=None,
        score_text="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _pick(**kw):
    base = dict(
        main_match_id="m1",
        main_player_id="a",
        main_opponent_id="b",
        alt_match_id=None,
        alt_player_id=None,
        use_alt_on_opponent_change=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_score_parsers():
    assert score_is_walkover("W/O")
    assert score_is_walkover("6-0 wo")
    assert score_has_retirement("6-3 2-0 ret")
    assert completed_sets_before_stop("6-3 2-0 ret") == 1
    assert completed_sets_before_stop("2-0 ret") == 0
    assert completed_sets_before_stop("6-4 7-6 1-0 ret") == 2


def test_main_set1_retire_uses_alt():
    main = _match(score_text="2-1 ret", winner_player_id="b")
    alt = _match(
        id="m2",
        player_a_id="c",
        player_b_id="d",
        winner_player_id="c",
        score_text="6-3 6-2",
    )
    pick = _pick(alt_match_id="m2", alt_player_id="c")
    eff, pending = resolve_singles_effective(pick, main, alt)
    assert pending is None
    assert eff and eff.used_alt and eff.player_id == "c"


def test_main_normal_loss_no_alt():
    main = _match(score_text="6-3 6-4", winner_player_id="b")
    alt = _match(
        id="m2",
        player_a_id="c",
        player_b_id="d",
        winner_player_id="c",
        score_text="6-1 6-1",
    )
    pick = _pick(alt_match_id="m2", alt_player_id="c")
    eff, pending = resolve_singles_effective(pick, main, alt)
    assert pending is None
    assert eff and not eff.used_alt and eff.player_id == "a"


def test_opponent_change_flag():
    main = _match(
        player_b_id="b2",  # 对手已换成 b2
        winner_player_id="a",
        score_text="6-2 6-2",
        status="finished",
    )
    alt = _match(
        id="m2",
        player_a_id="c",
        player_b_id="d",
        winner_player_id="c",
        score_text="6-3 6-3",
    )
    pick = _pick(
        main_opponent_id="b",
        alt_match_id="m2",
        alt_player_id="c",
        use_alt_on_opponent_change=True,
    )
    eff, pending = resolve_singles_effective(pick, main, alt)
    assert pending is None
    assert eff and eff.used_alt


def test_walkover_to_opponent_uses_alt_when_present():
    main = _match(score_text="W/O", winner_player_id="b")
    alt = _match(
        id="m2",
        player_a_id="c",
        player_b_id="d",
        winner_player_id="c",
        score_text="6-4 6-4",
    )
    pick = _pick(alt_match_id="m2", alt_player_id="c")
    eff, _ = resolve_singles_effective(pick, main, alt)
    assert eff and eff.used_alt
