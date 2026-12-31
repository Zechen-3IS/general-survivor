"""密保问题目录、答案校验与找回密码核对。"""

from __future__ import annotations

import re
import threading
import time
from typing import Iterable, List, Sequence

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models import User, UserSecurityAnswer

QUESTION_COUNT = 3
RECOVER_NEED = 2
ANSWER_MIN = 1
ANSWER_MAX = 32

SECURITY_QUESTIONS = (
    {"id": "birth_city", "text": "你的出生城市是？"},
    {"id": "mother_name", "text": "你母亲的名字是？"},
    {"id": "father_name", "text": "你父亲的名字是？"},
    {"id": "primary_school", "text": "你的小学叫什么？"},
    {"id": "favorite_player", "text": "你最喜欢的网球选手是？"},
    {"id": "first_pet", "text": "你的第一只宠物叫什么？"},
    {"id": "best_friend", "text": "你最好的朋友叫什么？"},
    {"id": "favorite_food", "text": "你最喜欢的食物是？"},
    {"id": "childhood_nick", "text": "你童年的绰号是？"},
    {"id": "favorite_movie", "text": "你最喜欢的一部电影是？"},
    {"id": "first_sport", "text": "你学会的第一项运动是？"},
    {"id": "childhood_hero", "text": "你少年时最崇拜的人是谁？"},
)

_QUESTION_BY_ID = {q["id"]: q["text"] for q in SECURITY_QUESTIONS}

_RECOVER_FAILS: dict[str, list[float]] = {}
_RECOVER_LOCK = threading.Lock()
_RECOVER_WINDOW_SEC = 15 * 60
_RECOVER_MAX_FAILS = 8


def question_catalog() -> list[dict]:
    return [{"id": q["id"], "text": q["text"]} for q in SECURITY_QUESTIONS]


def question_text(question_id: str) -> str:
    return _QUESTION_BY_ID.get(question_id) or ""


def normalize_answer(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"\s+", "", text)
    return text.casefold()


def _validate_answer(raw: str) -> str:
    answer = normalize_answer(raw)
    if len(answer) < ANSWER_MIN or len(answer) > ANSWER_MAX:
        raise HTTPException(status_code=400, detail="密保答案须为 1–32 个字")
    if "\n" in (raw or "") or "\r" in (raw or ""):
        raise HTTPException(status_code=400, detail="密保答案须为 1–32 个字")
    return answer


def parse_security_items(items: Sequence[object] | None) -> list[tuple[str, str]]:
    rows = list(items or [])
    if len(rows) != QUESTION_COUNT:
        raise HTTPException(status_code=400, detail="请设置 3 个密保问题")
    seen: set[str] = set()
    parsed: list[tuple[str, str]] = []
    for item in rows:
        qid = str(getattr(item, "questionId", None) or (item.get("questionId") if isinstance(item, dict) else "") or "").strip()
        answer_raw = getattr(item, "answer", None)
        if answer_raw is None and isinstance(item, dict):
            answer_raw = item.get("answer")
        if qid not in _QUESTION_BY_ID:
            raise HTTPException(status_code=400, detail="请选择有效的密保问题")
        if qid in seen:
            raise HTTPException(status_code=400, detail="3 个密保问题不能重复")
        seen.add(qid)
        parsed.append((qid, _validate_answer(str(answer_raw or ""))))
    return parsed


def list_user_questions(db: Session, user_id: int) -> list[UserSecurityAnswer]:
    return list(
        db.scalars(
            select(UserSecurityAnswer)
            .where(UserSecurityAnswer.user_id == user_id)
            .order_by(UserSecurityAnswer.slot.asc())
        )
    )


def user_has_security(db: Session, user_id: int) -> bool:
    return len(list_user_questions(db, user_id)) >= QUESTION_COUNT


def security_status_dict(db: Session, user: User) -> dict:
    rows = list_user_questions(db, user.id)
    return {
        "configured": len(rows) >= QUESTION_COUNT,
        "questions": [
            {"id": r.question_id, "text": question_text(r.question_id), "slot": r.slot}
            for r in rows
        ],
    }


def replace_user_security(db: Session, user: User, items: Sequence[object]) -> None:
    parsed = parse_security_items(items)
    db.execute(delete(UserSecurityAnswer).where(UserSecurityAnswer.user_id == user.id))
    for idx, (qid, answer) in enumerate(parsed, start=1):
        db.add(
            UserSecurityAnswer(
                user_id=user.id,
                slot=idx,
                question_id=qid,
                answer_hash=hash_password(answer),
            )
        )


def recover_questions_for_nickname(db: Session, nickname: str) -> dict:
    nick = (nickname or "").strip()
    if not nick:
        raise HTTPException(status_code=400, detail="请填写昵称")
    user = db.scalar(select(User).where(User.nickname == nick))
    if not user:
        raise HTTPException(status_code=400, detail="无法找回密码，请确认昵称")
    rows = list_user_questions(db, user.id)
    if len(rows) < QUESTION_COUNT:
        raise HTTPException(
            status_code=400,
            detail="该账号尚未设置密保，请登录后在「我的」里设置",
        )
    return {
        "nickname": user.nickname,
        "questions": [
            {"id": r.question_id, "text": question_text(r.question_id)}
            for r in rows
        ],
        "needCorrect": RECOVER_NEED,
    }


def _recover_key(nickname: str) -> str:
    return (nickname or "").strip().casefold()


def assert_recover_allowed(nickname: str) -> None:
    key = _recover_key(nickname)
    now = time.time()
    with _RECOVER_LOCK:
        hits = [t for t in _RECOVER_FAILS.get(key, []) if now - t < _RECOVER_WINDOW_SEC]
        _RECOVER_FAILS[key] = hits
        if len(hits) >= _RECOVER_MAX_FAILS:
            raise HTTPException(status_code=429, detail="尝试次数过多，请稍后再试")


def record_recover_failure(nickname: str) -> None:
    key = _recover_key(nickname)
    now = time.time()
    with _RECOVER_LOCK:
        hits = [t for t in _RECOVER_FAILS.get(key, []) if now - t < _RECOVER_WINDOW_SEC]
        hits.append(now)
        _RECOVER_FAILS[key] = hits


def clear_recover_failures(nickname: str) -> None:
    with _RECOVER_LOCK:
        _RECOVER_FAILS.pop(_recover_key(nickname), None)


def count_correct_answers(
    stored: Iterable[UserSecurityAnswer],
    submitted: Sequence[object] | None,
) -> int:
    by_id = {r.question_id: r.answer_hash for r in stored}
    correct = 0
    seen: set[str] = set()
    for item in submitted or []:
        qid = str(getattr(item, "questionId", None) or (item.get("questionId") if isinstance(item, dict) else "") or "").strip()
        answer_raw = getattr(item, "answer", None)
        if answer_raw is None and isinstance(item, dict):
            answer_raw = item.get("answer")
        if not qid or qid in seen or qid not in by_id:
            continue
        seen.add(qid)
        answer = normalize_answer(str(answer_raw or ""))
        if not answer:
            continue
        if verify_password(answer, by_id[qid]):
            correct += 1
    return correct


def verify_recover_answers(db: Session, user: User, submitted: Sequence[object] | None) -> None:
    stored = list_user_questions(db, user.id)
    if len(stored) < QUESTION_COUNT:
        raise HTTPException(
            status_code=400,
            detail="该账号尚未设置密保，请登录后在「我的」里设置",
        )
    if count_correct_answers(stored, submitted) < RECOVER_NEED:
        record_recover_failure(user.nickname)
        raise HTTPException(status_code=400, detail="密保答案不正确，至少答对 2 题")
    clear_recover_failures(user.nickname)
