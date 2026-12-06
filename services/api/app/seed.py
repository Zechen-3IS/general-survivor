import json
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    CalendarSlot,
    ConsumedPlayer,
    Entry,
    Match,
    Tournament,
    TournamentDay,
    User,
)

DEMO_TOURNAMENT_ID = "t-cincy-250"


def sync_slot_copy(db: Session) -> None:
    """首页/详情不再把 Seed 周包装成「整季赛历第 N 周」。"""
    slot = db.get(CalendarSlot, "slot-2026-w32")
    if not slot:
        return
    slot.label = "加拿大公开赛周"
    slot.note = ""
    slot.register_hint = ""
    db.commit()


def scrub_meta_player_copy(db: Session) -> None:
    """清掉库里面向玩家的实现/示意类文案（模拟站、级别示意梯等）。"""
    markers = ("模拟", "示意", "丘网", "级别示意", "本地 Seed", "非官网")
    dirty = False
    for t in db.scalars(select(Tournament)).all():
        blurb = t.blurb or ""
        if blurb and any(m in blurb for m in markers):
            t.blurb = ""
            dirty = True
    for slot in db.scalars(select(CalendarSlot)).all():
        note = slot.note or ""
        hint = slot.register_hint or ""
        if note and any(m in note for m in markers):
            slot.note = ""
            dirty = True
        if hint and any(m in hint for m in ("示意", "本地 Seed", "非官网")):
            slot.register_hint = ""
            dirty = True
    if dirty:
        db.commit()


def scrub_usd_prize_ladders(db: Session, *, usd_hint: float = 50000.0) -> None:
    """把仍按美元量级存储的奖池一次性 ÷100 四舍五入为虚拟币。

    判定：prize_ladder 或任一日 p_prize 的最大值 ≥ usd_hint 时视为未换算。
    示意档（LEVEL_PROFILE）量级远小于此阈值，不会被误伤。
    """
    import json
    import math

    from app.models import TournamentDay

    def scale(v: float) -> float:
        return float(math.floor(max(0.0, float(v or 0.0)) / 100.0 + 0.5))

    dirty = False
    for t in db.scalars(select(Tournament)).all():
        try:
            ladder = json.loads(t.prize_ladder_json or "[]")
        except Exception:
            ladder = []
        days = list(
            db.scalars(select(TournamentDay).where(TournamentDay.tournament_id == t.id))
        )
        day_vals = [float(d.p_prize or 0) for d in days]
        peak = 0.0
        if ladder:
            peak = max(peak, max(float(x or 0) for x in ladder))
        if day_vals:
            peak = max(peak, max(day_vals))
        if peak < usd_hint:
            continue
        if ladder:
            t.prize_ladder_json = json.dumps([scale(x) for x in ladder])
        for d in days:
            d.p_prize = scale(float(d.p_prize or 0))
        dirty = True
    if dirty:
        db.commit()


def cleanup_demo_tournament(db: Session) -> None:
    """移除早期 Seed 里的「示例 250 站」（若仍存在）。"""
    scrub_meta_player_copy(db)
    scrub_usd_prize_ladders(db)
    exists = db.get(Tournament, DEMO_TOURNAMENT_ID)
    if not exists:
        sync_slot_copy(db)
        return

    entry_ids = [
        e.id
        for e in db.scalars(select(Entry).where(Entry.tournament_id == DEMO_TOURNAMENT_ID)).all()
    ]
    if entry_ids:
        from app.models import DailyPick

        db.execute(delete(ConsumedPlayer).where(ConsumedPlayer.entry_id.in_(entry_ids)))
        db.execute(delete(DailyPick).where(DailyPick.entry_id.in_(entry_ids)))
        db.execute(delete(Entry).where(Entry.id.in_(entry_ids)))

    db.execute(delete(TournamentDay).where(TournamentDay.tournament_id == DEMO_TOURNAMENT_ID))
    db.execute(delete(Match).where(Match.tournament_id == DEMO_TOURNAMENT_ID))
    db.execute(delete(Tournament).where(Tournament.id == DEMO_TOURNAMENT_ID))

    toronto = db.get(Tournament, "t-toronto-1000")
    if toronto and toronto.blurb:
        toronto.blurb = ""
    db.commit()
    sync_slot_copy(db)


def seed_if_empty(db: Session) -> None:
    if db.scalar(select(CalendarSlot.id).limit(1)):
        cleanup_demo_tournament(db)
        return

    user = User(openid="dev-openid-f3", nickname="开发者（API）", role="admin", wallet=500)
    db.add(user)
    db.flush()

    slot = CalendarSlot(
        id="slot-2026-w32",
        label="加拿大公开赛周",
        note="可报名示意站：ATP 蒙特利尔 + WTA 多伦多（本地 Seed，非官网实时）",
        register_hint="同周 ATP / WTA 各可报名一站",
    )
    db.add(slot)

    montreal_days = [
        (1, date(2026, 8, 7), "R128", 10, 100, "含玩家轮空日可能"),
        (2, date(2026, 8, 8), "R64", 25, 200, ""),
        (3, date(2026, 8, 9), "R32", 50, 400, "当前选人日"),
        (4, date(2026, 8, 11), "R16", 90, 800, ""),
        (5, date(2026, 8, 13), "QF", 160, 1500, "复活卡可用至本轮对应日"),
        (6, date(2026, 8, 14), "SF", 280, 2800, "不可使用复活卡"),
        (7, date(2026, 8, 16), "F", 500, 5000, "不可使用复活卡"),
    ]
    toronto_days = [
        (1, date(2026, 8, 7), "R128", 10, 80, ""),
        (2, date(2026, 8, 8), "R64", 25, 160, ""),
        (3, date(2026, 8, 9), "R32", 50, 320, ""),
        (4, date(2026, 8, 11), "R16", 90, 640, ""),
        (5, date(2026, 8, 13), "QF", 160, 1200, ""),
        (6, date(2026, 8, 14), "SF", 280, 2200, ""),
        (7, date(2026, 8, 16), "F", 500, 4000, ""),
    ]

    tournaments = [
        Tournament(
            id="t-montreal-1000",
            slot_id=slot.id,
            name="蒙特利尔",
            tour="ATP",
            level="1000",
            city="Montreal",
            surface="硬地",
            capacity=96,
            status="open",
            status_label="报名中",
            start_date=date(2026, 8, 7),
            end_date=date(2026, 8, 16),
            days=7,
            bye_n=4,
            entry_count=128,
            candidate_capacity=96,
            blurb="",
            score_ladder_json=json.dumps([0, 10, 25, 50, 90, 160, 280, 500]),
            prize_ladder_json=json.dumps([0, 100, 200, 400, 800, 1500, 2800, 5000]),
        ),
        Tournament(
            id="t-toronto-1000",
            slot_id=slot.id,
            name="多伦多",
            tour="WTA",
            level="1000",
            city="Toronto",
            surface="硬地",
            capacity=96,
            status="open",
            status_label="报名中",
            start_date=date(2026, 8, 7),
            end_date=date(2026, 8, 16),
            days=7,
            bye_n=2,
            entry_count=110,
            candidate_capacity=90,
            blurb="",
            score_ladder_json=json.dumps([0, 10, 25, 50, 90, 160, 280, 500]),
            prize_ladder_json=json.dumps([0, 80, 160, 320, 640, 1200, 2200, 4000]),
        ),
    ]
    db.add_all(tournaments)

    for t, d, r, s, p, note in montreal_days:
        db.add(
            TournamentDay(
                tournament_id="t-montreal-1000",
                t=t,
                local_date=d,
                round_label=r,
                s_points=s,
                p_prize=p,
                note=note,
            )
        )
    for t, d, r, s, p, note in toronto_days:
        db.add(
            TournamentDay(
                tournament_id="t-toronto-1000",
                t=t,
                local_date=d,
                round_label=r,
                s_points=s,
                p_prize=p,
                note=note,
            )
        )

    entry = Entry(
        id="entry-demo-1",
        user_id=user.id,
        tournament_id="t-montreal-1000",
        draw="main",
        status="alive",
        day_index=2,
        revive_used=False,
        accept_reassign=True,
    )
    db.add(entry)
    db.add(
        ConsumedPlayer(
            entry_id=entry.id,
            player_id="p-sinner",
            player_name="辛纳",
            note="此前比赛日已消耗（Seed）",
        )
    )

    matches = [
        ("m-1", "中心场", "p-alcaraz", "阿尔卡拉斯", 2, "p-ruud", "鲁德", 8),
        ("m-2", "1 号场", "p-sinner", "辛纳", 1, "p-fritz", "弗里茨", 5),
        ("m-3", "2 号场", "p-med", "梅德韦杰夫", 6, "p-zverev", "兹韦列夫", 3),
    ]
    for mid, court, a_id, a_name, a_rank, b_id, b_name, b_rank in matches:
        db.add(
            Match(
                id=mid,
                tournament_id="t-montreal-1000",
                day_index=2,
                court=court,
                status="scheduled",
                start_hint="未开赛",
                player_a_id=a_id,
                player_a_name=a_name,
                player_a_rank=a_rank,
                player_b_id=b_id,
                player_b_name=b_name,
                player_b_rank=b_rank,
            )
        )

    # 多伦多 WTA 场次一并写入
    wta_matches = [
        ("w-1", "中心场", "p-sabalenka", "萨巴莲卡", 1, "p-gauff", "高芙", 4),
        ("w-2", "1 号场", "p-swiatek", "斯维亚特克", 2, "p-rybakina", "雷巴金娜", 3),
    ]
    for mid, court, a_id, a_name, a_rank, b_id, b_name, b_rank in wta_matches:
        db.add(
            Match(
                id=mid,
                tournament_id="t-toronto-1000",
                day_index=2,
                court=court,
                status="scheduled",
                start_hint="未开赛",
                player_a_id=a_id,
                player_a_name=a_name,
                player_a_rank=a_rank,
                player_b_id=b_id,
                player_b_name=b_name,
                player_b_rank=b_rank,
            )
        )

    db.commit()


def ensure_toronto_matches(db: Session) -> None:
    """保证多伦多站有可选场次，便于同周报名 WTA 后验收选人。"""
    existing = db.scalar(
        select(Match.id).where(Match.tournament_id == "t-toronto-1000").limit(1)
    )
    if existing:
        return
    rows = [
        ("w-1", "中心场", "p-sabalenka", "萨巴莲卡", 1, "p-gauff", "高芙", 4),
        ("w-2", "1 号场", "p-swiatek", "斯维亚特克", 2, "p-rybakina", "雷巴金娜", 3),
    ]
    for mid, court, a_id, a_name, a_rank, b_id, b_name, b_rank in rows:
        db.add(
            Match(
                id=mid,
                tournament_id="t-toronto-1000",
                day_index=2,
                court=court,
                status="scheduled",
                start_hint="未开赛",
                player_a_id=a_id,
                player_a_name=a_name,
                player_a_rank=a_rank,
                player_b_id=b_id,
                player_b_name=b_name,
                player_b_rank=b_rank,
            )
        )
    for e in db.scalars(
        select(Entry).where(Entry.tournament_id == "t-toronto-1000", Entry.status == "alive")
    ):
        e.day_index = 2
    db.commit()


def ensure_washington_500(db: Session) -> None:
    """同周加一站 ATP 500，便于管理端演示「跨站调剂」（打破独站 1000 全进正赛）。"""
    if db.get(Tournament, "t-washington-500"):
        return
    if not db.get(CalendarSlot, "slot-2026-w32"):
        return
    days = [
        (1, date(2026, 8, 7), "R32", 8, 40, ""),
        (2, date(2026, 8, 8), "R16", 20, 80, ""),
        (3, date(2026, 8, 9), "QF", 40, 160, ""),
        (4, date(2026, 8, 11), "SF", 70, 320, ""),
        (5, date(2026, 8, 12), "F", 120, 600, ""),
    ]
    db.add(
        Tournament(
            id="t-washington-500",
            slot_id="slot-2026-w32",
            name="华盛顿",
            tour="ATP",
            level="500",
            city="Washington",
            surface="硬地",
            capacity=4,
            status="open",
            status_label="报名中",
            start_date=date(2026, 8, 7),
            end_date=date(2026, 8, 12),
            days=5,
            bye_n=0,
            entry_count=0,
            candidate_capacity=2,
            blurb="",
            score_ladder_json=json.dumps([0, 8, 20, 40, 70, 120]),
            prize_ladder_json=json.dumps([0, 40, 80, 160, 320, 600]),
        )
    )
    for t, d, r, s, p, note in days:
        db.add(
            TournamentDay(
                tournament_id="t-washington-500",
                t=t,
                local_date=d,
                round_label=r,
                s_points=s,
                p_prize=p,
                note=note,
            )
        )
    db.add(
        Match(
            id="wa-1",
            tournament_id="t-washington-500",
            day_index=1,
            court="示意场",
            status="scheduled",
            start_hint="未开赛",
            player_a_id="p-fritz",
            player_a_name="弗里茨",
            player_a_rank=5,
            player_b_id="p-ruud",
            player_b_name="鲁德",
            player_b_rank=6,
        )
    )
    db.commit()
