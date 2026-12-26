"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Runtime settings for VoiceDesk AI backend."""

    app_name: str = "VoiceDesk AI"
    environment: str = "sandbox"

    app_encryption_key: str = Field(
        default="",
        repr=False,
        exclude=True,
        validation_alias=AliasChoices("APP_ENCRYPTION_KEY", "app_encryption_key"),
    )
    teler_api_key: str = Field(default="", repr=False)
    teler_webhook_secret: str = Field(default="", repr=False)
    teler_from_number: str = ""
    teler_api_base_url: str = "https://api.frejun.ai"
    human_handoff_number: str = ""
    teler_flow_mode: Literal["stream", "dial"] = "stream"
    public_base_url: str = "http://localhost:8000"

    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = "gemini-3.1-flash-live-preview"
    outbound_turn_delay_ms: int = 300

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    ops_api_token: str = Field(default="", repr=False)
    admin_email: str = ""
    admin_password: str = Field(default="", repr=False)
    auth_session_ttl_hours: int = 72
    database_path: Path = PROJECT_ROOT / "data" / "voicedesk.db"

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    callback_path: str = "/api/v1/teler"
    sip_handoff_uri: str = ""

    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins cleanly."""
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    def is_production(self) -> bool:
        """Return True when configured for production deployment."""
        return self.environment.strip().lower() == "production"

    def ready_checks(self) -> dict[str, bool]:
        """Return non-secret deployment readiness flags."""
        base = self.public_base_url.strip().rstrip("/")
        return {
            "teler_api": bool(self.teler_api_key.strip()),
            "teler_from": bool(self.teler_from_number.strip()),
            "webhook_secret": bool(self.teler_webhook_secret.strip()),
            "gemini_api": bool(self.gemini_api_key.strip()),
            "public_url": bool(base) and (not self.is_production() or base.startswith("https://")),
            "handoff_env": bool(self.human_handoff_number.strip()),
        }

    def is_ready(self) -> bool:
        """Return True when required calling and AI credentials are configured."""
        checks = self.ready_checks()
        core_ready = checks["teler_api"] and checks["teler_from"] and checks["gemini_api"]
        if self.is_production():
            return core_ready and checks["webhook_secret"] and checks["public_url"]
        return core_ready


@lru_cache
def get_settings() -> Settings:
    """Return cached runtime settings instance."""
    return Settings()
