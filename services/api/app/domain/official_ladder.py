"""把官方「轮次积分/奖金」映射为幸存者每日 S_t / P_t。

规则对应：
- 玩家在第 t 日幸存 → 结算 S_t；当日奖池为 P_t（幸存玩家均分）。
- S 取自丘网签表 PAP 官方积分；P 取自官方奖金（美元）÷100 后四舍五入，作为虚拟币。
- 比赛日「打的是 R」时，幸存 = 赢下该轮 → 取下一档结果（打 F 幸存 → W）。
- 同一轮跨多日时，在上一档与本档之间线性插值，再向下取整，保证整数且严格递增。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from app.crawl.live_tennis_pap import RoundPrize, _get_text

# 结果档位从低到高（含资格赛）
RESULT_ORDER = [
    "Q1",
    "Q2",
    "Q3",
    "Qualify",
    "R128",
    "R64",
    "R32",
    "R16",
    "QF",
    "SF",
    "F",
    "W",
]

# 「比赛轮」顺序（资格赛 + 正赛；不含 W）
PLAY_ORDER = ["Q1", "Q2", "Q3", "Q4", "R128", "R64", "R32", "R16", "QF", "SF", "F"]

# 正赛轮次缩写（不可当成资格赛：QF 以 Q 开头）
MAIN_ROUND_LABELS = frozenset(
    {"R128", "R64", "R32", "R16", "QF", "QTR", "SF", "F", "W"}
)


def is_qual_round_label(label: str) -> bool:
    """是否资格赛轮次标签。QF/QTR 是八强，不是资格赛。"""
    lab = (label or "").strip().upper()
    if not lab:
        return False
    if lab in MAIN_ROUND_LABELS:
        return False
    if lab in ("Q1", "Q2", "Q3", "Q4", "QUALIFY", "QUAL"):
        return True
    if "QUAL" in lab:
        return True
    # Q1ST / Q2ND 等
    if lab.startswith("Q") and lab not in MAIN_ROUND_LABELS:
        return True
    return False


@dataclass
class DayLadderRow:
    t: int
    local_date: date
    round_label: str  # 当日比赛轮 / 展示轮
    s_points: float
    p_prize: float
    result_round: str  # 对应官方结果档
    note: str = ""


@dataclass
class OfficialLadder:
    days: List[DayLadderRow]
    score_ladder: List[float]  # index 0 = 首段签表 S0（资格赛优先），其后为各日 S
    prize_ladder: List[float]  # index 0 = 对应 P0
    source: str
    # 各签表首日出局分 = 该签表首轮 PAP 基线（如女单Q的 Q1=1）
    s0_qual: float = 0.0
    s0_main: float = 0.0
    p0_qual: float = 0.0
    p0_main: float = 0.0


def _by_round(rows: Sequence[RoundPrize]) -> Dict[str, RoundPrize]:
    return {r.round: r for r in rows}


def _next_result(played: str, available: Optional[Sequence[str]] = None) -> str:
    played = (played or "").upper()
    if played == "F":
        return "W"
    if played not in RESULT_ORDER:
        return played
    i = RESULT_ORDER.index(played)
    avail = {a for a in (available or [])}
    for j in range(i + 1, len(RESULT_ORDER)):
        cand = RESULT_ORDER[j]
        if not avail or cand in avail:
            return cand
    return played


def _survivor_round_to_played(label: str, available: Sequence[str]) -> str:
    """丘网幸存者 R1/R2/… → PAP 的 R128/R64/…"""
    lab = (label or "").upper()
    avail = [a for a in PLAY_ORDER if a in available]
    if lab in ("QF", "SF", "F"):
        return lab if lab in available or lab in avail else (avail[-1] if avail else lab)
    m = re.fullmatch(r"R(\d+)", lab)
    if m and avail:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(avail):
            return avail[idx]
    if lab in available:
        return lab
    return avail[0] if avail else lab


def fetch_survivor_day_rounds(
    draw_id: str, year: int, *, tour: str
) -> List[Tuple[str, Optional[date]]]:
    """拉取丘网幸存者页的每日轮次；失败返回空。

    返回 [(round_label, local_date|None), ...]，顺序即 Day1..n。
    日期不可靠时返回 None，由上层用赛历起止日均分。
    """
    tour_u = (tour or "ATP").upper()
    sex = "MS" if tour_u == "ATP" else "WS"
    url = f"https://www.live-tennis.cn/zh/survivor/event/{draw_id}/{year}/{sex}/my"
    try:
        html = _get_text(url, referer=url)
    except Exception:  # noqa: BLE001
        return []
    rounds = re.findall(r"当前轮次：([A-Z0-9]+)", html)
    if not rounds:
        return []
    # 仅返回轮次序列；日期交给赛历插值，避免选人卡片日期错位
    return [(rnd, None) for rnd in rounds]


def _lerp(a: float, b: float, t: float) -> float:
    return float(a + (b - a) * t)


def _floor_int(v: float) -> float:
    """向下取整为非负整数（以 float 存，便于与既有字段兼容）。"""
    return float(math.floor(float(v)))


GAME_PRIZE_DIVISOR = 100.0


def to_game_prize(usd: float) -> float:
    """真实奖金（美元）→ 虚拟币：÷100 后四舍五入（正数 half-up）。"""
    x = max(0.0, float(usd or 0.0)) / GAME_PRIZE_DIVISOR
    return float(math.floor(x + 0.5))


def _ensure_strict_increase(vals: List[float], *, step: float = 1.0) -> List[float]:
    """保证严格递增的整数序列（插值撞车或官方同档时 +step）。"""
    if not vals:
        return vals
    out = [_floor_int(vals[0])]
    for v in vals[1:]:
        v = _floor_int(v)
        if v <= out[-1]:
            v = out[-1] + step
        out.append(v)
    return out


def build_day_ladder(
    pap_rows: Sequence[RoundPrize],
    *,
    start_date: date,
    end_date: date,
    day_rounds: Optional[Sequence[Tuple[str, Optional[date]]]] = None,
) -> OfficialLadder:
    """pap_rows: 单分区（如男单）官方表。"""
    by_r = _by_round(pap_rows)
    if not by_r:
        raise ValueError("PAP 分区为空")

    available_play = [r for r in PLAY_ORDER if r in by_r]
    if not available_play and "F" in by_r:
        available_play = ["F"]

    # 构造每日「比赛轮」
    schedule: List[Tuple[str, date]] = []
    if day_rounds:
        n = len(day_rounds)
        span_days = max(0, (end_date - start_date).days)
        for i, (lab, d) in enumerate(day_rounds):
            played = _survivor_round_to_played(lab, available_play)
            if d is not None and start_date <= d <= end_date:
                local = d
            elif n <= 1:
                local = start_date
            else:
                # 按日序把赛历窗口均分到各比赛日
                off = round(i * span_days / (n - 1)) if n > 1 else 0
                local = start_date + timedelta(days=off)
                if local > end_date:
                    local = end_date
            schedule.append((played, local))
    else:
        # 无幸存者日程：默认「一轮一日」（250≈5 天），勿把含资格赛的 ESPN 日历窗口
        # （如布里斯班 1/1–1/12）逐日展开成 12 个选人日。
        rounds = available_play or ["F"]
        n = len(rounds)
        span_days = max(0, (end_date - start_date).days)
        for i, played in enumerate(rounds):
            if n <= 1:
                local = start_date
            else:
                off = round(i * span_days / (n - 1))
                local = start_date + timedelta(days=off)
                if local > end_date:
                    local = end_date
            schedule.append((played, local))

    # 分组：同一比赛轮跨多日 → 从该轮「出局档」线性插到「晋级档」
    groups: List[Tuple[str, List[Tuple[int, date]]]] = []
    for idx, (played, local) in enumerate(schedule):
        if not groups or groups[-1][0] != played:
            groups.append((played, []))
        groups[-1][1].append((idx, local))

    rows_by_idx: Dict[int, DayLadderRow] = {}
    available_results = set(by_r.keys())
    # 各签表首轮 PAP 基线 = 该签表首日出局分 S0（规则：第 t 日出局 → S_{t-1}）
    s0_qual: Optional[float] = None
    s0_main: Optional[float] = None
    p0_qual: Optional[float] = None
    p0_main: Optional[float] = None
    for played, items in groups:
        result = _next_result(played, available_results)
        if result not in by_r:
            result = played if played in by_r else result
        baseline = by_r.get(played)
        target = by_r.get(result) or by_r.get(played)
        if not target:
            continue
        base_pts = float(baseline.points) if baseline else 0.0
        base_prize = to_game_prize(float(baseline.prize) if baseline else 0.0)
        # 若目标不高于基线（极少见），略抬高目标以保持可插值
        tgt_pts = float(target.points)
        tgt_prize = to_game_prize(float(target.prize))
        if tgt_pts <= base_pts:
            tgt_pts = base_pts + max(1.0, base_pts * 0.05)
        if tgt_prize <= base_prize:
            tgt_prize = base_prize + max(1.0, base_prize * 0.05)
        is_q = is_qual_round_label(played)
        if is_q and s0_qual is None:
            s0_qual = _floor_int(base_pts)
            p0_qual = _floor_int(base_prize)
        if not is_q and s0_main is None:
            s0_main = _floor_int(base_pts)
            p0_main = _floor_int(base_prize)
        n = len(items)
        for j, (idx, local) in enumerate(items):
            frac = (j + 1) / n
            rows_by_idx[idx] = DayLadderRow(
                t=idx + 1,
                local_date=local,
                round_label=played,
                s_points=_floor_int(_lerp(base_pts, tgt_pts, frac)),
                p_prize=_floor_int(_lerp(base_prize, tgt_prize, frac)),
                result_round=result,
                note=f"官方 {played}→{result}",
            )

    ordered = [rows_by_idx[i] for i in range(len(schedule)) if i in rows_by_idx]
    if not ordered:
        raise ValueError("未能生成比赛日梯")

    # 资格赛与正赛分开保证严格递增，互不挤压；总分 = 资格赛分 + 正赛分
    qual_seg = [r for r in ordered if is_qual_round_label(r.round_label)]
    main_seg = [r for r in ordered if not is_qual_round_label(r.round_label)]
    for segment in (qual_seg, main_seg):
        if not segment:
            continue
        s_vals = _ensure_strict_increase([r.s_points for r in segment])
        p_vals = _ensure_strict_increase([r.p_prize for r in segment])
        for r, s, p in zip(segment, s_vals, p_vals):
            r.s_points = float(s)
            r.p_prize = float(p)

    s0_q = float(s0_qual if s0_qual is not None else 0.0)
    s0_m = float(s0_main if s0_main is not None else 0.0)
    p0_q = float(p0_qual if p0_qual is not None else 0.0)
    p0_m = float(p0_main if p0_main is not None else 0.0)
    # 保证 S0 < 该签表首日 S（严格递增）；PAP 基线撞车时退一档
    if qual_seg and s0_q >= qual_seg[0].s_points:
        s0_q = max(0.0, qual_seg[0].s_points - 1.0)
    if main_seg and s0_m >= main_seg[0].s_points:
        s0_m = max(0.0, main_seg[0].s_points - 1.0)
    if qual_seg and p0_q >= qual_seg[0].p_prize:
        p0_q = max(0.0, qual_seg[0].p_prize - 1.0)
    if main_seg and p0_m >= main_seg[0].p_prize:
        p0_m = max(0.0, main_seg[0].p_prize - 1.0)

    # 签表首日 note 写入 S0，回放/结算无上一存活日时读取
    if qual_seg:
        q0 = qual_seg[0]
        q0.note = f"{q0.note} · S0={s0_q:g}" if q0.note else f"S0={s0_q:g}"
    if main_seg:
        m0 = main_seg[0]
        m0.note = f"{m0.note} · S0={s0_m:g}" if m0.note else f"S0={s0_m:g}"

    for i, r in enumerate(ordered, start=1):
        r.t = i

    # score_ladder[0]：有资格赛时用资格赛 S0，否则正赛 S0（兼容旧「首日出局看 ladder[0]」）
    s0_primary = s0_q if qual_seg else s0_m
    p0_primary = p0_q if qual_seg else p0_m
    score = [s0_primary] + [r.s_points for r in ordered]
    prize = [p0_primary] + [r.p_prize for r in ordered]
    return OfficialLadder(
        days=ordered,
        score_ladder=score,
        prize_ladder=prize,
        source="live-tennis-pap",
        s0_qual=s0_q,
        s0_main=s0_m,
        p0_qual=p0_q,
        p0_main=p0_m,
    )


def build_ladder_for_tour(
    pap_sections: Dict[str, List[RoundPrize]],
    *,
    tour: str,
    start_date: date,
    end_date: date,
    draw_id: str = "",
    year: int = 0,
    use_survivor_schedule: bool = True,
    discipline: str = "singles",
) -> OfficialLadder:
    tour_u = (tour or "ATP").upper()
    disc = (discipline or "singles").lower()
    if disc == "doubles":
        key = "男双" if tour_u == "ATP" else "女双"
    else:
        key = "男单" if tour_u == "ATP" else "女单"
    rows = pap_sections.get(key) or []
    if not rows:
        raise ValueError(f"PAP 无 {key} 分区")
    day_rounds = None
    # 双打日程暂按轮次一日展开（无独立幸存者双打日表时）
    if disc == "singles" and use_survivor_schedule and draw_id and year:
        raw = fetch_survivor_day_rounds(draw_id, year, tour=tour_u)
        if raw:
            day_rounds = raw
    return build_day_ladder(
        rows,
        start_date=start_date,
        end_date=end_date,
        day_rounds=day_rounds,
    )
