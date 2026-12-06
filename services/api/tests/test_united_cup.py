"""团体赛判定单测（联合杯 / 拉沃尔 / 戴维斯 / 比利简金）。"""

from __future__ import annotations

from datetime import date

from app.crawl.qiu_levels import parse_level_hint
from app.domain.season_total import ResultRow, classify_result, compute_season_total
from app.domain.united_cup import (
    filter_out_united_cup,
    is_bjk_cup,
    is_davis_cup,
    is_excluded_team_event,
    is_laver_cup,
    is_united_cup,
    should_include_in_main_circuit,
)


def test_is_united_cup_by_name_and_level():
    assert is_united_cup("United Cup", level="United Cup")
    assert is_united_cup("united cup 2026", name_zh="联合杯")
    assert is_united_cup("", name_zh="联合杯", city="Perth")
    assert not is_united_cup("Australian Open", level="GS")
    assert not is_united_cup("辛辛那提", level="1000")


def test_laver_cup_by_logo_draw_and_name():
    assert parse_level_hint("ATP-LVR.png") == "Laver Cup"
    assert parse_level_hint("ATP-queen.png") == "500"
    assert is_laver_cup("旧金山", level="Laver Cup")
    assert is_laver_cup("伦敦", external_id="29210-2026")
    assert is_laver_cup("", name_zh="拉沃尔杯")
    # 伦敦女王杯等正规 500 勿误伤
    assert not is_laver_cup("伦敦", level="500", external_id="129-2026")
    assert not is_laver_cup("Queens", name_zh="伦敦", level="500", external_id="20311-2025")


def test_davis_and_bjk_cup():
    assert is_davis_cup("GC 2025 Davis Cup Junior Finals")
    assert is_davis_cup("", name_zh="戴维斯杯")
    assert is_bjk_cup("Billie Jean King Cup Finals")
    assert is_bjk_cup("", name_zh="比利·简·金杯")
    assert is_excluded_team_event("Davis Cup Qualifiers")
    assert is_excluded_team_event("Billie Jean King Cup")


def test_main_circuit_excludes_team_cups():
    assert should_include_in_main_circuit("Australian Open", level="GS")
    assert not should_include_in_main_circuit("United Cup", name_zh="联合杯")
    assert not should_include_in_main_circuit("旧金山", external_id="29210-2025")
    assert not should_include_in_main_circuit("Davis Cup")


def test_filter_out_united_cup_objects():
    class E:
        def __init__(self, name, name_zh="", level="", external_id=""):
            self.name = name
            self.name_zh = name_zh
            self.city = ""
            self.level = level
            self.external_id = external_id

    rows = [
        E("United Cup", "联合杯", "United Cup"),
        E("旧金山", "旧金山", "500", "29210-2025"),
        E("Cincinnati", "辛辛那提", "1000"),
        E("Davis Cup", "戴维斯杯"),
    ]
    kept = filter_out_united_cup(rows)
    assert len(kept) == 1
    assert kept[0].name == "Cincinnati"


def test_season_total_excludes_united_cup_points():
    as_of = date(2026, 2, 1)
    results = [
        ResultRow(
            key="uc",
            points=999,
            tour="ATP",
            level="United Cup",
            name="United Cup",
            end_date=date(2026, 1, 10),
        ),
        ResultRow(
            key="ao",
            points=100,
            tour="ATP",
            level="GS",
            name="Australian Open",
            end_date=date(2026, 1, 26),
        ),
    ]
    assert classify_result(results[0]) == "united_cup"
    out = compute_season_total(results, as_of=as_of, gs_events=[], tour="ATP")
    assert out.total == 100
    assert all(c.key != "uc" for c in out.counted)
    assert any(c.reason == "united_cup_excluded" for c in out.dropped)
