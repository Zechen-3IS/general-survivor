from __future__ import annotations

import json
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models import Entry, Tournament, TournamentDay, User
from app.domain.day_labels import build_day_label_map, day_label_for, is_qual_day

_META_BLURB_MARKERS = ("模拟", "示意", "丘网", "级别示意", "本地 Seed", "非官网")


def public_blurb(raw: Optional[str]) -> str:
    """玩家可见简介：过滤掉实现/数据源类说明。"""
    text = (raw or "").strip()
    if not text:
        return ""
    if any(m in text for m in _META_BLURB_MARKERS):
        return ""
    return text


def tournament_to_dict(
    t: Tournament,
    days: Optional[List[TournamentDay]] = None,
    include_timeline: bool = True,
) -> dict:
    payload = {
        "id": t.id,
        "name": t.name,
        "tour": t.tour,
        "level": t.level,
        "city": t.city,
        "surface": t.surface,
        "capacity": t.capacity,
        "status": t.status,
        "statusLabel": t.status_label,
        "startDate": t.start_date.isoformat(),
        "endDate": t.end_date.isoformat(),
        "days": t.days,
        "byeN": t.bye_n,
        "qualByeN": int(getattr(t, "qual_bye_n", 0) or 0),
        "doublesByeN": int(getattr(t, "doubles_bye_n", 0) or 0),
        "entryCount": t.entry_count,
        "candidateCapacity": t.candidate_capacity,
        "blurb": public_blurb(t.blurb),
        "scoreLadder": json.loads(t.score_ladder_json or "[]"),
        "prizeLadder": json.loads(t.prize_ladder_json or "[]"),
    }
    if include_timeline:
        day_rows = days if days is not None else sorted(t.day_rows, key=lambda x: x.t)
        label_map = build_day_label_map(day_rows)
        main_n = 0
        timeline = []
        for d in day_rows:
            qual = is_qual_day(d)
            main_idx = None
            if not qual:
                main_n += 1
                main_idx = main_n
            timeline.append(
                {
                    "t": d.t,
                    "date": d.local_date.isoformat(),
                    "roundLabel": d.round_label,
                    "dayLabel": label_map.get(d.t, f"D{d.t}"),
                    "isQualifying": qual,
                    "mainDayIndex": main_idx,
                    "S": d.s_points,
                    "P": d.p_prize,
                    "note": d.note,
                }
            )
        payload["dayTimeline"] = timeline
    else:
        payload["dayTimeline"] = []
    return payload


def entry_to_dict(
    entry: Entry,
    tournament_name: str,
    *,
    days: Optional[List[TournamentDay]] = None,
) -> dict:
    label = f"D{entry.day_index}"
    is_qual = False
    main_day = None
    if days:
        label = day_label_for(days, int(entry.day_index or 0))
        label_map = build_day_label_map(days)
        # 反查是否资格赛日
        for d in days:
            if int(d.t) == int(entry.day_index or 0):
                is_qual = is_qual_day(d)
                break
        if not is_qual and label.startswith("D"):
            try:
                main_day = int(label[1:])
            except ValueError:
                main_day = None
    return {
        "id": entry.id,
        "tournamentId": entry.tournament_id,
        "tournamentName": tournament_name,
        "draw": entry.draw,
        "status": entry.status,
        "dayIndex": entry.day_index,
        "dayLabel": label,
        "isQualifyingDay": is_qual,
        "mainDayIndex": main_day,
        "hasByeDay1": bool(getattr(entry, "has_day1_bye", False)),
        "hasDay1Bye": bool(getattr(entry, "has_day1_bye", False)),
        "reviveUsed": entry.revive_used,
        "tournamentPoints": getattr(entry, "tournament_points", 0) or 0,
        "tournamentPrize": int(float(getattr(entry, "tournament_prize", 0) or 0)),
        "prizeEligible": getattr(entry, "prize_eligible", True),
    }


def user_to_dict(user: User, *, include_sensitive: bool = False) -> dict:
    row = {
        "id": user.id,
        "nickname": user.nickname,
        "openid": user.openid,
        "wallet": float(user.wallet or 0),
        "role": getattr(user, "role", None) or "player",
        "avatarUrl": user.avatar_url or "",
    }
    if include_sensitive:
        row["avatarUrl"] = user.avatar_url or ""
    return row


def ensure_demo_user(db: Session) -> User:
    user = db.query(User).filter(User.openid == "dev-openid-f3").one_or_none()
    if user:
        if (getattr(user, "role", None) or "player") != "admin":
            user.role = "admin"
            db.commit()
        return user
    user = User(openid="dev-openid-f3", nickname="开发者（API）", role="admin", wallet=500)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
