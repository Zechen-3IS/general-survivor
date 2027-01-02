"""丘网横签表解析单测（用本地缓存 HTML，不访问外网）。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from datetime import date

from app.crawl.live_tennis_draw import (
    _remap_qualifying_rounds,
    apply_qiu_local_dates,
    parse_doubles_matches,
    parse_qiu_schedule,
    parse_singles_matches,
)
from app.crawl.live_tennis_draw import QiuMatch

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


def test_parse_dubai_md_doubles():
    path = DATA / "_dubai_draw_2026.html"
    if not path.is_file():
        return
    md = parse_doubles_matches(path.read_text(), draw_id="20495", section="MD")
    by = Counter(m.round_abbr for m in md)
    assert by["R16"] == 8
    assert by["F"] == 1
    assert all(m.discipline == "doubles" for m in md)
    r16 = [m for m in md if m.round_abbr == "R16"][0]
    assert r16.player_a2_id and r16.player_b2_id
    assert "+" in (r16.team_a_id or "")
    assert r16.team_a_id != r16.team_b_id
    final = [m for m in md if m.round_abbr == "F"][0]
    assert final.status == "finished"
    assert final.winner_team_id in (final.team_a_id, final.team_b_id)
    assert "海利厄瓦拉" in (final.player_a_name, final.player_b_name) or "阿雷瓦洛" in (
        final.player_a_name,
        final.player_b_name,
    )


def test_parse_ao_wd_doubles():
    path = DATA / "_ao_draw_2026.html"
    if not path.is_file():
        return
    wd = parse_doubles_matches(path.read_text(), draw_id="AO", section="WD")
    by = Counter(m.round_abbr for m in wd)
    assert by["R64"] == 32
    assert by["F"] == 1
    final = [m for m in wd if m.round_abbr == "F"][0]
    assert final.player_a2_name and final.player_b2_name
    assert final.winner_team_id
    assert "西尼亚科娃" in (
        final.player_a_name,
        final.player_b_name,
        final.player_a2_name,
        final.player_b2_name,
    ) or final.status == "finished"


def test_parse_qiu_schedule_uses_venue_local_date():
    html = """
    <div class=cResultTourInfoDate data-date="2027-01-02">2027-01-02</div>
    <div class="cResultMatch" match-id="RS009">
        <div class=cResultMatchTime>1798848000</div>
        <div class=cResultMatchRound>Q2</div>
        <div class=cResultMatchGender>女单</div>
        <div onclick="open_stat(&quot;30800&quot;,&quot;wta&quot;,&quot;RS009&quot;,&quot;2027&quot;,&quot;326653&quot;,&quot;328631&quot;,&quot;盖德基&quot;,&quot;诺哈-阿库古&quot;)"></div>
        <span>奥利维娅·盖德基</span>
        <span>努玛·诺哈-阿库古</span>
    </div>
    """
    rows = parse_qiu_schedule(html)
    assert len(rows) == 1
    assert rows[0]["date"] == date(2027, 1, 2)
    assert rows[0]["unix"] == 1798848000
    m = QiuMatch(
        competition_id="x",
        round_abbr="Q2",
        player_a_id="qiu-326653",
        player_a_name="盖德基",
        player_a_name_en="",
        player_b_id="qiu-328631",
        player_b_name="诺哈-阿库古",
        player_b_name_en="",
        winner_player_id=None,
        score_text="",
        status="scheduled",
        slot=0,
        section="PS",
        draw_id="30800",
        start_at_unix=1798848000,
    )
    apply_qiu_local_dates(
        [m],
        draw_id="30800",
        year=2027,
        tour="WTA",
        city="布里斯班",
        schedule_html=html,
    )
    assert m.match_date == date(2027, 1, 2)
    finished = QiuMatch(
        competition_id="y",
        round_abbr="Q1",
        player_a_id="qiu-317790",
        player_a_name="萨斯诺维奇",
        player_a_name_en="",
        player_b_id="qiu-321179",
        player_b_name="英格利斯",
        player_b_name_en="",
        winner_player_id=None,
        score_text="",
        status="finished",
        slot=1,
        section="PS",
        draw_id="30800",
        start_at_unix=None,
    )
    html_q1 = """
    <div class=cResultTourInfoDate data-date="2027-01-01">2027-01-01</div>
    <div class="cResultMatch" match-id="RS022">
        <div class=cResultMatchTime>1798762200</div>
        <div class=cResultMatchRound>Q1</div>
        <div class=cResultMatchGender>女单</div>
        <div onclick="open_stat(&quot;30800&quot;,&quot;wta&quot;,&quot;RS022&quot;,&quot;2027&quot;,&quot;317790&quot;,&quot;321179&quot;,&quot;萨斯诺维奇&quot;,&quot;英格利斯&quot;)"></div>
        <span>阿莱雅克珊德拉·萨斯诺维奇</span>
        <span>麦迪森·英格利斯</span>
    </div>
    """
    apply_qiu_local_dates(
        [finished],
        draw_id="30800",
        year=2027,
        tour="WTA",
        city="布里斯班",
        schedule_html=html_q1,
    )
    assert finished.match_date == date(2027, 1, 1)
    assert finished.start_at_unix == 1798762200
