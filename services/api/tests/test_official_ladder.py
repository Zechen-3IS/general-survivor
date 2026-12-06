"""官方积分/奖金 → 每日 S/P 单测（不依赖网络）。"""

from __future__ import annotations

from datetime import date

from app.crawl.live_tennis_pap import RoundPrize
from app.domain.official_ladder import build_day_ladder


def _cin_ms():
    return [
        RoundPrize("W", 1000, 1151380),
        RoundPrize("F", 650, 612340),
        RoundPrize("SF", 400, 340190),
        RoundPrize("QF", 200, 193645),
        RoundPrize("R16", 100, 105720),
        RoundPrize("R32", 50, 61865),
        RoundPrize("R64", 30, 36110),
        RoundPrize("R128", 10, 23250),
    ]


def test_cincy_one_day_per_round_ends_at_champion():
    rows = _cin_ms()
    out = build_day_ladder(
        rows,
        start_date=date(2026, 8, 11),
        end_date=date(2026, 8, 17),
        day_rounds=[
            ("R1", date(2026, 8, 11)),
            ("R2", date(2026, 8, 12)),
            ("R3", date(2026, 8, 13)),
            ("R4", date(2026, 8, 14)),
            ("QF", date(2026, 8, 15)),
            ("SF", date(2026, 8, 16)),
            ("F", date(2026, 8, 17)),
        ],
    )
    assert out.score_ladder[0] == 10  # R128 PAP 基线 = 正赛首日出局 S0
    assert out.score_ladder[-1] == 1000
    assert out.prize_ladder[-1] == 11514  # 1151380 USD ÷100 四舍五入
    assert out.days[-1].round_label == "F"
    assert out.days[-1].result_round == "W"
    # 严格递增
    for a, b in zip(out.score_ladder, out.score_ladder[1:]):
        assert a < b
    for a, b in zip(out.prize_ladder, out.prize_ladder[1:]):
        assert a < b


def test_qual_and_main_scores_are_separate_tracks():
    """资格赛与正赛分段递增；夺冠总分 = Qualify + W（如 13+250）。"""
    from app.domain.official_ladder import is_qual_round_label

    assert is_qual_round_label("Q1")
    assert is_qual_round_label("Q2")
    assert is_qual_round_label("Qualify")
    assert not is_qual_round_label("QF")
    assert not is_qual_round_label("SF")

    rows = [
        RoundPrize("W", 250, 114060),
        RoundPrize("F", 165, 66555),
        RoundPrize("SF", 100, 38885),
        RoundPrize("QF", 50, 21980),
        RoundPrize("R16", 25, 12885),
        RoundPrize("R32", 0, 7740),
        RoundPrize("Qualify", 13, 0),
        RoundPrize("Q2", 7, 4095),
        RoundPrize("Q1", 0, 2195),
    ]
    out = build_day_ladder(
        rows,
        start_date=date(2026, 1, 5),
        end_date=date(2026, 1, 11),
        day_rounds=[
            ("Q1", date(2026, 1, 5)),
            ("Q2", date(2026, 1, 6)),
            ("R32", date(2026, 1, 7)),
            ("R16", date(2026, 1, 8)),
            ("QF", date(2026, 1, 9)),
            ("SF", date(2026, 1, 10)),
            ("F", date(2026, 1, 11)),
        ],
    )
    qual_days = [d for d in out.days if is_qual_round_label(d.round_label)]
    main_days = [d for d in out.days if not is_qual_round_label(d.round_label)]
    assert len(qual_days) == 2
    assert len(main_days) == 5
    # 资格赛晋级分不被正赛压缩
    assert qual_days[-1].s_points == 13
    assert main_days[-1].s_points == 250
    # 资格赛夺冠再正赛夺冠：13+250
    assert qual_days[-1].s_points + main_days[-1].s_points == 263
    # 首日出局分 = PAP 首轮基线（ATP 男单Q Q1=0）
    assert out.s0_qual == 0
    assert out.score_ladder[0] == 0
    assert "S0=0" in (qual_days[0].note or "")
    # 分段各自严格递增
    for a, b in zip(qual_days, qual_days[1:]):
        assert a.s_points < b.s_points
    for a, b in zip(main_days, main_days[1:]):
        assert a.s_points < b.s_points


def test_wta_brisbane_qual_s0_is_one():
    """布里斯班女单资格赛 PAP Q1=1 → 资格赛首轮淘汰得 1 分。"""
    from app.domain.official_ladder import is_qual_round_label

    rows = [
        RoundPrize("W", 500, 214530),
        RoundPrize("F", 325, 134600),
        RoundPrize("SF", 195, 77115),
        RoundPrize("QF", 108, 37640),
        RoundPrize("R16", 60, 19909),
        RoundPrize("R32", 32, 13735),
        RoundPrize("R64", 1, 11920),
        RoundPrize("Qualify", 25, 0),
        RoundPrize("Q2", 13, 9955),
        RoundPrize("Q1", 1, 5115),
    ]
    out = build_day_ladder(
        rows,
        start_date=date(2026, 1, 4),
        end_date=date(2026, 1, 11),
        day_rounds=[
            ("Q1", date(2026, 1, 4)),
            ("Q2", date(2026, 1, 5)),
            ("R64", date(2026, 1, 6)),
            ("R32", date(2026, 1, 7)),
            ("R16", date(2026, 1, 8)),
            ("QF", date(2026, 1, 9)),
            ("SF", date(2026, 1, 10)),
            ("F", date(2026, 1, 11)),
        ],
    )
    assert out.s0_qual == 1
    assert out.score_ladder[0] == 1
    qual_days = [d for d in out.days if is_qual_round_label(d.round_label)]
    assert "S0=1" in (qual_days[0].note or "")
    assert qual_days[0].s_points == 13  # 幸存 Q1 → Q2 档


def test_interpolate_within_round_matches_official_bounds():
    rows = _cin_ms()
    out = build_day_ladder(
        rows,
        start_date=date(2026, 8, 11),
        end_date=date(2026, 8, 14),
        day_rounds=[
            ("R1", date(2026, 8, 11)),
            ("R1", date(2026, 8, 12)),
            ("R2", date(2026, 8, 13)),
            ("R2", date(2026, 8, 14)),
        ],
    )
    # R1→R64: 10→30；两日 → floor(20)=20, 30
    assert out.days[0].s_points == 20
    assert out.days[1].s_points == 30
    # R1 奖金 23250→36110 USD ÷100 → 233→361，两日插值下取整
    assert out.days[0].p_prize == 297
    assert out.days[1].p_prize == 361
    # R2→R32: 30→50
    assert out.days[2].s_points == 40
    assert out.days[3].s_points == 50
    # R2 奖金 36110→61865 USD ÷100 → 361→619
    assert out.days[2].p_prize == 490
    assert out.days[3].p_prize == 619
    # 插值结果均为整数
    for d in out.days:
        assert float(d.s_points) == float(int(d.s_points))
        assert float(d.p_prize) == float(int(d.p_prize))


def test_interpolate_floors_half_steps():
    """中间插值向下取整，避免 16.5 这类小数。"""
    rows = [
        RoundPrize("W", 100, 1000),
        RoundPrize("F", 50, 500),
        RoundPrize("R32", 10, 100),
        RoundPrize("R64", 0, 50),
    ]
    out = build_day_ladder(
        rows,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
        day_rounds=[
            ("R64", date(2026, 1, 1)),
            ("R64", date(2026, 1, 2)),
            ("F", date(2026, 1, 3)),
        ],
    )
    # R64→R32: 0→10；两日 frac=0.5/1 → floor(5)=5, 10
    assert out.days[0].round_label == "R64"
    assert out.days[0].s_points == 5
    assert out.days[1].s_points == 10
    assert out.days[2].s_points == 100
    # 奖金 ÷100 后：50→1、100→1，抬高目标后插值下取整
    assert out.days[0].p_prize >= 1
    assert out.days[1].p_prize >= out.days[0].p_prize
    for d in out.days:
        assert d.s_points == float(int(d.s_points))
        assert d.p_prize == float(int(d.p_prize))


def test_to_game_prize_divides_by_100_half_up():
    from app.domain.official_ladder import to_game_prize

    assert to_game_prize(1151380) == 11514
    assert to_game_prize(23250) == 233
    assert to_game_prize(50) == 1
    assert to_game_prize(49) == 0
    assert to_game_prize(0) == 0
