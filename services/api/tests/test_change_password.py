"""已登录修改密码。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.main import app
from app.models import User


def _client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    user = User(
        openid="web:pwduser",
        nickname="pwduser",
        password_hash=hash_password("oldpass12"),
        role="player",
        wallet=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    uid = user.id

    def _override():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override
    client = TestClient(app)
    token = create_access_token(uid)
    return client, db, uid, token


def test_change_password_ok():
    client, db, uid, token = _client()
    res = client.post(
        "/auth/change-password",
        headers={"Authorization": f"Bearer {token}"},
        json={"currentPassword": "oldpass12", "newPassword": "newpass34"},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True
    user = db.get(User, uid)
    assert verify_password("newpass34", user.password_hash)
    assert not verify_password("oldpass12", user.password_hash)
    app.dependency_overrides.clear()
    db.close()


def test_change_password_wrong_current():
    client, db, uid, token = _client()
    res = client.post(
        "/auth/change-password",
        headers={"Authorization": f"Bearer {token}"},
        json={"currentPassword": "wrongpass1", "newPassword": "newpass34"},
    )
    assert res.status_code == 400
    assert "当前密码" in res.json()["detail"]
    app.dependency_overrides.clear()
    db.close()
