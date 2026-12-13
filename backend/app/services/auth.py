"""Operator password verification, session lifecycle and per-process login limits."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore, Lock
from time import monotonic

from app.config import Settings
from app.db import Database, utc_now_iso
from app.models import UserProfile

COOKIE = "voicedesk_session"
_hash_slots = BoundedSemaphore(2)


def _derive(password: str, salt: bytes) -> bytes:
    with _hash_slots:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32
        )


def _hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_derive(password, salt).hex()}"


def _matches(password: str, encoded: str | None) -> bool:
    if not encoded:
        _derive(password, secrets.token_bytes(16))
        return False
    scheme, salt, digest = encoded.split("$")
    return scheme == "scrypt" and hmac.compare_digest(
        _derive(password, bytes.fromhex(salt)), bytes.fromhex(digest)
    )


def sync_admin(db: Database, settings: Settings) -> None:
    email = settings.admin_email.strip().lower()
    password = settings.admin_password
    if not email or not password.strip():
        return
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        unchanged = row and _matches(password, row["password_hash"])
        if unchanged and row["env_admin"] == 1 and row["role"] == "admin":
            return
        now = utc_now_iso()
        # Retire the previous managed identity on rename, preserving unrelated users.
        conn.execute(
            """UPDATE user_sessions SET revoked_at=? WHERE revoked_at IS NULL
                        AND user_id IN (SELECT id FROM users WHERE env_admin=1 OR email=?)""",
            (now, email),
        )
        conn.execute(
            # -1 marks automatic retirement only. Never undo a manual disable.
            """UPDATE users SET env_admin=CASE WHEN is_active=1 THEN -1 ELSE 0 END,
                      is_active=0 WHERE env_admin=1 AND email<>?""",
            (email,),
        )
        conn.execute(
            """INSERT INTO users(email,password_hash,role,created_at,env_admin)
                        VALUES (?,?,'admin',?,1) ON CONFLICT(email) DO UPDATE SET
                        is_active=CASE WHEN users.env_admin=-1 THEN 1 ELSE users.is_active END,
                        password_hash=excluded.password_hash, role='admin', env_admin=1""",
            (email, row["password_hash"] if unchanged else _hash(password), now),
        )


class LoginLimiter:
    """Reserve attempts before hashing to bound parallel requests."""

    def __init__(self):
        self.lock = Lock()
        self.buckets: dict[str, list[float]] = {}

    def reserve(self, ip: str, email: str) -> bool:
        with self.lock:
            now = monotonic()
            if len(self.buckets) >= 4096:
                self.buckets = {k: v for k, v in self.buckets.items() if v[-1] > now - 60}
                if len(self.buckets) >= 4096:
                    return False
            attempts = []
            for key, limit in (("ip:" + ip, 20), ("email:" + email, 5)):
                recent = [t for t in self.buckets.get(key, []) if t > now - 60]
                if len(recent) >= limit:
                    return False
                attempts.append((key, recent))
            for key, recent in attempts:
                self.buckets[key] = [*recent, now]
            return True


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(
    db: Database, email: str, password: str, ttl: int
) -> tuple[UserProfile, str] | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not _matches(password, row["password_hash"] if row else None) or not row["is_active"]:
            return None
        token = secrets.token_urlsafe(32)
        expires = datetime.now(UTC) + timedelta(seconds=ttl)
        result = conn.execute(
            """INSERT INTO user_sessions(token_hash,user_id,expires_at,created_at)
            SELECT ?,id,?,? FROM users WHERE id=? AND is_active=1 AND password_hash=?""",
            (_digest(token), expires.isoformat(), utc_now_iso(), row["id"], row["password_hash"]),
        )
        if result.rowcount:
            return UserProfile(**dict(row)), token
    return None


def session_user(db: Database, token: str | None) -> UserProfile | None:
    if not token:
        return None
    with db.connect() as conn:
        row = conn.execute(
            """SELECT u.* FROM user_sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND u.is_active=1""",
            (_digest(token), datetime.now(UTC).isoformat()),
        ).fetchone()
    return UserProfile(**dict(row)) if row else None


def revoke(db: Database, token: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE user_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
            (utc_now_iso(), _digest(token)),
        )


def auth_required(db: Database, settings: Settings) -> bool:
    if settings.is_production() or settings.ops_api_token.strip():
        return True
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
