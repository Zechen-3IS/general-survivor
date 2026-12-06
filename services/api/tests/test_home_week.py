"""首页「本周赛事」：有未完赛场次时应显示该站（如辛辛那提）。"""

from __future__ import annotations

from datetime import date

from app.domain.live_sync import current_week_tournaments, list_live_tournaments


def test_list_live_includes_unfinished_after_calendar_end():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.core.db import Base
    from app.models import CalendarSlot, Match, Tournament

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(CalendarSlot(id="slot-cincy", label="辛辛那提", note="", register_hint=""))
        t = Tournament(
            id="sim-cincy",
            slot_id="slot-cincy",
            name="辛辛那提",
            tour="ATP",
            level="1000",
            city="",
            surface="Hard",
            capacity=96,
            status="open",
            status_label="",
            start_date=date(2026, 8, 10),
            end_date=date(2026, 8, 16),
            days=7,
            candidate_capacity=0,
            blurb="",
        )
        db.add(t)
        db.add(
            Match(
                id="m1",
                tournament_id=t.id,
                day_index=6,
                court="",
                status="scheduled",
                start_hint="SF",
                player_a_id="a",
                player_a_name="甲",
                player_b_id="b",
                player_b_name="乙",
                source="live_tennis",
            )
        )
        db.commit()
        live = list_live_tournaments(db, today=date(2026, 8, 22))
        assert any(x.id == "sim-cincy" for x in live)
        week = current_week_tournaments(db, today=date(2026, 8, 22))
        assert week and week[0].id == "sim-cincy"
