"""单打选人段与当地赛程日期：当前段按轮次切，日期仍取比赛地日历。"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.domain.live_sync import current_round_matches
from app.domain.play_day import align_calendar_days, match_play_date, qiu_play_date
from app.domain.tournament_replay import _assign_day_indices, _assign_doubles_day_indices
from app.models import (
    CalendarSlot,
    DailyPick,
    DayResult,
    Entry,
    Match,
    Tournament,
    TournamentDay,
    User,
)


VENUE = ZoneInfo("Australia/Brisbane")
CN = ZoneInfo("Asia/Shanghai")


def _ms(year: int, month: int, day: int, hour: int = 12) -> int:
    dt = datetime(year, month, day, hour, 0, tzinfo=VENUE)
    return int(dt.timestamp() * 1000)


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
        "source": "live_tennis",
        "venue_tz": VENUE,
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_match_play_date_ignores_sort_keys():
    assert match_play_date(_m(start_at_ms=1)) is None
    assert match_play_date(_m(start_at_ms=_ms(2027, 1, 2))).isoformat() == "2027-01-02"


def test_match_play_date_uses_venue_calendar_not_china():
    # 布里斯班 1月2日 01:10 = 中国 1月1日 23:10，应按当地日历算 1月2日
    start = datetime(2027, 1, 2, 1, 10, tzinfo=VENUE)
    ms = int(start.timestamp() * 1000)
    assert start.astimezone(CN).date().isoformat() == "2027-01-01"
    assert match_play_date(_m(start_at_ms=ms)).isoformat() == "2027-01-02"
    qiu = SimpleNamespace(
        start_at_unix=int(start.timestamp()),
        match_date=None,
        venue_tz=VENUE,
    )
    assert qiu_play_date(qiu).isoformat() == "2027-01-02"


def test_same_round_two_calendar_days_are_separate_slates():
    days = [
        SimpleNamespace(t=9, round_label="R16", local_date=date(2027, 1, 8)),
        SimpleNamespace(t=10, round_label="R16", local_date=date(2027, 1, 9)),
    ]
    matches = [
        _m(id="r16a", day_index=9, start_at_ms=_ms(2027, 1, 8)),
        _m(id="r16b", day_index=10, start_at_ms=_ms(2027, 1, 9)),
    ]
    slate, day = current_round_matches(matches, days)
    assert {m.id for m in slate} == {"r16a"}
    assert day.t == 9


def test_undated_slate_stays_on_single_day_index():
    days = [
        SimpleNamespace(t=1, round_label="R32", local_date=date(2027, 1, 4)),
        SimpleNamespace(t=2, round_label="R32", local_date=date(2027, 1, 5)),
    ]
    matches = [
        _m(id="a", day_index=1),
        _m(id="b", day_index=2),
    ]
    slate, day = current_round_matches(matches, days)
    assert {m.id for m in slate} == {"a"}
    assert day.t == 1


def test_dated_slate_uses_play_date_even_if_day_index_differs():
    days = [
        SimpleNamespace(t=1, round_label="Q2", local_date=date(2027, 1, 6)),
        SimpleNamespace(t=2, round_label="Q2", local_date=date(2027, 1, 7)),
    ]
    matches = [
        _m(id="q2a", day_index=1, start_hint="Q2", start_at_ms=_ms(2027, 1, 2, 11)),
        _m(id="q2b", day_index=2, start_hint="Q2", start_at_ms=_ms(2027, 1, 2, 18)),
        _m(id="q2c", day_index=2, start_hint="Q2", start_at_ms=_ms(2027, 1, 3, 11)),
    ]
    slate, _day = current_round_matches(matches, days)
    assert {m.id for m in slate} == {"q2a"}


def test_assign_day_indices_prefers_play_date():
    days = [
        SimpleNamespace(t=1, round_label="Q1", local_date=date(2027, 1, 2)),
        SimpleNamespace(t=2, round_label="R32", local_date=date(2027, 1, 4)),
        SimpleNamespace(t=3, round_label="R32", local_date=date(2027, 1, 5)),
    ]
    q1 = SimpleNamespace(
        competition_id="q1",
        round_abbr="Q1",
        slot=0,
        is_qualifying=True,
        start_at_unix=int(_ms(2027, 1, 2) / 1000),
        match_date=date(2027, 1, 2),
    )
    r32 = SimpleNamespace(
        competition_id="r32",
        round_abbr="R32",
        slot=0,
        is_qualifying=False,
        start_at_unix=int(_ms(2027, 1, 5) / 1000),
        match_date=date(2027, 1, 5),
    )
    out = _assign_day_indices(days, [q1, r32])
    assert out["q1"] == 1
    assert out["r32"] == 2
    assert qiu_play_date(r32) == date(2027, 1, 5)


def test_assign_doubles_by_round_not_play_date():
    a = SimpleNamespace(
        competition_id="t-qiu-1-MD-R16-0",
        round_abbr="R16",
        slot=0,
        start_at_unix=int(_ms(2027, 1, 4) / 1000),
        match_date=date(2027, 1, 4),
        player_a_name="A",
        player_b_name="B",
    )
    b = SimpleNamespace(
        competition_id="t-qiu-1-MD-R16-2",
        round_abbr="R16",
        slot=2,
        start_at_unix=int(_ms(2027, 1, 5) / 1000),
        match_date=date(2027, 1, 5),
        player_a_name="C",
        player_b_name="D",
    )
    out = _assign_doubles_day_indices([a, b])
    assert out["t-qiu-1-MD-R16-0"] == 1
    assert out["t-qiu-1-MD-R16-2"] == 1


def _tour(db: Session, tid: str = "t-cal") -> Tournament:
    slot = CalendarSlot(id="slot-cal", label="周", note="", register_hint="")
    db.add(slot)
    t = Tournament(
        id=tid,
        slot_id=slot.id,
        name="日历站",
        tour="ATP",
        level="250",
        city="布里斯班",
        surface="",
        capacity=32,
        status="open",
        status_label="进行中",
        start_date=date(2027, 1, 4),
        end_date=date(2027, 1, 10),
        days=2,
        bye_n=0,
        entry_count=0,
        candidate_capacity=32,
        blurb="",
        score_ladder_json="[]",
        prize_ladder_json="[]",
    )
    db.add(t)
    db.flush()
    return t


def test_align_inserts_missing_qual_day_and_keeps_pick():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = _tour(db)
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=date(2027, 1, 4),
                round_label="R32",
                s_points=3,
                p_prize=1,
                note="",
            )
        )
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=2,
                local_date=date(2027, 1, 5),
                round_label="R32",
                s_points=6,
                p_prize=2,
                note="",
            )
        )
        db.add(
            Match(
                id="q1",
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
                start_at_ms=_ms(2027, 1, 2),
            )
        )
        db.add(
            Match(
                id="r32",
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
            )
        )
        user = User(openid="web:cal-q", nickname="cal-q", wallet=0)
        db.add(user)
        db.flush()
        entry = Entry(
            id="e-cal-q",
            user_id=user.id,
            tournament_id=t.id,
            draw="qual",
            status="alive",
            day_index=1,
        )
        db.add(entry)
        db.flush()
        db.add(
            DailyPick(
                entry_id=entry.id,
                day_index=1,
                main_match_id="q1",
                main_player_id="qa",
            )
        )
        db.commit()
        align_calendar_days(db, t.id)
        db.commit()
        days = list(db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id))
        q_day = next(d for d in days if d.round_label == "Q1")
        assert q_day.t == 1
        q_match = db.get(Match, "q1")
        r_match = db.get(Match, "r32")
        entry = db.get(Entry, "e-cal-q")
        pick = db.query(DailyPick).filter(DailyPick.entry_id == entry.id).one()
        assert q_match.day_index == q_day.t
        assert q_day.local_date == date(2027, 1, 2)
        assert r_match.day_index != q_match.day_index
        assert pick.day_index == q_match.day_index
        assert entry.day_index == q_match.day_index


def test_align_splits_one_day_into_two_play_dates():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = _tour(db, "t-split")
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=date(2027, 1, 8),
                round_label="R64",
                s_points=10,
                p_prize=5,
                note="",
            )
        )
        db.add(
            Match(
                id="a",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="scheduled",
                start_hint="R64",
                player_a_id="a1",
                player_a_name="甲",
                player_b_id="a2",
                player_b_name="乙",
                source="live_tennis",
                start_at_ms=_ms(2027, 1, 8),
            )
        )
        db.add(
            Match(
                id="b",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="scheduled",
                start_hint="R64",
                player_a_id="b1",
                player_a_name="丙",
                player_b_id="b2",
                player_b_name="丁",
                source="live_tennis",
                start_at_ms=_ms(2027, 1, 9),
            )
        )
        db.commit()
        align_calendar_days(db, t.id)
        db.commit()
        a = db.get(Match, "a")
        b = db.get(Match, "b")
        assert a.day_index != b.day_index
        days = {
            d.t: d.local_date
            for d in db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id)
        }
        assert days[a.day_index] == date(2027, 1, 8)
        assert days[b.day_index] == date(2027, 1, 9)
        slate, _ = current_round_matches(
            [a, b],
            list(db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id)),
        )
        assert {m.id for m in slate} == {"a"}


def test_align_corrects_wrong_stored_local_date():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = _tour(db, "t-q2-date")
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=date(2027, 1, 4),
                round_label="Q1",
                s_points=13,
                p_prize=1,
                note="",
            )
        )
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=2,
                local_date=date(2027, 1, 6),
                round_label="Q2",
                s_points=25,
                p_prize=2,
                note="",
            )
        )
        db.add(
            Match(
                id="q1",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="finished",
                start_hint="Q1",
                player_a_id="qa",
                player_a_name="资格甲",
                player_b_id="qb",
                player_b_name="资格乙",
                source="live_tennis",
            )
        )
        db.add(
            Match(
                id="q2",
                tournament_id=t.id,
                day_index=2,
                court="",
                status="scheduled",
                start_hint="Q2",
                player_a_id="qc",
                player_a_name="资格丙",
                player_b_id="qd",
                player_b_name="资格丁",
                source="live_tennis",
                start_at_ms=_ms(2027, 1, 2),
            )
        )
        db.commit()
        align_calendar_days(db, t.id)
        db.commit()
        q2_day = db.query(TournamentDay).filter(
            TournamentDay.tournament_id == t.id, TournamentDay.t == 2
        ).one()
        q2 = db.get(Match, "q2")
        assert q2.day_index == 2
        assert q2_day.local_date == date(2027, 1, 2)
        slate, day = current_round_matches(
            list(db.query(Match).filter(Match.tournament_id == t.id)),
            list(db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id)),
        )
        assert {m.id for m in slate} == {"q2"}
        assert day.local_date == date(2027, 1, 2)


def test_align_swaps_pick_days_without_unique_conflict():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = _tour(db, "t-swap")
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=date(2027, 1, 4),
                round_label="Q1",
                s_points=13,
                p_prize=100,
                note="官方 Q1→Q2 · S0=1",
            )
        )
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=2,
                local_date=date(2027, 1, 6),
                round_label="Q2",
                s_points=25,
                p_prize=105,
                note="官方 Q2→Qualify",
            )
        )
        db.add(
            Match(
                id="q1",
                tournament_id=t.id,
                day_index=2,
                court="",
                status="finished",
                start_hint="Q1",
                player_a_id="qa",
                player_a_name="资格甲",
                player_b_id="qb",
                player_b_name="资格乙",
                source="live_tennis",
            )
        )
        db.add(
            Match(
                id="q2",
                tournament_id=t.id,
                day_index=1,
                court="",
                status="scheduled",
                start_hint="Q2",
                player_a_id="qc",
                player_a_name="资格丙",
                player_b_id="qd",
                player_b_name="资格丁",
                source="live_tennis",
                start_at_ms=_ms(2027, 1, 2),
            )
        )
        user = User(openid="web:cal-swap", nickname="cal-swap", wallet=0)
        db.add(user)
        db.flush()
        entry = Entry(
            id="e-cal-swap",
            user_id=user.id,
            tournament_id=t.id,
            draw="qual",
            status="alive",
            day_index=2,
        )
        db.add(entry)
        db.flush()
        db.add(
            DailyPick(
                entry_id=entry.id,
                day_index=1,
                main_match_id="q1",
                main_player_id="qa",
            )
        )
        db.add(
            DailyPick(
                entry_id=entry.id,
                day_index=2,
                main_match_id="q2",
                main_player_id="qc",
            )
        )
        db.add(
            DayResult(
                entry_id=entry.id,
                day_index=1,
                outcome="survived",
                effective_match_id="q1",
                points=13,
            )
        )
        db.commit()
        align_calendar_days(db, t.id)
        db.commit()
        days = {
            d.round_label: d
            for d in db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id)
        }
        assert days["Q1"].t == 1
        assert days["Q2"].t == 2
        assert days["Q1"].s_points < days["Q2"].s_points
        assert db.get(Match, "q1").day_index == 1
        assert db.get(Match, "q2").day_index == 2
        picks = {
            p.main_match_id: p.day_index
            for p in db.query(DailyPick).filter(DailyPick.entry_id == entry.id)
        }
        assert picks == {"q1": 1, "q2": 2}
        result = db.query(DayResult).filter(DayResult.entry_id == entry.id).one()
        assert result.day_index == 1
        slate, day = current_round_matches(
            list(db.query(Match).filter(Match.tournament_id == t.id)),
            list(db.query(TournamentDay).filter(TournamentDay.tournament_id == t.id)),
        )
        assert {m.id for m in slate} == {"q2"}
        assert day.round_label == "Q2"


def test_undated_main_slot_days_are_not_collapsed():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = _tour(db, "t-undated-main")
        for i, pts in enumerate((3, 6, 9), start=1):
            db.add(
                TournamentDay(
                    tournament_id=t.id,
                    t=i,
                    local_date=date(2027, 1, 3 + i),
                    round_label="R32",
                    s_points=pts,
                    p_prize=80 + i,
                    note="官方 R32→R16",
                )
            )
            db.add(
                Match(
                    id=f"r{i}",
                    tournament_id=t.id,
                    day_index=i,
                    court="",
                    status="scheduled",
                    start_hint="R32",
                    player_a_id=f"a{i}",
                    player_a_name=f"甲{i}",
                    player_b_id=f"b{i}",
                    player_b_name=f"乙{i}",
                    source="live_tennis",
                )
            )
        db.commit()
        align_calendar_days(db, t.id)
        db.commit()
        days = list(
            db.query(TournamentDay)
            .filter(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
        assert [d.round_label for d in days] == ["R32", "R32"]
        assert {db.get(Match, f"r{i}").day_index for i in (1, 2, 3)} == {1, 2}


def test_undated_r64_matches_stay_on_r64_day():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        t = _tour(db, "t-r64")
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=1,
                local_date=date(2027, 1, 8),
                round_label="R64",
                s_points=32,
                p_prize=137,
                note="",
            )
        )
        db.add(
            TournamentDay(
                tournament_id=t.id,
                t=2,
                local_date=date(2027, 1, 10),
                round_label="R32",
                s_points=60,
                p_prize=199,
                note="",
            )
        )
        db.add(
            Match(
                id="r64",
                tournament_id=t.id,
                day_index=2,
                court="",
                status="scheduled",
                start_hint="R64",
                player_a_id="a1",
                player_a_name="甲",
                player_b_id="b1",
                player_b_name="乙",
                source="live_tennis",
            )
        )
        db.commit()
        align_calendar_days(db, t.id)
        db.commit()
        assert db.get(Match, "r64").day_index == 1
        days = list(
            db.query(TournamentDay)
            .filter(TournamentDay.tournament_id == t.id)
            .order_by(TournamentDay.t.asc())
        )
        assert [d.round_label for d in days] == ["R64"]
