"""Smoke tests for application health endpoint."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_health_returns_ok() -> None:
    """Health endpoint returns 200 with service metadata."""
    client = TestClient(create_app())
    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "VoiceDesk AI"
    assert payload["environment"] == "sandbox"
    assert payload["database"] == "ok"


def test_production_readiness_and_cors_configuration(tmp_path: Path) -> None:
    """Production health reports readiness only when required HTTPS/secret settings exist."""
    incomplete = Settings(
        _env_file=None,
        database_path=tmp_path / "inc.db",
        environment="production",
        teler_api_key="live-key",
        teler_from_number="+910000000001",
        gemini_api_key="gem-key",
        public_base_url="http://localhost:8000",
        cors_origins="https://app.example.com",
    )
    incomplete_client = TestClient(create_app(incomplete))
    res = incomplete_client.get("/health", headers={"Origin": "https://app.example.com"})
    assert res.status_code == 200
    assert res.json()["ready"] is False
    assert res.headers.get("access-control-allow-origin") == "https://app.example.com"

    ready_settings = Settings(
        _env_file=None,
        database_path=tmp_path / "ready.db",
        environment="production",
        teler_api_key="live-key",
        teler_from_number="+910000000001",
        teler_webhook_secret="prod-secret",
        gemini_api_key="gem-key",
        public_base_url="https://voice.example.com",
        ops_api_token="ops-secret",
    )
    ready_client = TestClient(create_app(ready_settings))
    ready_res = ready_client.get("/health")
    assert ready_res.status_code == 200
    assert ready_res.json()["ready"] is True
    assert ready_res.json()["ops_auth_required"] is True


def test_runtime_defaults_reflect_live_voice_and_pacing() -> None:
    """Default configuration pins Gemini 3.1 Live and the 300 ms conversational turn delay."""
    defaults = Settings(_env_file=None)
    assert defaults.gemini_model == "gemini-3.1-flash-live-preview"
    assert defaults.outbound_turn_delay_ms == 300
    assert defaults.admin_email == ""
    assert defaults.admin_password == ""
