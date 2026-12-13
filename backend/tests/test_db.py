"""Unit tests for VoiceDesk AI SQLite data layer and ROI calculations."""

import sqlite3
from pathlib import Path

import pytest

from app.db import Database, SlotUnavailableError
from app.models import (
    ActionTaskCreate,
    ActionTaskUpdate,
    AppointmentCreate,
    CallRecordUpsert,
    LeadCreate,
    PlaybookUpdate,
)
from app.seed import seed_defaults


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Database:
    """Create an isolated temporary SQLite database with default playbooks."""
    db = Database(tmp_path / "voicedesk_test.db")
    seed_defaults(db)
    return db


def test_schema_and_idempotent_seed(seeded_db: Database) -> None:
    """All core tables exist and repeated seeding does not duplicate playbooks."""
    seed_defaults(seeded_db)

    with sqlite3.connect(seeded_db.db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

    expected = {
        "playbooks",
        "appointments",
        "leads",
        "calls",
        "call_events",
        "webhook_receipts",
        "action_tasks",
    }
    assert expected.issubset(tables)

    playbooks = seeded_db.list_playbooks()
    assert [p.slug for p in playbooks] == ["dental-clinic", "auto-service", "real-estate"]
    assert seeded_db.get_active_playbook().slug == "dental-clinic"


def test_playbook_switch_and_update(seeded_db: Database) -> None:
    """Switching and editing playbooks persists cleanly."""
    activated = seeded_db.set_active_playbook("auto-service")
    assert activated.is_active is True
    assert seeded_db.get_active_playbook().slug == "auto-service"

    updated = seeded_db.update_playbook(
        "auto-service",
        PlaybookUpdate(avg_ticket_value=4100.0, business_name="Apex Pro Motors"),
    )
    assert updated.avg_ticket_value == 4100.0
    assert updated.business_name == "Apex Pro Motors"


def test_availability_booking_conflict_and_reschedule(seeded_db: Database) -> None:
    """Booking removes an open slot, prevents double-booking, and rescheduling frees it."""
    target_date = "2026-12-15"
    initial_slots = seeded_db.check_availability(target_date, "dental-clinic")
    assert f"{target_date}T09:00" in initial_slots
    assert f"{target_date}T17:30" in initial_slots
    assert f"{target_date}T18:00" not in initial_slots

    lead = seeded_db.create_lead(
        LeadCreate(
            playbook_slug="dental-clinic",
            name="Test Patient",
            phone="+919000000010",
            source="missed_call",
        )
    )
    call = seeded_db.upsert_call(
        CallRecordUpsert(
            id="call_test_001",
            direction="outbound",
            from_number="+910000000000",
            to_number="+919000000010",
            playbook_slug="dental-clinic",
            lead_id=lead.id,
            status="answered",
        )
    )

    appt = seeded_db.book_appointment(
        AppointmentCreate(
            playbook_slug="dental-clinic",
            caller_name="Test Patient",
            caller_phone="+919000000010",
            service_type="Checkup",
            slot_start=f"{target_date}T10:00",
            call_id=call.id,
            lead_id=lead.id,
        )
    )
    assert appt.status == "booked"

    # Lead should now be marked recovered
    leads = seeded_db.list_leads("dental-clinic")
    assert leads[0].status == "recovered"
    assert leads[0].last_call_id == call.id

    # Slot is no longer available and double-booking raises SlotUnavailableError
    after_book_slots = seeded_db.check_availability(target_date, "dental-clinic")
    assert f"{target_date}T10:00" not in after_book_slots

    with pytest.raises(SlotUnavailableError):
        seeded_db.book_appointment(
            AppointmentCreate(
                playbook_slug="dental-clinic",
                caller_name="Another Patient",
                caller_phone="+919000000011",
                service_type="Cleaning",
                slot_start=f"{target_date}T10:00",
            )
        )

    # Rescheduling frees 10:00 and reserves 11:30
    rescheduled = seeded_db.reschedule_appointment(
        appt.id,
        f"{target_date}T11:30",
        notes="Moved by caller request",
    )
    assert rescheduled.status == "rescheduled"
    assert rescheduled.slot_start == f"{target_date}T11:30"

    after_reschedule_slots = seeded_db.check_availability(target_date, "dental-clinic")
    assert f"{target_date}T10:00" in after_reschedule_slots
    assert f"{target_date}T11:30" not in after_reschedule_slots

    # Cancelling frees 11:30
    cancelled = seeded_db.cancel_appointment(appt.id)
    assert cancelled.status == "cancelled"
    assert f"{target_date}T11:30" in seeded_db.check_availability(target_date, "dental-clinic")


def test_webhook_idempotency_and_roi_summary(seeded_db: Database) -> None:
    """Webhook receipts deduplicate retries and ROI math matches booked/recovered records."""
    assert seeded_db.record_webhook_receipt("evt_001", "call.initiated", signature_valid=True)
    assert not seeded_db.record_webhook_receipt("evt_001", "call.initiated", signature_valid=True)

    receipts = seeded_db.list_webhook_receipts()
    assert len(receipts) == 1
    assert receipts[0].event_id == "evt_001"
    assert receipts[0].signature_valid is True

    lead1 = seeded_db.create_lead(
        LeadCreate(name="Lead One", phone="+919000000021", source="missed_call")
    )
    seeded_db.create_lead(LeadCreate(name="Lead Two", phone="+919000000022", source="after_hours"))
    seeded_db.upsert_call(
        CallRecordUpsert(
            id="call_roi_01",
            direction="outbound",
            status="in_progress",
            lead_id=lead1.id,
        )
    )
    appt1 = seeded_db.book_appointment(
        AppointmentCreate(
            caller_name="Lead One",
            caller_phone="+919000000021",
            service_type="Teeth Cleaning",
            slot_start="2026-12-16T09:30",
            call_id="call_roi_01",
            lead_id=lead1.id,
        )
    )
    appt2 = seeded_db.book_appointment(
        AppointmentCreate(
            caller_name="Walk-in Caller",
            caller_phone="+919000000023",
            service_type="Consultation",
            slot_start="2026-12-16T10:30",
        )
    )
    seeded_db.reschedule_appointment(appt2.id, "2026-12-16T12:00")
    seeded_db.record_call_event("call_roi_01", "tool.book_appointment", {"appt_id": appt1.id})

    events = seeded_db.list_call_events("call_roi_01")
    assert len(events) == 1
    assert events[0].event_type == "tool.book_appointment"

    summary = seeded_db.get_roi_summary()
    assert summary.total_calls == 1
    assert summary.active_calls == 1
    assert summary.appointments_booked == 1
    assert summary.appointments_rescheduled == 1
    assert summary.missed_leads_total == 2
    assert summary.leads_recovered == 1
    assert summary.recovery_rate_pct == 50.0
    # 2 active bookings * 1500.0 INR default ticket value = 3000.0
    assert summary.estimated_recovered_revenue == 3000.0


def test_action_tasks_and_missed_call_queue(seeded_db: Database) -> None:
    """Action tasks persist, order pending-first, auto-fill caller phone, and protect deletion."""
    seeded_db.upsert_call(
        CallRecordUpsert(
            id="cs_task_01",
            direction="inbound",
            from_number="+919800000011",
            to_number="+918065000001",
        )
    )
    first = seeded_db.create_task(
        ActionTaskCreate(
            call_id="cs_task_01",
            kind="inform",
            title="Inform Dr. Verma about chest pain follow-up",
            detail="Caller requested callback before 4 PM.",
            target_person="Dr. Verma",
            caller_name="Neha",
            source="ai_tool",
        )
    )
    second = seeded_db.create_task(
        ActionTaskCreate(
            kind="direct_call",
            title="Direct call patient regarding X-ray",
            caller_phone="+919800000022",
        )
    )
    assert first.caller_phone == "+919800000011"
    assert [t.id for t in seeded_db.list_tasks()] == [second.id, first.id]
    done = seeded_db.update_task(second.id, ActionTaskUpdate(status="done"))
    assert done.status == "done"
    assert [t.id for t in seeded_db.list_tasks()] == [first.id, second.id]
    with pytest.raises(ValueError, match="cannot be deleted"):
        seeded_db.delete_playbook("dental-clinic")
    seeded_db.delete_task(first.id)
    assert len(seeded_db.list_tasks()) == 1

    queued = seeded_db.queue_missed_call_lead("cs_task_01", "+919800000011", "dental-clinic")
    assert queued is not None and queued.source == "missed_call"
    assert seeded_db.queue_missed_call_lead("cs_task_01", "+919800000011") is None


def test_playbook_voice_and_handoff_migration(tmp_path: Path) -> None:
    """Voice, language, and human handoff fields update and migrate cleanly."""
    import sqlite3

    legacy_db_path = tmp_path / "legacy.db"
    with sqlite3.connect(legacy_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE playbooks (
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
                is_active INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )

    db = Database(legacy_db_path)
    seed_defaults(db)
    active = db.get_active_playbook()
    assert active.voice_name == "Aoede"
    assert active.language_code == "en-US"
    assert active.allow_human_handoff is True

    updated = db.update_playbook(
        "dental-clinic",
        PlaybookUpdate(
            voice_name="CustomVoice-Studio-01",
            language_code="hi-IN",
            handoff_number="+919000000088",
            allow_human_handoff=False,
        ),
    )
    assert updated.voice_name == "CustomVoice-Studio-01"
    assert updated.language_code == "hi-IN"
    assert updated.handoff_number == "+919000000088"
    assert updated.allow_human_handoff is False


def test_delete_unused_playbook_and_reseed(seeded_db):
    db = seeded_db
    with pytest.raises(LookupError):
        db.delete_playbook("absent")
    assert db.delete_playbook("real-estate").slug == "dental-clinic"
    assert db.delete_playbook("dental-clinic").slug == "auto-service"
    with pytest.raises(ValueError, match="at least one"):
        db.delete_playbook("auto-service")
    seed_defaults(db)
    assert [pb.slug for pb in db.list_playbooks()] == ["auto-service"]
    assert db.get_active_playbook().is_active


def test_delete_preserves_history(seeded_db):
    seeded_db.book_appointment(
        AppointmentCreate(
            playbook_slug="dental-clinic",
            caller_name="Meera Patel",
            caller_phone="+919000000019",
            service_type="Consultation",
            slot_start="2026-12-20T10:00",
        )
    )
    seeded_db.create_lead(
        LeadCreate(
            playbook_slug="dental-clinic",
            name="Kiran",
            phone="+919000000020",
        )
    )
    with pytest.raises(ValueError, match="cannot be deleted"):
        seeded_db.delete_playbook("dental-clinic")
    assert seeded_db.list_appointments("dental-clinic")
    assert seeded_db.list_leads("dental-clinic")
    assert seeded_db.get_active_playbook().slug == "dental-clinic"
