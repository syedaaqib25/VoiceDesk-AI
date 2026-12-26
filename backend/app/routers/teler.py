"""FreJun Teler webhook, CallFlow, and bidirectional media WebSocket routes."""

import json
import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from teler import CallFlow

from app.db import Database, utc_now_iso
from app.models import CallRecordUpsert
from app.services.event_hub import EventHub, get_event_hub
from app.services.media_bridge import bridge
from app.services.secrets_vault import VaultError
from app.services.teler_client import open_teler_client, resolve_settings
from app.services.webhook_security import issue_media_token, media_tenant, valid_signature

router = APIRouter()

CALL_EVENT_STATUS = {
    "call.initiated": "initiated",
    "call.answered": "answered",
    "call.completed": "completed",
    "call.failed": "failed",
    "call.busy": "failed",
    "call.no_answer": "failed",
}


def _apply_webhook_event(
    db: Database,
    hub: EventHub,
    event_id: str,
    event_type: str,
    event: dict[str, Any],
) -> None:
    """Persist call status/recording updates from verified webhooks and notify subscribers."""
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    call_id = event.get("call_id") or data.get("call_id")
    recording_id = str(data.get("recording_id") or "")
    recording_url = str(data.get("url") or data.get("recording_url") or "")

    if isinstance(call_id, str) and call_id.strip():
        raw_dir = str(data.get("direction") or event.get("direction") or "inbound").lower()
        direction = "outbound" if raw_dir == "outbound" else "inbound"
        if event_type in CALL_EVENT_STATUS:
            status = CALL_EVENT_STATUS[event_type]
        else:
            try:
                status = db.get_call(call_id).status
            except LookupError:
                status = "completed" if event_type == "recording.completed" else "in_progress"
        ended_at = (
            str(data.get("ended_at") or event.get("occurred_at") or utc_now_iso())
            if event_type in {"call.completed", "call.failed", "call.busy", "call.no_answer"}
            else None
        )
        duration = int(
            data.get("duration_seconds")
            or data.get("duration")
            or event.get("duration_seconds")
            or 0
        )
        call_row = db.upsert_call(
            CallRecordUpsert(
                id=call_id,
                direction=direction,
                from_number=_number(event, "from"),
                to_number=_number(event, "to"),
                status=status,
                recording_url=recording_url,
                ended_at=ended_at,
                duration_seconds=duration,
            )
        )
        payload: dict[str, Any] = {"event_id": event_id}
        if recording_id:
            payload["recording_id"] = recording_id
        if recording_url:
            payload["recording_url"] = recording_url
        db.record_call_event(call_id, f"webhook.{event_type}", payload)

        if call_row.direction == "inbound" and (
            event_type in {"call.failed", "call.busy", "call.no_answer"}
            or (event_type == "call.completed" and call_row.duration_seconds <= 3)
        ):
            had_live_stream = any(
                ev.event_type in {"stream.started", "call.transferred"}
                for ev in db.list_call_events(call_id)
            )
            if event_type != "call.completed" or not had_live_stream:
                lead = db.queue_missed_call_lead(
                    call_id=call_id,
                    caller_phone=call_row.from_number,
                    playbook_slug=call_row.playbook_slug,
                    reason=f"Auto-queued from inbound {event_type}",
                )
                if lead is not None:
                    hub.publish(
                        {
                            "type": "lead.created",
                            "call_id": call_id,
                            "data": {
                                "lead_id": lead.id,
                                "playbook_slug": lead.playbook_slug,
                                "auto_missed": True,
                            },
                        },
                        tenant_id=db.tenant_id,
                    )

    hub.publish(
        {
            "id": event_id,
            "call_id": call_id if isinstance(call_id, str) else None,
            "type": f"webhook.{event_type}",
            "data": {"event_id": event_id},
        },
        tenant_id=db.tenant_id,
    )


def _number(event: dict, side: str) -> str:
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    return str(
        data.get(side + "_number")
        or event.get(side + "_number")
        or data.get(side)
        or event.get(side)
        or ""
    ).strip()


def _managed(db: Database, event: dict, call_id: str | None) -> Database:
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    numbers = [_number(event, "to"), _number(event, "from")]
    if (data.get("direction") or event.get("direction")) == "outbound":
        numbers.reverse()
    return db.managed_route(numbers, call_id)


def _signed(request: Request, secret: str, body: bytes) -> bool:
    return valid_signature(
        secret,
        request.headers.get("X-Teler-Timestamp", ""),
        request.headers.get("X-Teler-Signature", ""),
        body,
    )


def _extract_flow_call_id(flow: Any) -> str | None:
    if not isinstance(flow, dict):
        return None
    data = flow.get("data") if isinstance(flow.get("data"), dict) else {}
    for candidate in (
        flow.get("call_id"),
        flow.get("call_session_id"),
        flow.get("id"),
        data.get("call_id"),
        data.get("call_session_id"),
    ):
        if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9_-]{2,128}", candidate):
            return candidate
    return None


async def _verify_live_flow_call(settings, call_id: str) -> dict:
    """Authenticate an unsigned /flow callback by verifying an active call in FreJun."""
    if not settings.teler_api_key.strip():
        raise HTTPException(401, "Invalid signature or timestamp")
    try:
        async with open_teler_client(settings) as teler:
            remote = await teler.sdk.voice.calls.retrieve(call_id)
    except Exception:
        raise HTTPException(401, "Unverified flow call") from None
    if getattr(remote, "id", None) != call_id or getattr(remote, "ended_at", None):
        raise HTTPException(401, "Inactive flow call")

    return {key: getattr(remote, key, None) for key in ("direction", "from_number", "to_number")}


async def _callback(request: Request, *, flow: bool):
    root = request.app.state.database
    base = request.app.state.settings
    slug = request.path_params.get("tenant_slug")
    body = await request.body()
    if slug:
        try:
            db = await run_in_threadpool(root.tenant_by_slug, slug)
        except LookupError:
            raise HTTPException(404, "Unknown route.") from None
        if (await run_in_threadpool(db.route))["billing_mode"] != "byo_frejun":
            raise HTTPException(403, "Not a BYO callback.")
        settings = await run_in_threadpool(resolve_settings, db, base)
        if not _signed(request, settings.teler_webhook_secret, body):
            raise HTTPException(401, "Invalid signature or timestamp")
    signed = bool(slug) or _signed(request, base.teler_webhook_secret, body)
    legacy_open = flow and not slug and not base.is_production() and not base.teler_webhook_secret
    if not signed and not flow:
        raise HTTPException(401, "Invalid signature or timestamp")
    try:
        event = json.loads(body) if body else {}
    except (ValueError, RecursionError):
        raise HTTPException(400 if signed else 401, "Invalid callback.") from None
    if not isinstance(event, dict):
        raise HTTPException(400 if signed else 401, "Invalid callback.")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    call_id = _extract_flow_call_id(event) if flow else event.get("call_id") or data.get("call_id")
    if call_id is not None and (
        not isinstance(call_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{2,128}", call_id)
    ):
        raise HTTPException(400, "Invalid call ID.")
    if not slug:
        routing = event
        if not signed and not legacy_open:
            if not call_id or not base.teler_webhook_secret:
                raise HTTPException(401, "Invalid signature or timestamp")
            # Never choose a workspace from an unauthenticated request body.
            routing = await _verify_live_flow_call(base, call_id)
        db = await run_in_threadpool(_managed, root, routing, call_id)
        settings = await run_in_threadpool(resolve_settings, db, base)
        if legacy_open and db.tenant_id != 1:
            raise HTTPException(401, "Managed callbacks require signing.")
    if (await run_in_threadpool(db.tenant))["status"] != "active":
        raise HTTPException(403, "Workspace is inactive.")
    if flow and not call_id and not legacy_open:
        raise HTTPException(400, "Invalid flow call ID")
    return db, settings, event, call_id


@router.post("/api/v1/teler/t/{tenant_slug}/flow")
@router.post("/api/v1/teler/flow")
async def call_flow(request: Request, response: Response):
    db, settings, _, call_id = await _callback(request, flow=True)
    base = urlsplit(settings.public_base_url)
    scheme = {"http": "ws", "https": "wss"}[base.scheme]
    path = base.path.rstrip("/") + "/ws/media"
    query = ""
    if call_id:
        await run_in_threadpool(db.admit, call_id, "flow")
    else:
        # Legacy sandbox callbacks can omit a call ID. There is no stream to reserve yet.
        await run_in_threadpool(db.admit, "", "check")
    if settings.teler_webhook_secret:
        query = "token=" + issue_media_token(settings.teler_webhook_secret, call_id, db.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    if settings.teler_flow_mode == "dial":
        # Never allow a flow query parameter or caller-provided body to select a PSTN target.
        target = settings.human_handoff_number.strip()
        if not re.fullmatch(r"\+[1-9]\d{5,14}", target, flags=re.ASCII):
            raise HTTPException(503, "Direct bridging requires a configured handoff number.")
        if target == settings.teler_from_number.strip():
            raise HTTPException(503, "The bridge destination must differ from the voice number.")
        response.headers["Cache-Control"] = "no-store"
        return CallFlow.dial(target, timeout=30)
    return CallFlow.stream(
        base._replace(scheme=scheme, path=path, query=query, fragment="").geturl(),
        chunk_size=100,
    )


@router.post("/api/v1/teler/t/{tenant_slug}/webhooks")
@router.post("/api/v1/teler/webhooks")
async def webhook(request: Request):
    db, _, event, call_id = await _callback(request, flow=False)
    headers = request.headers
    event_id = headers.get("X-Teler-Event-Id", "")
    if not event_id.strip() or not isinstance(event, dict) or event.get("id") != event_id:
        raise HTTPException(400, "Missing or inconsistent webhook event ID")
    event_type = event.get("type")
    if not isinstance(event_type, str) or not event_type.strip():
        raise HTTPException(400, "Missing webhook event type")

    if await run_in_threadpool(db.webhook_received, event_id):
        return {"duplicate": True}
    if call_id:
        await run_in_threadpool(db.check_callback_owner, call_id)
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        duration = (
            data.get("duration_seconds") or data.get("duration") or event.get("duration_seconds")
        )
        if duration is not None and not re.fullmatch(r"[0-9]{1,9}", str(duration)):
            raise HTTPException(400, "Invalid call duration.")
        if event_type in {"call.initiated", "call.answered"}:
            await run_in_threadpool(db.admit, call_id, "flow")
    inserted = await run_in_threadpool(
        db.record_webhook_receipt,
        event_id,
        event_type,
        signature_valid=True,
    )
    if inserted:
        hub = get_event_hub(request.app)
        await run_in_threadpool(_apply_webhook_event, db, hub, event_id, event_type, event)
    return {"duplicate": not inserted}


@router.websocket("/ws/media")
async def media(ws: WebSocket):
    try:
        # Check status before the handshake. The token is authenticated against
        # the start frame inside bridge before opening any upstream connection.
        hint = media_tenant(ws.query_params["token"]) if "token" in ws.query_params else 1
        tenant = await run_in_threadpool(ws.app.state.database.for_tenant(hint).tenant)
        if tenant["status"] != "active":
            await ws.close(code=1008)
            return
    except (ValueError, LookupError):
        await ws.accept()
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        await bridge(ws)
    except WebSocketDisconnect:
        return
    except (ValueError, LookupError, VaultError):
        await ws.close(code=1008, reason="Invalid media stream")
    except Exception:
        await ws.close(code=1011, reason="Media session failed")
    else:
        await ws.close()
