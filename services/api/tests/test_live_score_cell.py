"""丘网比分单元格：时间戳场地 vs 网球比分。"""

from types import SimpleNamespace

from app.crawl.live_tennis_draw import (
    classify_score_cell,
    format_qiu_score,
    is_placeholder_name,
    resolve_live_status,
)
from app.domain.live_sync import current_round_matches


def test_schedule_cell_is_not_a_score():
    raw = "1787158800&nbsp;P&G STADIUM COURT"
    meta = classify_score_cell(raw)
    assert meta["kind"] == "schedule"
    assert meta["unix"] == 1787158800
    assert "STADIUM" in meta["court"]
    assert meta["score"] == ""


def test_compact_tennis_score():
    meta = classify_score_cell("76(4) 76(6)")
    assert meta["kind"] == "score"
    assert format_qiu_score(meta["score"]) == "7-6(4) 7-6(6)"
    meta2 = classify_score_cell("62 61")
    assert format_qiu_score(meta2["score"]) == "6-2 6-1"


def test_status_schedule_before_start():
    assert (
        resolve_live_status(
            winner_id=None, tennis_score="", start_unix=3_000_000_000, now_ts=1_700_000_000
        )
        == "scheduled"
    )
    assert (
        resolve_live_status(
            winner_id=None, tennis_score="", start_unix=1_000, now_ts=2_000
        )
        == "scheduled"
    )
    assert (
        resolve_live_status(winner_id="qiu-X", tennis_score="6-2 6-1", start_unix=None)
        == "finished"
    )
    assert (
        resolve_live_status(winner_id=None, tennis_score="6-2 3-2", start_unix=None)
        == "in_progress"
    )


def test_live_note_is_scoreboard_moved():
    meta = classify_score_cell("比赛中")
    assert meta["kind"] == "live"
    assert meta["score"] == "比赛中"
    assert (
        resolve_live_status(winner_id=None, tennis_score="比赛中", start_unix=None)
        == "in_progress"
    )


def test_placeholder_names():
    assert is_placeholder_name("即将开始")
    assert is_placeholder_name("进行中")
    assert not is_placeholder_name("辛纳")


def _m(**kw):
    defaults = {
        "id": "m",
        "day_index": 1,
        "status": "scheduled",
        "start_at_ms": 0,
        "player_a_name": "A",
        "player_b_name": "B",
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_current_round_stays_on_earliest_unfinished():
    days = [
        SimpleNamespace(t=8, round_label="R32"),
        SimpleNamespace(t=9, round_label="R16"),
    ]
    matches = [
        _m(id="r32", day_index=8, status="scheduled", start_at_ms=1),
        _m(id="r16a", day_index=9, status="scheduled", start_at_ms=100),
        _m(id="r16b", day_index=9, status="scheduled", start_at_ms=200),
        _m(
            id="junk",
            day_index=8,
            status="scheduled",
            player_a_name="即将开始",
            player_b_name="进行中",
        ),
    ]
    slate, day = current_round_matches(matches, days)
    assert day.round_label == "R32"
    assert {m.id for m in slate} == {"r32"}


def test_current_round_advances_when_prior_finished():
    days = [
        SimpleNamespace(t=8, round_label="R32"),
        SimpleNamespace(t=9, round_label="R16"),
        SimpleNamespace(t=10, round_label="R16"),
    ]
    matches = [
        _m(id="r32", day_index=8, status="finished", start_at_ms=1),
        _m(id="r16a", day_index=9, status="scheduled", start_at_ms=100),
        _m(id="r16b", day_index=10, status="scheduled", start_at_ms=200),
    ]
    slate, day = current_round_matches(matches, days)
    assert day.round_label == "R16"
    assert {m.id for m in slate} == {"r16a"}
