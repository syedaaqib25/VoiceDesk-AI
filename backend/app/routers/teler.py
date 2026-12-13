"""FreJun Teler webhook, CallFlow, and bidirectional media WebSocket routes."""

import hmac
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from teler import CallFlow

from app.db import Database, utc_now_iso
from app.models import CallRecordUpsert
from app.services.event_hub import EventHub, get_event_hub
from app.services.media_bridge import bridge
from app.services.teler_client import open_teler_client
from app.services.webhook_security import issue_media_token, valid_signature

logger = logging.getLogger(__name__)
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
        raw_dir = str(data.get("direction") or "inbound").lower()
        direction = "outbound" if raw_dir == "outbound" else "inbound"
        if event_type in CALL_EVENT_STATUS:
            status = CALL_EVENT_STATUS[event_type]
        else:
            try:
                status = db.get_call(call_id).status
            except LookupError:
                status = "in_progress"
        ended_at = (
            str(data.get("ended_at") or event.get("occurred_at") or utc_now_iso())
            if event_type in {"call.completed", "call.failed", "call.busy", "call.no_answer"}
            else None
        )
        duration = int(data.get("duration_seconds") or data.get("duration") or 0)
        call_row = db.upsert_call(
            CallRecordUpsert(
                id=call_id,
                direction=direction,
                from_number=str(data.get("from_number") or data.get("from") or ""),
                to_number=str(data.get("to_number") or data.get("to") or ""),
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
                        }
                    )

    hub.publish(
        {
            "id": event_id,
            "call_id": call_id if isinstance(call_id, str) else None,
            "type": f"webhook.{event_type}",
            "data": data,
        }
    )


async def _signed_body(request: Request) -> bytes:
    body = await request.body()
    if not valid_signature(
        request.app.state.settings.teler_webhook_secret,
        request.headers.get("X-Teler-Timestamp", ""),
        request.headers.get("X-Teler-Signature", ""),
        body,
    ):
        raise HTTPException(401, "Invalid signature or timestamp")
    return body


def _parse_flow_json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, "Invalid flow JSON") from exc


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


async def _verify_live_flow_call(settings, call_id: str) -> None:
    """Authenticate an unsigned /flow callback by verifying an active call in FreJun."""
    if not settings.teler_api_key.strip():
        raise HTTPException(401, "Invalid signature or timestamp")
    try:
        async with open_teler_client(settings) as teler:
            remote = await teler.sdk.voice.calls.retrieve(call_id)
    except Exception as exc:
        logger.warning("Flow lookup failed for call_id=%s: %s", call_id, type(exc).__name__)
        raise HTTPException(401, "Unverified flow call") from exc
    if getattr(remote, "id", None) != call_id or getattr(remote, "ended_at", None):
        raise HTTPException(401, "Inactive flow call")


def _flow_sig_diagnostics(secret: str, headers, body: bytes, flow: Any) -> dict[str, Any]:
    ts = headers.get("X-Teler-Timestamp", "")
    sig = headers.get("X-Teler-Signature", "")
    clean_sig = sig.split("=", 1)[-1].strip() if "=" in sig else sig.strip()
    body_only = hmac.digest(secret.encode(), body, "sha256").hex() if secret else ""
    ts_dot_body = (
        hmac.digest(secret.encode(), ts.encode("utf-8") + b"." + body, "sha256").hex()
        if secret and ts
        else ""
    )
    compact_body = (
        json.dumps(flow, separators=(",", ":")).encode("utf-8")
        if isinstance(flow, dict)
        else b""
    )
    ts_dot_compact = (
        hmac.digest(secret.encode(), ts.encode("utf-8") + b"." + compact_body, "sha256").hex()
        if secret and ts and compact_body
        else ""
    )
    sig_kind = (
        f"prefixed:{sig.split('=', 1)[0]}"
        if "=" in sig
        else ("hex64" if re.fullmatch(r"[0-9a-fA-F]{64}", sig) else f"len:{len(sig)}")
    )
    return {
        "ts_len": len(ts),
        "ts_isdigit": ts.isdigit(),
        "ts_delta_s": (int(time.time()) - int(ts)) if ts.isdigit() and len(ts) <= 12 else None,
        "sig_kind": sig_kind,
        "body_len": len(body),
        "body_keys": sorted(flow.keys()) if isinstance(flow, dict) else [],
        "match_body_only": bool(body_only and hmac.compare_digest(clean_sig.lower(), body_only)),
        "match_ts_dot_body": bool(
            ts_dot_body and hmac.compare_digest(clean_sig.lower(), ts_dot_body)
        ),
        "match_ts_dot_compact": bool(
            ts_dot_compact and hmac.compare_digest(clean_sig.lower(), ts_dot_compact)
        ),
    }


@router.post("/api/v1/teler/flow")
async def call_flow(request: Request, response: Response):
    settings = request.app.state.settings
    base = urlsplit(settings.public_base_url)
    scheme = {"http": "ws", "https": "wss"}[base.scheme]
    path = base.path.rstrip("/") + "/ws/media"
    query = ""
    if settings.teler_webhook_secret:
        body = await request.body()
        ts = request.headers.get("X-Teler-Timestamp", "")
        sig = request.headers.get("X-Teler-Signature", "")
        if valid_signature(settings.teler_webhook_secret, ts, sig, body):
            flow = _parse_flow_json(body)
            call_id = _extract_flow_call_id(flow)
            if not call_id:
                raise HTTPException(400, "Invalid flow call ID")
        else:
            try:
                flow = json.loads(body) if body else {}
            except (ValueError, RecursionError):
                flow = {}
            diag = _flow_sig_diagnostics(settings.teler_webhook_secret, request.headers, body, flow)
            logger.warning("Flow HMAC check missed; verifying via Teler API: %s", diag)
            call_id = _extract_flow_call_id(flow)
            if not call_id:
                raise HTTPException(401, "Invalid signature or timestamp")
            await _verify_live_flow_call(settings, call_id)
        query = "token=" + issue_media_token(settings.teler_webhook_secret, call_id)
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


@router.post("/api/v1/teler/webhooks")
async def webhook(request: Request):
    body = await _signed_body(request)
    headers = request.headers
    try:
        event = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, "Invalid webhook JSON") from exc

    event_id = headers.get("X-Teler-Event-Id", "")
    if not event_id.strip() or not isinstance(event, dict) or event.get("id") != event_id:
        raise HTTPException(400, "Missing or inconsistent webhook event ID")
    event_type = event.get("type")
    if not isinstance(event_type, str) or not event_type.strip():
        raise HTTPException(400, "Missing webhook event type")

    db = request.app.state.database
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
    await ws.accept()
    try:
        await bridge(ws)
    except WebSocketDisconnect:
        return
    except ValueError:
        await ws.close(code=1008, reason="Invalid media stream")
    except Exception:
        await ws.close(code=1011, reason="Media session failed")
    else:
        await ws.close()
