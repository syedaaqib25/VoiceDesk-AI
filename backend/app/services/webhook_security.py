"""Authenticate the exact bytes delivered by Teler before decoding the event."""

import hmac
import re
import time

TOLERANCE_SECONDS = 300


def valid_signature(secret: str, timestamp: str, signature: str, body: bytes) -> bool:
    if not secret or not re.fullmatch(r"[0-9]{1,12}", timestamp):
        return False
    if abs(int(time.time()) - int(timestamp)) > TOLERANCE_SECONDS:
        return False
    if not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
        return False
    signed = timestamp.encode("ascii") + b"." + body
    expected = hmac.digest(secret.encode(), signed, "sha256")
    return hmac.compare_digest(expected, bytes.fromhex(signature))


MEDIA_TOKEN_TTL_SECONDS = 60


def _media_signature(secret: str, stamp: str, call_id: str, tenant_id: int) -> str:
    message = (
        f"teler-media-v1:{stamp}:{call_id}"
        if tenant_id == 1
        else f"teler-media-v2:{stamp}:{tenant_id}:{call_id}"
    )
    return hmac.digest(secret.encode(), message.encode(), "sha256").hex()


def issue_media_token(secret: str, call_id: str, tenant_id: int = 1) -> str:
    if not secret or tenant_id < 1:
        raise ValueError("Media signing unavailable.")
    stamp = str(int(time.time()))
    prefix = stamp if tenant_id == 1 else f"{stamp}.{tenant_id}"
    return f"{prefix}.{_media_signature(secret, stamp, call_id, tenant_id)}"


def media_tenant(token: str) -> int:
    """Read only a routing hint. Validate the MAC before using any call resources."""
    match = re.fullmatch(r"[0-9]{1,12}\.(?:([1-9][0-9]{0,17})\.)?[0-9a-f]{64}", token)
    if not match or match[1] == "1":
        raise ValueError("Invalid media token.")
    return int(match[1] or "1")


def valid_media_token(secret: str, token: str, call_id: str, tenant_id: int = 1) -> bool:
    try:
        if not secret or media_tenant(token) != tenant_id:
            return False
    except ValueError:
        return False
    stamp, *_, signature = token.split(".")
    age = int(time.time()) - int(stamp)
    return 0 <= age < MEDIA_TOKEN_TTL_SECONDS and hmac.compare_digest(
        signature, _media_signature(secret, stamp, call_id, tenant_id)
    )
