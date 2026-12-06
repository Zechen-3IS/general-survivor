"""同名多站 drawId 消歧：开赛日就近匹配 calendar_list。"""

from __future__ import annotations

from datetime import date

from app.crawl.live_tennis_pap import QiuCalendarWeekTour, QiuDrawRef, match_draw_ref


def test_match_draw_ref_disambiguates_indian_wells():
    refs = [
        QiuDrawRef(draw_id="30808", year=2026, tour="WTA", name_zh="印第安维尔斯"),
        QiuDrawRef(draw_id="30609", year=2026, tour="WTA", name_zh="印第安维尔斯"),
    ]
    weeks = [
        QiuCalendarWeekTour(
            year=2026,
            tour="WTA",
            week_start=date(2026, 3, 2),
            name_zh="印第安维尔斯",
            draw_id="30609",
        ),
        QiuCalendarWeekTour(
            year=2026,
            tour="WTA",
            week_start=date(2026, 11, 9),
            name_zh="印第安维尔斯",
            draw_id="30808",
        ),
    ]
    mar = match_draw_ref(
        refs,
        name_zh="印第安维尔斯",
        tour="WTA",
        event_start=date(2026, 3, 4),
        weeks=weeks,
    )
    nov = match_draw_ref(
        refs,
        name_zh="印第安维尔斯",
        tour="WTA",
        event_start=date(2026, 11, 9),
        weeks=weeks,
    )
    assert mar and mar.draw_id == "30609"
    assert nov and nov.draw_id == "30808"


def test_match_draw_ref_disambiguates_london():
    refs = [
        QiuDrawRef(draw_id="29210", year=2026, tour="ATP", name_zh="伦敦"),
        QiuDrawRef(draw_id="20311", year=2026, tour="ATP", name_zh="伦敦"),
    ]
    weeks = [
        QiuCalendarWeekTour(
            year=2026,
            tour="ATP",
            week_start=date(2026, 6, 15),
            name_zh="伦敦",
            draw_id="20311",
        ),
        QiuCalendarWeekTour(
            year=2026,
            tour="ATP",
            week_start=date(2026, 9, 21),
            name_zh="伦敦",
            draw_id="29210",
        ),
    ]
    queens = match_draw_ref(
        refs,
        name_zh="伦敦",
        tour="ATP",
        event_start=date(2026, 6, 15),
        weeks=weeks,
    )
    laver = match_draw_ref(
        refs,
        name_zh="伦敦",
        tour="ATP",
        event_start=date(2026, 9, 21),
        weeks=weeks,
    )
    assert queens and queens.draw_id == "20311"
    assert laver and laver.draw_id == "29210"
