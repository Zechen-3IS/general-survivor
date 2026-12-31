import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.domain.security_questions import (
    assert_recover_allowed,
    question_catalog,
    recover_questions_for_nickname,
    replace_user_security,
    security_status_dict,
    user_has_security,
    verify_recover_answers,
)
from app.models import Entry, User
from app.serializers import ensure_demo_user, user_to_dict

router = APIRouter(prefix="/auth", tags=["auth"])

_NICK_RE = re.compile(r"^[\w\u4e00-\u9fff·.\-]{2,32}$")


class DevLoginBody(BaseModel):
    nickname: str = Field(default="")
    user_id: Optional[int] = None
    openid: str = ""


class AdminLoginBody(BaseModel):
    username: str = "admin"
    password: str = "admin"


class WebAuthBody(BaseModel):
    nickname: str = Field(default="", max_length=32)
    password: str = Field(default="", max_length=16)


class SecurityAnswerBody(BaseModel):
    questionId: str = Field(default="", max_length=32)
    answer: str = Field(default="", max_length=64)


class RegisterBody(WebAuthBody):
    securityQuestions: list[SecurityAnswerBody] = Field(default_factory=list)


class ChangePasswordBody(BaseModel):
    currentPassword: str = Field(default="", max_length=16)
    newPassword: str = Field(default="", max_length=16)


class UpdateSecurityBody(BaseModel):
    currentPassword: str = Field(default="", max_length=16)
    securityQuestions: list[SecurityAnswerBody] = Field(default_factory=list)


class RecoverLookupBody(BaseModel):
    nickname: str = Field(default="", max_length=32)


class RecoverResetBody(BaseModel):
    nickname: str = Field(default="", max_length=32)
    answers: list[SecurityAnswerBody] = Field(default_factory=list)
    newPassword: str = Field(default="", max_length=16)


def _normalize_nick(raw: str) -> str:
    return (raw or "").strip()


def _validate_password(password: str) -> str:
    code = (password or "").strip()
    if (
        len(code) < 8
        or len(code) > 16
        or "\n" in code
        or "\r" in code
        or not re.search(r"[A-Za-z]", code)
        or not re.search(r"\d", code)
    ):
        raise HTTPException(
            status_code=400,
            detail="密码须为 8–16 位，且同时包含字母和数字",
        )
    return code


def _validate_web_credentials(nickname: str, password: str) -> tuple[str, str]:
    nick = _normalize_nick(nickname)
    if not nick or not _NICK_RE.match(nick):
        raise HTTPException(
            status_code=400,
            detail="昵称须为 2–32 位字母数字或中文",
        )
    return nick, _validate_password(password)


def _web_openid(nickname: str) -> str:
    return f"web:{nickname.casefold()}"


def _resolve_dev_user(db: Session, body: DevLoginBody) -> User:
    """开发登录：按 nickname / user_id / openid 解析。"""
    if body.user_id:
        user = db.get(User, int(body.user_id))
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        return user
    openid = (body.openid or "").strip()
    if openid:
        user = db.scalar(select(User).where(User.openid == openid))
        if not user:
            raise HTTPException(status_code=404, detail="openid 不存在")
        return user
    nick = (body.nickname or "").strip()
    if nick and nick not in ("开发者（API）", "开发者"):
        user = db.scalar(select(User).where(User.nickname == nick))
        if user:
            return user
    user = ensure_demo_user(db)
    if nick:
        user.nickname = nick
        db.commit()
        db.refresh(user)
    return user


@router.get("/session")
def auth_session(user: User = Depends(get_current_user)):
    """轻量校验 token（勿做重同步）。"""
    return user_to_dict(user)


@router.get("/security-questions")
def list_security_questions():
    """密保问题目录。"""
    return {"questions": question_catalog(), "required": 3, "recoverNeed": 2}


@router.post("/register")
def web_register(body: RegisterBody, db: Session = Depends(get_db)):
    """网页注册：昵称 + 密码 + 3 个密保问题。"""
    nick, code = _validate_web_credentials(body.nickname, body.password)
    openid = _web_openid(nick)
    exists = db.scalar(
        select(User).where(or_(User.openid == openid, User.nickname == nick))
    )
    if exists:
        raise HTTPException(status_code=400, detail=f"{nick} 已被注册")
    user = User(
        openid=openid,
        nickname=nick,
        password_hash=hash_password(code),
        role="player",
        wallet=0,
    )
    db.add(user)
    db.flush()
    replace_user_security(db, user, body.securityQuestions)
    db.commit()
    db.refresh(user)
    token = create_access_token(user.id)
    return {"token": token, "user": user_to_dict(user)}


@router.post("/login")
def web_login(body: WebAuthBody, db: Session = Depends(get_db)):
    """网页登录：昵称 + 密码。"""
    nick, code = _validate_web_credentials(body.nickname, body.password)
    openid = _web_openid(nick)
    user = db.scalar(
        select(User).where(or_(User.openid == openid, User.nickname == nick))
    )
    if not user or not verify_password(code, getattr(user, "password_hash", None)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="昵称或密码不对",
        )
    token = create_access_token(user.id)
    return {"token": token, "user": user_to_dict(user)}


@router.post("/change-password")
def change_password(
    body: ChangePasswordBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """已登录用户修改密码：校验当前密码后写入新密码。"""
    current = (body.currentPassword or "").strip()
    new_code = _validate_password(body.newPassword)
    if not verify_password(current, getattr(user, "password_hash", None)):
        raise HTTPException(status_code=400, detail="当前密码不对")
    if current == new_code:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
    user.password_hash = hash_password(new_code)
    db.commit()
    return {"ok": True, "message": "密码已修改"}


@router.get("/me/security")
def my_security(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return security_status_dict(db, user)


@router.put("/me/security")
def update_my_security(
    body: UpdateSecurityBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """已登录用户设置或修改密保，须校验当前密码。"""
    current = (body.currentPassword or "").strip()
    if not verify_password(current, getattr(user, "password_hash", None)):
        raise HTTPException(status_code=400, detail="当前密码不对")
    replace_user_security(db, user, body.securityQuestions)
    db.commit()
    return {"ok": True, "message": "密保已保存", **security_status_dict(db, user)}


@router.post("/recover/questions")
def recover_questions(body: RecoverLookupBody, db: Session = Depends(get_db)):
    return recover_questions_for_nickname(db, body.nickname)


@router.post("/recover/reset")
def recover_reset(body: RecoverResetBody, db: Session = Depends(get_db)):
    nick = (body.nickname or "").strip()
    assert_recover_allowed(nick)
    user = db.scalar(select(User).where(User.nickname == nick))
    if not user or not user_has_security(db, user.id):
        raise HTTPException(status_code=400, detail="无法找回密码，请确认昵称或先设置密保")
    verify_recover_answers(db, user, body.answers)
    new_code = _validate_password(body.newPassword)
    user.password_hash = hash_password(new_code)
    db.commit()
    token = create_access_token(user.id)
    return {"ok": True, "message": "密码已重置", "token": token, "user": user_to_dict(user)}


@router.post("/dev-login")
def dev_login(body: DevLoginBody, db: Session = Depends(get_db)):
    """开发者工具 / 无真实 AppSecret 时使用（玩家端）。"""
    user = _resolve_dev_user(db, body)
    token = create_access_token(user.id)
    return {
        "token": token,
        "user": user_to_dict(user),
    }


@router.get("/sim-users")
def list_sim_users(
    q: str = Query(default="", max_length=64),
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """列出模拟玩家（调试用）。"""
    stmt = select(User).where(User.openid.like("sim-player-%"))
    qq = (q or "").strip()
    if qq:
        if qq.isdigit():
            stmt = stmt.where(or_(User.id == int(qq), User.nickname.contains(qq)))
        else:
            stmt = stmt.where(User.nickname.contains(qq))
    users = list(db.scalars(stmt.order_by(User.id.asc()).limit(limit)))
    out = []
    for u in users:
        n_entries = db.scalar(
            select(func.count()).select_from(Entry).where(Entry.user_id == u.id)
        )
        out.append(
            {
                "id": u.id,
                "nickname": u.nickname,
                "openid": u.openid,
                "entryCount": int(n_entries or 0),
                "wallet": float(u.wallet or 0),
            }
        )
    return {"users": out, "total": len(out), "q": qq}


@router.post("/admin/login")
def admin_login(body: AdminLoginBody, db: Session = Depends(get_db)):
    """独立 Web 管理台登录。"""
    settings = get_settings()
    if body.username != settings.admin_username or body.password != settings.admin_password:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号或密码错误")
    user = ensure_demo_user(db)
    if (getattr(user, "role", None) or "player") != "admin":
        user.role = "admin"
        db.commit()
    token = create_access_token(user.id, extra={"role": "admin"})
    return {
        "token": token,
        "user": user_to_dict(user),
    }
