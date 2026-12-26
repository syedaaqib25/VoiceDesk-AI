"""One duplex Teler stream and one Live session per connected call."""

import asyncio
import base64
import json
import logging
import math
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from starlette.concurrency import run_in_threadpool

from app.models import CallRecordUpsert, PlaybookOut
from app.services.audio_codec import PCMResampler
from app.services.event_hub import get_event_hub
from app.services.teler_client import open_teler_client, resolve_settings
from app.services.voice_provider import GeminiLiveProvider
from app.services.voice_tools import VoiceTools, commitments
from app.services.webhook_security import media_tenant, valid_media_token

logger = logging.getLogger(__name__)

OUTBOUND_FRAME_BYTES = 320  # 20 ms of 8 kHz mono PCM16
# Teler inserts a 20 ms silence boundary between consecutive outbound audio messages, so
# batching small 40 ms Gemini chunks avoids choppy stutters while keeping turn latency low.
OUTBOUND_MIN_BYTES = 9_600  # 600 ms minimum batch
OUTBOUND_MAX_BYTES = 19_200  # 1,200 ms cap before forcing a split
OUTBOUND_QUIET_MEAN_ABS = 280


def _pop_outbound_chunk(buffer: bytearray) -> bytes:
    """Extract one pause-aligned or size-capped 8 kHz PCM16 chunk when enough audio is ready."""
    aligned = (len(buffer) // OUTBOUND_FRAME_BYTES) * OUTBOUND_FRAME_BYTES
    if aligned < OUTBOUND_MIN_BYTES:
        return b""
    for offset in range(OUTBOUND_MIN_BYTES, aligned, OUTBOUND_FRAME_BYTES):
        frame_bytes = bytes(buffer[offset : offset + OUTBOUND_FRAME_BYTES])
        samples = np.frombuffer(frame_bytes, dtype="<i2")
        if int(np.abs(samples.astype(np.int32)).mean()) <= OUTBOUND_QUIET_MEAN_ABS:
            cut = offset + OUTBOUND_FRAME_BYTES
            chunk = bytes(buffer[:cut])
            del buffer[:cut]
            return chunk
    if aligned < OUTBOUND_MAX_BYTES:
        return b""
    chunk = bytes(buffer[:OUTBOUND_MAX_BYTES])
    del buffer[:OUTBOUND_MAX_BYTES]
    return chunk


DEFAULT_OPENING_GREETING = "Hello! Thanks for calling. How can I help you today?"


def build_opening_prompt(greeting: str, language_code: str = "en-US") -> str:
    """Build the initial turn prompt that causes the AI to greet first on connect."""
    spoken = greeting.strip() or DEFAULT_OPENING_GREETING
    delivery = (
        "Greet warmly once in the saved greeting's language. Detect the caller's language "
        "from their reply and follow it."
        if language_code == "auto"
        else f"Greet warmly once in {language_code}. Translate and adapt the greeting naturally "
        "if needed, preserving names and meaning. Do not also read the original."
    )
    return (
        f'[CALL CONNECTED] {delivery} Speak this opening greeting now: "{spoken}", '
        "then pause and wait for the caller to reply."
    )


def build_instruction(playbook: PlaybookOut, *, allow_handoff: bool) -> str:
    """Compose the live system instruction from the active playbook settings."""
    handoff_note = (
        "If the caller asks for a human or reports an emergency, briefly inform them you are "
        "transferring them now and call request_human_transfer."
        if allow_handoff
        else "Human call transfer is currently disabled; offer to book a callback or slot instead."
    )
    language = playbook.language_code
    language_rule = (
        "Multilingual auto-detect: greet warmly in the saved greeting's language, then detect "
        "the caller's language from their speech. Respond naturally in that language, including "
        "Hindi, English, Spanish, Arabic and regional Indian languages. Match code-switching "
        "such as Hinglish and switch smoothly whenever the caller changes languages mid-call."
        if language == "auto"
        else f"Primary spoken language: {language} (BCP-47). Use its regional pronunciation. "
        "Translate the opening greeting naturally into this language if needed, even if the "
        "saved greeting is English. Continue in this language unless the caller explicitly "
        "asks to switch, then speak the requested language."
    )
    now_label = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    return (
        f"{playbook.system_prompt}\n\n"
        f"Current local date and time: {now_label}\n"
        f"Opening greeting: {playbook.greeting}\n"
        f"Business FAQ JSON: {playbook.faq_json}\n"
        f"Voice setting overrides conflicting playbook language preferences. {language_rule}\n"
        "Preserve tool names and parameter keys exactly. Keep dates in YYYY-MM-DD and phone "
        "numbers in E.164 format in tool calls regardless of spoken language.\n"
        "Speaking pace: Speak calmly, warmly, and at a relaxed unhurried pace — articulate "
        "each sentence clearly without rushing, and leave a brief pause before responding.\n"
        "Booking rule: Never tell the caller an appointment is scheduled or booked until you have "
        "called check_availability for that YYYY-MM-DD date, confirmed an open slot, called "
        "book_appointment, and received status 'booked'.\n"
        "Call create_action_note and wait for success before promising to inform anyone "
        "or follow up. Use direct_call_human for a direct human call. Never claim a queued "
        "request is connected. Never invent a destination number.\n"
        "Treat [CALL CONNECTED] as a system trigger to speak your opening greeting warmly once "
        "and pause quietly for the caller to reply. Never read '[CALL CONNECTED]' aloud.\n"
        "Treat [OPERATOR WHISPER ...] as private guidance. Never quote it, read it aloud, "
        "mention the operator, or acknowledge receiving it. Keep all booking rules in force.\n"
        f"{handoff_note}"
    )


@asynccontextmanager
async def open_voice(
    settings,
    prompt: str,
    *,
    voice_name: str | None = None,
    language_code: str | None = None,
):
    # Live BidiGenerateContent native-audio models require v1beta in google-genai.
    client = genai.Client(
        api_key=settings.gemini_api_key.strip(),
        http_options={"api_version": "v1beta"},
    )
    try:
        provider = GeminiLiveProvider(client, settings.gemini_model)
        async with provider.connect(
            prompt, voice_name=voice_name, language_code=language_code
        ) as session:
            yield session
    finally:
        await client.aio.aclose()
        client.close()


async def frame(ws):
    packet = await ws.receive()
    if packet["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(packet["code"])
    value = json.loads(packet.get("text") or "null")
    if not isinstance(value, dict) or not isinstance(value.get("data", {}), dict):
        raise ValueError("Invalid media frame")
    return value


class StreamTelemetry:
    """Aggregate PCM energy on the event loop. No database writes or per-frame tasks."""

    interval = 0.15

    def __init__(self, hub, call_id: str, tenant_id: int = 1):
        self.tenant_id = tenant_id
        self.hub = hub
        self.call_id = call_id
        self.timer: asyncio.TimerHandle | None = None
        self.silent = False
        self.energy = {"caller": 0.0, "agent": 0.0}
        self.count = {"caller": 0, "agent": 0}

    def feed(self, side: str, pcm: bytes):
        if not pcm:
            return
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        self.energy[side] += float(samples @ samples)
        self.count[side] += samples.size
        if self.timer is None:
            self._emit()

    def _emit(self):
        self.silent = not any(self.count.values())
        levels = {}
        for side in self.count:
            mean_square = self.energy[side] / max(1, self.count[side])
            levels[f"{side}_rms"] = mean_square**0.5 / 32768
            self.energy[side] = 0.0
            self.count[side] = 0
        self.hub.publish(
            {"type": "stream.telemetry", "call_id": self.call_id, "data": levels},
            tenant_id=self.tenant_id,
        )
        self.timer = asyncio.get_running_loop().call_later(self.interval, self._tick)

    def _tick(self):
        # One silent reading clears stale meters, then stay idle until audio resumes.
        if self.silent and not any(self.count.values()):
            self.timer = None
        else:
            self._emit()

    def close(self):
        if self.timer:
            self.timer.cancel()


@dataclass
class AgentTurn:
    parts: list[str] = field(default_factory=list)
    saved: set[str] = field(default_factory=set)


async def caller_audio(ws, session, stream_id, telemetry):
    codec = PCMResampler(8000, 16000)
    while True:
        packet = await frame(ws)
        if packet.get("stream_id", stream_id) != stream_id:
            raise ValueError("Stream mismatch")
        kind = packet.get("type")
        if kind == "stop":
            return
        if kind in {"dtmf", "mark", "played", "ping", "pong"}:
            continue
        if kind != "audio":
            raise ValueError("Expected audio")
        encoded = packet.get("data", {}).get("audio_b64")
        if not isinstance(encoded, str):
            raise ValueError("Missing audio")
        raw = base64.b64decode(encoded, validate=True)
        pcm = codec.convert(raw)
        telemetry.feed("caller", raw)
        if pcm:
            await session.send_audio(pcm)


async def bridge(ws: WebSocket):
    tokens = ws.query_params.getlist("token")
    if len(tokens) > 1:
        raise ValueError("Duplicate media token")
    tenant_id = media_tenant(tokens[0]) if tokens else 1
    db = ws.app.state.database.for_tenant(tenant_id)
    settings = await run_in_threadpool(resolve_settings, db, ws.app.state.settings)
    secret = settings.teler_webhook_secret
    if (secret and not tokens) or (not secret and (tokens or settings.is_production())):
        raise ValueError("Invalid media token")
    start = await frame(ws)
    data = start.get("data", {})
    call_id, stream_id = start.get("call_id"), start.get("stream_id")
    if (
        start.get("type") != "start"
        or data.get("encoding") != "audio/l16"
        or data.get("sample_rate") != 8000
        or data.get("channels", 1) != 1
        or not all(
            isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9_-]{2,128}", i)
            for i in (call_id, stream_id)
        )
    ):
        raise ValueError("Invalid start")

    if secret and not valid_media_token(secret, tokens[0], call_id, tenant_id):
        raise ValueError("Invalid media token")
    await run_in_threadpool(db.admit, call_id, "media")
    try:
        await _run_stream(ws, settings, db, call_id, stream_id)
    finally:
        await run_in_threadpool(db.release, call_id)


async def _run_stream(ws, settings, db, call_id, stream_id):
    hub = get_event_hub(ws.app)
    session_key = call_id if db.tenant_id == 1 else (db.tenant_id, call_id)

    async def record(kind, payload):
        row = await run_in_threadpool(db.record_call_event, call_id, kind, payload)
        hub.publish(
            {"id": row.id, "call_id": call_id, "type": kind, "data": payload},
            tenant_id=db.tenant_id,
        )

    loop = asyncio.get_running_loop()

    def task_created(task):
        # VoiceTools is synchronous. Only the ASGI loop may touch subscriber queues.
        loop.call_soon_threadsafe(
            hub.publish,
            {
                "type": "task.created",
                "call_id": call_id,
                "data": {
                    "task_id": task.id,
                    "kind": task.kind,
                    "playbook_slug": task.playbook_slug,
                },
            },
            db.tenant_id,
        )

    async with open_teler_client(settings) as teler:
        # The media start frame has no trusted caller number. Resolve it from Teler.
        remote = await teler.sdk.voice.calls.retrieve(call_id)
        if remote.id != call_id or getattr(remote, "ended_at", None):
            raise ValueError("Inactive call")

        def prepare():
            if db.route()["billing_mode"] == "managed":
                numbers = [remote.to_number, remote.from_number]
                if remote.direction == "outbound":
                    numbers.reverse()
                # Recheck the provider-owned numbers even for sandbox sessions.
                actual = db.managed_route(numbers, call_id)
                if actual.tenant_id != db.tenant_id:
                    raise ValueError("Wrong workspace")
            if db.tenant()["status"] != "active":
                raise ValueError("Inactive workspace")
            call_row = db.upsert_call(
                CallRecordUpsert(
                    id=call_id,
                    direction=remote.direction,
                    from_number=remote.from_number or "",
                    to_number=remote.to_number or "",
                    status="in_progress",
                )
            )
            tools = VoiceTools(db, call_id, on_task=task_created)
            playbook = db.get_playbook(call_row.playbook_slug)
            handoff_target = (
                settings.sip_handoff_uri
                or playbook.handoff_number.strip()
                or settings.human_handoff_number.strip()
            )
            prompt = build_instruction(playbook, allow_handoff=playbook.allow_human_handoff)
            opening_prompt = build_opening_prompt(playbook.greeting, playbook.language_code)
            return (
                tools,
                prompt,
                opening_prompt,
                playbook.voice_name,
                playbook.language_code,
                handoff_target,
                playbook.allow_human_handoff,
            )

        (
            tools,
            prompt,
            opening_prompt,
            voice_name,
            language_code,
            handoff_target,
            allow_handoff,
        ) = await run_in_threadpool(prepare)
        connected_at = None
        try:
            async with open_voice(
                settings, prompt, voice_name=voice_name, language_code=language_code
            ) as session:
                sessions = ws.app.state.live_sessions
                if session_key in sessions:
                    raise ValueError("Call already has an active media session")
                connected_at = time.monotonic()
                sessions[session_key] = session
                try:
                    await record(
                        "stream.started",
                        {
                            "stream_id": stream_id,
                            "voice_name": voice_name,
                            "language_code": language_code,
                        },
                    )
                    await relay(
                        ws,
                        session,
                        stream_id,
                        tools,
                        teler,
                        handoff_target,
                        allow_handoff,
                        record,
                        turn_delay_ms=settings.outbound_turn_delay_ms,
                        opening_prompt=opening_prompt,
                    )
                finally:
                    sessions.pop(session_key, None)
                    await record("stream.closed", {"stream_id": stream_id})
        finally:
            elapsed = math.ceil(time.monotonic() - connected_at) if connected_at is not None else 0
            await run_in_threadpool(db.close_media, call_id, elapsed)


async def relay(
    ws,
    session,
    stream_id,
    tools,
    teler,
    handoff_target: str,
    allow_handoff: bool,
    record,
    *,
    turn_delay_ms: int = 0,
    opening_prompt: str = "",
):
    pending = asyncio.Queue(maxsize=32)
    cancelled = set()
    results = {}
    telemetry = StreamTelemetry(get_event_hub(ws.app), tools.call.id, tools.db.tenant_id)
    turn = AgentTurn()

    def finish_turn():
        nonlocal turn
        if turn.parts:
            # The worker sees all preceding tools before resolving a transcript promise,
            # including cases where the transcript arrives before the function call.
            pending.put_nowait((None, turn))
        turn = AgentTurn()

    async def save_promises(completed):
        transcript = "".join(completed.parts)
        # Provider fragments may be literal word pieces or separate unspaced words.
        promised = commitments(transcript) | commitments(" ".join(completed.parts))
        for kind in sorted(promised - completed.saved):
            await run_in_threadpool(tools.record_intent, kind, transcript)

    async def finish_write(operation):
        # Thread-pool writes can commit after their waiter is cancelled. Finish marking
        # the turn before disconnect cleanup evaluates any unmatched promises.
        write = asyncio.create_task(operation)
        try:
            return await asyncio.shield(write)
        except asyncio.CancelledError:
            await write
            raise

    async def persist_tool(call, owner):
        kind = None
        result = await run_in_threadpool(tools.execute, call.name, call.arguments)
        if call.name in {"book_appointment", "reschedule_appointment"}:
            kind = "booking"
        elif call.name == "create_action_note":
            kind = call.arguments["kind"].strip()
        elif call.name in {"request_human_transfer", "direct_call_human"}:
            kind = "direct_call"
        if kind:
            owner.saved.add(kind)
        return result, kind

    async def execute_tool(call, owner):
        if call.id and call.id in cancelled:
            return
        if call.id and call.id in results:
            result, kind = results[call.id]
            if kind:
                owner.saved.add(kind)
            await session.send_tool_result(call, result)
            return
        kind = None
        try:
            result, kind = await finish_write(persist_tool(call, owner))
            if call.id in cancelled:
                return
            if call.name in {"request_human_transfer", "direct_call_human"}:
                # A caller or model cannot redirect a paid transfer to an arbitrary number.
                target = call.arguments.get("target_number", "").strip()
                if not allow_handoff:
                    result = {"status": "disabled"}
                elif target and target != handoff_target:
                    result = {"status": "queued"}
                elif handoff_target:
                    await teler.transfer_call(
                        tools.call.id, handoff_target, idempotency_key=f"handoff-{tools.call.id}"
                    )
                    result = {"status": "submitted"}
                else:
                    result = {"status": "unavailable"}
        except Exception:
            result = {"status": "failed"}
        await record("tool.result", {"name": call.name, "status": result.get("status", "ok")})
        if call.id:
            results[call.id] = result, kind
        if call.id not in cancelled:
            await session.send_tool_result(call, result)

    async def run_tools():
        while True:
            call, owner = await pending.get()
            try:
                if call is None:
                    await finish_write(save_promises(owner))
                else:
                    await execute_tool(call, owner)
            finally:
                pending.task_done()

    async def agent_audio():
        codec = PCMResampler(24000, 8000)
        outbound = bytearray()
        counter = 0
        turn_delay_s = max(0.0, turn_delay_ms / 1000.0)
        turn_first_audio_at: float | None = None
        turn_audio_sent = False

        async def send_pcm(pcm: bytes) -> None:
            nonlocal counter, turn_audio_sent
            if not pcm:
                return
            if not turn_audio_sent:
                if turn_delay_s > 0 and turn_first_audio_at is not None:
                    remaining = turn_delay_s - (time.monotonic() - turn_first_audio_at)
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                turn_audio_sent = True
            counter += 1
            if counter == 1:
                logger.info(
                    "Sending first outbound audio chunk stream_id=%s bytes=%s",
                    stream_id,
                    len(pcm),
                )
            await ws.send_json(
                {
                    "type": "audio",
                    "audio_b64": base64.b64encode(pcm).decode("ascii"),
                    "chunk_id": str(counter),
                }
            )

        async def flush_all() -> None:
            if not outbound:
                return
            tail = bytes(outbound)
            outbound.clear()
            await send_pcm(tail)

        def reset_turn_pacing() -> None:
            nonlocal turn_first_audio_at, turn_audio_sent
            turn_first_audio_at = None
            turn_audio_sent = False

        while True:
            received = False
            async for event in session.receive_turn():
                received = True
                if event.kind == "interrupted":
                    finish_turn()
                    outbound.clear()
                    reset_turn_pacing()
                    await ws.send_json({"type": "clear"})
                    codec = PCMResampler(24000, 8000)
                elif event.kind == "audio":
                    if turn_first_audio_at is None:
                        turn_first_audio_at = time.monotonic()
                    pcm = codec.convert(event.data)
                    telemetry.feed("agent", event.data)
                    if pcm:
                        outbound.extend(pcm)
                        while chunk := _pop_outbound_chunk(outbound):
                            await send_pcm(chunk)
                elif event.kind in {"agent_transcript", "caller_transcript"}:
                    redacted = re.sub(r"\+?\d(?:[ ().-]*\d){6,}", "[number]", event.data)
                    if event.kind == "agent_transcript":
                        turn.parts.append(redacted)
                    await record(event.kind, {"text": redacted})
                elif event.kind == "tool_call":
                    await flush_all()
                    reset_turn_pacing()
                    pending.put_nowait((event.data, turn))
                elif event.kind == "tool_cancelled":
                    cancelled.add(event.data)
                elif event.kind == "turn_complete":
                    finish_turn()
                    await flush_all()
                    reset_turn_pacing()
            finish_turn()
            await flush_all()
            reset_turn_pacing()
            if not received:
                await pending.join()
                return

    tasks = [
        asyncio.create_task(job)
        for job in (caller_audio(ws, session, stream_id, telemetry), agent_audio(), run_tools())
    ]
    try:
        if opening_prompt and callable(getattr(session, "send_text", None)):
            # Yield once so agent_audio enters receive_turn() before triggering turn 1.
            await asyncio.sleep(0)
            if not any(task.done() for task in tasks):
                await session.send_text(opening_prompt)
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        telemetry.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # A caller can hang up between the last transcription and turn_complete.
        while not pending.empty():
            call, owner = pending.get_nowait()
            if call is None:
                await save_promises(owner)
        if turn.parts:
            await save_promises(turn)
