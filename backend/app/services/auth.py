"""Operator password verification, session lifecycle and per-process login limits."""

import hashlib
import hmac
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore, Lock
from time import monotonic

from fastapi import HTTPException, Request

from app.config import Settings
from app.db import Database, utc_now_iso
from app.models import (
    PasswordChangeRequest,
    SignupRequest,
    TeamCreate,
    TeamMember,
    TeamPatch,
    TenantOut,
    UserProfile,
)
from app.seed import starter_playbook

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
        if row and row["tenant_id"] != 1:
            raise RuntimeError("Configured operator identity conflicts with a workspace user.")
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


def _profile(conn: sqlite3.Connection, row: sqlite3.Row) -> UserProfile:
    tenant = conn.execute("SELECT * FROM tenants WHERE id=?", (row["tenant_id"],)).fetchone()
    return UserProfile(
        **dict(row), is_superadmin=row["env_admin"] == 1, tenant=TenantOut(**dict(tenant))
    )


def _issue(conn: sqlite3.Connection, row: sqlite3.Row, ttl: int) -> tuple[UserProfile, str]:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(seconds=ttl)
    conn.execute(
        """INSERT INTO user_sessions(token_hash,user_id,expires_at,created_at)
           VALUES (?,?,?,?)""",
        (_digest(token), row["id"], expires.isoformat(), utc_now_iso()),
    )
    return _profile(conn, row), token


def authenticate(
    db: Database, email: str, password: str, ttl: int
) -> tuple[UserProfile, str] | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not _matches(password, row["password_hash"] if row else None) or not row["is_active"]:
            return None
        # A concurrent disable or password rotation may have occurred during hashing.
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT * FROM users WHERE id=? AND is_active=1 AND password_hash=?",
            (row["id"], row["password_hash"]),
        ).fetchone()
        return _issue(conn, current, ttl) if current else None


def session_user(db: Database, token: str | None) -> UserProfile | None:
    if not token:
        return None
    with db.connect() as conn:
        row = conn.execute(
            """SELECT u.* FROM user_sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND u.is_active=1""",
            (_digest(token), datetime.now(UTC).isoformat()),
        ).fetchone()
        return _profile(conn, row) if row else None


def _add_user(conn, tenant_id, payload, password_hash, role):
    try:
        return conn.execute(
            """INSERT INTO users(tenant_id,email,full_name,password_hash,role,created_at)
               VALUES (?,?,?,?,?,?) RETURNING *""",
            (tenant_id, payload.email, payload.full_name, password_hash, role, utc_now_iso()),
        ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "This email is already registered.") from exc


def signup(db: Database, payload: SignupRequest, ttl: int) -> tuple[UserProfile, str]:
    encoded = _hash(payload.password.get_secret_value())
    starter = starter_playbook(payload.business_name, payload.industry)
    base = re.sub("[^a-z0-9]+", "-", payload.business_name.lower())[:50].strip("-") or "workspace"
    if base.isdecimal():
        base = f"workspace-{base}"
    managed = payload.billing_mode == "managed"
    now = utc_now_iso()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        slug = base
        while conn.execute("SELECT 1 FROM tenants WHERE slug=?", (slug,)).fetchone():
            slug = f"{base}-{secrets.token_hex(4)}"
        tenant_id = conn.execute(
            """INSERT INTO tenants(slug,business_name,industry,billing_mode,status,
               requested_channels,terms_accepted_at,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                slug,
                payload.business_name,
                payload.industry,
                payload.billing_mode,
                "pending_setup" if managed else "active",
                payload.requested_channels,
                None if managed else now,
                now,
                now,
            ),
        ).lastrowid
        row = _add_user(conn, tenant_id, payload, encoded, "owner")
        db.for_tenant(tenant_id).insert_playbook(conn, starter, True)
        return _issue(conn, row, ttl)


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


@dataclass(frozen=True)
class Access:
    role: str
    is_superadmin: bool
    db: Database
    tenant: TenantOut
    user_id: int | None
    session_hash: str | None = field(repr=False)


def resolve_access(request: Request) -> Access:
    """Resolve one workspace per request. Only authenticated platform identities can switch."""
    state = request.app.state
    settings = state.settings
    root = state.database
    expected = settings.ops_api_token.strip()
    auth = request.headers.get("authorization", "")
    candidates = [request.headers.get("x-ops-token", "")]
    if auth.lower().startswith("bearer "):
        candidates.append(auth[7:])
    if request.scope["route"].path == "/api/v1/ops/events":
        candidates.append(request.query_params.get("token", ""))
    platform = bool(expected) and any(
        hmac.compare_digest(value.strip().encode(), expected.encode()) for value in candidates
    )
    user = None if platform else session_user(root, request.cookies.get(COOKIE))
    if user:
        platform = user.is_superadmin
    elif not platform and auth_required(root, settings):
        raise HTTPException(401, "Operator authentication required.")
    overrides = request.headers.getlist("x-tenant-slug")
    for key, value in request.query_params.multi_items():
        if key.lower() in {"tenant_slug", "x-tenant-slug", "tenant", "tenant_id"}:
            overrides.append(value)
    if overrides:
        if not platform:
            raise HTTPException(403, "Tenant override requires platform access.")
        if len(overrides) != 1 or not overrides[0]:
            raise HTTPException(400, "Supply one tenant slug.")
        with root.connect() as conn:
            row = conn.execute("SELECT * FROM tenants WHERE slug=?", (overrides[0],)).fetchone()
        if not row:
            raise HTTPException(404, "Workspace not found.")
        tenant = TenantOut(**dict(row))
    else:
        tenant = user.tenant if user else TenantOut(**dict(root.tenant()))
    return Access(
        user.role if user else "admin",
        platform,
        root.for_tenant(tenant.id),
        tenant,
        user.id if user else None,
        _digest(request.cookies[COOKIE]) if user else None,
    )


def require_access(request: Request) -> None:
    request.state.access = resolve_access(request)


def require_manager(request: Request) -> None:
    access = request.state.access
    if not access.is_superadmin and access.role not in ("admin", "owner"):
        raise HTTPException(403, "Workspace administrator access required.")


def require_owner(request: Request) -> None:
    access = request.state.access
    if not access.is_superadmin and access.role != "owner":
        raise HTTPException(403, "Owner access required.")


def require_platform(request: Request) -> None:
    if not request.state.access.is_superadmin:
        raise HTTPException(403, "Platform access required.")


def require_active(request: Request) -> None:
    if request.state.access.tenant.status != "active":
        raise HTTPException(403, "Workspace must be active for live calls or AI generation.")


def _revoke_sessions(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute(
        "UPDATE user_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
        (utc_now_iso(), user_id),
    )


def change_password(
    access: Access, payload: PasswordChangeRequest, ttl: int
) -> tuple[UserProfile, str]:
    with access.db.connect() as conn:
        row = conn.execute(
            """SELECT password_hash FROM users WHERE tenant_id=current_tenant()
               AND id=? AND env_admin=0 AND is_active=1""",
            (access.user_id,),
        ).fetchone()
        if not row or not _matches(payload.current_password.get_secret_value(), row[0]):
            raise HTTPException(401, "Current password is incorrect.")

        # Keep scrypt outside the write lock. Recheck the cookie and hash under that lock.
        encoded = _hash(payload.new_password.get_secret_value())
        conn.execute("BEGIN IMMEDIATE")
        updated = conn.execute(
            """UPDATE users SET password_hash=?
               WHERE tenant_id=current_tenant() AND id=? AND password_hash=?
                 AND is_active=1 AND env_admin=0
                 AND EXISTS (SELECT 1 FROM user_sessions WHERE user_id=users.id
                     AND token_hash=? AND revoked_at IS NULL AND expires_at>?)
               RETURNING *""",
            (encoded, access.user_id, row[0], access.session_hash, datetime.now(UTC).isoformat()),
        ).fetchone()
        if not updated:
            raise HTTPException(401, "Session expired. Sign in again.")
        _revoke_sessions(conn, access.user_id)
        return _issue(conn, updated, ttl)


def _check_team_target(access: Access, role: str) -> None:
    if access.is_superadmin or access.role == "owner":
        return
    if access.role != "admin" or access.user_id is None or role != "agent":
        raise HTTPException(403, "Only owners can manage administrators or owners.")


def _check_actor(conn, access: Access):
    # Serialize privilege checks with concurrent role changes and last-owner checks.
    conn.execute("BEGIN IMMEDIATE")
    if access.user_id is not None and not conn.execute(
        """SELECT 1 FROM user_sessions WHERE user_id=? AND token_hash=?
           AND revoked_at IS NULL AND expires_at>?""",
        (access.user_id, access.session_hash, datetime.now(UTC).isoformat()),
    ).fetchone():
        raise HTTPException(401, "Session expired. Sign in again.")
    if access.is_superadmin:
        return
    row = conn.execute(
        "SELECT role FROM users WHERE tenant_id=current_tenant() AND id=? AND is_active=1",
        (access.user_id,),
    ).fetchone()
    if not row or row["role"] != access.role:
        raise HTTPException(403, "Team access changed.")


def list_team(access: Access) -> list[TeamMember]:
    _check_team_target(access, "agent")
    with access.db.connect() as conn:
        rows = conn.execute(
            """SELECT * FROM users WHERE tenant_id=current_tenant() AND env_admin=0
               AND (? OR role='agent') ORDER BY id""",
            (access.is_superadmin or access.role == "owner",),
        ).fetchall()
    return [TeamMember(**dict(row)) for row in rows]


def create_member(access: Access, payload: TeamCreate) -> TeamMember:
    _check_team_target(access, payload.role)
    encoded = _hash(payload.password.get_secret_value())
    with access.db.connect() as conn:
        _check_actor(conn, access)
        return TeamMember(**dict(_add_user(conn, access.tenant.id, payload, encoded, payload.role)))


def update_member(access: Access, user_id: int, payload: TeamPatch) -> TeamMember:
    encoded = None
    if payload.password is not None:
        _check_team_target(access, payload.role or "agent")
        encoded = _hash(payload.password.get_secret_value())
    with access.db.connect() as conn:
        _check_actor(conn, access)
        row = conn.execute(
            "SELECT * FROM users WHERE tenant_id=current_tenant() AND id=?",
            (user_id,),
        ).fetchone()
        if row and row["env_admin"] and encoded:
            raise HTTPException(403, "Environment-managed passwords cannot be reset.")
        if not row or row["env_admin"]:
            raise HTTPException(404, "Team member not found.")
        role = payload.role or row["role"]
        active = row["is_active"] if payload.is_active is None else payload.is_active
        _check_team_target(access, row["role"])
        _check_team_target(access, role)
        if encoded and "owner" in (row["role"], role):
            raise HTTPException(403, "Owners must change their own passwords.")
        if row["role"] == "owner" and row["is_active"] and (not active or role != "owner"):
            if not conn.execute(
                """SELECT 1 FROM users WHERE tenant_id=current_tenant()
                   AND role='owner' AND is_active=1 AND id<>?""",
                (user_id,),
            ).fetchone():
                raise HTTPException(409, "Keep at least one active owner.")
        updated = conn.execute(
            """UPDATE users SET role=?,is_active=?,full_name=?,
                   password_hash=coalesce(?,password_hash)
               WHERE tenant_id=current_tenant() AND id=? RETURNING *""",
            (role, active, payload.full_name or row["full_name"], encoded, user_id),
        ).fetchone()
        if encoded or not active or row["role"] != role:
            _revoke_sessions(conn, user_id)
        return TeamMember(**dict(updated))
