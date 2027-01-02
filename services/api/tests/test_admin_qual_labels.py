"""管理台场次与日期标签：资格赛 / 正赛分开。"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.routers.admin import _annotate_day_timeline, admin_match_dict


def _m(**kw):
    defaults = {
        "id": "m",
        "day_index": 1,
        "court": "",
        "status": "scheduled",
        "start_hint": "",
        "score_text": "",
        "player_a_id": "a",
        "player_a_name": "甲",
        "player_a_rank": 1,
        "player_b_id": "b",
        "player_b_name": "乙",
        "player_b_rank": 2,
        "player_a2_id": None,
        "player_a2_name": None,
        "player_b2_id": None,
        "player_b2_name": None,
        "winner_player_id": None,
        "source": "live_tennis",
        "discipline": "singles",
        "start_at_ms": 0,
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_admin_match_dict_marks_qual_and_date():
    q = _m(
        id="t-QS-Q1-0",
        start_hint="资格赛第一轮",
        start_at_ms=1798848000000,
    )
    main = _m(id="t-MS-R32-0", start_hint="第一轮")
    day = SimpleNamespace(round_label="R32", local_date=date(2027, 1, 4))
    q_row = admin_match_dict(q, day)
    main_row = admin_match_dict(main, day)
    assert q_row["isQualifying"] is True
    assert q_row["drawLabel"] == "资格赛"
    assert q_row["roundLabel"] == "Q1"
    assert q_row["dateLabel"] == "1月2日"
    assert main_row["isQualifying"] is False
    assert main_row["drawLabel"] == "正赛"
    assert main_row["roundLabel"] == "R32"
    assert main_row["dateLabel"] == "1月4日"
    doubles = _m(id="t-WD-R16-0", start_hint="R16", discipline="doubles")
    qday = SimpleNamespace(round_label="Q1", local_date=date(2027, 1, 4))
    d_row = admin_match_dict(doubles, qday)
    assert d_row["drawLabel"] == "正赛"
    assert d_row["disciplineLabel"] == "双打"
    assert d_row["roundLabel"] == "R16"


def test_annotate_mixed_day_timeline():
    timeline = [
        {"t": 1, "roundLabel": "R32", "isQualifying": False},
        {"t": 2, "roundLabel": "R32", "isQualifying": False},
    ]
    matches = [
        _m(id="t-QS-Q1-0", day_index=1, start_hint="资格赛第一轮"),
        _m(id="t-MS-R32-0", day_index=1, start_hint="第一轮"),
        _m(id="t-MS-R32-2", day_index=2, start_hint="第一轮"),
    ]
    rows = _annotate_day_timeline(timeline, matches)
    assert rows[0]["drawKind"] == "mixed"
    assert rows[0]["drawLabel"] == "资格赛+正赛"
    assert rows[0]["qualMatchCount"] == 1
    assert rows[0]["mainMatchCount"] == 1
    assert rows[1]["drawKind"] == "main"
    assert rows[1]["drawLabel"] == "正赛"
