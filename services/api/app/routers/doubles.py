"""双打：席位、首日互选、个人/组合榜。"""

from __future__ import annotations

import time
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.domain.doubles_entry_ops import (
    finalize_day1_pairing,
    list_eligible_partner_user_ids,
)
from app.domain.doubles_rules import (
    RANDOM_PARTNER_ID,
    DoublesMainPick,
    daily_pair_coeff,
)
from app.domain.doubles_season_total import (
    compute_individual_doubles_total,
    compute_team_doubles_total,
    doubles_individual_leaderboard,
)
from app.models import (
    DoublesConsumedTeam,
    DoublesDailyPick,
    DoublesEntry,
    DoublesPair,
    Match,
    Tournament,
    User,
)

router = APIRouter(tags=["doubles"])


class DoublesDay1Body(BaseModel):
    partnerUserId: int  # 具体队友，或 -1 表示随机匹配
    mainMatchId: str
    mainTeamId: str
    altMatchId: Optional[str] = None
    altTeamId: Optional[str] = None
    useAltOnOpponentChange: bool = False


class DoublesPickBody(BaseModel):
    mainMatchId: str
    mainTeamId: str
    altMatchId: Optional[str] = None
    altTeamId: Optional[str] = None
    useAltOnOpponentChange: bool = False
    partnerUserId: Optional[int] = None  # 具体队友，或 -1 随机；仅未配对时需要


def _doubles_match_payload(m: Match) -> dict:
    def side(p1_id, p1_name, p1_rank, p2_id, p2_name, team_id):
        return {
            "teamId": team_id or "",
            "player1": {"id": p1_id, "name": p1_name, "rank": p1_rank},
            "player2": {"id": p2_id or "", "name": p2_name or ""} if p2_id or p2_name else None,
            "label": f"{p1_name}" + (f" / {p2_name}" if p2_name else ""),
        }

    return {
        "id": m.id,
        "dayIndex": m.day_index,
        "status": m.status,
        "court": m.court or "",
        "startHint": m.start_hint or "",
        "scoreText": m.score_text or "",
        "winnerTeamId": m.winner_team_id,
        "pickClosed": bool(
            (m.status or "") in ("in_progress", "finished")
            or (m.score_text or "").strip()
            or m.winner_team_id
            or m.winner_player_id
        ),
        "discipline": m.discipline or "doubles",
        "teamA": side(
            m.player_a_id,
            m.player_a_name,
            m.player_a_rank,
            m.player_a2_id,
            m.player_a2_name,
            m.team_a_id,
        ),
        "teamB": side(
            m.player_b_id,
            m.player_b_name,
            m.player_b_rank,
            m.player_b2_id,
            m.player_b2_name,
            m.team_b_id,
        ),
    }


@router.get("/tournaments/{tournament_id}/doubles/board")
def doubles_tournament_board(
    tournament_id: str,
    db: Session = Depends(get_db),
):
    """本站双打名单、选人记录与分数。该段未全部完赛前不公示选人。"""
    from app.domain.board_privacy import build_doubles_tournament_board

    t = db.get(Tournament, tournament_id)
    if not t:
        raise HTTPException(status_code=404, detail="赛事不存在")
    return build_doubles_tournament_board(db, tournament_id)


@router.get("/tournaments/{tournament_id}/doubles/me")
def my_doubles_entry(
    tournament_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de:
        return {"entry": None, "partners": []}
    partners = []
    for uid in list_eligible_partner_user_ids(
        db, tournament_id=tournament_id, exclude_user_id=user.id
    ):
        u = db.get(User, uid)
        partners.append({"userId": uid, "nickname": u.nickname if u else f"用户{uid}"})
    pair = db.get(DoublesPair, de.pair_id) if de.pair_id else None
    partner = db.get(User, de.partner_user_id) if de.partner_user_id else None
    return {
        "entry": {
            "id": de.id,
            "status": de.status,
            "partnerNickname": partner.nickname if partner else "",
            "playStatus": de.play_status,
            "dayIndex": de.day_index,
            "partnerUserId": de.partner_user_id,
            "pairId": de.pair_id,
            "personalPoints": de.personal_points,
            "coeffPoints": de.coeff_points,
            "teamPoints": pair.team_points if pair else None,
            "reviveUsed": de.revive_used,
        },
        "partners": partners,
    }


@router.post("/tournaments/{tournament_id}/doubles/day1")
def submit_doubles_day1(
    tournament_id: str,
    body: DoublesDay1Body,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """首日：强制队友 + 主选组合；写意向并尝试互选结算。"""
    tour = db.get(Tournament, tournament_id)
    if not tour:
        raise HTTPException(status_code=404, detail="赛事不存在")
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de:
        raise HTTPException(status_code=400, detail="无本站双打席位（须先有单打落位）")
    if de.status == "paired":
        raise HTTPException(status_code=400, detail="已完成双打配对")
    from app.domain.match_pick_lock import match_unpickable_reason, refresh_scoreboard_for_pick

    refresh_scoreboard_for_pick(db, tournament_id)
    # failed_pair 可改选指定队友或随机匹配后重新提交
    partner_id = int(body.partnerUserId)
    if partner_id == user.id:
        raise HTTPException(status_code=400, detail="不能选择自己为队友")
    if partner_id != RANDOM_PARTNER_ID:
        allowed = set(
            list_eligible_partner_user_ids(
                db, tournament_id=tournament_id, exclude_user_id=user.id
            )
        )
        if partner_id not in allowed:
            raise HTTPException(status_code=400, detail="队友须为本站有双打席的其他玩家")
    if not body.mainMatchId or not body.mainTeamId:
        raise HTTPException(status_code=400, detail="须同时提交主选组合")

    now = int(time.time() * 1000)
    pick = db.scalar(
        select(DoublesDailyPick).where(
            DoublesDailyPick.doubles_entry_id == de.id,
            DoublesDailyPick.day_index == 1,
        )
    )
    from app.domain.pick_resolution import opponent_team_id

    main_m = db.get(Match, body.mainMatchId)
    if not main_m or main_m.tournament_id != tournament_id or (main_m.discipline or "") != "doubles":
        raise HTTPException(status_code=400, detail="无效的双打场次")
    if int(main_m.day_index or 0) != 1:
        raise HTTPException(status_code=400, detail="首日请选择当前轮次/半区的场次")
    blocked = match_unpickable_reason(main_m, role="主选比赛")
    if blocked:
        raise HTTPException(status_code=400, detail=blocked)
    if body.altMatchId:
        alt_m = db.get(Match, body.altMatchId)
        blocked = match_unpickable_reason(alt_m, role="备选比赛")
        if blocked:
            raise HTTPException(status_code=400, detail=blocked)
    opp_team = opponent_team_id(main_m, body.mainTeamId) if main_m else None
    if pick:
        pick.partner_user_id = partner_id
        pick.main_match_id = body.mainMatchId
        pick.main_team_id = body.mainTeamId
        pick.main_opponent_team_id = opp_team
        pick.alt_match_id = body.altMatchId
        pick.alt_team_id = body.altTeamId
        pick.use_alt_on_opponent_change = body.useAltOnOpponentChange
        pick.submitted_at_ms = now
    else:
        db.add(
            DoublesDailyPick(
                doubles_entry_id=de.id,
                day_index=1,
                partner_user_id=partner_id,
                main_match_id=body.mainMatchId,
                main_team_id=body.mainTeamId,
                main_opponent_team_id=opp_team,
                alt_match_id=body.altMatchId,
                alt_team_id=body.altTeamId,
                use_alt_on_opponent_change=body.useAltOnOpponentChange,
                submitted_at_ms=now,
            )
        )
    de.status = "pending_pair"
    db.flush()

    # 收集本站所有已提交首日意向者：互选 + 随机池
    day1_picks = list(
        db.scalars(
            select(DoublesDailyPick)
            .join(DoublesEntry, DoublesEntry.id == DoublesDailyPick.doubles_entry_id)
            .where(
                DoublesEntry.tournament_id == tournament_id,
                DoublesDailyPick.day_index == 1,
                DoublesDailyPick.partner_user_id.is_not(None),
            )
        )
    )
    intentions: List[tuple] = []
    for p in day1_picks:
        owner = db.get(DoublesEntry, p.doubles_entry_id)
        if owner and p.partner_user_id is not None:
            intentions.append((owner.user_id, int(p.partner_user_id)))
    result = finalize_day1_pairing(db, tournament_id=tournament_id, intentions=intentions)
    db.commit()
    db.refresh(de)
    return {
        "ok": True,
        "status": de.status,
        "pairId": de.pair_id,
        "partnerUserId": de.partner_user_id,
        "pairing": result,
        "message": (
            "双打配对成功"
            if de.status == "paired"
            else (
                "已加入随机匹配池，等待其他玩家"
                if partner_id == RANDOM_PARTNER_ID
                else "已提交意向，等待队友互选并提交首日主选"
            )
        ),
    }


@router.get("/rankings/doubles/individual")
def rankings_doubles_individual(
    tour: str = "ATP",
    limit: int = 100,
    db: Session = Depends(get_db),
):
    return {
        "tour": tour.upper(),
        "mode": "individual",
        "board": doubles_individual_leaderboard(db, tour=tour, limit=limit),
    }


@router.get("/rankings/doubles/me")
def rankings_doubles_me(
    tour: str = "ATP",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    indiv = compute_individual_doubles_total(db, user.id, tour=tour)
    # 最近一对搭档的组合榜（若有）
    de = db.scalar(
        select(DoublesEntry)
        .where(DoublesEntry.user_id == user.id, DoublesEntry.status == "paired")
        .order_by(DoublesEntry.created_at_ms.desc())
    )
    team = None
    if de and de.partner_user_id:
        team_total = compute_team_doubles_total(
            db, user.id, int(de.partner_user_id), tour=tour
        )
        partner = db.get(User, de.partner_user_id)
        team = {
            "partnerUserId": de.partner_user_id,
            "partnerNickname": partner.nickname if partner else "",
            "total": team_total.total,
            "counted": len(team_total.counted),
            "bestN": team_total.best_n,
        }
    return {
        "tour": tour.upper(),
        "individual": {
            "total": indiv.total,
            "counted": len(indiv.counted),
            "bestN": indiv.best_n,
            "events": [
                {
                    "tournamentId": r.tournament_id,
                    "name": r.name,
                    "points": r.points,
                    "endDate": r.end_date.isoformat(),
                }
                for r in indiv.counted
            ],
        },
        "team": team,
    }


@router.get("/tournaments/{tournament_id}/doubles/coeff-preview")
def coeff_preview(
    tournament_id: str,
    dayIndex: int = 1,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """预览与队友当日主选的系数（调试/前端展示）。"""
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de or not de.partner_user_id or de.status != "paired":
        return {"coeff": 1.0, "reason": "unpaired"}
    my_pick = db.scalar(
        select(DoublesDailyPick).where(
            DoublesDailyPick.doubles_entry_id == de.id,
            DoublesDailyPick.day_index == dayIndex,
        )
    )
    partner_entry = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == de.partner_user_id,
        )
    )
    their_pick = None
    if partner_entry:
        their_pick = db.scalar(
            select(DoublesDailyPick).where(
                DoublesDailyPick.doubles_entry_id == partner_entry.id,
                DoublesDailyPick.day_index == dayIndex,
            )
        )
    a = (
        DoublesMainPick(
            user_id=user.id,
            match_id=my_pick.main_match_id if my_pick else "",
            team_id=my_pick.main_team_id if my_pick else "",
            alive=de.play_status == "alive",
        )
        if my_pick
        else None
    )
    b = (
        DoublesMainPick(
            user_id=int(de.partner_user_id),
            match_id=their_pick.main_match_id if their_pick else "",
            team_id=their_pick.main_team_id if their_pick else "",
            alive=(partner_entry.play_status == "alive") if partner_entry else False,
        )
        if their_pick
        else None
    )
    return {"coeff": daily_pair_coeff(a, b), "dayIndex": dayIndex}


@router.get("/tournaments/{tournament_id}/doubles/pick-board")
def doubles_pick_board(
    tournament_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de:
        raise HTTPException(status_code=400, detail="无本站双打席位")
    from app.domain.match_pick_lock import refresh_scoreboard_for_pick

    refresh_scoreboard_for_pick(db, tournament_id)
    day_index = int(de.day_index or 1) if de.status == "paired" else 1
    matches = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == tournament_id,
                Match.discipline == "doubles",
                Match.day_index == day_index,
            )
        )
    )
    consumed = {
        c.team_id
        for c in db.scalars(
            select(DoublesConsumedTeam).where(DoublesConsumedTeam.doubles_entry_id == de.id)
        )
    }
    pick = db.scalar(
        select(DoublesDailyPick).where(
            DoublesDailyPick.doubles_entry_id == de.id,
            DoublesDailyPick.day_index == day_index,
        )
    )
    need_partner = de.status in ("eligible", "pending_pair", "failed_pair")
    partners = []
    if need_partner:
        for uid in list_eligible_partner_user_ids(
            db, tournament_id=tournament_id, exclude_user_id=user.id
        ):
            u = db.get(User, uid)
            partners.append({"userId": uid, "nickname": u.nickname if u else f"用户{uid}"})
    partner = db.get(User, de.partner_user_id) if de.partner_user_id else None
    from app.domain.doubles_segments import segment_label_for_matches

    all_dbl = list(
        db.scalars(
            select(Match).where(
                Match.tournament_id == tournament_id,
                Match.discipline == "doubles",
            )
        )
    )
    segment_label = segment_label_for_matches(matches, all_matches=all_dbl)
    return {
        "doublesEntryId": de.id,
        "status": de.status,
        "playStatus": de.play_status,
        "dayIndex": day_index,
        "segmentLabel": segment_label,
        "roundLabel": segment_label,
        "partnerUserId": de.partner_user_id,
        "partnerNickname": partner.nickname if partner else "",
        "needPartner": need_partner,
        "randomPartnerId": RANDOM_PARTNER_ID,
        "partners": partners,
        "consumedTeamIds": sorted(consumed),
        "matches": [_doubles_match_payload(m) for m in matches],
        "currentPick": (
            {
                "mainMatchId": pick.main_match_id,
                "mainTeamId": pick.main_team_id,
                "altMatchId": pick.alt_match_id,
                "altTeamId": pick.alt_team_id,
                "useAltOnOpponentChange": bool(pick.use_alt_on_opponent_change),
                "partnerUserId": pick.partner_user_id,
                "locked": pick.locked,
            }
            if pick
            else None
        ),
        "hasDay1Bye": bool(getattr(de, "has_day1_bye", False)),
        "personalPoints": de.personal_points,
        "coeffPoints": de.coeff_points,
    }


@router.post("/tournaments/{tournament_id}/doubles/pick")
def submit_doubles_pick(
    tournament_id: str,
    body: DoublesPickBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """提交当前比赛日双打主选；未配对时须带 partnerUserId（等同首日）。"""
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de:
        raise HTTPException(status_code=400, detail="无本站双打席位")
    if de.status == "paired" and de.play_status != "alive":
        raise HTTPException(status_code=400, detail="已出局，无法选人")
    # failed_pair 允许改选队友/随机匹配后重新走首日配对
    from app.domain.match_pick_lock import match_unpickable_reason, refresh_scoreboard_for_pick

    refresh_scoreboard_for_pick(db, tournament_id)

    match = db.get(Match, body.mainMatchId)
    if not match or match.tournament_id != tournament_id or (match.discipline or "") != "doubles":
        raise HTTPException(status_code=400, detail="无效的双打场次")
    if body.mainTeamId not in (match.team_a_id, match.team_b_id):
        raise HTTPException(status_code=400, detail="主选组合不属于该场")
    blocked = match_unpickable_reason(match, role="主选比赛")
    if blocked:
        raise HTTPException(status_code=400, detail=blocked)

    day_index = int(de.day_index or 1) if de.status == "paired" else 1
    if int(match.day_index or 0) != day_index:
        raise HTTPException(status_code=400, detail="请选择当前轮次/半区的场次")

    consumed = {
        c.team_id
        for c in db.scalars(
            select(DoublesConsumedTeam).where(DoublesConsumedTeam.doubles_entry_id == de.id)
        )
    }
    if body.mainTeamId in consumed:
        raise HTTPException(status_code=400, detail="该组合已消耗")

    now = int(time.time() * 1000)
    need_partner = de.status in ("eligible", "pending_pair", "failed_pair")
    partner_id = int(body.partnerUserId) if body.partnerUserId is not None else None
    if need_partner:
        if partner_id is None or partner_id == user.id:
            raise HTTPException(status_code=400, detail="须选择同站队友或随机匹配")
        if partner_id != RANDOM_PARTNER_ID:
            allowed = set(
                list_eligible_partner_user_ids(
                    db, tournament_id=tournament_id, exclude_user_id=user.id
                )
            )
            if partner_id not in allowed:
                raise HTTPException(status_code=400, detail="队友无效")

    pick = db.scalar(
        select(DoublesDailyPick).where(
            DoublesDailyPick.doubles_entry_id == de.id,
            DoublesDailyPick.day_index == day_index,
        )
    )
    if pick and pick.locked:
        raise HTTPException(status_code=400, detail="当日选人已锁定")
    from app.domain.pick_resolution import opponent_team_id

    opp_team = opponent_team_id(match, body.mainTeamId)
    if body.altMatchId and body.altTeamId:
        if body.altMatchId == body.mainMatchId:
            raise HTTPException(status_code=400, detail="备选须与主选为不同场")
        alt_m = db.get(Match, body.altMatchId)
        if (
            not alt_m
            or alt_m.tournament_id != tournament_id
            or (alt_m.discipline or "") != "doubles"
        ):
            raise HTTPException(status_code=400, detail="无效的备选双打场次")
        if body.altTeamId not in (alt_m.team_a_id, alt_m.team_b_id):
            raise HTTPException(status_code=400, detail="备选组合不属于该场")
        if int(alt_m.day_index or 0) != day_index:
            raise HTTPException(status_code=400, detail="备选须为当日场次")
        if body.altTeamId in consumed:
            raise HTTPException(status_code=400, detail="备选组合已消耗")
        blocked = match_unpickable_reason(alt_m, role="备选比赛")
        if blocked:
            raise HTTPException(status_code=400, detail=blocked)

    if pick:
        pick.main_match_id = body.mainMatchId
        pick.main_team_id = body.mainTeamId
        pick.main_opponent_team_id = opp_team
        pick.alt_match_id = body.altMatchId
        pick.alt_team_id = body.altTeamId
        pick.use_alt_on_opponent_change = body.useAltOnOpponentChange
        pick.submitted_at_ms = now
        if need_partner:
            pick.partner_user_id = partner_id
    else:
        db.add(
            DoublesDailyPick(
                doubles_entry_id=de.id,
                day_index=day_index,
                partner_user_id=partner_id if need_partner else de.partner_user_id,
                main_match_id=body.mainMatchId,
                main_team_id=body.mainTeamId,
                main_opponent_team_id=opp_team,
                alt_match_id=body.altMatchId,
                alt_team_id=body.altTeamId,
                use_alt_on_opponent_change=body.useAltOnOpponentChange,
                submitted_at_ms=now,
            )
        )

    pairing = None
    if need_partner:
        de.status = "pending_pair"
        db.flush()
        day1_picks = list(
            db.scalars(
                select(DoublesDailyPick)
                .join(DoublesEntry, DoublesEntry.id == DoublesDailyPick.doubles_entry_id)
                .where(
                    DoublesEntry.tournament_id == tournament_id,
                    DoublesDailyPick.day_index == 1,
                    DoublesDailyPick.partner_user_id.is_not(None),
                )
            )
        )
        intentions = []
        for p in day1_picks:
            owner = db.get(DoublesEntry, p.doubles_entry_id)
            if owner and p.partner_user_id is not None:
                intentions.append((owner.user_id, int(p.partner_user_id)))
        pairing = finalize_day1_pairing(
            db, tournament_id=tournament_id, intentions=intentions
        )

    db.commit()
    db.refresh(de)
    wait_msg = ""
    if need_partner and de.status != "paired":
        wait_msg = (
            " · 已加入随机匹配池"
            if partner_id == RANDOM_PARTNER_ID
            else " · 等待队友互选"
        )
    return {
        "ok": True,
        "status": de.status,
        "dayIndex": day_index,
        "pairId": de.pair_id,
        "partnerUserId": de.partner_user_id,
        "pairing": pairing,
        "message": (
            "双打选人已提交 · 配对成功"
            if de.status == "paired" and need_partner
            else f"双打选人已提交{wait_msg}"
        ),
    }


@router.get("/tournaments/{tournament_id}/doubles/revive-eligibility")
def doubles_revive_elig(
    tournament_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de:
        raise HTTPException(status_code=404, detail="无双打对局")
    from app.domain.doubles_revive import doubles_revive_eligibility

    return doubles_revive_eligibility(db, de, user)


@router.post("/tournaments/{tournament_id}/doubles/revive")
def doubles_revive(
    tournament_id: str,
    cardId: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    de = db.scalar(
        select(DoublesEntry).where(
            DoublesEntry.tournament_id == tournament_id,
            DoublesEntry.user_id == user.id,
        )
    )
    if not de:
        raise HTTPException(status_code=404, detail="无双打对局")
    from app.domain.doubles_revive import use_doubles_revive_card

    return use_doubles_revive_card(db, user, de.id, card_id=cardId)


@router.get("/rankings/doubles/teams")
def rankings_doubles_teams(
    tour: str = "ATP",
    limit: int = 50,
    db: Session = Depends(get_db),
):
    """组合榜：按已配对组合汇总 team_points 再套年/Race 配额。"""
    tour_u = (tour or "ATP").upper()
    pairs = list(
        db.scalars(
            select(DoublesPair)
            .join(Tournament, Tournament.id == DoublesPair.tournament_id)
            .where(Tournament.tour == tour_u)
        )
    )
    # 去重 (lo,hi)
    seen = set()
    board = []
    for p in pairs:
        key = (p.user_a_id, p.user_b_id)
        if key in seen:
            continue
        seen.add(key)
        total = compute_team_doubles_total(db, p.user_a_id, p.user_b_id, tour=tour_u)
        ua = db.get(User, p.user_a_id)
        ub = db.get(User, p.user_b_id)
        board.append(
            {
                "userAId": p.user_a_id,
                "userBId": p.user_b_id,
                "nicknameA": ua.nickname if ua else f"用户{p.user_a_id}",
                "nicknameB": ub.nickname if ub else f"用户{p.user_b_id}",
                "total": total.total,
                "counted": len(total.counted),
                "bestN": total.best_n,
            }
        )
    board.sort(key=lambda x: (-x["total"], x["userAId"], x["userBId"]))
    return {"tour": tour_u, "mode": "team", "board": board[:limit]}
