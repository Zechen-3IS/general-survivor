"""首日玩家轮空：签表第一轮人数、澳网及以前全员不轮空。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.crawl.live_tennis_draw import parse_singles_matches
from app.domain.bye_ops import (
    apply_draw_bye_counts,
    count_first_round_byes,
    grant_singles_day1_byes,
    player_bye_quota,
    player_byes_enabled,
)
from app.models import CalendarSlot, Entry, Tournament, User

DATA = Path(__file__).resolve().parents[1] / "data"


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def _slot(db):
    slot = CalendarSlot(id="slot-bye", label="轮空周", note="", register_hint="")
    db.add(slot)
    return slot


def _tour(db, *, tid, name, start, end, bye_n=0, qual_bye_n=0):
    t = Tournament(
        id=tid,
        slot_id="slot-bye",
        name=name,
        tour="ATP",
        level="250",
        city="",
        surface="",
        capacity=32,
        status="upcoming",
        status_label="未开赛",
        start_date=start,
        end_date=end,
        days=5,
        bye_n=bye_n,
        qual_bye_n=qual_bye_n,
        doubles_bye_n=0,
        entry_count=0,
        candidate_capacity=24,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    return t


def _user_entry(db, tour, nick, *, draw="main"):
    u = User(openid=f"web:{nick}", nickname=nick, wallet=0, role="player")
    db.add(u)
    db.flush()
    e = Entry(
        id=f"e-{nick}",
        user_id=u.id,
        tournament_id=tour.id,
        draw=draw,
        status="alive",
        day_index=1,
    )
    db.add(e)
    db.flush()
    return e


def _m(round_abbr, a, b, *, qual=False, section="MS"):
    return SimpleNamespace(
        round_abbr=round_abbr,
        player_a_name=a,
        player_b_name=b,
        player_a_name_en=a,
        player_b_name_en=b,
        is_qualifying=qual,
        section=section,
    )


def test_count_first_round_byes_ignores_later_rounds():
    matches = [
        _m("R32", "甲", "轮空"),
        _m("R32", "乙", "丙"),
        _m("R16", "甲", "BYE"),
    ]
    assert count_first_round_byes(matches, qualifying=False) == 1


def test_count_qual_and_main_separately():
    matches = [
        _m("Q1", "甲", "轮空", qual=True, section="QS"),
        _m("Q1", "乙", "丙", qual=True, section="QS"),
        _m("R32", "丁", "戊"),
        _m("R32", "己", "庚"),
    ]
    assert count_first_round_byes(matches, qualifying=True) == 1
    assert count_first_round_byes(matches, qualifying=False) == 0


def test_ao_cached_draw_has_zero_main_byes():
    path = DATA / "_ao_draw_2026.html"
    if not path.is_file():
        return
    ms = parse_singles_matches(path.read_text(), draw_id="AO", section="MS")
    assert count_first_round_byes(ms, qualifying=False) == 0


def test_ao_and_earlier_events_disable_byes():
    db = _db()
    _slot(db)
    _tour(
        db,
        tid="sim-2027-atp-AO-2027",
        name="澳网",
        start=date(2027, 1, 18),
        end=date(2027, 1, 24),
    )
    brisbane = _tour(
        db,
        tid="t-brisbane",
        name="布里斯班",
        start=date(2027, 1, 2),
        end=date(2027, 1, 10),
        bye_n=4,
    )
    after = _tour(
        db,
        tid="t-montpellier",
        name="蒙彼利埃",
        start=date(2027, 2, 1),
        end=date(2027, 2, 7),
    )
    db.commit()
    assert player_byes_enabled(db, brisbane) is False
    assert player_byes_enabled(db, after) is True
    apply_draw_bye_counts(
        db,
        brisbane,
        singles=[_m("R32", "甲", "轮空"), _m("R32", "乙", "丙")],
    )
    assert brisbane.bye_n == 0
    apply_draw_bye_counts(
        db,
        after,
        singles=[_m("R32", "甲", "轮空"), _m("R32", "乙", "丙")],
    )
    assert after.bye_n == 1


def test_player_bye_quota_is_proportional():
    assert player_bye_quota(entrants=16, official_byes=8, draw_size=32) == 4
    assert player_bye_quota(entrants=32, official_byes=0, draw_size=32) == 0
    assert player_bye_quota(entrants=1, official_byes=1, draw_size=32) == 0


def test_grant_top_n_after_ao_only():
    db = _db()
    _slot(db)
    _tour(
        db,
        tid="sim-2027-atp-AO-2027",
        name="澳网",
        start=date(2027, 1, 18),
        end=date(2027, 1, 31),
    )
    early = _tour(
        db,
        tid="t-early",
        name="香港",
        start=date(2027, 1, 4),
        end=date(2027, 1, 10),
        bye_n=8,
    )
    late = _tour(
        db,
        tid="t-late",
        name="蒙彼利埃",
        start=date(2027, 2, 1),
        end=date(2027, 2, 7),
        bye_n=2,
        qual_bye_n=4,
    )
    late.main_draw_size = 32
    late.qual_draw_size = 16
    e1 = _user_entry(db, early, "early-a")
    mains = [_user_entry(db, late, f"late-main-{i}") for i in range(16)]
    quals = [_user_entry(db, late, f"late-qual-{i}", draw="qual") for i in range(8)]
    db.commit()
    assert grant_singles_day1_byes(db, early.id, rank_hint={e1.id: 1}) == 0
    db.refresh(e1)
    assert e1.has_day1_bye is False
    hint = {e.id: i + 1 for i, e in enumerate(mains + quals)}
    granted = grant_singles_day1_byes(db, late.id, rank_hint=hint)
    assert granted == 3
    db.refresh(mains[0])
    db.refresh(mains[1])
    db.refresh(quals[0])
    db.refresh(quals[1])
    db.refresh(quals[2])
    assert mains[0].has_day1_bye is True
    assert mains[1].has_day1_bye is False
    assert quals[0].has_day1_bye is True
    assert quals[1].has_day1_bye is True
    assert quals[2].has_day1_bye is False
