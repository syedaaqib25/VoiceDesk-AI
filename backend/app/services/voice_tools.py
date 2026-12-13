"""Call-scoped tool schemas and SQLite operations exposed to the voice provider."""

import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db import Database
from app.models import ActionTaskCreate, ActionTaskOut, AppointmentCreate


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Availability(ToolArgs):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class Booking(ToolArgs):
    caller_name: str = Field(min_length=1, max_length=120)
    service_type: str = Field(min_length=2, max_length=120)
    slot_start: str


class Reschedule(ToolArgs):
    appointment_id: int = Field(gt=0)
    slot_start: str


class Transfer(ToolArgs):
    reason: str = Field(min_length=1, max_length=500)


class ActionNote(ToolArgs):
    kind: Literal["inform", "follow_up", "direct_call"]
    title: str = Field(min_length=2, max_length=140)
    detail: str = Field(default="", max_length=1000)
    target_person: str = Field(default="", max_length=120)
    callback_number: str = Field(default="", max_length=32)


class DirectCall(Transfer):
    target_number: str = Field(default="", max_length=32)


TOOLS = {
    "check_availability": (Availability, "List available local appointment times for a date."),
    "book_appointment": (Booking, "Book an available time after the caller confirms."),
    "reschedule_appointment": (Reschedule, "Move the caller's appointment to an available time."),
    "create_action_note": (ActionNote, "Save a team message, follow-up or direct call request."),
    "direct_call_human": (
        DirectCall,
        "Request a direct human call. Only the configured handoff can be connected now.",
    ),
    "request_human_transfer": (Transfer, "Request a handoff to the human receptionist."),
}


# A turn may contain both a tool-backed commitment and a distinct unhandled promise.
_PROMISE = re.compile(
    r"\b(?:i|we)(?:\s+will|\s*['’]ll)\s*(?:also\s+)?"
    r"(?:(?P<inform>inform|notify|let\s+.{1,60}?\s+know)|"
    r"(?P<booking>book|schedule|reschedule)|"
    r"(?P<direct_call>(?:arrange\s+(?:a\s+)?)?direct\s+call|transfer\s+you|connect\s+you)|"
    r"(?P<follow_up>follow[- ]?up|call\s+you\s+back))\b",
    re.IGNORECASE,
)
INTENT_TITLES = {
    "booking": "Verify promised booking",
    "inform": "Pass on the caller's message",
    "direct_call": "Arrange a direct call",
    "follow_up": "Follow up with the caller",
}


def commitments(transcript: str) -> set[str]:
    return {match.lastgroup for match in _PROMISE.finditer(transcript) if match.lastgroup}


class VoiceTools:
    def __init__(
        self,
        database: Database,
        call_id: str,
        on_task: Callable[[ActionTaskOut], None] | None = None,
    ):
        self.on_task = on_task
        self.db = database
        self.call = database.get_call(call_id)
        self.phone = (
            self.call.from_number if self.call.direction == "inbound" else self.call.to_number
        )

    def _task(self, kind, title, *, source="ai_tool", connection=None, **fields):
        payload = ActionTaskCreate(
            call_id=self.call.id,
            playbook_slug=self.call.playbook_slug,
            kind=kind,
            title=title,
            source=source,
            **fields,
        )
        return self.db.create_task(payload, connection=connection)

    def _publish(self, task: ActionTaskOut):
        if self.on_task:
            self.on_task(task)

    def record_intent(self, kind: str, transcript: str) -> None:
        task = self._task(
            kind, INTENT_TITLES[kind], detail=transcript[:1000], source="transcript_intent"
        )
        self._publish(task)

    def execute(self, name: str, arguments: dict) -> dict:
        """Run in a worker thread when called from an async media loop."""
        if name not in TOOLS:
            raise ValueError("Unknown voice tool")
        args = TOOLS[name][0].model_validate(arguments)
        slug = self.call.playbook_slug
        if isinstance(args, Availability):
            return {"slots": self.db.check_availability(args.date, slug)}
        if isinstance(args, ActionNote):
            task = self._task(
                args.kind,
                args.title,
                detail=args.detail,
                target_person=args.target_person,
                caller_phone=args.callback_number,
            )
            self._publish(task)
            return {"status": "saved", "task_id": task.id}
        if isinstance(args, Transfer):
            direct = isinstance(args, DirectCall)
            with self.db.connect() as conn:
                self.db.record_call_event(
                    self.call.id,
                    "direct_call_requested" if direct else "human_transfer_requested",
                    {"reason": args.reason},
                    connection=conn,
                )
                task = self._task(
                    "direct_call",
                    "Direct call requested" if direct else "Human handoff requested",
                    detail=args.reason,
                    caller_phone=args.target_number if direct else "",
                    connection=conn,
                )
            self._publish(task)
            return {"status": "requested"}

        if isinstance(args, Reschedule):
            with self.db.connect() as conn:
                owned = conn.execute(
                    "SELECT 1 FROM appointments WHERE id=? AND playbook_slug=? AND caller_phone=?",
                    (args.appointment_id, slug, self.phone),
                ).fetchone()
            if not owned:
                raise LookupError("Caller appointment not found")

        if args.slot_start not in self.db.check_availability(args.slot_start[:10], slug):
            raise ValueError("Choose an available time")
        # Commit the appointment and its action note together before notifying the console.
        with self.db.connect() as conn:
            if isinstance(args, Booking):
                appointment = self.db.book_appointment(
                    AppointmentCreate(
                        **args.model_dump(),
                        playbook_slug=slug,
                        caller_phone=self.phone,
                        call_id=self.call.id,
                        lead_id=self.call.lead_id,
                    ),
                    connection=conn,
                )
            else:
                appointment = self.db.reschedule_appointment(
                    args.appointment_id, args.slot_start, connection=conn
                )
            task = self._task(
                "booking",
                f"Appointment {appointment.status}",
                detail=f"{appointment.service_type} at {appointment.slot_start}",
                caller_name=appointment.caller_name,
                connection=conn,
            )
        self._publish(task)
        return {
            "appointment_id": appointment.id,
            "slot_start": appointment.slot_start,
            "status": appointment.status,
        }
