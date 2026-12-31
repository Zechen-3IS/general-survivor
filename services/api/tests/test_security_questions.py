"""密保：注册必填 3 问，答对 2 问可找回密码。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.core.security import hash_password, verify_password
from app.main import app
from app.models import User, UserSecurityAnswer

QUESTIONS = [
    {"questionId": "birth_city", "answer": "上海"},
    {"questionId": "favorite_player", "answer": "费德勒"},
    {"questionId": "first_pet", "answer": "豆豆"},
]


def _client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()

    def _override():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override
    return TestClient(app), db


def test_catalog_has_common_questions():
    client, db = _client()
    res = client.get("/auth/security-questions")
    assert res.status_code == 200
    ids = [q["id"] for q in res.json()["questions"]]
    assert "birth_city" in ids
    assert len(ids) >= 8
    app.dependency_overrides.clear()
    db.close()


def test_register_requires_three_security_questions():
    client, db = _client()
    missing = client.post(
        "/auth/register",
        json={"nickname": "密保甲", "password": "pass1234"},
    )
    assert missing.status_code == 400
    dup = client.post(
        "/auth/register",
        json={
            "nickname": "密保乙",
            "password": "pass1234",
            "securityQuestions": [
                {"questionId": "birth_city", "answer": "上海"},
                {"questionId": "birth_city", "answer": "北京"},
                {"questionId": "first_pet", "answer": "豆豆"},
            ],
        },
    )
    assert dup.status_code == 400
    ok = client.post(
        "/auth/register",
        json={
            "nickname": "密保丙",
            "password": "pass1234",
            "securityQuestions": QUESTIONS,
        },
    )
    assert ok.status_code == 200, ok.text
    user = db.query(User).filter(User.nickname == "密保丙").one()
    rows = db.query(UserSecurityAnswer).filter(UserSecurityAnswer.user_id == user.id).all()
    assert len(rows) == 3
    app.dependency_overrides.clear()
    db.close()


def test_recover_with_two_correct_answers():
    client, db = _client()
    created = client.post(
        "/auth/register",
        json={
            "nickname": "密保丁",
            "password": "pass1234",
            "securityQuestions": QUESTIONS,
        },
    )
    assert created.status_code == 200, created.text
    lookup = client.post("/auth/recover/questions", json={"nickname": "密保丁"})
    assert lookup.status_code == 200
    assert len(lookup.json()["questions"]) == 3

    fail = client.post(
        "/auth/recover/reset",
        json={
            "nickname": "密保丁",
            "newPassword": "newpass34",
            "answers": [
                {"questionId": "birth_city", "answer": "上海"},
                {"questionId": "favorite_player", "answer": "纳达尔"},
                {"questionId": "first_pet", "answer": "错的"},
            ],
        },
    )
    assert fail.status_code == 400

    ok = client.post(
        "/auth/recover/reset",
        json={
            "nickname": "密保丁",
            "newPassword": "newpass34",
            "answers": [
                {"questionId": "birth_city", "answer": " 上海 "},
                {"questionId": "favorite_player", "answer": "费德勒"},
                {"questionId": "first_pet", "answer": ""},
            ],
        },
    )
    assert ok.status_code == 200, ok.text
    user = db.query(User).filter(User.nickname == "密保丁").one()
    assert verify_password("newpass34", user.password_hash)
    login = client.post("/auth/login", json={"nickname": "密保丁", "password": "newpass34"})
    assert login.status_code == 200
    app.dependency_overrides.clear()
    db.close()


def test_old_user_can_set_security_later():
    client, db = _client()
    user = User(
        openid="web:olduser",
        nickname="老用户甲",
        password_hash=hash_password("oldpass12"),
        role="player",
        wallet=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    lookup = client.post("/auth/recover/questions", json={"nickname": "老用户甲"})
    assert lookup.status_code == 400
    token = client.post(
        "/auth/login", json={"nickname": "老用户甲", "password": "oldpass12"}
    ).json()["token"]
    saved = client.put(
        "/auth/me/security",
        headers={"Authorization": f"Bearer {token}"},
        json={"currentPassword": "oldpass12", "securityQuestions": QUESTIONS},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["configured"] is True
    lookup2 = client.post("/auth/recover/questions", json={"nickname": "老用户甲"})
    assert lookup2.status_code == 200
    app.dependency_overrides.clear()
    db.close()
