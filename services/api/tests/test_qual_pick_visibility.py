"""资格赛签表可见、选人仅限资格赛选手。"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.entry_ops import admin_register_user
from app.domain.live_sync import (
    current_round_matches,
    current_round_matches_for_draw,
    is_displayable_match,
)
from app.domain.live_sync import pick_date_label
from app.domain.match_schedule import (
    entry_can_pick_match,
    filter_pick_matches_for_draw,
    infer_match_round_label,
    is_qual_match_row,
)
from app.models import CalendarSlot, Entry, Match, Tournament, TournamentDay, User
from app.routers.picks import _entry_pick_slate


def _m(**kw):
    defaults = {
        "id": "m",
        "day_index": 1,
        "status": "scheduled",
        "start_at_ms": 0,
        "player_a_name": "A",
        "player_b_name": "B",
        "start_hint": "",
        "discipline": "singles",
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_sim_draw_is_not_displayable():
    sim = _m(
        id="sim-m1",
        source="sim",
        player_a_name="模拟甲",
        player_b_name="模拟丙",
    )
    real = _m(id="q1", source="live_tennis", player_a_name="辛纳", player_b_name="阿尔卡拉斯")
    assert is_displayable_match(sim) is False
    assert is_displayable_match(real) is True
    days = [SimpleNamespace(t=1, round_label="D1")]
    slate, _day = current_round_matches([sim], days)
    assert slate == []
    slate, _day = current_round_matches([sim, real], days)
    assert {m.id for m in slate} == {"q1"}


def test_unfinished_qual_is_current_display_round():
    days = [
        SimpleNamespace(t=1, round_label="Q1"),
        SimpleNamespace(t=2, round_label="R32"),
    ]
    matches = [
        _m(id="q1", day_index=1, start_hint="资格赛第一轮"),
        _m(id="r32", day_index=2, start_hint="第一轮"),
    ]
    slate, day = current_round_matches(matches, days)
    assert day.round_label == "Q1"
    assert {m.id for m in slate} == {"q1"}


def test_main_player_pool_skips_unfinished_qual():
    days = [
        SimpleNamespace(t=1, round_label="Q1"),
        SimpleNamespace(t=2, round_label="R32"),
    ]
    matches = [
        _m(id="q1", day_index=1, start_hint="资格赛第一轮"),
        _m(id="r32", day_index=2, start_hint="第一轮"),
    ]
    slate, day = current_round_matches_for_draw(matches, days, entry_draw="main")
    assert day.round_label == "R32"
    assert {m.id for m in slate} == {"r32"}
    q_slate, q_day = current_round_matches_for_draw(matches, days, entry_draw="qual")
    assert q_day.round_label == "Q1"
    assert {m.id for m in q_slate} == {"q1"}


def test_only_qual_draw_can_pick_qual_match():
    q = _m(id="q1", start_hint="资格赛第一轮")
    main = _m(id="r32", day_index=2, start_hint="第一轮")
    assert entry_can_pick_match("qual", q, day_is_qual=True) is True
    assert entry_can_pick_match("main", q, day_is_qual=True) is False
    assert filter_pick_matches_for_draw([q], entry_draw="main", day_is_qual=True) == []
    assert entry_can_pick_match("main", main, day_is_qual=False) is True
    assert entry_can_pick_match("qual", main, day_is_qual=False) is True


def test_main_entry_cannot_pick_during_qual_day():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=4)
    with Session(engine) as db:
        slot = CalendarSlot(id="slot-q", label="资格赛周", note="", register_hint="")
        db.add(slot)
        t = Tournament(
            id="t-qual-pick",
            slot_id=slot.id,
            name="资格赛站",
            tour="WTA",
            level="250",
            city="",
            surface="",
            capacity=32,
            status="upcoming",
            status_label="未开赛",
            start_date=start,
            end_date=start + timedelta(days=6),
            days=2,
            bye_n=0,
            entry_count=0,
            candidate_capacity=24,
            blurb="",
            score_ladder_json="[]",
            prize_ladder_json="[]",
        )
        peer = Tournament(
            id="t-qual-pick-b",
            slot_id=slot.id,
            name="资格赛站乙",
            tour="WTA",
            level="250",
            city="",
            surface="",
            capacity=32,
            status="upcoming",
            status_label="未开赛",
            start_date=start,
            end_date=start + timedelta(days=6),
            days=2,
            bye_n=0,
            entry_count=0,
            candidate_capacity=24,
            blurb="",
            score_ladder_json="[]",
            prize_ladder_json="[]",
        )
        db.add_all([t, peer])
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=start,
                round_label="Q1",
                s_points=1,
                p_prize=1,
                note="",
            )
        )
        db.add(
            Match(
                id="t-qual-pick-q1",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="scheduled",
                start_hint="资格赛第一轮",
                player_a_id="a",
                player_a_name="A",
                player_b_id="b",
                player_b_name="B",
                source="live_tennis",
            )
        )
        main_user = User(openid="web:main-q", nickname="main-q", wallet=0)
        qual_user = User(openid="web:qual-q", nickname="qual-q", wallet=0)
        db.add_all([main_user, qual_user])
        db.commit()
        db.refresh(main_user)
        db.refresh(qual_user)
        admin_register_user(db, user_id=main_user.id, tournament_id=t.id)
        admin_register_user(db, user_id=qual_user.id, tournament_id=t.id)
        main_entry = db.query(Entry).filter(Entry.user_id == main_user.id).one()
        qual_entry = db.query(Entry).filter(Entry.user_id == qual_user.id).one()
        main_entry.draw = "main"
        main_entry.day_index = 2
        qual_entry.draw = "qual"
        qual_entry.day_index = 1
        db.commit()
        days = list(db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id))
        matches = list(db.query(Match).filter(Match.tournament_id == t.id))
        main_slate, _, _, main_can, main_reason = _entry_pick_slate(
            main_entry, t, matches, days
        )
        qual_slate, _, _, qual_can, _ = _entry_pick_slate(qual_entry, t, matches, days)
        assert main_can is False
        assert main_slate == []
        assert "资格赛" in main_reason
        assert qual_can is True
        assert len(qual_slate) == 1


def test_mixed_day_keeps_qual_and_main_picks_apart():
    """同一天既有资格赛又有正赛时，资格赛选手不能看到正赛场次。"""
    from app.domain.match_schedule import matches_for_entry_on_day
    from app.domain.settlement import _entry_day_pick_matches

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    start = date.today() + timedelta(days=3)
    with Session(engine) as db:
        slot = CalendarSlot(id="slot-mix", label="混排周", note="", register_hint="")
        db.add(slot)
        t = Tournament(
            id="t-mix-qual",
            slot_id=slot.id,
            name="混排站",
            tour="ATP",
            level="250",
            city="",
            surface="",
            capacity=32,
            status="upcoming",
            status_label="未开赛",
            start_date=start,
            end_date=start + timedelta(days=6),
            days=1,
            bye_n=0,
            entry_count=0,
            candidate_capacity=32,
            blurb="",
            score_ladder_json="[]",
            prize_ladder_json="[]",
        )
        peer = Tournament(
            id="t-mix-qual-b",
            slot_id=slot.id,
            name="混排站乙",
            tour="ATP",
            level="250",
            city="",
            surface="",
            capacity=32,
            status="upcoming",
            status_label="未开赛",
            start_date=start,
            end_date=start + timedelta(days=6),
            days=1,
            bye_n=0,
            entry_count=0,
            candidate_capacity=32,
            blurb="",
            score_ladder_json="[]",
            prize_ladder_json="[]",
        )
        db.add_all([t, peer])
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=start,
                round_label="R32",
                s_points=3,
                p_prize=1,
                note="",
            )
        )
        db.add_all(
            [
                Match(
                    id="t-mix-qual-QS-Q1-0",
                    tournament_id=t.id,
                    day_index=1,
                    court="",
                    status="scheduled",
                    start_hint="资格赛第一轮",
                    player_a_id="qa",
                    player_a_name="资格甲",
                    player_b_id="qb",
                    player_b_name="资格乙",
                    source="live_tennis",
                    discipline="singles",
                ),
                Match(
                    id="t-mix-qual-MS-R32-0",
                    tournament_id=t.id,
                    day_index=1,
                    court="",
                    status="scheduled",
                    start_hint="第一轮",
                    player_a_id="ma",
                    player_a_name="正赛甲",
                    player_b_id="mb",
                    player_b_name="正赛乙",
                    source="live_tennis",
                    discipline="singles",
                ),
            ]
        )
        main_user = User(openid="web:mix-main", nickname="mix-main", wallet=0)
        qual_user = User(openid="web:mix-qual", nickname="mix-qual", wallet=0)
        db.add_all([main_user, qual_user])
        db.commit()
        db.refresh(main_user)
        db.refresh(qual_user)
        admin_register_user(db, user_id=main_user.id, tournament_id=t.id)
        admin_register_user(db, user_id=qual_user.id, tournament_id=t.id)
        main_entry = db.query(Entry).filter(Entry.user_id == main_user.id).one()
        qual_entry = db.query(Entry).filter(Entry.user_id == qual_user.id).one()
        main_entry.draw = "main"
        main_entry.day_index = 1
        qual_entry.draw = "qual"
        qual_entry.day_index = 1
        db.commit()
        days = list(db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id))
        matches = list(db.query(Match).filter(Match.tournament_id == t.id))
        main_slate, _, _, main_can, main_reason = _entry_pick_slate(
            main_entry, t, matches, days
        )
        qual_slate, _, _, qual_can, _ = _entry_pick_slate(qual_entry, t, matches, days)
        assert main_can is False
        assert main_slate == []
        assert "资格赛" in main_reason
        assert qual_can is True
        assert {m.id for m in qual_slate} == {"t-mix-qual-QS-Q1-0"}
        assert {m.id for m in matches_for_entry_on_day(matches, entry_draw="qual", day_index=1)} == {
            "t-mix-qual-QS-Q1-0"
        }
        assert {m.id for m in _entry_day_pick_matches(db, qual_entry, 1)} == {"t-mix-qual-QS-Q1-0"}
        assert {m.id for m in _entry_day_pick_matches(db, main_entry, 1)} == {"t-mix-qual-MS-R32-0"}


def test_qual_round_and_date_labels():
    q = _m(id="x-QS-Q1-0", start_hint="资格赛第一轮", start_at_ms=1798848000000)
    wta = _m(id="x-PS-Q2-0", start_hint="Q2")
    main = _m(id="x-MS-R32-0", start_hint="第一轮")
    assert is_qual_match_row(q) is True
    assert is_qual_match_row(wta) is True
    assert is_qual_match_row(main) is False
    assert infer_match_round_label(q, "R32") == "Q1"
    assert infer_match_round_label(wta, "R32") == "Q2"
    assert infer_match_round_label(main, "R32") == "R32"
    label, iso = pick_date_label([q])
    assert label == "1月2日"
    assert iso == "2027-01-02"
