"""丘网横签表解析单测（用本地缓存 HTML，不访问外网）。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from app.crawl.live_tennis_draw import _remap_qualifying_rounds, parse_singles_matches

DATA = Path(__file__).resolve().parents[1] / "data"


def test_parse_ao_ms_from_cache():
    path = DATA / "_ao_draw_2026.html"
    if not path.is_file():
        return
    ms = parse_singles_matches(path.read_text(), draw_id="AO", section="MS")
    by = Counter(m.round_abbr for m in ms)
    assert by["R128"] == 64
    assert by["R64"] == 32
    assert by["R32"] == 16
    assert by["R16"] == 8
    assert by["QF"] == 4
    assert by["SF"] == 2
    assert by["F"] == 1
    final = [m for m in ms if m.round_abbr == "F"][0]
    assert final.winner_player_id == final.player_a_id or final.winner_player_id == final.player_b_id
    assert "阿尔卡拉斯" in (final.player_a_name, final.player_b_name)
    assert final.status == "finished"


def test_parse_ao_ws_from_cache():
    path = DATA / "_ao_draw_2026.html"
    if not path.is_file():
        return
    ms = parse_singles_matches(path.read_text(), draw_id="AO", section="WS")
    by = Counter(m.round_abbr for m in ms)
    assert by["F"] == 1
    assert sum(by.values()) == 127
    final = [m for m in ms if m.round_abbr == "F"][0]
    assert final.status == "finished"
    winner_name = (
        final.player_a_name
        if final.winner_player_id == final.player_a_id
        else final.player_b_name
    )
    assert "雷巴金娜" in winner_name


def test_parse_ao_qs_remapped():
    path = DATA / "_ao_draw_2026.html"
    if not path.is_file():
        return
    ms = parse_singles_matches(path.read_text(), draw_id="AO", section="QS")
    ms = _remap_qualifying_rounds(ms)
    by = Counter(m.round_abbr for m in ms)
    assert by["Q1"] == 64
    assert by["Q2"] == 32
    assert by["Q3"] == 16
    assert all(m.is_qualifying for m in ms)


def test_parse_dubai_ms_from_cache():
    path = DATA / "_dubai_draw_2026.html"
    if not path.is_file():
        return
    ms = parse_singles_matches(path.read_text(), draw_id="20495", section="MS")
    by = Counter(m.round_abbr for m in ms)
    assert by["R32"] == 16
    assert by["F"] == 1
    final = [m for m in ms if m.round_abbr == "F"][0]
    assert "梅德韦杰夫" in (
        final.player_a_name
        if final.winner_player_id == final.player_a_id
        else final.player_b_name
    )


def test_parse_dubai_qs_remapped():
    path = DATA / "_dubai_draw_2026.html"
    if not path.is_file():
        return
    ms = parse_singles_matches(path.read_text(), draw_id="20495", section="QS")
    ms = _remap_qualifying_rounds(ms)
    by = Counter(m.round_abbr for m in ms)
    assert by["Q1"] == 8
    assert by["Q2"] == 4
    assert sum(by.values()) == 12
