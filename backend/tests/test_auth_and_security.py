"""Operator security checks using isolated databases and ephemeral credentials."""

import hashlib
import secrets

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.auth import COOKIE, LoginLimiter

AUTH = "/api/v1/auth"
OPS = "/api/v1/ops"


@pytest.fixture
def config(tmp_path):
    return Settings(
        _env_file=None,
        database_path=tmp_path / "auth.db",
        admin_email="Owner@Example.test",
        admin_password=secrets.token_urlsafe(),
        auth_session_ttl_hours=2,
        ops_api_token="",
    )


def login(client, config):
    return client.post(
        AUTH + "/login",
        json={"email": config.admin_email.upper(), "password": config.admin_password},
    )


def test_cookie_session_and_sse(config):
    with TestClient(create_app(config)) as client:
        assert client.get(AUTH + "/me").status_code == 401
        assert client.get(OPS + "/events").status_code == 401
        assert client.get(OPS + "/summary").status_code == 401
        health = client.get("/health")
        assert health.status_code == 200 and health.json()["ops_auth_required"] is True
        result = login(client, config)
        assert result.status_code == 200
        assert result.json()["email"] == config.admin_email.lower()
        assert result.json()["role"] == "admin"
        assert "password_hash" not in result.json()
        cookie = result.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
        assert "max-age=7200" in cookie
        assert client.get(AUTH + "/me").json() == result.json()
        assert client.get(OPS + "/runtime").json()["ops_auth_required"]
        with client.stream("GET", OPS + "/events") as stream:
            assert next(stream.iter_lines()) == "event: ready"
        token = client.cookies[COOKIE]
        with client.app.state.database.connect() as conn:
            row = conn.execute("SELECT * FROM user_sessions").fetchone()
            assert row["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
            assert row["expires_at"] > row["created_at"]
        assert client.post(AUTH + "/logout").status_code == 204
        assert COOKIE not in client.cookies
        client.cookies.set(COOKIE, token)
        assert client.get(AUTH + "/me").status_code == 401
        assert client.get(OPS + "/summary").status_code == 401


def test_sync_rotation_and_inactive(config):
    def stored(client):
        with client.app.state.database.connect() as conn:
            rows = conn.execute("SELECT password_hash FROM users").fetchall()
            assert len(rows) == 1
            return rows[0][0]

    with TestClient(create_app(config)) as client:
        initial = stored(client)
        assert initial.startswith("scrypt$") and len(bytes.fromhex(initial.split("$")[1])) == 16
        assert login(client, config).status_code == 200
        token = client.cookies[COOKIE]
    with TestClient(create_app(config)) as client:
        assert stored(client) == initial
        client.cookies.set(COOKIE, token)
        assert client.get(AUTH + "/me").status_code == 200
    updated = config.model_copy(update={"admin_password": secrets.token_urlsafe()})
    with TestClient(create_app(updated)) as client:
        assert stored(client).split("$")[1] != initial.split("$")[1]
        client.cookies.set(COOKIE, token)
        assert client.get(AUTH + "/me").status_code == 401
        client.cookies.clear()
        assert login(client, config).status_code == 401
        assert login(client, updated).status_code == 200
        with client.app.state.database.connect() as conn:
            conn.execute("UPDATE user_sessions SET expires_at='2000-01-01'")
        assert client.get(OPS + "/summary").status_code == 401
        assert login(client, updated).status_code == 200
        with client.app.state.database.connect() as conn:
            conn.execute("UPDATE users SET is_active=0")
        assert client.get(OPS + "/summary").status_code == 401
        assert login(client, updated).status_code == 401


def test_production_and_alternative_credentials(config):
    config.environment = "production"
    with TestClient(create_app(config.model_copy(update={"admin_password": ""}))) as client:
        assert client.get(OPS + "/summary").status_code == 401
    config.ops_api_token = secrets.token_urlsafe()
    with TestClient(create_app(config), base_url="https://testserver") as client:
        assert client.get(
            OPS + "/summary", headers={"X-Ops-Token": config.ops_api_token}
        ).is_success
        assert "Secure" in login(client, config).headers["set-cookie"]
        assert client.get(OPS + "/summary").status_code == 200


def test_admin_email_round_trip(config):
    alternate = config.model_copy(update={"admin_email": "alternate@example.test"})
    with TestClient(create_app(config)) as client:
        assert login(client, config).is_success
        old = client.cookies[COOKIE]
    with TestClient(create_app(alternate)) as client:
        assert login(client, config).status_code == 401
        assert login(client, alternate).is_success
    with TestClient(create_app(config)) as client:
        client.cookies.set(COOKIE, old)
        assert client.get(AUTH + "/me").status_code == 401
        assert login(client, alternate).status_code == 401
        assert login(client, config).is_success


def test_throttle(config, monkeypatch):
    clock = [0]
    monkeypatch.setattr("app.services.auth.monotonic", lambda: clock[0])
    with TestClient(create_app(config)) as client:
        wrong = config.model_copy(update={"admin_password": secrets.token_urlsafe()})
        for _ in range(5):
            assert login(client, wrong).status_code == 401
        assert login(client, config).status_code == 429
        clock[0] += 61
        assert login(client, config).status_code == 200
    limiter = LoginLimiter()
    assert all(limiter.reserve("same", str(i)) for i in range(20))
    assert not limiter.reserve("same", "next")
