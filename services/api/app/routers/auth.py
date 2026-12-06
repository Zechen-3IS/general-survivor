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
from app.models import Entry, User
from app.serializers import ensure_demo_user, user_to_dict

router = APIRouter(prefix="/auth", tags=["auth"])

_NICK_RE = re.compile(r"^[\w\u4e00-\u9fff·.\-]{2,32}$")


class DevLoginBody(BaseModel):
    nickname: str = Field(default="")
    user_id: Optional[int] = None
    openid: str = ""


class WechatLoginBody(BaseModel):
    code: str = ""


class AdminLoginBody(BaseModel):
    username: str = "admin"
    password: str = "admin"


class WebAuthBody(BaseModel):
    nickname: str = Field(default="", max_length=32)
    password: str = Field(default="", max_length=16)


def _normalize_nick(raw: str) -> str:
    return (raw or "").strip()


def _validate_web_credentials(nickname: str, password: str) -> tuple[str, str]:
    nick = _normalize_nick(nickname)
    code = (password or "").strip()
    if not nick or not _NICK_RE.match(nick):
        raise HTTPException(
            status_code=400,
            detail="昵称须为 2–32 位字母数字或中文",
        )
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
    return nick, code


def _web_openid(nickname: str) -> str:
    return f"web:{nickname.casefold()}"


def _resolve_dev_user(db: Session, body: DevLoginBody) -> User:
    """开发登录：按 nickname / user_id / openid 解析；小程序固定用默认昵称。"""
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
    """轻量校验 token，供小程序 ensureLogin 使用（勿做重同步）。"""
    return user_to_dict(user)


@router.post("/register")
def web_register(body: WebAuthBody, db: Session = Depends(get_db)):
    """网页注册：昵称 + 密码。"""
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
    """列出模拟玩家（调试用；小程序端不暴露切换）。"""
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
    """独立 Web 管理台登录；与玩家小程序分离。"""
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


@router.post("/wechat/login")
def wechat_login(body: WechatLoginBody, db: Session = Depends(get_db)):
    """
    F3：未配置 WECHAT_APPID/SECRET 时，等价于开发登录。
    后续接 code2session。
    """
    openid = f"wx-{body.code}" if body.code else "dev-openid-f3"
    user = db.query(User).filter(User.openid == openid).one_or_none()
    if not user:
        # 无真实微信时仍落到演示账号，避免开发工具每次新建
        user = ensure_demo_user(db)
    token = create_access_token(user.id)
    return {
        "token": token,
        "user": user_to_dict(user),
        "mode": "dev-fallback",
    }
