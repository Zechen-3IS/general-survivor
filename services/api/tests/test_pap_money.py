"""丘网 PAP 奖金：原币折美元并向下取整。"""

from pathlib import Path

from app.crawl.live_tennis_pap import (
    FX_TO_USD,
    _parse_pap_chunk,
    money_to_usd,
)

DATA = Path(__file__).resolve().parents[1] / "data"


def test_usd_unchanged():
    assert money_to_usd("$1151380") == 1151380
    assert money_to_usd("US$100") == 100


def test_eur_to_usd_floor():
    assert FX_TO_USD["EUR"] == 1.10
    assert money_to_usd("€2800000") == 3080000
    assert money_to_usd("€1007165") == 1107881
    assert money_to_usd("&euro;100") == 110


def test_gbp_fullwidth_and_ascii():
    assert money_to_usd("￡3600000") == 4572000
    assert money_to_usd("£3600000") == 4572000


def test_aud_not_treated_as_usd():
    assert money_to_usd("A$4150000") == 2739000


def test_parse_cached_html_currencies():
    ao = DATA / "_ao_draw_2026.html"
    dubai = DATA / "_dubai_draw_2026.html"
    if ao.is_file():
        sections = _parse_pap_chunk(ao.read_text(encoding="utf-8", errors="ignore"))
        w = next(x for x in sections["男单"] if x.round == "W")
        assert w.prize == 2739000
    if dubai.is_file():
        sections = _parse_pap_chunk(dubai.read_text(encoding="utf-8", errors="ignore"))
        w = next(x for x in sections["男单"] if x.round == "W")
        assert w.prize == 619160
