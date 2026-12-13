"""Operations console, missed-call recovery, ROI KPIs, and SSE telemetry routes."""

from __future__ import annotations

import asyncio
import hmac
import json
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.db import Database, SlotUnavailableError, utc_now_iso
from app.models import (
    ActionTaskCreate,
    ActionTaskOut,
    ActionTaskUpdate,
    AppointmentCreate,
    AppointmentOut,
    AppointmentReschedule,
    CallDetailOut,
    CallRecordOut,
    CallRecordUpsert,
    DtmfCallRequest,
    LeadCreate,
    LeadOut,
    MuteCallRequest,
    OutboundCallRequest,
    PlaybookCreate,
    PlaybookGenerateRequest,
    PlaybookOut,
    PlaybookUpdate,
    PlayCallRequest,
    RoiSummaryOut,
    RuntimeStatusOut,
    TaskStatus,
    TransferCallRequest,
    VoiceOptionOut,
    WebhookReceiptOut,
    WhisperRequest,
)
from app.seed import CURATED_VOICES
from app.services.auth import COOKIE, auth_required, session_user
from app.services.event_hub import EventHub, get_event_hub
from app.services.playbook_generator import GenerationError, generate_playbook
from app.services.teler_client import open_teler_client


def _require_ops_auth(request: Request) -> None:
    """Validate operator credentials, allowing anonymous access only in open sandbox."""
    expected = _settings(request).ops_api_token.strip()
    authorization = request.headers.get("authorization", "")
    bearer = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    query = (
        request.query_params.get("token", "")
        if request.scope["route"].path == "/api/v1/ops/events"
        else ""
    )
    if expected and any(
        hmac.compare_digest(value.strip().encode(), expected.encode())
        for value in (bearer, request.headers.get("x-ops-token", ""), query)
    ):
        return
    if session_user(_db(request), request.cookies.get(COOKIE)):
        return
    if auth_required(_db(request), _settings(request)):
        raise HTTPException(status_code=401, detail="Operator authentication required.")


router = APIRouter(
    prefix="/api/v1/ops",
    tags=["ops"],
    dependencies=[Depends(_require_ops_auth)],
)


def _db(request: Request) -> Database:
    return request.app.state.database


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _hub(request: Request) -> EventHub:
    return get_event_hub(request.app)


def _require_teler_configured(settings: Settings) -> None:
    if not settings.teler_api_key.strip() or not settings.teler_from_number.strip():
        raise HTTPException(
            status_code=503,
            detail="Configure TELER_API_KEY and TELER_FROM_NUMBER in backend/.env first.",
        )


def _record_and_publish(
    db: Database,
    hub: EventHub,
    call_id: str | None,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    event_row_id: int | str = event_type
    if call_id:
        row = db.record_call_event(call_id, event_type, payload)
        event_row_id = row.id
    hub.publish(
        {
            "id": event_row_id,
            "call_id": call_id,
            "type": event_type,
            "data": payload,
        }
    )


async def _start_outbound_call(
    request: Request,
    *,
    to_number: str,
    playbook_slug: str | None,
    lead_id: int | None,
) -> CallRecordOut:
    settings = _settings(request)
    _require_teler_configured(settings)
    db = _db(request)
    hub = _hub(request)

    try:
        playbook = await run_in_threadpool(
            lambda: db.get_playbook(playbook_slug) if playbook_slug else db.get_active_playbook()
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    idempotency_key = f"outbound-{uuid4().hex[:12]}"
    try:
        async with open_teler_client(settings) as teler:
            created = await teler.initiate(to_number, idempotency_key=idempotency_key)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Teler call initiation failed: {exc}") from exc

    def persist() -> CallRecordOut:
        call_row = db.upsert_call(
            CallRecordUpsert(
                id=created.id,
                direction="outbound",
                from_number=settings.teler_from_number,
                to_number=to_number,
                playbook_slug=playbook.slug,
                lead_id=lead_id,
                status="initiated",
            )
        )
        if lead_id is not None:
            db.update_lead_status(lead_id, "calling", last_call_id=created.id)
        _record_and_publish(
            db,
            hub,
            created.id,
            "call.outbound_initiated",
            {"playbook_slug": playbook.slug, "lead_id": lead_id},
        )
        return call_row

    return await run_in_threadpool(persist)


# ------------------------------------------------------------------ Summary, Runtime & Voices
def _build_ws_media_url(public_base_url: str) -> str:
    base = public_base_url.strip().rstrip("/")
    if base.startswith("https://"):
        return f"wss://{base[8:]}/ws/media"
    if base.startswith("http://"):
        return f"ws://{base[7:]}/ws/media"
    return f"wss://{base}/ws/media" if base else "/ws/media"


@router.get("/runtime", response_model=RuntimeStatusOut)
async def get_runtime_status(request: Request) -> RuntimeStatusOut:
    """Return non-secret environment readiness flags and FreJun webhook URLs."""
    settings = _settings(request)
    base = settings.public_base_url.strip().rstrip("/")
    checks = settings.ready_checks()
    return RuntimeStatusOut(
        environment=settings.environment,
        public_base_url=base,
        flow_url=f"{base}/api/v1/teler/flow" if base else "/api/v1/teler/flow",
        webhooks_url=f"{base}/api/v1/teler/webhooks" if base else "/api/v1/teler/webhooks",
        ws_media_url=_build_ws_media_url(base),
        teler_from_number=settings.teler_from_number.strip(),
        teler_api_configured=checks["teler_api"],
        teler_from_configured=checks["teler_from"],
        webhook_secret_configured=checks["webhook_secret"],
        gemini_configured=checks["gemini_api"],
        handoff_env_configured=checks["handoff_env"],
        ops_auth_required=await run_in_threadpool(auth_required, _db(request), settings),
        ready_for_calls=settings.is_ready(),
    )


@router.get("/summary", response_model=RoiSummaryOut)
async def get_summary(request: Request, playbook_slug: str | None = None) -> RoiSummaryOut:
    """Return conversion and recovered revenue KPIs for the active or requested playbook."""
    try:
        return await run_in_threadpool(_db(request).get_roi_summary, playbook_slug)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/voices", response_model=list[VoiceOptionOut])
async def list_voices() -> list[VoiceOptionOut]:
    """Return curated AI voice presets (custom voice IDs are also accepted)."""
    return list(CURATED_VOICES)


# ------------------------------------------------------------------ Playbooks
@router.get("/playbooks", response_model=list[PlaybookOut])
async def list_playbooks(request: Request) -> list[PlaybookOut]:
    """List all vertical business playbooks."""
    return await run_in_threadpool(_db(request).list_playbooks)


@router.post("/playbooks", response_model=PlaybookOut)
async def create_playbook(request: Request, payload: PlaybookCreate) -> PlaybookOut:
    """Create a custom business vertical playbook."""
    return await _save_playbook(request, payload, generated=False)


@router.post("/playbooks/generate", response_model=PlaybookOut)
async def generate_agent(request: Request, payload: PlaybookGenerateRequest) -> PlaybookOut:
    key = _settings(request).gemini_api_key.strip()
    if not key:
        raise HTTPException(503, "Agent generation requires a configured Gemini API key.")
    try:
        generated = await run_in_threadpool(generate_playbook, key, payload)
    except GenerationError:
        raise HTTPException(502, "Gemini could not produce a valid agent. Try again.") from None
    return await _save_playbook(request, generated, generated=True)


async def _save_playbook(
    request: Request, payload: PlaybookCreate, *, generated: bool
) -> PlaybookOut:
    db = _db(request)
    hub = _hub(request)
    try:
        playbook = await run_in_threadpool(
            db.create_playbook, payload, activate=payload.activate, deduplicate=generated
        )
    except ValueError as exc:
        detail = str(exc)
        status = 409 if "already exists" in detail else 422
        raise HTTPException(status_code=status, detail=detail) from exc
    hub.publish(
        {
            "type": "playbook.created",
            "call_id": None,
            "data": {"slug": playbook.slug, "is_active": playbook.is_active},
        }
    )
    return playbook


@router.delete("/playbooks/{slug}", response_model=PlaybookOut)
async def delete_playbook(request: Request, slug: str) -> PlaybookOut:
    try:
        active = await run_in_threadpool(_db(request).delete_playbook, slug)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    _hub(request).publish(
        {
            "type": "playbook.deleted",
            "call_id": None,
            "data": {"slug": slug, "active_slug": active.slug},
        }
    )
    return active


@router.post("/playbooks/{slug}/activate", response_model=PlaybookOut)
async def activate_playbook(request: Request, slug: str) -> PlaybookOut:
    """Set the active business playbook used for incoming/outgoing calls and KPIs."""
    db = _db(request)
    hub = _hub(request)
    try:
        playbook = await run_in_threadpool(db.set_active_playbook, slug)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    hub.publish({"type": "playbook.activated", "call_id": None, "data": {"slug": slug}})
    return playbook


@router.patch("/playbooks/{slug}", response_model=PlaybookOut)
async def update_playbook(request: Request, slug: str, payload: PlaybookUpdate) -> PlaybookOut:
    """Update voice, language, handoff number, hours, FAQ, prompt, or ticket value."""
    db = _db(request)
    hub = _hub(request)
    try:
        playbook = await run_in_threadpool(db.update_playbook, slug, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "playbook.updated",
            "call_id": None,
            "data": {"slug": slug, "voice_name": playbook.voice_name},
        }
    )
    return playbook


# ------------------------------------------------------------------ Calls & Controls
@router.get("/calls", response_model=list[CallRecordOut])
async def list_calls(
    request: Request,
    playbook_slug: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[CallRecordOut]:
    """List recent calls newest first."""
    return await run_in_threadpool(_db(request).list_calls, playbook_slug, limit)


@router.get("/calls/{call_id}", response_model=CallDetailOut)
async def get_call_detail(request: Request, call_id: str) -> CallDetailOut:
    """Return call metadata and chronological transcript/tool/webhook events."""
    db = _db(request)

    def load() -> CallDetailOut:
        call = db.get_call(call_id)
        events = db.list_call_events(call_id)
        return CallDetailOut(call=call, events=events)

    try:
        return await run_in_threadpool(load)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/calls/outbound", response_model=CallRecordOut)
async def create_outbound_call(request: Request, payload: OutboundCallRequest) -> CallRecordOut:
    """Trigger an outbound AI receptionist or recovery call via FreJun Teler."""
    return await _start_outbound_call(
        request,
        to_number=payload.to_number,
        playbook_slug=payload.playbook_slug,
        lead_id=payload.lead_id,
    )


@router.post("/calls/{call_id}/transfer")
async def transfer_call(
    request: Request, call_id: str, payload: TransferCallRequest
) -> dict[str, str]:
    """Forward an active call to a human operator (target override -> playbook -> .env)."""
    settings = _settings(request)
    _require_teler_configured(settings)
    db = _db(request)
    hub = _hub(request)

    try:
        call_row, playbook = await run_in_threadpool(
            lambda: (db.get_call(call_id), db.get_playbook(db.get_call(call_id).playbook_slug))
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    target = (
        (payload.target_number or "").strip()
        or playbook.handoff_number.strip()
        or settings.human_handoff_number.strip()
    )
    if not target:
        raise HTTPException(
            status_code=400,
            detail="No target handoff number configured on request, playbook, or environment.",
        )

    idempotency_key = f"transfer-{call_id}-{uuid4().hex[:8]}"
    try:
        async with open_teler_client(settings) as teler:
            await teler.transfer_call(call_id, target, idempotency_key=idempotency_key)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Teler transfer failed: {exc}") from exc

    def record_transfer() -> None:
        db.upsert_call(
            CallRecordUpsert(
                id=call_row.id,
                direction=call_row.direction,
                playbook_slug=call_row.playbook_slug,
                status="transferred",
                outcome="transferred_to_human",
            )
        )
        if call_row.lead_id is not None:
            db.update_lead_status(call_row.lead_id, "handoff", last_call_id=call_id)
        _record_and_publish(
            db,
            hub,
            call_id,
            "call.transferred",
            {"reason": payload.reason or "manual_operator_transfer"},
        )

    await run_in_threadpool(record_transfer)
    return {"status": "submitted", "call_id": call_id, "target_number": target}


@router.post("/calls/{call_id}/hangup")
async def hangup_call(request: Request, call_id: str) -> dict[str, str]:
    """Hang up an active call via Teler."""
    settings = _settings(request)
    _require_teler_configured(settings)
    db = _db(request)
    hub = _hub(request)

    try:
        call_row = await run_in_threadpool(db.get_call, call_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        async with open_teler_client(settings) as teler:
            await teler.hangup(call_id, idempotency_key=f"hangup-{call_id}-{uuid4().hex[:8]}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Teler hangup failed: {exc}") from exc

    def record_hangup() -> None:
        db.upsert_call(
            CallRecordUpsert(
                id=call_row.id,
                direction=call_row.direction,
                playbook_slug=call_row.playbook_slug,
                status="completed",
                ended_at=utc_now_iso(),
            )
        )
        _record_and_publish(db, hub, call_id, "call.hangup_requested", {})

    await run_in_threadpool(record_hangup)
    return {"status": "completed", "call_id": call_id}


async def _log_control(request: Request, call_id: str, kind: str, data: dict) -> None:
    row = await run_in_threadpool(_db(request).record_call_event, call_id, kind, data)
    _hub(request).publish({"id": row.id, "type": kind, "call_id": call_id, "data": data})


@router.post("/calls/{call_id}/whisper")
async def whisper(request: Request, call_id: str, payload: WhisperRequest) -> dict:
    sessions = request.app.state.live_sessions
    session = sessions.get(call_id)
    if session is None:
        raise HTTPException(409, "Call has no live AI session.")
    instruction = (
        "[OPERATOR WHISPER — follow this silently without telling the caller who prompted you]: "
        + payload.message
    )
    try:
        await session.send_text(instruction)
    except Exception:
        if sessions.get(call_id) is not session:
            raise HTTPException(409, "Call is no longer live.") from None
        raise HTTPException(502, "Unable to deliver coaching to the live session.") from None
    # Audit delivery without retaining coaching text in the transcript or SSE feed.
    await _log_control(request, call_id, "operator.whisper", {"characters": len(payload.message)})
    return {"status": "sent", "call_id": call_id}


async def _control_settings(request: Request, call_id: str) -> Settings:
    settings = _settings(request)
    _require_teler_configured(settings)
    try:
        await run_in_threadpool(_db(request).get_call, call_id)
    except LookupError as exc:
        raise HTTPException(404, "Call not found.") from exc
    return settings


@router.get("/calls/{call_id}/legs")
async def list_call_legs(request: Request, call_id: str) -> list[dict]:
    settings = await _control_settings(request, call_id)
    try:
        async with open_teler_client(settings) as teler:
            return await teler.list_legs(call_id)
    except Exception:
        raise HTTPException(502, "Unable to retrieve Teler call legs.") from None


@router.post("/calls/{call_id}/play")
async def play_audio(request: Request, call_id: str, payload: PlayCallRequest) -> dict:
    settings = await _control_settings(request, call_id)
    try:
        async with open_teler_client(settings) as teler:
            await teler.play(
                call_id,
                str(payload.media_url),
                leg_id=payload.leg_id,
                idempotency_key=f"play-{call_id}-{uuid4().hex}",
            )
    except Exception:
        raise HTTPException(502, "Teler audio playback failed.") from None
    await _log_control(request, call_id, "call.play_requested", {"leg_id": payload.leg_id})
    return {"status": "submitted", "call_id": call_id, "leg_id": payload.leg_id}


@router.post("/calls/{call_id}/mute")
async def mute_call(request: Request, call_id: str, payload: MuteCallRequest) -> dict[str, Any]:
    """Mute or unmute a specific call leg."""
    settings = _settings(request)
    _require_teler_configured(settings)
    db = _db(request)
    hub = _hub(request)

    try:
        await run_in_threadpool(db.get_call, call_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        async with open_teler_client(settings) as teler:
            await teler.mute(
                call_id,
                payload.leg_id,
                payload.on,
                idempotency_key=f"mute-{call_id}-{uuid4().hex[:8]}",
            )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Teler mute failed: {exc}") from exc

    await run_in_threadpool(
        _record_and_publish,
        db,
        hub,
        call_id,
        "call.mute_toggled",
        {"leg_id": payload.leg_id, "on": payload.on},
    )
    return {"status": "ok", "call_id": call_id, "on": payload.on}


@router.post("/calls/{call_id}/dtmf")
async def send_dtmf(request: Request, call_id: str, payload: DtmfCallRequest) -> dict[str, str]:
    """Send DTMF keypad tones into an active call."""
    settings = _settings(request)
    _require_teler_configured(settings)
    db = _db(request)
    hub = _hub(request)

    try:
        await run_in_threadpool(db.get_call, call_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        async with open_teler_client(settings) as teler:
            await teler.dtmf(
                call_id,
                payload.digits,
                idempotency_key=f"dtmf-{call_id}-{uuid4().hex[:8]}",
            )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Teler DTMF failed: {exc}") from exc

    await run_in_threadpool(
        _record_and_publish,
        db,
        hub,
        call_id,
        "call.dtmf_sent",
        {"digits": payload.digits},
    )
    return {"status": "sent", "call_id": call_id, "digits": payload.digits}


@router.get("/calls/{call_id}/recording")
async def get_call_recording(request: Request, call_id: str) -> dict[str, str]:
    """Return a stored or freshly signed Teler download URL for a call recording."""
    settings = _settings(request)
    db = _db(request)

    try:
        call_row, events = await run_in_threadpool(
            lambda: (db.get_call(call_id), db.list_call_events(call_id))
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if call_row.recording_url.startswith(("http://", "https://")):
        return {"call_id": call_id, "recording_url": call_row.recording_url}

    recording_id = ""
    for ev in reversed(events):
        if ev.event_type == "webhook.recording.completed":
            parsed = json.loads(ev.payload_json or "{}")
            recording_id = str(parsed.get("recording_id") or "")
            if recording_id:
                break

    if not recording_id and not settings.teler_api_key.strip():
        raise HTTPException(status_code=404, detail="No recording available for this call.")

    _require_teler_configured(settings)
    try:
        async with open_teler_client(settings) as teler:
            if not recording_id:
                remote = await teler.sdk.voice.calls.retrieve(call_id)
                for leg in getattr(remote, "legs", None) or []:
                    recs = leg.get("recordings") if isinstance(leg, dict) else None
                    if recs:
                        first = recs[0]
                        recording_id = str(first.get("id") if isinstance(first, dict) else first)
                        break
            if not recording_id:
                raise HTTPException(status_code=404, detail="No recording found for this call.")
            signed_url = await teler.recording_url(recording_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Teler recording lookup failed: {exc}"
        ) from exc

    return {"call_id": call_id, "recording_id": recording_id, "recording_url": signed_url}


# ------------------------------------------------------------------ Availability & Appointments
@router.get("/availability")
async def check_availability(
    request: Request,
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    playbook_slug: str | None = None,
) -> dict[str, Any]:
    """Return open slot timestamps for a YYYY-MM-DD date."""
    try:
        slots = await run_in_threadpool(_db(request).check_availability, date, playbook_slug)
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"date": date, "slots": slots}


@router.get("/appointments", response_model=list[AppointmentOut])
async def list_appointments(
    request: Request, playbook_slug: str | None = None
) -> list[AppointmentOut]:
    """List appointments ordered by slot time."""
    return await run_in_threadpool(_db(request).list_appointments, playbook_slug)


@router.post("/appointments", response_model=AppointmentOut)
async def create_appointment(request: Request, payload: AppointmentCreate) -> AppointmentOut:
    """Book a new appointment directly from the console or external integration."""
    db = _db(request)
    hub = _hub(request)
    try:
        appt = await run_in_threadpool(db.book_appointment, payload)
    except SlotUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "appointment.booked",
            "call_id": appt.call_id,
            "data": {"appointment_id": appt.id, "slot_start": appt.slot_start},
        }
    )
    return appt


@router.post("/appointments/{appointment_id}/reschedule", response_model=AppointmentOut)
async def reschedule_appointment(
    request: Request, appointment_id: int, payload: AppointmentReschedule
) -> AppointmentOut:
    """Reschedule an active appointment."""
    db = _db(request)
    hub = _hub(request)
    try:
        appt = await run_in_threadpool(
            db.reschedule_appointment,
            appointment_id,
            payload.new_slot_start,
            payload.notes,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SlotUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "appointment.rescheduled",
            "call_id": appt.call_id,
            "data": {"appointment_id": appt.id, "slot_start": appt.slot_start},
        }
    )
    return appt


@router.post("/appointments/{appointment_id}/cancel", response_model=AppointmentOut)
async def cancel_appointment(request: Request, appointment_id: int) -> AppointmentOut:
    """Cancel an appointment."""
    db = _db(request)
    hub = _hub(request)
    try:
        appt = await run_in_threadpool(db.cancel_appointment, appointment_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "appointment.cancelled",
            "call_id": appt.call_id,
            "data": {"appointment_id": appt.id},
        }
    )
    return appt


# ------------------------------------------------------------------ Missed-Call Leads
@router.get("/leads", response_model=list[LeadOut])
async def list_leads(request: Request, playbook_slug: str | None = None) -> list[LeadOut]:
    """List missed-call and callback leads."""
    return await run_in_threadpool(_db(request).list_leads, playbook_slug)


@router.post("/leads", response_model=LeadOut)
async def create_lead(request: Request, payload: LeadCreate) -> LeadOut:
    """Add a missed-call lead to the recovery queue."""
    db = _db(request)
    hub = _hub(request)
    try:
        lead = await run_in_threadpool(db.create_lead, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "lead.created",
            "call_id": None,
            "data": {"lead_id": lead.id, "playbook_slug": lead.playbook_slug},
        }
    )
    return lead


@router.post("/leads/{lead_id}/recover", response_model=CallRecordOut)
async def recover_lead(request: Request, lead_id: int) -> CallRecordOut:
    """Launch an automated outbound AI callback to recover a missed-call lead."""
    try:
        lead = await run_in_threadpool(_db(request).get_lead, lead_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return await _start_outbound_call(
        request,
        to_number=lead.phone,
        playbook_slug=lead.playbook_slug,
        lead_id=lead.id,
    )


# ------------------------------------------------------------------ Webhooks, Tasks & SSE
@router.get("/webhooks", response_model=list[WebhookReceiptOut])
async def list_webhooks(
    request: Request, limit: int = Query(default=50, ge=1, le=200)
) -> list[WebhookReceiptOut]:
    """List verified webhook receipts newest first."""
    return await run_in_threadpool(_db(request).list_webhook_receipts, limit)


@router.get("/tasks", response_model=list[ActionTaskOut])
async def list_tasks(
    request: Request,
    playbook_slug: str | None = None,
    status: TaskStatus | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[ActionTaskOut]:
    """List persisted AI action commitments and operator tasks."""
    return await run_in_threadpool(_db(request).list_tasks, playbook_slug, status, limit)


@router.post("/tasks", response_model=ActionTaskOut)
async def create_task(request: Request, payload: ActionTaskCreate) -> ActionTaskOut:
    """Create an operator or AI action note / follow-up task."""
    db = _db(request)
    hub = _hub(request)
    try:
        task = await run_in_threadpool(db.create_task, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "task.created",
            "call_id": task.call_id,
            "data": {"task_id": task.id, "kind": task.kind, "playbook_slug": task.playbook_slug},
        }
    )
    return task


@router.patch("/tasks/{task_id}", response_model=ActionTaskOut)
async def update_task(
    request: Request, task_id: int, payload: ActionTaskUpdate
) -> ActionTaskOut:
    """Update status or wording of an existing action task."""
    db = _db(request)
    hub = _hub(request)
    try:
        task = await run_in_threadpool(db.update_task, task_id, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "task.updated",
            "call_id": task.call_id,
            "data": {
                "task_id": task.id,
                "status": task.status,
                "playbook_slug": task.playbook_slug,
            },
        }
    )
    return task


@router.delete("/tasks/{task_id}")
async def delete_task(request: Request, task_id: int) -> dict[str, int]:
    """Delete a completed or obsolete action task."""
    db = _db(request)
    hub = _hub(request)
    try:
        existing = await run_in_threadpool(db.get_task, task_id)
        await run_in_threadpool(db.delete_task, task_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    hub.publish(
        {
            "type": "task.deleted",
            "call_id": existing.call_id,
            "data": {"task_id": task_id, "playbook_slug": existing.playbook_slug},
        }
    )
    return {"deleted": task_id}


async def _still_authorized(request: Request) -> bool:
    try:
        await run_in_threadpool(_require_ops_auth, request)
    except HTTPException:
        return False
    return True


@router.get("/events")
async def stream_events(request: Request) -> StreamingResponse:
    """Server-Sent Events stream broadcasting live call, tool, webhook, and booking events."""
    hub = _hub(request)

    async def event_stream():
        yield 'event: ready\ndata: {"status":"connected"}\n\n'
        async with hub.subscribe() as queue:
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if not await _still_authorized(request):
                        return
                    payload = json.dumps(event, separators=(",", ":"))
                    event_name = str(event.get("type") or "message")
                    yield f"event: {event_name}\ndata: {payload}\n\n"
                except TimeoutError:
                    if not await _still_authorized(request):
                        return
                    yield ": keepalive\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
