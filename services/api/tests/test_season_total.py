"""52 周总积分选站算法单测。"""

from __future__ import annotations

from datetime import date

from app.domain.season_total import ResultRow, classify_result, compute_season_total


def R(**kw):
    return ResultRow(**kw)


def test_classify_montreal_atp_mandatory():
    r = R(key="t1", points=100, tour="ATP", level="1000", name="蒙特利尔", city="Montreal")
    assert classify_result(r) == "atp_m1000"


def test_classify_monte_carlo_not_mandatory():
    r = R(key="t2", points=90, tour="ATP", level="1000", name="Monte Carlo", city="Monaco")
    assert classify_result(r) == "other"


def test_classify_toronto_wta_combined():
    r = R(key="t3", points=80, tour="WTA", level="1000", name="多伦多", city="Toronto")
    assert classify_result(r) == "wta_c"


def test_gs_force_zero_when_missing():
    as_of = date(2026, 8, 15)
    results = [
        R(
            key="cincy",
            points=200,
            tour="ATP",
            level="1000",
            name="辛辛那提",
            end_date=date(2026, 8, 14),
        )
    ]
    gs_events = [
        R(
            key="uso",
            points=0,
            tour="ATP",
            level="GS",
            name="US Open",
            end_date=date(2025, 9, 7),
        )
    ]
    out = compute_season_total(results, as_of=as_of, gs_events=gs_events)
    assert any(c.force_zero and c.reason == "gs_zero" for c in out.counted)
    assert out.total == 200  # cincy still fills; GS zero adds 0


def test_ranked_atp_miss_fills_zeros_then_top5():
    """有排名者缺席强制 1000：补 0 后再取最高 5 站。"""
    as_of = date(2026, 12, 1)
    # 只打了 2 站高分；赛历 8 站齐
    results = [
        R(
            key="cin",
            points=80,
            tour="ATP",
            level="1000",
            name="Cincinnati",
            end_date=date(2026, 8, 20),
        ),
        R(
            key="sha",
            points=70,
            tour="ATP",
            level="1000",
            name="Shanghai",
            end_date=date(2026, 10, 15),
        ),
        # 另有 250 分，证明此人有排名
        R(
            key="250a",
            points=30,
            tour="ATP",
            level="250",
            name="Sofia",
            end_date=date(2026, 9, 1),
        ),
    ]
    cal = [
        R(key=k, points=0, tour="ATP", level="1000", name=n, end_date=date(2026, 3, 1), category="atp_m1000")
        for k, n in [
            ("IW", "Indian Wells"),
            ("MIA", "Miami"),
            ("MAD", "Madrid"),
            ("ROM", "Rome"),
            ("MTL", "Montreal"),
            ("CIN", "Cincinnati"),
            ("SHA", "Shanghai"),
            ("PAR", "BNP Paribas Masters"),
        ]
    ]
    out = compute_season_total(
        results,
        as_of=as_of,
        gs_events=[],
        mandatory_1000_events=cal,
        ranked=True,
        tour="ATP",
    )
    locked = [c for c in out.counted if c.reason in ("atp_m1000", "atp_m1000_zero")]
    assert len(locked) == 5
    assert sorted(c.points for c in locked) == [0, 0, 0, 70, 80]
    assert sum(1 for c in locked if c.force_zero) == 3


def test_unranked_skips_mandatory_zeros():
    as_of = date(2026, 12, 1)
    results = [
        R(
            key="cin",
            points=80,
            tour="ATP",
            level="1000",
            name="Cincinnati",
            end_date=date(2026, 8, 20),
        ),
    ]
    cal = [
        R(
            key="iw",
            points=0,
            tour="ATP",
            level="1000",
            name="Indian Wells",
            end_date=date(2026, 3, 1),
            category="atp_m1000",
        ),
    ]
    out = compute_season_total(
        results,
        as_of=as_of,
        gs_events=[],
        mandatory_1000_events=cal,
        ranked=False,
        tour="ATP",
    )
    locked = [c for c in out.counted if c.reason.startswith("atp_m1000")]
    assert len(locked) == 1
    assert locked[0].points == 80
    assert not any(c.force_zero for c in locked)


def test_atp_mandatory_takes_best_5_of_8():
    as_of = date(2026, 12, 1)
    names = [
        ("IW", "Indian Wells", 10),
        ("MIA", "Miami", 20),
        ("MAD", "Madrid", 30),
        ("ROM", "Rome", 40),
        ("MTL", "Montreal", 50),
        ("CIN", "Cincinnati", 60),
        ("SHA", "Shanghai", 70),
        ("PAR", "BNP Paribas Masters", 80),
    ]
    results = [
        R(
            key=k,
            points=float(p),
            tour="ATP",
            level="1000",
            name=n,
            end_date=date(2026, 3, 1),
        )
        for k, n, p in names
    ]
    # 另加一个高分 500，不应挤掉强制 1000 配额中的低分站？
    # 规则：须计入其中 5 站 → 取强制池最高 5 个锁定；其余可进 fill。
    results.append(
        R(
            key="500a",
            points=1000,
            tour="ATP",
            level="500",
            name="Halle",
            end_date=date(2026, 6, 1),
        )
    )
    out = compute_season_total(results, as_of=as_of, gs_events=[])
    locked = [c for c in out.counted if c.reason == "atp_m1000"]
    assert len(locked) == 5
    assert sorted(c.points for c in locked) == [40, 50, 60, 70, 80]
    assert any(c.key == "500a" for c in out.counted)


def test_year_end_is_extra_beyond_18():
    as_of = date(2026, 12, 1)
    results = []
    for i in range(18):
        results.append(
            R(
                key=f"o{i}",
                points=10 + i,
                tour="ATP",
                level="250",
                name=f"Event{i}",
                end_date=date(2026, 1, 15),
            )
        )
    results.append(
        R(
            key="yf",
            points=999,
            tour="ATP",
            level="Finals",
            name="ATP Finals",
            end_date=date(2026, 11, 20),
        )
    )
    out = compute_season_total(results, as_of=as_of, gs_events=[])
    assert len([c for c in out.counted if c.reason != "year_end"]) == 18
    assert any(c.reason == "year_end" and c.points == 999 for c in out.counted)
    assert out.total == sum(10 + i for i in range(18)) + 999


def test_wta_quotas():
    as_of = date(2026, 12, 1)
    results = [
        R(key="doha", points=11, tour="WTA", level="1000", name="Doha", end_date=date(2026, 2, 1)),
        R(key="dubai", points=22, tour="WTA", level="1000", name="Dubai", end_date=date(2026, 2, 15)),
        R(key="wuhan", points=5, tour="WTA", level="1000", name="Wuhan", end_date=date(2026, 10, 1)),
    ]
    for i, n in enumerate(
        ["Indian Wells", "Miami", "Madrid", "Rome", "Toronto", "Cincinnati", "Beijing"]
    ):
        results.append(
            R(
                key=f"wc{i}",
                points=float(100 + i),
                tour="WTA",
                level="1000",
                name=n,
                end_date=date(2026, 3, 1),
            )
        )
    out = compute_season_total(results, as_of=as_of, gs_events=[])
    assert len([c for c in out.counted if c.reason == "wta_nc"]) == 1
    assert max(c.points for c in out.counted if c.reason == "wta_nc") == 22
    assert len([c for c in out.counted if c.reason == "wta_c"]) == 6


def test_world_mode_replaces_prior_edition():
    as_of = date(2026, 8, 20)
    results = [
        R(
            key="sim-2025-atp-421-2025",
            points=120,
            tour="ATP",
            level="1000",
            name="辛辛那提",
            end_date=date(2025, 8, 25),
        ),
        R(
            key="sim-2026-atp-421-2026",
            points=90,
            tour="ATP",
            level="1000",
            name="辛辛那提",
            end_date=date(2026, 8, 18),
        ),
    ]
    out = compute_season_total(
        results, as_of=as_of, gs_events=[], tour="ATP", mode="world"
    )
    assert out.total == 90
    assert any(c.key.endswith("421-2026") for c in out.counted)
    assert any(c.reason == "edition_replaced" for c in out.dropped)


def test_champion_mode_calendar_year_only():
    as_of = date(2026, 8, 20)
    results = [
        R(
            key="a25",
            points=300,
            tour="ATP",
            level="500",
            name="多哈",
            end_date=date(2025, 2, 10),
        ),
        R(
            key="a26",
            points=40,
            tour="ATP",
            level="500",
            name="鹿特丹",
            end_date=date(2026, 2, 10),
        ),
    ]
    out = compute_season_total(
        results, as_of=as_of, gs_events=[], tour="ATP", mode="champion"
    )
    assert out.window_start == date(2026, 1, 1)
    assert out.total == 40
    assert all(c.key != "a25" for c in out.counted)


def test_live_qual_before_calendar_start_counts():
    as_of = date(2027, 1, 1)
    live = R(
        key="brisbane-qual",
        points=13,
        tour="WTA",
        level="500",
        name="布里斯班",
        start_date=date(2027, 1, 4),
        end_date=as_of,
        live=True,
    )
    world = compute_season_total([live], as_of=as_of, gs_events=[], tour="WTA", mode="world")
    champ = compute_season_total(
        [live], as_of=as_of, gs_events=[], tour="WTA", mode="champion"
    )
    assert world.total == 13
    assert champ.total == 13


def test_live_week_counts_in_champion_and_world():
    as_of = date(2026, 8, 20)
    finished = R(
        key="old-500",
        points=100,
        tour="ATP",
        level="500",
        name="华盛顿",
        start_date=date(2026, 8, 2),
        end_date=date(2026, 8, 9),
    )
    live = R(
        key="live-cincy",
        points=160,
        tour="ATP",
        level="1000",
        name="辛辛那提",
        start_date=date(2026, 8, 11),
        end_date=as_of,
        live=True,
    )
    champ = compute_season_total(
        [finished, live], as_of=as_of, gs_events=[], tour="ATP", mode="champion"
    )
    assert champ.total == 260
    assert any(c.key == "live-cincy" for c in champ.counted)

    prior = R(
        key="cincy-2025",
        points=200,
        tour="ATP",
        level="1000",
        name="辛辛那提",
        start_date=date(2025, 8, 11),
        end_date=date(2025, 8, 25),
    )
    world = compute_season_total(
        [prior, live], as_of=as_of, gs_events=[], tour="ATP", mode="world"
    )
    assert world.total == 160
    assert any(c.reason == "edition_replaced" for c in world.dropped)


def test_atp_and_wta_points_not_mixed():
    """男女线分榜：WTA 成绩不得计入 ATP 总分。"""
    as_of = date(2026, 8, 15)
    results = [
        R(
            key="mtl",
            points=100,
            tour="ATP",
            level="1000",
            name="Montreal",
            end_date=date(2026, 8, 10),
        ),
        R(
            key="tor",
            points=500,
            tour="WTA",
            level="1000",
            name="Toronto",
            end_date=date(2026, 8, 10),
        ),
    ]
    atp = compute_season_total(results, as_of=as_of, gs_events=[], tour="ATP")
    wta = compute_season_total(results, as_of=as_of, gs_events=[], tour="WTA")
    assert atp.total == 100
    assert all((c.key != "tor") for c in atp.counted)
    assert wta.total == 500
    assert all((c.key != "mtl") for c in wta.counted)

