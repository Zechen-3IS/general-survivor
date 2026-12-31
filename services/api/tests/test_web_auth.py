from fastapi.testclient import TestClient

from app.main import app, _ensure_sqlite_columns


def test_web_register_and_login():
    _ensure_sqlite_columns()
    with TestClient(app) as client:
        import time
        nick = f"网页测试{int(time.time())%100000}"
        password = "pass1234"
        questions = [
            {"questionId": "birth_city", "answer": "上海"},
            {"questionId": "favorite_player", "answer": "费德勒"},
            {"questionId": "first_pet", "answer": "豆豆"},
        ]
        r = client.post(
            "/auth/register",
            json={"nickname": nick, "password": password, "securityQuestions": questions},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["token"]
        assert body["user"]["nickname"] == nick

        bad = client.post("/auth/login", json={"nickname": nick, "password": "wrong12ab"})
        assert bad.status_code == 401

        ok = client.post("/auth/login", json={"nickname": nick, "password": password})
        assert ok.status_code == 200
        assert ok.json()["token"]

        dup = client.post(
            "/auth/register",
            json={"nickname": nick, "password": password, "securityQuestions": questions},
        )
        assert dup.status_code == 400


def test_web_register_validation():
    with TestClient(app) as client:
        r = client.post("/auth/register", json={"nickname": "a", "password": "12"})
        assert r.status_code == 400
        only_letters = client.post(
            "/auth/register", json={"nickname": "测乙", "password": "abcdefgh"}
        )
        assert only_letters.status_code == 400
        only_digits = client.post(
            "/auth/register", json={"nickname": "测丙", "password": "12345678"}
        )
        assert only_digits.status_code == 400
        short_mix = client.post(
            "/auth/register", json={"nickname": "测丁", "password": "ab12"}
        )
        assert short_mix.status_code == 400
