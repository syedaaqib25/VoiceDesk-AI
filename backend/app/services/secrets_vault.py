"""Workspace-bound encryption for provider credentials, SIP passwords and PINs."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings

SECRET_FIELDS = frozenset(
    {
        "byo_teler_api_key",
        "byo_teler_webhook_secret",
        "byo_gemini_api_key",
        "sip_password",
        "sip_trunk_pin",
    }
)


class VaultError(Exception):
    """Safe to handle at the API boundary without exposing secret values."""


def _cipher(settings: Settings) -> Fernet:
    key = settings.app_encryption_key.strip()
    if not key:
        if settings.environment.strip().lower() not in {
            "sandbox",
            "development",
            "dev",
            "test",
            "local",
        }:
            raise VaultError("APP_ENCRYPTION_KEY is required.")
        # Reproducible for the same local workspace. Never used in production.
        scope = f"voicedesk/local-only/v1/{settings.database_path.resolve()}"
        key = base64.urlsafe_b64encode(hashlib.sha256(scope.encode()).digest())
    try:
        return Fernet(key)
    except (ValueError, TypeError):
        raise VaultError("Invalid APP_ENCRYPTION_KEY.") from None


def vault_key_configured(settings: Settings) -> bool:
    """Report an explicit usable Fernet key, excluding the local fallback."""
    if not settings.app_encryption_key.strip():
        return False
    try:
        _cipher(settings)
    except VaultError:
        return False
    return True


def seal(settings: Settings, tenant_id: int, field: str, value: str) -> str:
    if not value:
        return ""
    return _cipher(settings).encrypt(f"{tenant_id}:{field}:{value}".encode()).decode()


def unseal(settings: Settings, tenant_id: int, field: str, ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        text = _cipher(settings).decrypt(ciphertext.encode()).decode()
    except (InvalidToken, UnicodeError):
        raise VaultError("Workspace credentials unavailable.") from None
    prefix = f"{tenant_id}:{field}:"
    if not text.startswith(prefix):
        raise VaultError("Workspace credential mismatch.")
    return text[len(prefix) :]
