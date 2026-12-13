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


def _media_signature(secret: str, stamp: str, call_id: str) -> str:
    message = f"teler-media-v1:{stamp}:{call_id}".encode()
    return hmac.digest(secret.encode(), message, "sha256").hex()


def issue_media_token(secret: str, call_id: str) -> str:
    stamp = str(int(time.time()))
    return f"{stamp}.{_media_signature(secret, stamp, call_id)}"


def valid_media_token(secret: str, token: str, call_id: str) -> bool:
    match = re.fullmatch(r"([0-9]{1,12})\.([0-9a-f]{64})", token)
    if not secret or not match:
        return False
    stamp, signature = match.groups()
    age = int(time.time()) - int(stamp)
    return 0 <= age < MEDIA_TOKEN_TTL_SECONDS and hmac.compare_digest(
        signature, _media_signature(secret, stamp, call_id)
    )
