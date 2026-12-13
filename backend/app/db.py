"""SQLite persistence layer for VoiceDesk AI."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.models import (
    ActionTaskCreate,
    ActionTaskOut,
    ActionTaskUpdate,
    AppointmentCreate,
    AppointmentOut,
    CallEventOut,
    CallRecordOut,
    CallRecordUpsert,
    LeadCreate,
    LeadOut,
    LeadStatus,
    PlaybookBase,
    PlaybookOut,
    PlaybookUpdate,
    RoiSummaryOut,
    TaskStatus,
    WebhookReceiptOut,
)

ACTIVE_APPOINTMENT_STATUSES = ("booked", "rescheduled")
ACTIVE_CALL_STATUSES = ("initiated", "ringing", "in_progress", "answered")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE CHECK (email = lower(email)),
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    env_admin INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_env_admin ON users(env_admin) WHERE env_admin = 1;

CREATE TABLE IF NOT EXISTS user_sessions (
    token_hash TEXT PRIMARY KEY NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_by_user ON user_sessions(user_id);

-- Remember explicit deletions so startup seeding cannot resurrect a removed preset.
CREATE TABLE IF NOT EXISTS removed_playbooks (slug TEXT PRIMARY KEY);

CREATE TABLE IF NOT EXISTS playbooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    industry TEXT NOT NULL,
    business_name TEXT NOT NULL,
    greeting TEXT NOT NULL,
    system_prompt TEXT NOT NULL,
    faq_json TEXT NOT NULL DEFAULT '{}',
    avg_ticket_value REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    open_hour INTEGER NOT NULL DEFAULT 9,
    close_hour INTEGER NOT NULL DEFAULT 18,
    slot_minutes INTEGER NOT NULL DEFAULT 30,
    voice_name TEXT NOT NULL DEFAULT 'Aoede',
    language_code TEXT NOT NULL DEFAULT 'en-US',
    handoff_number TEXT NOT NULL DEFAULT '',
    allow_human_handoff INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playbook_slug TEXT NOT NULL,
    caller_name TEXT NOT NULL,
    caller_phone TEXT NOT NULL,
    service_type TEXT NOT NULL,
    slot_start TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    notes TEXT NOT NULL DEFAULT '',
    call_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (playbook_slug) REFERENCES playbooks(slug) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_appointments_playbook_slot
    ON appointments (playbook_slug, slot_start, status);

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playbook_slug TEXT NOT NULL,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'missed_call',
    status TEXT NOT NULL DEFAULT 'pending',
    notes TEXT NOT NULL DEFAULT '',
    last_call_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (playbook_slug) REFERENCES playbooks(slug) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_leads_playbook_status
    ON leads (playbook_slug, status);

CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    direction TEXT NOT NULL,
    from_number TEXT NOT NULL DEFAULT '',
    to_number TEXT NOT NULL DEFAULT '',
    playbook_slug TEXT NOT NULL,
    lead_id INTEGER,
    status TEXT NOT NULL DEFAULT 'initiated',
    outcome TEXT NOT NULL DEFAULT '',
    recording_url TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (playbook_slug) REFERENCES playbooks(slug) ON DELETE CASCADE,
    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS call_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (call_id) REFERENCES calls(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_call_events_call_id
    ON call_events (call_id, id);

CREATE TABLE IF NOT EXISTS webhook_receipts (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    signature_valid INTEGER NOT NULL,
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playbook_slug TEXT NOT NULL,
    call_id TEXT,
    kind TEXT NOT NULL DEFAULT 'follow_up',
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    target_person TEXT NOT NULL DEFAULT '',
    caller_name TEXT NOT NULL DEFAULT '',
    caller_phone TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT 'operator',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (playbook_slug) REFERENCES playbooks(slug) ON DELETE CASCADE,
    FOREIGN KEY (call_id) REFERENCES calls(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_action_tasks_playbook_status
    ON action_tasks (playbook_slug, status, id DESC);
"""

PLAYBOOK_MIGRATION_COLUMNS = {
    "voice_name": "TEXT NOT NULL DEFAULT 'Aoede'",
    "language_code": "TEXT NOT NULL DEFAULT 'en-US'",
    "handoff_number": "TEXT NOT NULL DEFAULT ''",
    "allow_human_handoff": "INTEGER NOT NULL DEFAULT 1",
}


class SlotUnavailableError(ValueError):
    """Raised when a requested appointment slot is already booked."""


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _parse_slot_datetime(slot_start: str) -> datetime:
    """Validate an ISO-8601 slot timestamp."""
    try:
        return datetime.fromisoformat(slot_start)
    except ValueError as exc:
        raise ValueError(f"Invalid ISO slot timestamp: {slot_start}") from exc


def _validate_playbook_schedule_and_faq(*, open_hour: int, close_hour: int, faq_json: str) -> None:
    """Validate business hours and JSON format for playbook updates/creation."""
    if close_hour <= open_hour:
        raise ValueError("close_hour must be greater than open_hour.")
    try:
        parsed = json.loads(faq_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"faq_json must be valid JSON: {exc.msg}") from exc
    if not isinstance(parsed, (dict, list)):
        raise ValueError("faq_json must be a JSON object or array.")


class Database:
    """SQLite repository managing VoiceDesk AI domain state."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection with commit/rollback handling."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create tables and indexes and safely migrate missing playbook columns."""
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(SCHEMA_SQL)
            existing = {
                row["name"] for row in conn.execute("PRAGMA table_info(playbooks)").fetchall()
            }
            for col_name, col_def in PLAYBOOK_MIGRATION_COLUMNS.items():
                if col_name not in existing:
                    conn.execute(f"ALTER TABLE playbooks ADD COLUMN {col_name} {col_def}")

    def _row_to_playbook(self, row: sqlite3.Row) -> PlaybookOut:
        return PlaybookOut(
            id=row["id"],
            slug=row["slug"],
            name=row["name"],
            industry=row["industry"],
            business_name=row["business_name"],
            greeting=row["greeting"],
            system_prompt=row["system_prompt"],
            faq_json=row["faq_json"],
            avg_ticket_value=row["avg_ticket_value"],
            currency=row["currency"],
            open_hour=row["open_hour"],
            close_hour=row["close_hour"],
            slot_minutes=row["slot_minutes"],
            voice_name=row["voice_name"],
            language_code=row["language_code"],
            handoff_number=row["handoff_number"],
            allow_human_handoff=bool(row["allow_human_handoff"]),
            is_active=bool(row["is_active"]),
            created_at=row["created_at"],
        )

    def _row_to_appointment(self, row: sqlite3.Row) -> AppointmentOut:
        return AppointmentOut(
            id=row["id"],
            playbook_slug=row["playbook_slug"],
            caller_name=row["caller_name"],
            caller_phone=row["caller_phone"],
            service_type=row["service_type"],
            slot_start=row["slot_start"],
            status=row["status"],
            notes=row["notes"],
            call_id=row["call_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_lead(self, row: sqlite3.Row) -> LeadOut:
        return LeadOut(
            id=row["id"],
            playbook_slug=row["playbook_slug"],
            name=row["name"],
            phone=row["phone"],
            source=row["source"],
            status=row["status"],
            notes=row["notes"],
            last_call_id=row["last_call_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_call(self, row: sqlite3.Row) -> CallRecordOut:
        return CallRecordOut(
            id=row["id"],
            direction=row["direction"],
            from_number=row["from_number"],
            to_number=row["to_number"],
            playbook_slug=row["playbook_slug"],
            lead_id=row["lead_id"],
            status=row["status"],
            outcome=row["outcome"],
            recording_url=row["recording_url"],
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            duration_seconds=row["duration_seconds"],
        )

    def _row_to_task(self, row: sqlite3.Row) -> ActionTaskOut:
        return ActionTaskOut(
            id=row["id"],
            playbook_slug=row["playbook_slug"],
            call_id=row["call_id"],
            kind=row["kind"],
            title=row["title"],
            detail=row["detail"],
            target_person=row["target_person"],
            caller_name=row["caller_name"],
            caller_phone=row["caller_phone"],
            status=row["status"],
            source=row["source"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ Playbooks
    def insert_playbook_if_missing(
        self, playbook: PlaybookBase, *, is_active: bool = False
    ) -> None:
        """Seed a playbook preset if its slug is not yet present."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM removed_playbooks WHERE slug=?", (playbook.slug,)
            ).fetchone():
                return
            conn.execute(
                """
                INSERT OR IGNORE INTO playbooks (
                    slug, name, industry, business_name, greeting, system_prompt,
                    faq_json, avg_ticket_value, currency, open_hour, close_hour,
                    slot_minutes, voice_name, language_code, handoff_number,
                    allow_human_handoff, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    playbook.slug,
                    playbook.name,
                    playbook.industry,
                    playbook.business_name,
                    playbook.greeting,
                    playbook.system_prompt,
                    playbook.faq_json,
                    playbook.avg_ticket_value,
                    playbook.currency,
                    playbook.open_hour,
                    playbook.close_hour,
                    playbook.slot_minutes,
                    playbook.voice_name,
                    playbook.language_code,
                    playbook.handoff_number,
                    int(playbook.allow_human_handoff),
                    int(is_active),
                    utc_now_iso(),
                ),
            )

    def list_playbooks(self) -> list[PlaybookOut]:
        """Return all configured vertical playbooks."""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM playbooks ORDER BY id ASC").fetchall()
        return [self._row_to_playbook(r) for r in rows]

    def get_playbook(self, slug: str) -> PlaybookOut:
        """Return a playbook by slug or raise LookupError."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM playbooks WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            raise LookupError(f"Playbook not found: {slug}")
        return self._row_to_playbook(row)

    def get_active_playbook(self) -> PlaybookOut:
        """Return the currently active playbook, falling back to the first row."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM playbooks WHERE is_active = 1 LIMIT 1").fetchone()
            if row is None:
                row = conn.execute("SELECT * FROM playbooks ORDER BY id ASC LIMIT 1").fetchone()
        if row is None:
            raise LookupError("No playbooks exist in database.")
        return self._row_to_playbook(row)

    def set_active_playbook(self, slug: str) -> PlaybookOut:
        """Activate a vertical playbook by slug."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute("SELECT 1 FROM playbooks WHERE slug = ?", (slug,)).fetchone()
            if exists is None:
                raise LookupError(f"Playbook not found: {slug}")
            conn.execute("UPDATE playbooks SET is_active = 0")
            conn.execute("UPDATE playbooks SET is_active = 1 WHERE slug = ?", (slug,))
        return self.get_playbook(slug)

    def create_playbook(
        self, playbook: PlaybookBase, *, activate: bool = True, deduplicate: bool = False
    ) -> PlaybookOut:
        """Create a new custom vertical business playbook."""
        _validate_playbook_schedule_and_faq(
            open_hour=playbook.open_hour,
            close_hour=playbook.close_hour,
            faq_json=playbook.faq_json,
        )
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if deduplicate:
                base = playbook.slug
                slug = base
                number = 1
                while conn.execute("SELECT 1 FROM playbooks WHERE slug=?", (slug,)).fetchone():
                    number += 1
                    suffix = f"-{number}"
                    slug = base[: 63 - len(suffix)].rstrip("-") + suffix
                playbook = playbook.model_copy(update={"slug": slug})
            if activate:
                conn.execute("UPDATE playbooks SET is_active = 0")
            try:
                conn.execute(
                    """
                    INSERT INTO playbooks (
                        slug, name, industry, business_name, greeting, system_prompt,
                        faq_json, avg_ticket_value, currency, open_hour, close_hour,
                        slot_minutes, voice_name, language_code, handoff_number,
                        allow_human_handoff, is_active, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        playbook.slug,
                        playbook.name,
                        playbook.industry,
                        playbook.business_name,
                        playbook.greeting,
                        playbook.system_prompt,
                        playbook.faq_json,
                        playbook.avg_ticket_value,
                        playbook.currency.upper(),
                        playbook.open_hour,
                        playbook.close_hour,
                        playbook.slot_minutes,
                        playbook.voice_name,
                        playbook.language_code,
                        playbook.handoff_number,
                        int(playbook.allow_human_handoff),
                        int(activate),
                        utc_now_iso(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Playbook already exists: {playbook.slug}") from exc
            row = conn.execute("SELECT * FROM playbooks WHERE slug=?", (playbook.slug,)).fetchone()
            return self._row_to_playbook(row)

    def delete_playbook(self, slug: str) -> PlaybookOut:
        """Remove an unused agent without cascading into customer or call history."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT is_active FROM playbooks WHERE slug=?", (slug,)).fetchone()
            if not row:
                raise LookupError("Playbook not found.")
            next_row = conn.execute(
                "SELECT slug FROM playbooks WHERE slug<>? ORDER BY is_active DESC,id LIMIT 1",
                (slug,),
            ).fetchone()
            if not next_row:
                raise ValueError("Keep at least one agent in the workspace.")
            for table in ("calls", "appointments", "leads", "action_tasks"):
                if conn.execute(
                    f"SELECT 1 FROM {table} WHERE playbook_slug=? LIMIT 1", (slug,)
                ).fetchone():
                    raise ValueError(
                        "Agents with calls, appointments, leads or tasks cannot be deleted."
                    )
            conn.execute("INSERT OR IGNORE INTO removed_playbooks(slug) VALUES (?)", (slug,))
            conn.execute("DELETE FROM playbooks WHERE slug=?", (slug,))
            if row["is_active"]:
                conn.execute("UPDATE playbooks SET is_active=(slug=?)", (next_row["slug"],))
            active = conn.execute(
                "SELECT * FROM playbooks WHERE slug=?", (next_row["slug"],)
            ).fetchone()
            return self._row_to_playbook(active)

    def update_playbook(self, slug: str, patch: PlaybookUpdate) -> PlaybookOut:
        """Apply partial edits to a vertical playbook."""
        existing = self.get_playbook(slug)
        updates = patch.model_dump(exclude_none=True)
        if not updates:
            return existing

        allowed = {
            "business_name",
            "greeting",
            "system_prompt",
            "faq_json",
            "avg_ticket_value",
            "currency",
            "open_hour",
            "close_hour",
            "slot_minutes",
            "voice_name",
            "language_code",
            "handoff_number",
            "allow_human_handoff",
        }
        filtered: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in allowed:
                continue
            if key == "allow_human_handoff":
                filtered[key] = int(value)
            elif key == "currency":
                filtered[key] = str(value).strip().upper()
            else:
                filtered[key] = value

        if not filtered:
            return existing

        _validate_playbook_schedule_and_faq(
            open_hour=int(filtered.get("open_hour", existing.open_hour)),
            close_hour=int(filtered.get("close_hour", existing.close_hour)),
            faq_json=str(filtered.get("faq_json", existing.faq_json)),
        )

        assignments = ", ".join(f"{col} = ?" for col in filtered)
        values = [*filtered.values(), slug]
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE playbooks SET {assignments} WHERE slug = ?", values)
            if cur.rowcount == 0:
                raise LookupError(f"Playbook not found: {slug}")
        return self.get_playbook(slug)

    # ------------------------------------------------------------------ Appointments
    def check_availability(self, date_str: str, playbook_slug: str | None = None) -> list[str]:
        """Return available ISO slot strings for a YYYY-MM-DD date."""
        target_date = date.fromisoformat(date_str)
        playbook = self.get_playbook(playbook_slug) if playbook_slug else self.get_active_playbook()
        if playbook.close_hour <= playbook.open_hour:
            return []

        start_dt = datetime.combine(target_date, datetime.min.time()) + timedelta(
            hours=playbook.open_hour
        )
        end_dt = datetime.combine(target_date, datetime.min.time()) + timedelta(
            hours=playbook.close_hour
        )
        step = timedelta(minutes=playbook.slot_minutes)

        candidates: list[str] = []
        cursor_dt = start_dt
        while cursor_dt < end_dt:
            candidates.append(cursor_dt.strftime("%Y-%m-%dT%H:%M"))
            cursor_dt += step

        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT slot_start FROM appointments
                WHERE playbook_slug = ?
                  AND slot_start LIKE ?
                  AND status IN (?, ?)
                """,
                (playbook.slug, f"{date_str}%", *ACTIVE_APPOINTMENT_STATUSES),
            ).fetchall()
        taken = {r["slot_start"][:16] for r in rows}
        return [slot for slot in candidates if slot not in taken]

    def book_appointment(
        self, payload: AppointmentCreate, *, connection: sqlite3.Connection | None = None
    ) -> AppointmentOut:
        """Reserve an open slot and optionally mark its originating lead recovered."""
        slot_dt = _parse_slot_datetime(payload.slot_start)
        normalized_slot = slot_dt.strftime("%Y-%m-%dT%H:%M")
        playbook = (
            self.get_playbook(payload.playbook_slug)
            if payload.playbook_slug
            else self.get_active_playbook()
        )
        now = utc_now_iso()

        with nullcontext(connection) if connection is not None else self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conflict = conn.execute(
                """
                SELECT id FROM appointments
                WHERE playbook_slug = ?
                  AND slot_start = ?
                  AND status IN (?, ?)
                LIMIT 1
                """,
                (playbook.slug, normalized_slot, *ACTIVE_APPOINTMENT_STATUSES),
            ).fetchone()
            if conflict is not None:
                raise SlotUnavailableError(
                    f"Slot {normalized_slot} is already reserved for {playbook.slug}."
                )

            cur = conn.execute(
                """
                INSERT INTO appointments (
                    playbook_slug, caller_name, caller_phone, service_type,
                    slot_start, status, notes, call_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'booked', ?, ?, ?, ?)
                """,
                (
                    playbook.slug,
                    payload.caller_name.strip(),
                    payload.caller_phone.strip(),
                    payload.service_type.strip(),
                    normalized_slot,
                    payload.notes.strip(),
                    payload.call_id,
                    now,
                    now,
                ),
            )
            appt_id = int(cur.lastrowid)

            if payload.lead_id is not None:
                conn.execute(
                    """
                    UPDATE leads
                    SET status = 'recovered',
                        last_call_id = COALESCE(?, last_call_id),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (payload.call_id, now, payload.lead_id),
                )

            row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
        return self._row_to_appointment(row)

    def reschedule_appointment(
        self,
        appointment_id: int,
        new_slot_start: str,
        notes: str | None = None,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AppointmentOut:
        """Move an active appointment to another free slot."""
        normalized_slot = _parse_slot_datetime(new_slot_start).strftime("%Y-%m-%dT%H:%M")
        now = utc_now_iso()

        with nullcontext(connection) if connection is not None else self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
            if existing is None:
                raise LookupError(f"Appointment not found: {appointment_id}")
            if existing["status"] == "cancelled":
                raise ValueError(f"Cannot reschedule cancelled appointment {appointment_id}")

            conflict = conn.execute(
                """
                SELECT id FROM appointments
                WHERE playbook_slug = ?
                  AND slot_start = ?
                  AND id != ?
                  AND status IN (?, ?)
                LIMIT 1
                """,
                (
                    existing["playbook_slug"],
                    normalized_slot,
                    appointment_id,
                    *ACTIVE_APPOINTMENT_STATUSES,
                ),
            ).fetchone()
            if conflict is not None:
                raise SlotUnavailableError(
                    f"Slot {normalized_slot} is already reserved for {existing['playbook_slug']}."
                )

            new_notes = notes.strip() if notes is not None else existing["notes"]
            conn.execute(
                """
                UPDATE appointments
                SET slot_start = ?, status = 'rescheduled', notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (normalized_slot, new_notes, now, appointment_id),
            )
            updated = conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
        return self._row_to_appointment(updated)

    def cancel_appointment(self, appointment_id: int) -> AppointmentOut:
        """Cancel an appointment so its slot becomes available again."""
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE appointments SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (now, appointment_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Appointment not found: {appointment_id}")
            row = conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
        return self._row_to_appointment(row)

    def list_appointments(self, playbook_slug: str | None = None) -> list[AppointmentOut]:
        """List appointments ordered by slot timestamp."""
        with self.connect() as conn:
            if playbook_slug:
                rows = conn.execute(
                    "SELECT * FROM appointments WHERE playbook_slug = ? ORDER BY slot_start ASC",
                    (playbook_slug,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM appointments ORDER BY slot_start ASC").fetchall()
        return [self._row_to_appointment(r) for r in rows]

    # ------------------------------------------------------------------ Leads
    def create_lead(self, payload: LeadCreate) -> LeadOut:
        """Insert a missed-call or callback lead."""
        playbook = (
            self.get_playbook(payload.playbook_slug)
            if payload.playbook_slug
            else self.get_active_playbook()
        )
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO leads (
                    playbook_slug, name, phone, source, status, notes,
                    last_call_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', ?, NULL, ?, ?)
                """,
                (
                    playbook.slug,
                    payload.name.strip(),
                    payload.phone.strip(),
                    payload.source,
                    payload.notes.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_lead(row)

    def get_lead(self, lead_id: int) -> LeadOut:
        """Return a single lead by ID or raise LookupError."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if row is None:
            raise LookupError(f"Lead not found: {lead_id}")
        return self._row_to_lead(row)

    def update_lead_status(
        self,
        lead_id: int,
        status: LeadStatus,
        *,
        last_call_id: str | None = None,
        notes: str | None = None,
    ) -> LeadOut:
        """Update lead recovery status and optional call linkage."""
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE leads
                SET status = ?,
                    last_call_id = COALESCE(?, last_call_id),
                    notes = COALESCE(?, notes),
                    updated_at = ?
                WHERE id = ?
                """,
                (status, last_call_id, notes, now, lead_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Lead not found: {lead_id}")
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return self._row_to_lead(row)

    def list_leads(self, playbook_slug: str | None = None) -> list[LeadOut]:
        """List missed-call leads ordered newest first."""
        with self.connect() as conn:
            if playbook_slug:
                rows = conn.execute(
                    "SELECT * FROM leads WHERE playbook_slug = ? ORDER BY id DESC",
                    (playbook_slug,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM leads ORDER BY id DESC").fetchall()
        return [self._row_to_lead(r) for r in rows]

    # ------------------------------------------------------------------ Calls & Events
    def upsert_call(self, payload: CallRecordUpsert) -> CallRecordOut:
        """Insert a new call or merge updated call metadata."""
        playbook = (
            self.get_playbook(payload.playbook_slug)
            if payload.playbook_slug
            else self.get_active_playbook()
        )
        started_at = payload.started_at or utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO calls (
                    id, direction, from_number, to_number, playbook_slug, lead_id,
                    status, outcome, recording_url, started_at, ended_at, duration_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    from_number = CASE
                        WHEN calls.from_number = '' THEN excluded.from_number
                        ELSE calls.from_number
                    END,
                    to_number = CASE
                        WHEN calls.to_number = '' THEN excluded.to_number
                        ELSE calls.to_number
                    END,
                    status = excluded.status,
                    outcome = CASE
                        WHEN excluded.outcome != '' THEN excluded.outcome
                        ELSE calls.outcome
                    END,
                    recording_url = CASE
                        WHEN excluded.recording_url != '' THEN excluded.recording_url
                        ELSE calls.recording_url
                    END,
                    ended_at = COALESCE(excluded.ended_at, calls.ended_at),
                    duration_seconds = CASE
                        WHEN excluded.duration_seconds > 0 THEN excluded.duration_seconds
                        ELSE calls.duration_seconds
                    END
                """,
                (
                    payload.id,
                    payload.direction,
                    payload.from_number,
                    payload.to_number,
                    playbook.slug,
                    payload.lead_id,
                    payload.status,
                    payload.outcome,
                    payload.recording_url,
                    started_at,
                    payload.ended_at,
                    payload.duration_seconds,
                ),
            )
            row = conn.execute("SELECT * FROM calls WHERE id = ?", (payload.id,)).fetchone()
        return self._row_to_call(row)

    def get_call(self, call_id: str) -> CallRecordOut:
        """Return a call by ID or raise LookupError."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        if row is None:
            raise LookupError(f"Call not found: {call_id}")
        return self._row_to_call(row)

    def list_calls(self, playbook_slug: str | None = None, limit: int = 50) -> list[CallRecordOut]:
        """List recent calls newest first."""
        with self.connect() as conn:
            if playbook_slug:
                rows = conn.execute(
                    "SELECT * FROM calls WHERE playbook_slug = ? ORDER BY started_at DESC LIMIT ?",
                    (playbook_slug, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM calls ORDER BY started_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_call(r) for r in rows]

    def record_call_event(
        self,
        call_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CallEventOut:
        """Append a timeline or tool execution event to a call."""
        now = utc_now_iso()
        serialized = json.dumps(payload or {}, separators=(",", ":"))
        with nullcontext(connection) if connection is not None else self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO call_events (call_id, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (call_id, event_type, serialized, now),
            )
            row = conn.execute(
                "SELECT * FROM call_events WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return CallEventOut(
            id=row["id"],
            call_id=row["call_id"],
            event_type=row["event_type"],
            payload_json=row["payload_json"],
            created_at=row["created_at"],
        )

    def list_call_events(self, call_id: str) -> list[CallEventOut]:
        """List chronological events for a single call."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM call_events WHERE call_id = ? ORDER BY id ASC",
                (call_id,),
            ).fetchall()
        return [
            CallEventOut(
                id=r["id"],
                call_id=r["call_id"],
                event_type=r["event_type"],
                payload_json=r["payload_json"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ Webhook Receipts
    def record_webhook_receipt(
        self,
        event_id: str,
        event_type: str,
        *,
        signature_valid: bool,
    ) -> bool:
        """Insert a webhook event receipt; return False if event_id was already recorded."""
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO webhook_receipts (
                    event_id, event_type, signature_valid, received_at
                ) VALUES (?, ?, ?, ?)
                """,
                (event_id, event_type, int(signature_valid), utc_now_iso()),
            )
        return cur.rowcount == 1

    def list_webhook_receipts(self, limit: int = 50) -> list[WebhookReceiptOut]:
        """Return recent webhook receipts newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM webhook_receipts ORDER BY received_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            WebhookReceiptOut(
                event_id=r["event_id"],
                event_type=r["event_type"],
                signature_valid=bool(r["signature_valid"]),
                received_at=r["received_at"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ ROI Summary
    def get_roi_summary(self, playbook_slug: str | None = None) -> RoiSummaryOut:
        """Compute conversion counts, lead recovery rate, and estimated recovered revenue."""
        playbook = self.get_playbook(playbook_slug) if playbook_slug else self.get_active_playbook()
        with self.connect() as conn:
            call_counts = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_calls,
                    SUM(CASE WHEN status IN (?, ?, ?, ?) THEN 1 ELSE 0 END) AS active_calls
                FROM calls
                WHERE playbook_slug = ?
                """,
                (*ACTIVE_CALL_STATUSES, playbook.slug),
            ).fetchone()

            appt_counts = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status = 'booked' THEN 1 ELSE 0 END) AS booked,
                    SUM(CASE WHEN status = 'rescheduled' THEN 1 ELSE 0 END) AS rescheduled,
                    SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled
                FROM appointments
                WHERE playbook_slug = ?
                """,
                (playbook.slug,),
            ).fetchone()

            lead_counts = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_leads,
                    SUM(CASE WHEN status = 'recovered' THEN 1 ELSE 0 END) AS recovered_leads
                FROM leads
                WHERE playbook_slug = ?
                """,
                (playbook.slug,),
            ).fetchone()

        total_calls = int(call_counts["total_calls"] or 0)
        active_calls = int(call_counts["active_calls"] or 0)
        booked = int(appt_counts["booked"] or 0)
        rescheduled = int(appt_counts["rescheduled"] or 0)
        cancelled = int(appt_counts["cancelled"] or 0)
        missed_leads_total = int(lead_counts["total_leads"] or 0)
        leads_recovered = int(lead_counts["recovered_leads"] or 0)

        recovery_rate_pct = (
            round((leads_recovered / missed_leads_total) * 100.0, 1)
            if missed_leads_total > 0
            else 0.0
        )
        recovered_revenue = round((booked + rescheduled) * playbook.avg_ticket_value, 2)

        return RoiSummaryOut(
            active_playbook_slug=playbook.slug,
            active_playbook_name=playbook.name,
            business_name=playbook.business_name,
            currency=playbook.currency,
            avg_ticket_value=playbook.avg_ticket_value,
            total_calls=total_calls,
            active_calls=active_calls,
            appointments_booked=booked,
            appointments_rescheduled=rescheduled,
            appointments_cancelled=cancelled,
            missed_leads_total=missed_leads_total,
            leads_recovered=leads_recovered,
            recovery_rate_pct=recovery_rate_pct,
            estimated_recovered_revenue=recovered_revenue,
        )

    # ------------------------------------------------------------------ Tasks & Missed Calls
    def queue_missed_call_lead(
        self,
        call_id: str,
        caller_phone: str,
        playbook_slug: str | None = None,
        reason: str = "Missed inbound call",
    ) -> LeadOut | None:
        """Idempotently queue an unanswered inbound call into missed-call leads."""
        phone = caller_phone.strip()
        if len(phone) < 6:
            return None
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM leads WHERE last_call_id = ? LIMIT 1", (call_id,)
            ).fetchone():
                return None
            call_row = conn.execute(
                "SELECT direction, outcome, playbook_slug FROM calls WHERE id = ?",
                (call_id,),
            ).fetchone()
            if call_row is not None:
                if (
                    call_row["direction"] != "inbound"
                    or call_row["outcome"] == "transferred_to_human"
                ):
                    return None
                slug = call_row["playbook_slug"]
            else:
                slug = (
                    self.get_playbook(playbook_slug).slug
                    if playbook_slug
                    else self.get_active_playbook().slug
                )
            if conn.execute(
                "SELECT 1 FROM appointments WHERE call_id = ? AND status IN (?, ?) LIMIT 1",
                (call_id, *ACTIVE_APPOINTMENT_STATUSES),
            ).fetchone():
                return None
            now = utc_now_iso()
            suffix = phone[-4:] if len(phone) >= 4 else phone
            cur = conn.execute(
                """
                INSERT INTO leads (
                    playbook_slug, name, phone, source, status, notes,
                    last_call_id, created_at, updated_at
                ) VALUES (?, ?, ?, 'missed_call', 'pending', ?, ?, ?, ?)
                """,
                (slug, f"Missed caller {suffix}", phone, reason.strip(), call_id, now, now),
            )
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_lead(row)

    def create_task(
        self, payload: ActionTaskCreate, *, connection: sqlite3.Connection | None = None
    ) -> ActionTaskOut:
        """Persist an AI action commitment or operator task."""
        playbook = (
            self.get_playbook(payload.playbook_slug)
            if payload.playbook_slug
            else self.get_active_playbook()
        )
        caller_phone = payload.caller_phone.strip()
        if payload.call_id:
            call_row = self.get_call(payload.call_id)
            if not caller_phone:
                caller_phone = (
                    call_row.from_number if call_row.direction == "inbound" else call_row.to_number
                )
        now = utc_now_iso()
        with nullcontext(connection) if connection is not None else self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO action_tasks (
                    playbook_slug, call_id, kind, title, detail, target_person,
                    caller_name, caller_phone, status, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    playbook.slug,
                    payload.call_id,
                    payload.kind,
                    payload.title.strip(),
                    payload.detail.strip(),
                    payload.target_person.strip(),
                    payload.caller_name.strip(),
                    caller_phone,
                    payload.source,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM action_tasks WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return self._row_to_task(row)

    def get_task(self, task_id: int) -> ActionTaskOut:
        """Return one task by ID or raise LookupError."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM action_tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LookupError(f"Task not found: {task_id}")
        return self._row_to_task(row)

    def list_tasks(
        self,
        playbook_slug: str | None = None,
        status: TaskStatus | None = None,
        limit: int = 100,
    ) -> list[ActionTaskOut]:
        """List action tasks ordered pending-first then newest-first."""
        clauses: list[str] = []
        params: list[Any] = []
        if playbook_slug:
            clauses.append("playbook_slug = ?")
            params.append(playbook_slug)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM action_tasks
                {where}
                ORDER BY
                    CASE status WHEN 'pending' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,
                    id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def update_task(self, task_id: int, patch: ActionTaskUpdate) -> ActionTaskOut:
        """Apply partial updates to an existing action task."""
        existing = self.get_task(task_id)
        updates = patch.model_dump(exclude_none=True)
        if not updates:
            return existing
        allowed = {"status", "title", "detail", "target_person"}
        fields = [f"{col} = ?" for col in updates if col in allowed]
        if not fields:
            return existing
        values: list[Any] = [
            updates[col].strip() if isinstance(updates[col], str) else updates[col]
            for col in updates
            if col in allowed
        ]
        values.append(utc_now_iso())
        values.append(task_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE action_tasks SET {', '.join(fields)}, updated_at = ? WHERE id = ?",
                values,
            )
        return self.get_task(task_id)

    def delete_task(self, task_id: int) -> None:
        """Delete an action task or raise LookupError if absent."""
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM action_tasks WHERE id = ?", (task_id,))
        if cur.rowcount == 0:
            raise LookupError(f"Task not found: {task_id}")
