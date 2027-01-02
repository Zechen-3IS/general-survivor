from datetime import date
from typing import Optional

from sqlalchemy import Boolean, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    openid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    nickname: Mapped[str] = mapped_column(String(64), default="访客")
    avatar_url: Mapped[str] = mapped_column(String(255), default="")
    wallet: Mapped[float] = mapped_column(Float, default=0)
    role: Mapped[str] = mapped_column(String(16), default="player")  # player | admin
    # 网页注册用户必填；模拟账号可为空
    password_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


class UserSecurityAnswer(Base):
    """用户密保：固定 3 问，答案只存哈希。"""

    __tablename__ = "user_security_answers"
    __table_args__ = (
        UniqueConstraint("user_id", "question_id", name="uq_user_security_question"),
        UniqueConstraint("user_id", "slot", name="uq_user_security_slot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    slot: Mapped[int] = mapped_column(Integer)
    question_id: Mapped[str] = mapped_column(String(32))
    answer_hash: Mapped[str] = mapped_column(String(255))


class CalendarSlot(Base):
    __tablename__ = "calendar_slots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(128))
    note: Mapped[str] = mapped_column(String(255), default="")
    register_hint: Mapped[str] = mapped_column(String(255), default="")
    # 管理员手动截止报名（与自动调剂窗口独立）；整周 ATP+WTA 一起关
    registration_closed: Mapped[bool] = mapped_column(Boolean, default=False)
    # 仅截止 WTA 报名；ATP 可继续开放
    wta_registration_closed: Mapped[bool] = mapped_column(Boolean, default=False)
    # WTA 定时截止（毫秒时间戳，0 表示未设定）
    wta_registration_close_at_ms: Mapped[int] = mapped_column(Integer, default=0)

    tournaments: Mapped[list["Tournament"]] = relationship(back_populates="slot")


class Tournament(Base):
    __tablename__ = "tournaments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slot_id: Mapped[str] = mapped_column(ForeignKey("calendar_slots.id"))
    name: Mapped[str] = mapped_column(String(128))
    tour: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(16))
    city: Mapped[str] = mapped_column(String(64), default="")
    surface: Mapped[str] = mapped_column(String(32), default="")
    capacity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="open")
    status_label: Mapped[str] = mapped_column(String(32), default="报名中")
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    days: Mapped[int] = mapped_column(Integer)
    bye_n: Mapped[int] = mapped_column(Integer, default=0)
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    candidate_capacity: Mapped[int] = mapped_column(Integer)
    blurb: Mapped[str] = mapped_column(Text, default="")
    score_ladder_json: Mapped[str] = mapped_column(Text, default="[]")
    prize_ladder_json: Mapped[str] = mapped_column(Text, default="[]")
    doubles_score_ladder_json: Mapped[str] = mapped_column(Text, default="[]")
    doubles_prize_ladder_json: Mapped[str] = mapped_column(Text, default="[]")
    doubles_bye_n: Mapped[int] = mapped_column(Integer, default=0)
    qual_bye_n: Mapped[int] = mapped_column(Integer, default=0)
    main_draw_size: Mapped[int] = mapped_column(Integer, default=0)
    qual_draw_size: Mapped[int] = mapped_column(Integer, default=0)
    doubles_draw_size: Mapped[int] = mapped_column(Integer, default=0)

    slot: Mapped[CalendarSlot] = relationship(back_populates="tournaments")
    day_rows: Mapped[list["TournamentDay"]] = relationship(back_populates="tournament")


class TournamentDay(Base):
    __tablename__ = "tournament_days"
    __table_args__ = (UniqueConstraint("tournament_id", "t", name="uq_tour_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tournament_id: Mapped[str] = mapped_column(ForeignKey("tournaments.id"))
    t: Mapped[int] = mapped_column(Integer)
    local_date: Mapped[date] = mapped_column(Date)
    round_label: Mapped[str] = mapped_column(String(16))
    s_points: Mapped[float] = mapped_column(Float)
    p_prize: Mapped[float] = mapped_column(Float)
    note: Mapped[str] = mapped_column(String(255), default="")

    tournament: Mapped[Tournament] = relationship(back_populates="day_rows")


class Entry(Base):
    __tablename__ = "entries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    tournament_id: Mapped[str] = mapped_column(ForeignKey("tournaments.id"))
    draw: Mapped[str] = mapped_column(String(16), default="main")
    status: Mapped[str] = mapped_column(String(16), default="alive")
    day_index: Mapped[int] = mapped_column(Integer, default=1)
    revive_used: Mapped[bool] = mapped_column(Boolean, default=False)
    accept_reassign: Mapped[bool] = mapped_column(Boolean, default=True)
    start_from_qual: Mapped[bool] = mapped_column(Boolean, default=False)
    tournament_points: Mapped[float] = mapped_column(Float, default=0)
    tournament_prize: Mapped[float] = mapped_column(Float, default=0)
    revive_eta: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    revive_out_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    prize_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    original_tournament_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    registered_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    # 该签表首日轮空：无需选人，结算时自动幸存
    has_day1_bye: Mapped[bool] = mapped_column(Boolean, default=False)


class ConsumedPlayer(Base):
    __tablename__ = "consumed_players"
    __table_args__ = (UniqueConstraint("entry_id", "player_id", name="uq_entry_player"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[str] = mapped_column(ForeignKey("entries.id"))
    player_id: Mapped[str] = mapped_column(String(64))
    player_name: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(String(255), default="")


class Match(Base):
    __tablename__ = "matches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tournament_id: Mapped[str] = mapped_column(ForeignKey("tournaments.id"))
    day_index: Mapped[int] = mapped_column(Integer)
    court: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="scheduled")
    start_hint: Mapped[str] = mapped_column(String(64), default="未开赛")
    # singles（默认）| doubles
    discipline: Mapped[str] = mapped_column(String(16), default="singles")
    player_a_id: Mapped[str] = mapped_column(String(64))
    player_a_name: Mapped[str] = mapped_column(String(64))
    player_a_rank: Mapped[int] = mapped_column(Integer, default=0)
    player_b_id: Mapped[str] = mapped_column(String(64))
    player_b_name: Mapped[str] = mapped_column(String(64))
    player_b_rank: Mapped[int] = mapped_column(Integer, default=0)
    # 双打第二人（singles 可空）
    player_a2_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    player_a2_name: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    player_b2_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    player_b2_name: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # 双打：组合 id（稳定键）；singles 可空，胜利用 winner_player_id
    team_a_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    team_b_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    winner_player_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    winner_team_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    score_text: Mapped[str] = mapped_column(String(64), default="")
    source: Mapped[str] = mapped_column(String(32), default="seed")
    last_synced_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    admin_override: Mapped[bool] = mapped_column(Boolean, default=False)
    start_at_ms: Mapped[int] = mapped_column(Integer, default=0)


class DoublesEntry(Base):
    """同站双打个人席位（随单打落位产生；首日互选成功后 paired）。"""

    __tablename__ = "doubles_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "tournament_id", name="uq_doubles_user_tournament"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    tournament_id: Mapped[str] = mapped_column(ForeignKey("tournaments.id"), index=True)
    singles_entry_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # eligible | pending_pair | paired | failed_pair | withdrawn
    status: Mapped[str] = mapped_column(String(16), default="eligible")
    # alive | eliminated — 仅 paired 后进入赛程
    play_status: Mapped[str] = mapped_column(String(16), default="alive")
    day_index: Mapped[int] = mapped_column(Integer, default=1)
    partner_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    pair_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    # 个人分（系数恒 1）与带系数线（用于组合均分）
    personal_points: Mapped[float] = mapped_column(Float, default=0)
    coeff_points: Mapped[float] = mapped_column(Float, default=0)
    tournament_prize: Mapped[float] = mapped_column(Float, default=0)
    revive_used: Mapped[bool] = mapped_column(Boolean, default=False)
    revive_eta: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    revive_out_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    prize_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    has_day1_bye: Mapped[bool] = mapped_column(Boolean, default=False)


class DoublesPair(Base):
    """互选成功的双打搭档。"""

    __tablename__ = "doubles_pairs"
    __table_args__ = (
        UniqueConstraint("tournament_id", "user_a_id", "user_b_id", name="uq_doubles_pair_users"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tournament_id: Mapped[str] = mapped_column(ForeignKey("tournaments.id"), index=True)
    user_a_id: Mapped[int] = mapped_column(Integer)
    user_b_id: Mapped[int] = mapped_column(Integer)
    # 组合本站分 = 两人 coeff_points 平均（结算时回写）
    team_points: Mapped[float] = mapped_column(Float, default=0)
    created_at_ms: Mapped[int] = mapped_column(Integer, default=0)


class DoublesDailyPick(Base):
    __tablename__ = "doubles_daily_picks"
    __table_args__ = (
        UniqueConstraint("doubles_entry_id", "day_index", name="uq_doubles_entry_day_pick"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doubles_entry_id: Mapped[str] = mapped_column(ForeignKey("doubles_entries.id"))
    day_index: Mapped[int] = mapped_column(Integer)
    # 首日必填：意向队友
    partner_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    main_match_id: Mapped[str] = mapped_column(String(64))
    main_team_id: Mapped[str] = mapped_column(String(128))
    # 提交时快照的对手组合，用于判定换对手
    main_opponent_team_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    alt_match_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    alt_team_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    use_alt_on_opponent_change: Mapped[bool] = mapped_column(Boolean, default=False)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    submitted_at_ms: Mapped[int] = mapped_column(Integer, default=0)


class DoublesDayResult(Base):
    __tablename__ = "doubles_day_results"
    __table_args__ = (
        UniqueConstraint("doubles_entry_id", "day_index", name="uq_doubles_entry_day_result"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doubles_entry_id: Mapped[str] = mapped_column(ForeignKey("doubles_entries.id"))
    day_index: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(32))
    effective_match_id: Mapped[str] = mapped_column(String(64), default="")
    effective_team_id: Mapped[str] = mapped_column(String(128), default="")
    effective_team_name: Mapped[str] = mapped_column(String(128), default="")
    coeff: Mapped[float] = mapped_column(Float, default=1.0)
    personal_points: Mapped[float] = mapped_column(Float, default=0)
    coeff_points: Mapped[float] = mapped_column(Float, default=0)
    message: Mapped[str] = mapped_column(String(255), default="")
    settled_at_ms: Mapped[int] = mapped_column(Integer, default=0)


class DoublesConsumedTeam(Base):
    __tablename__ = "doubles_consumed_teams"
    __table_args__ = (
        UniqueConstraint("doubles_entry_id", "team_id", name="uq_doubles_entry_team"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doubles_entry_id: Mapped[str] = mapped_column(ForeignKey("doubles_entries.id"))
    team_id: Mapped[str] = mapped_column(String(128))
    team_name: Mapped[str] = mapped_column(String(128), default="")
    note: Mapped[str] = mapped_column(String(255), default="")


class DailyPick(Base):
    __tablename__ = "daily_picks"
    __table_args__ = (UniqueConstraint("entry_id", "day_index", name="uq_entry_day_pick"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[str] = mapped_column(ForeignKey("entries.id"))
    day_index: Mapped[int] = mapped_column(Integer)
    main_match_id: Mapped[str] = mapped_column(String(64))
    main_player_id: Mapped[str] = mapped_column(String(64))
    # 提交时快照的对手，用于判定换对手
    main_opponent_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    alt_match_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    alt_player_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    use_alt_on_opponent_change: Mapped[bool] = mapped_column(Boolean, default=False)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    submitted_at_ms: Mapped[int] = mapped_column(Integer, default=0)


class DayResult(Base):
    __tablename__ = "day_results"
    __table_args__ = (UniqueConstraint("entry_id", "day_index", name="uq_entry_day_result"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[str] = mapped_column(ForeignKey("entries.id"))
    day_index: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(32))  # survived | eliminated | revived | withdrawn
    effective_match_id: Mapped[str] = mapped_column(String(64), default="")
    effective_player_id: Mapped[str] = mapped_column(String(64), default="")
    effective_player_name: Mapped[str] = mapped_column(String(64), default="")
    points: Mapped[float] = mapped_column(Float, default=0)
    message: Mapped[str] = mapped_column(String(255), default="")
    settled_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(32), default="")


class SeasonEvent(Base):
    """爬虫写入的赛季巡回赛日历（与局内 Tournament 种子表分离）。"""

    __tablename__ = "season_events"
    __table_args__ = (UniqueConstraint("external_id", "season", name="uq_season_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_id: Mapped[str] = mapped_column(String(128), index=True)
    tour: Mapped[str] = mapped_column(String(8), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(255))
    name_zh: Mapped[str] = mapped_column(String(64), default="")
    level: Mapped[str] = mapped_column(String(32), default="")
    city: Mapped[str] = mapped_column(String(64), default="")
    country: Mapped[str] = mapped_column(String(64), default="")
    surface: Mapped[str] = mapped_column(String(32), default="")
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="")
    source: Mapped[str] = mapped_column(String(32), default="")
    singles_draw: Mapped[int] = mapped_column(Integer, default=0)
    raw_json: Mapped[str] = mapped_column(Text, default="{}")


class ReviveCard(Base):
    __tablename__ = "revive_cards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    level: Mapped[int] = mapped_column(Integer, default=1000)  # 赛事级别上限
    max_round: Mapped[str] = mapped_column(String(16), default="QF")
    eta: Mapped[float] = mapped_column(Float, default=0.8)
    label: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="available")  # available | used
    used_entry_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    used_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    # purchase | champion | other；仅 purchase 计入年度购买限额
    origin: Mapped[str] = mapped_column(String(16), default="other")
    # 夺冠发卡时记 entry.id，避免同一站重复发
    origin_ref: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    # singles | doubles：购买额度与使用分轨
    discipline: Mapped[str] = mapped_column(String(16), default="singles")
