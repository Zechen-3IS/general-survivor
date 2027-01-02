"""开赛前定时盯签表：未公布不写库，公布后才换成真实对阵。"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from app.domain.live_sync import qiu_match_is_ready, tournament_in_draw_watch


def _t(**kw):
    defaults = {
        "id": "sim-2027-atp-20339-2027",
        "start_date": date(2027, 1, 4),
        "end_date": date(2027, 1, 10),
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_draw_watch_starts_five_days_before_main_week():
    today = date(2026, 12, 31)
    assert tournament_in_draw_watch(_t(), today=today) is True
    assert tournament_in_draw_watch(_t(start_date=date(2027, 1, 11), end_date=date(2027, 1, 17)), today=today) is False
    assert tournament_in_draw_watch(_t(start_date=date(2027, 1, 11), end_date=date(2027, 1, 17)), today=date(2027, 1, 6)) is True
    assert tournament_in_draw_watch(_t(start_date=date(2027, 2, 1), end_date=date(2027, 2, 7)), today=today) is False
    assert tournament_in_draw_watch(_t(id="t-toronto-1000"), today=today) is False
    assert tournament_in_draw_watch(_t(), today=date(2027, 1, 4) - timedelta(days=6)) is False


def test_qiu_placeholder_draw_is_not_ready():
    assert qiu_match_is_ready(SimpleNamespace(player_a_name="即将开始", player_b_name="辛纳")) is False
    assert qiu_match_is_ready(SimpleNamespace(player_a_name="", player_b_name="")) is False
    assert qiu_match_is_ready(SimpleNamespace(player_a_name="模拟甲", player_b_name="模拟丙")) is False
    assert (
        qiu_match_is_ready(SimpleNamespace(player_a_name="德约科维奇", player_b_name="阿尔卡拉斯"))
        is True
    )
    assert tournament_in_draw_watch(_t(), today=date(2027, 1, 4) - timedelta(days=5)) is True
