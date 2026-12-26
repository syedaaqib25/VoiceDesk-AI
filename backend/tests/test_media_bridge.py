import asyncio
import base64
import hmac
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.main import create_app
from app.services import media_bridge
from app.services.audio_codec import PCMResampler
from app.services.event_hub import get_event_hub
from app.services.voice_provider import ToolCall, VoiceEvent
from app.services.webhook_security import MEDIA_TOKEN_TTL_SECONDS

START = {
    "type": "start",
    "stream_id": "ms_test",
    "call_id": "cs_test",
    "data": {"encoding": "audio/l16", "sample_rate": 8000, "channels": 1},
}
IN = b"\x10\x22" * 160
OUT = b"\x10\x11" * 480


@pytest.mark.parametrize("handoff", ["+12025550199", ""])
def test_duplex_media(tmp_path, monkeypatch, handoff):
    app = create_app(
        Settings(
            _env_file=None,
            database_path=tmp_path / "db",
            human_handoff_number=handoff,
            teler_webhook_secret="test-only",
        )
    )
    remote = SimpleNamespace(
        id="cs_test", direction="inbound", from_number="+12025550101", to_number="+12025550102"
    )
    lookup = AsyncMock(return_value=remote)
    started = asyncio.Event()
    cleared = asyncio.Event()

    async def waiting_transfer(*args, **kwargs):
        started.set()
        await asyncio.wait_for(cleared.wait(), 5)

    transfer = AsyncMock(side_effect=waiting_transfer)

    @asynccontextmanager
    async def teler(settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(voice=SimpleNamespace(calls=SimpleNamespace(retrieve=lookup))),
            transfer_call=transfer,
        )

    results = {}

    class Session:
        def __init__(self):
            self.input = asyncio.Event()
            self.finished = asyncio.Event()
            self.turn = 0

        async def send_audio(self, pcm):
            assert pcm == PCMResampler(8000, 16000).convert(IN)
            self.input.set()

        async def send_tool_result(self, call, result):
            results[call.name] = result
            if call.id == "handoff":
                self.finished.set()

        async def receive_turn(self):
            self.turn += 1
            if self.turn == 1:
                await asyncio.wait_for(self.input.wait(), 5)
                yield VoiceEvent("caller_transcript", "Please book a visit")
                yield VoiceEvent("audio", OUT)
                yield VoiceEvent("turn_complete")
            elif self.turn == 2:
                yield VoiceEvent(
                    "tool_call",
                    ToolCall(
                        "book_appointment",
                        {
                            "caller_name": "Example",
                            "service_type": "Checkup",
                            "slot_start": "2026-12-16T10:00",
                        },
                        "booking",
                    ),
                )
                yield VoiceEvent(
                    "tool_call", ToolCall("request_human_transfer", {"reason": "asked"}, "handoff")
                )
                if handoff:
                    await asyncio.wait_for(started.wait(), 5)
                yield VoiceEvent("interrupted")
                await asyncio.wait_for(self.finished.wait(), 5)
                yield VoiceEvent("agent_transcript", "Requested")
                yield VoiceEvent("audio", OUT)
                yield VoiceEvent("turn_complete")
            else:
                await asyncio.Event().wait()

    closed = []

    @asynccontextmanager
    async def voice(settings, prompt, *, voice_name=None, language_code=None):
        assert prompt
        assert voice_name == "Aoede"
        assert language_code == "en-US"
        try:
            yield Session()
        finally:
            closed.append(True)

    monkeypatch.setattr(media_bridge, "open_teler_client", teler)
    monkeypatch.setattr(media_bridge, "open_voice", voice)
    with TestClient(app) as client:
        hub = get_event_hub(app)
        sub = hub.subscribe()
        events = client.portal.call(sub.__aenter__)
        body = b'{"call_id":"cs_test"}'
        stamp = str(int(time.time()))
        signature = hmac.digest(b"test-only", stamp.encode() + b"." + body, "sha256").hex()
        flow = client.post(
            "/api/v1/teler/flow",
            content=body,
            headers={
                "X-Teler-Timestamp": stamp,
                "X-Teler-Signature": signature,
            },
        )
        assert flow.status_code == 200
        url = urlsplit(flow.json()["ws_url"])
        with client.websocket_connect(f"{url.path}?{url.query}") as ws:
            ws.send_json(START)
            ws.send_json(
                {
                    "type": "audio",
                    "stream_id": "ms_test",
                    "data": {"audio_b64": base64.b64encode(IN).decode()},
                }
            )
            ws.send_json(
                {
                    "type": "dtmf",
                    "stream_id": "ms_test",
                    "data": {"digit": "1"},
                }
            )
            expected = base64.b64encode(PCMResampler(24000, 8000).convert(OUT)).decode()
            for n in (1, 2):
                if n == 2:
                    assert ws.receive_json() == {"type": "clear"}
                    client.portal.call(cleared.set)
                assert ws.receive_json() == {
                    "type": "audio",
                    "audio_b64": expected,
                    "chunk_id": str(n),
                }
            ws.send_json({"type": "stop"})
            assert ws.receive()["code"] == 1000
        client.portal.call(sub.__aexit__, None, None, None)
    assert closed == [True]
    assert results["book_appointment"]["status"] == "booked"
    if handoff:
        transfer.assert_awaited_once_with("cs_test", handoff, idempotency_key="handoff-cs_test")
        assert results["request_human_transfer"]["status"] == "submitted"
    else:
        transfer.assert_not_awaited()
        assert results["request_human_transfer"]["status"] == "unavailable"
    db = app.state.database
    assert db.list_appointments()[0].caller_phone == remote.from_number
    kinds = [e.event_type for e in db.list_call_events("cs_test")]
    assert kinds == [
        "stream.started",
        "caller_transcript",
        "tool.result",
        "human_transfer_requested",
        "tool.result",
        "agent_transcript",
        "stream.closed",
    ]
    messages = [events.get_nowait() for _ in range(events.qsize())]
    created = [e for e in messages if e["type"] == "task.created"]
    assert [e["data"]["kind"] for e in created] == ["booking", "direct_call"]
    assert {e["data"]["task_id"] for e in created} == {t.id for t in db.list_tasks()}
    metrics = [e["data"] for e in messages if e["type"] == "stream.telemetry"]
    assert metrics[0]["caller_rms"] == pytest.approx(0x2210 / 32768)
    assert any(e["agent_rms"] == pytest.approx(0x1110 / 32768) for e in metrics)
    delivered = [
        e["type"] for e in messages if e["type"] not in {"task.created", "stream.telemetry"}
    ]
    assert delivered == [kind for kind in kinds if kind != "human_transfer_requested"]


def test_bad_start_closes_before_opening_provider(tmp_path):
    app = create_app(Settings(_env_file=None, database_path=tmp_path / "db"))
    with TestClient(app) as client, client.websocket_connect("/ws/media") as ws:
        ws.send_json({**START, "data": {"encoding": "audio/l16", "sample_rate": 24000}})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1008


def test_media_bridge_uses_playbook_voice_and_handoff_override(tmp_path, monkeypatch):
    from app.models import PlaybookUpdate
    from app.seed import seed_defaults

    app = create_app(Settings(_env_file=None, database_path=tmp_path / "db"))
    app.state.database.init_schema()
    seed_defaults(app.state.database)
    app.state.database.update_playbook(
        "dental-clinic",
        PlaybookUpdate(
            voice_name="Puck",
            language_code="en-IN",
            handoff_number="+919000000077",
            allow_human_handoff=True,
        ),
    )
    remote = SimpleNamespace(
        id="cs_override",
        direction="inbound",
        from_number="+12025550101",
        to_number="+12025550102",
    )
    transfer = AsyncMock()

    @asynccontextmanager
    async def teler(settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(
                voice=SimpleNamespace(
                    calls=SimpleNamespace(retrieve=AsyncMock(return_value=remote))
                )
            ),
            transfer_call=transfer,
        )

    captured_voice = {}
    results = {}
    done = asyncio.Event()

    class Session:
        def __init__(self):
            self.turn = 0

        async def send_audio(self, pcm):
            return None

        async def send_tool_result(self, call, result):
            results[call.name] = result
            done.set()

        async def receive_turn(self):
            self.turn += 1
            if self.turn == 1:
                yield VoiceEvent(
                    "tool_call", ToolCall("request_human_transfer", {"reason": "urgent"}, "h1")
                )
                yield VoiceEvent("turn_complete")
            else:
                await asyncio.Event().wait()

    @asynccontextmanager
    async def voice(settings, prompt, *, voice_name=None, language_code=None):
        captured_voice["voice_name"] = voice_name
        captured_voice["language_code"] = language_code
        yield Session()

    monkeypatch.setattr(media_bridge, "open_teler_client", teler)
    monkeypatch.setattr(media_bridge, "open_voice", voice)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/media") as ws:
            ws.send_json({**START, "call_id": "cs_override"})
            client.portal.call(asyncio.wait_for, done.wait(), 5)
            ws.send_json({"type": "stop"})
            assert ws.receive()["code"] == 1000

    assert captured_voice == {"voice_name": "Puck", "language_code": "en-IN"}
    transfer.assert_awaited_once_with(
        "cs_override", "+919000000077", idempotency_key="handoff-cs_override"
    )
    assert results["request_human_transfer"]["status"] == "submitted"


@pytest.mark.parametrize(
    "case", ["missing", "malformed", "duplicate", "expired", "future", "tampered", "other_call"]
)
def test_rejects_token_before_teler_lookup(tmp_path, monkeypatch, case):
    from app.services.webhook_security import issue_media_token

    secret = "test-only"
    app = create_app(
        Settings(_env_file=None, database_path=tmp_path / "db", teler_webhook_secret=secret)
    )
    open_teler = Mock(side_effect=AssertionError("Unexpected Teler access"))
    monkeypatch.setattr(media_bridge, "open_teler_client", open_teler)
    now = int(time.time())
    offset = {"expired": -MEDIA_TOKEN_TTL_SECONDS, "future": 5}.get(case, 0)
    with monkeypatch.context() as clock:
        clock.setattr(time, "time", lambda: now + offset)
        token = issue_media_token(secret, "cs_other" if case == "other_call" else START["call_id"])
    query = {
        "missing": "",
        "malformed": "?token=abc",
        "duplicate": f"?token={token}&token={token}",
        "tampered": "?token=" + token[:-1] + ("0" if token[-1] != "0" else "1"),
    }.get(case, "?token=" + token)
    with TestClient(app) as client, client.websocket_connect("/ws/media" + query) as ws:
        ws.send_json(START)
        assert ws.receive()["code"] == 1008
    open_teler.assert_not_called()


def test_open_voice_uses_v1beta_client(monkeypatch):
    from app.config import Settings

    created = {}
    connected = {}
    closed = {"sync": 0, "async": 0}

    class FakeClient:
        def __init__(self, *, api_key, http_options=None):
            created["api_key"] = api_key
            created["http_options"] = http_options
            self.aio = SimpleNamespace(aclose=self._aclose)

        async def _aclose(self):
            closed["async"] += 1

        def close(self):
            closed["sync"] += 1

    class FakeProvider:
        def __init__(self, client, model):
            created["model"] = model

        @asynccontextmanager
        async def connect(self, instruction, *, voice_name=None, language_code=None):
            connected.update(
                instruction=instruction,
                voice_name=voice_name,
                language_code=language_code,
            )
            yield "fake-session"

    monkeypatch.setattr(media_bridge.genai, "Client", FakeClient)
    monkeypatch.setattr(media_bridge, "GeminiLiveProvider", FakeProvider)

    async def run():
        settings = Settings(
            _env_file=None,
            gemini_api_key=" test-key ",
            gemini_model="gemini-2.5-flash-native-audio-preview-09-2025",
        )
        async with media_bridge.open_voice(
            settings, "Greet caller", voice_name="Aoede", language_code="en-US"
        ) as session:
            assert session == "fake-session"

    asyncio.run(run())
    assert created == {
        "api_key": "test-key",
        "http_options": {"api_version": "v1beta"},
        "model": "gemini-2.5-flash-native-audio-preview-09-2025",
    }
    assert connected == {
        "instruction": "Greet caller",
        "voice_name": "Aoede",
        "language_code": "en-US",
    }
    assert closed == {"sync": 1, "async": 1}


def test_batches_small_outbound_chunks_until_threshold_or_turn_complete(tmp_path, monkeypatch):
    app = create_app(Settings(_env_file=None, database_path=tmp_path / "db"))
    remote = SimpleNamespace(
        id="cs_batch",
        direction="inbound",
        from_number="+12025550101",
        to_number="+12025550102",
    )
    chunk_40ms = b"\x00\x04" * 960  # 1,920 bytes at 24 kHz -> 640 bytes at 8 kHz
    loud_40ms = b"\x00\x30" * 960
    quiet_40ms = b"\x00\x00" * 960

    @asynccontextmanager
    async def teler(settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(
                voice=SimpleNamespace(
                    calls=SimpleNamespace(retrieve=AsyncMock(return_value=remote))
                )
            ),
            transfer_call=AsyncMock(),
        )

    class Session:
        def __init__(self):
            self.turn = 0

        async def send_audio(self, pcm):
            return None

        async def send_tool_result(self, call, result):
            return None

        async def receive_turn(self):
            self.turn += 1
            if self.turn == 1:
                for _ in range(20):
                    yield VoiceEvent("audio", loud_40ms)
                yield VoiceEvent("audio", quiet_40ms)
                yield VoiceEvent("audio", chunk_40ms)
                yield VoiceEvent("turn_complete")
            elif self.turn == 2:
                # Interrupted before threshold should discard unsent buffer before sending clear.
                yield VoiceEvent("audio", loud_40ms)
                yield VoiceEvent("interrupted")
                yield VoiceEvent("audio", chunk_40ms)
                yield VoiceEvent("turn_complete")
            else:
                await asyncio.Event().wait()

    @asynccontextmanager
    async def voice(settings, prompt, *, voice_name=None, language_code=None):
        yield Session()

    monkeypatch.setattr(media_bridge, "open_teler_client", teler)
    monkeypatch.setattr(media_bridge, "open_voice", voice)

    received = []
    with TestClient(app) as client, client.websocket_connect("/ws/media") as ws:
        ws.send_json({**START, "call_id": "cs_batch"})
        for _ in range(4):
            received.append(ws.receive_json())
        ws.send_json({"type": "stop"})
        assert ws.receive()["code"] == 1000

    assert [item["type"] for item in received] == ["audio", "audio", "clear", "audio"]
    first_pcm = base64.b64decode(received[0]["audio_b64"])
    second_pcm = base64.b64decode(received[1]["audio_b64"])
    third_pcm = base64.b64decode(received[3]["audio_b64"])
    assert len(first_pcm) >= media_bridge.OUTBOUND_MIN_BYTES
    assert len(first_pcm) < media_bridge.OUTBOUND_MAX_BYTES
    assert len(second_pcm) == 640
    assert third_pcm == PCMResampler(24000, 8000).convert(chunk_40ms)
    assert [item["chunk_id"] for item in (received[0], received[1], received[3])] == ["1", "2", "3"]


def test_build_instruction_includes_live_date_pacing_and_booking_guard(tmp_path):
    from app.db import Database
    from app.seed import seed_defaults

    db = Database(tmp_path / "inst.db")
    seed_defaults(db)
    pb = db.get_active_playbook()
    prompt = media_bridge.build_instruction(pb, allow_handoff=True)
    assert "create_action_note" in prompt and "direct_call_human" in prompt
    assert "OPERATOR WHISPER" in prompt
    assert "Current local date and time:" in prompt
    assert "relaxed unhurried pace" in prompt
    assert "book_appointment" in prompt
    assert "check_availability" in prompt


def test_outbound_turn_delay_pauses_first_packet(tmp_path, monkeypatch):
    app = create_app(
        Settings(_env_file=None, database_path=tmp_path / "delay.db", outbound_turn_delay_ms=150)
    )
    remote = SimpleNamespace(
        id="cs_delay",
        direction="inbound",
        from_number="+12025550101",
        to_number="+12025550102",
    )

    @asynccontextmanager
    async def teler(settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(
                voice=SimpleNamespace(
                    calls=SimpleNamespace(retrieve=AsyncMock(return_value=remote))
                )
            ),
            transfer_call=AsyncMock(),
        )

    sent_at: dict[str, float] = {}

    class Session:
        def __init__(self):
            self.turn = 0

        async def send_audio(self, pcm):
            return None

        async def send_tool_result(self, call, result):
            return None

        async def receive_turn(self):
            self.turn += 1
            if self.turn == 1:
                sent_at["start"] = time.perf_counter()
                yield VoiceEvent("audio", OUT)
                yield VoiceEvent("turn_complete")
            else:
                await asyncio.Event().wait()

    @asynccontextmanager
    async def voice(settings, prompt, *, voice_name=None, language_code=None):
        yield Session()

    monkeypatch.setattr(media_bridge, "open_teler_client", teler)
    monkeypatch.setattr(media_bridge, "open_voice", voice)

    with TestClient(app) as client, client.websocket_connect("/ws/media") as ws:
        ws.send_json({**START, "call_id": "cs_delay"})
        packet = ws.receive_json()
        elapsed = time.perf_counter() - sent_at["start"]
        ws.send_json({"type": "stop"})
        assert ws.receive()["code"] == 1000

    assert packet["type"] == "audio"
    assert elapsed >= 0.12


def test_whisper_and_turn_scoped_tasks(tmp_path, monkeypatch):
    app = create_app(
        Settings(
            _env_file=None,
            database_path=tmp_path / "live.db",
            human_handoff_number="+12025550188",
            outbound_turn_delay_ms=0,
        )
    )
    remote = SimpleNamespace(
        id="cs_test", direction="inbound", from_number="+12025550101", to_number="+12025550102"
    )
    transfer = AsyncMock()

    @asynccontextmanager
    async def teler(settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(
                voice=SimpleNamespace(
                    calls=SimpleNamespace(retrieve=AsyncMock(return_value=remote))
                )
            ),
            transfer_call=transfer,
        )

    ready = asyncio.Event()
    coached = asyncio.Event()
    results = []
    done = asyncio.Event()
    note = ToolCall("create_action_note", {"kind": "inform", "title": "Notify reception"}, "note")

    class Session:
        turn = 0
        opened = []
        guidance = []

        async def send_text(self, text):
            if text.startswith("[CALL CONNECTED]"):
                self.opened.append(text)
                return
            self.guidance.append(text)
            coached.set()

        async def send_tool_result(self, call, result):
            results.append((call.id, result["status"]))
            if call.id == "final":
                done.set()

        async def receive_turn(self):
            self.turn += 1
            if self.turn == 1:
                ready.set()
                await asyncio.wait_for(coached.wait(), 10)
                yield VoiceEvent("caller_transcript", "I will book my own taxi")
                yield VoiceEvent("agent_transcript", "I will in")
                yield VoiceEvent(
                    "agent_transcript", "form reception. I'll book a visit. I'll book it."
                )
                yield VoiceEvent("tool_call", note)
                yield VoiceEvent("tool_call", note)
            elif self.turn == 2:
                yield VoiceEvent("agent_transcript", "I will inform the manager.")
                yield VoiceEvent("agent_transcript", " I'll arrange a direct call.")
                yield VoiceEvent("interrupted")
            elif self.turn == 3:
                yield VoiceEvent(
                    "tool_call",
                    ToolCall(
                        "direct_call_human",
                        {"reason": "Connect us", "target_number": "+12025550133"},
                        "other",
                    ),
                )
                yield VoiceEvent("agent_transcript", "I'll arrange a direct call.")
            elif self.turn == 4:
                yield VoiceEvent(
                    "tool_call", ToolCall("direct_call_human", {"reason": "Reception"}, "final")
                )
                yield VoiceEvent("agent_transcript", "I'll follow up with the team.")
            else:
                await asyncio.Event().wait()
            yield VoiceEvent("turn_complete")

    session = Session()

    @asynccontextmanager
    async def voice(*args, **kwargs):
        yield session

    monkeypatch.setattr(media_bridge, "open_teler_client", teler)
    monkeypatch.setattr(media_bridge, "open_voice", voice)
    path = "/api/v1/ops/calls/cs_test/whisper"
    coaching = {"message": "  Use shorter sentences  "}
    with TestClient(app) as client:
        sub = get_event_hub(app).subscribe()
        events = client.portal.call(sub.__aenter__)
        with client.websocket_connect("/ws/media") as ws:
            ws.send_json(START)
            client.portal.call(asyncio.wait_for, ready.wait(), 5)
            assert (
                client.post(path.replace("cs_test", "cs_other"), json=coaching).status_code == 409
            )
            assert client.post(path, json=coaching).json() == {
                "status": "sent",
                "call_id": "cs_test",
            }
            assert len(session.opened) == 1
            assert session.opened[0].startswith("[CALL CONNECTED]")
            assert session.guidance == [
                "[OPERATOR WHISPER — follow this silently without telling "
                "the caller who prompted you]: "
                "Use shorter sentences"
            ]
            assert ws.receive_json() == {"type": "clear"}
            client.portal.call(asyncio.wait_for, done.wait(), 5)

            async def read_until_complete():
                received = []
                while sum(e["type"] == "task.created" for e in received) < 7:
                    received.append(await asyncio.wait_for(events.get(), 5))
                return received

            received = client.portal.call(read_until_complete)
            ws.send_json({"type": "stop"})
            assert ws.receive()["code"] == 1000
        assert not app.state.live_sessions
        assert client.post(path, json=coaching).status_code == 409
        client.portal.call(sub.__aexit__, None, None, None)

    assert results == [
        ("note", "saved"),
        ("note", "saved"),
        ("other", "queued"),
        ("final", "submitted"),
    ]
    transfer.assert_awaited_once_with("cs_test", "+12025550188", idempotency_key="handoff-cs_test")
    db = app.state.database
    tasks = db.list_tasks()
    assert len(tasks) == 7
    expected = ["booking", "direct_call", "follow_up", "inform"]
    assert sorted(t.kind for t in tasks if t.source == "transcript_intent") == expected
    assert sorted(t.kind for t in tasks if t.source == "ai_tool") == [
        "direct_call",
        "direct_call",
        "inform",
    ]
    assert {e["data"]["task_id"] for e in received if e["type"] == "task.created"} == {
        t.id for t in tasks
    }
    assert len([e for e in received if e["type"] == "operator.whisper"]) == 1
    logged = db.list_call_events("cs_test")
    assert len([e for e in logged if e.event_type == "operator.whisper"]) == 1
    assert "Use shorter sentences" not in str(logged) + str(received)


@pytest.mark.parametrize("language", ["en-US", "auto", "hi-IN", "es-MX", "ar-XA"])
def test_agent_speaks_opening_greeting_first(tmp_path, monkeypatch, language):
    app = create_app(
        Settings(_env_file=None, database_path=tmp_path / "greet.db", outbound_turn_delay_ms=0)
    )
    remote = SimpleNamespace(
        id="cs_greet", direction="inbound", from_number="+12025550101", to_number="+12025550102"
    )

    @asynccontextmanager
    async def teler(settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(
                voice=SimpleNamespace(
                    calls=SimpleNamespace(retrieve=AsyncMock(return_value=remote))
                )
            ),
            transfer_call=AsyncMock(),
        )

    greeted = asyncio.Event()
    prompts = []
    instructions = []

    class Session:
        turn = 0

        async def send_text(self, text):
            prompts.append(text)
            greeted.set()

        async def send_tool_result(self, call, result):
            pass

        async def receive_turn(self):
            self.turn += 1
            if self.turn == 1:
                await asyncio.wait_for(greeted.wait(), 5)
                yield VoiceEvent("audio", OUT)
                yield VoiceEvent("agent_transcript", "Hello! How can I help you today?")
                yield VoiceEvent("turn_complete")
            else:
                await asyncio.Event().wait()

    @asynccontextmanager
    async def voice(settings, prompt, *, voice_name=None, language_code=None):
        assert language_code == language
        instructions.append(prompt)
        yield Session()

    monkeypatch.setattr(media_bridge, "open_teler_client", teler)
    monkeypatch.setattr(media_bridge, "open_voice", voice)

    from app.models import PlaybookUpdate

    with TestClient(app) as client, client.websocket_connect("/ws/media") as ws:
        app.state.database.update_playbook("dental-clinic", PlaybookUpdate(language_code=language))
        ws.send_json({**START, "call_id": "cs_greet"})
        packet = ws.receive_json()
        ws.send_json({"type": "stop"})
        assert ws.receive()["code"] == 1000

    assert packet["type"] == "audio"
    assert len(prompts) == 1
    assert prompts[0].startswith("[CALL CONNECTED]")
    assert "SmileCraft Dental Studio" in prompts[0]
    assert "[CALL CONNECTED]" in instructions[0]
    assert "YYYY-MM-DD" in instructions[0] and "E.164" in instructions[0]
    assert "Preserve tool names" in instructions[0]
    if language == "auto":
        assert "Detect the caller's language" in prompts[0]
        assert "Hinglish" in instructions[0] and "switch smoothly" in instructions[0]
        assert "Primary spoken language" not in instructions[0]
    else:
        assert f"Primary spoken language: {language}" in instructions[0]
        assert "explicitly asks to switch" in instructions[0]
        assert language in prompts[0] and "Translate and adapt" in prompts[0]
    assert media_bridge.build_opening_prompt("   ").endswith(
        "then pause and wait for the caller to reply."
    )
    assert media_bridge.DEFAULT_OPENING_GREETING in media_bridge.build_opening_prompt("  ")
    logged = app.state.database.list_call_events("cs_greet")
    assert any(
        e.event_type == "agent_transcript" and "Hello! How can I help you today?" in e.payload_json
        for e in logged
    )


def test_pcm_telemetry_window_and_cleanup():
    async def exercise():
        hub = Mock()
        meter = media_bridge.StreamTelemetry(hub, "cs_test")
        meter.feed("caller", b"")
        hub.publish.assert_not_called()
        meter.feed("caller", b"\x00\x80" * 8)
        first = hub.publish.call_args.args[0]
        assert first == {
            "type": "stream.telemetry",
            "call_id": "cs_test",
            "data": {"caller_rms": 1.0, "agent_rms": 0.0},
        }
        for _ in range(50):
            meter.feed("caller", b"\x00\x40" * 10)
            meter.feed("agent", b"\x00\x00\x00\x40" * 10)
        assert hub.publish.call_count == 1
        assert 0.12 <= meter.interval <= 0.18
        await asyncio.sleep(meter.interval * 1.3)
        assert hub.publish.call_count == 2
        assert hub.publish.call_args.args[0]["data"] == pytest.approx(
            {"caller_rms": 0.5, "agent_rms": 0.5 / (2**0.5)}
        )
        await asyncio.sleep(meter.interval)
        assert hub.publish.call_args.args[0]["data"] == {"caller_rms": 0, "agent_rms": 0}
        meter.close()
        assert meter.timer.cancelled()

    asyncio.run(exercise())


def test_disconnect_during_tool_commit_keeps_only_unmatched_promises(tmp_path):
    """Hold the committed worker result until media cancellation has already begun."""
    import threading

    from app.models import CallRecordUpsert
    from app.seed import seed_defaults
    from app.services.voice_tools import VoiceTools

    app = create_app(Settings(_env_file=None, database_path=tmp_path / "closing.db"))
    db = app.state.database
    seed_defaults(db)
    db.upsert_call(CallRecordUpsert(id="cs_end", direction="inbound", from_number="+12025550101"))

    async def exercise():
        loop = asyncio.get_running_loop()
        committed = asyncio.Event()
        release = threading.Event()

        def hold_result(task):
            if task.source == "ai_tool":
                loop.call_soon_threadsafe(committed.set)
                assert release.wait(5)

        async def receive():
            await asyncio.wait_for(committed.wait(), 5)
            return {"type": "websocket.receive", "text": '{"type":"stop"}'}

        async def receive_turn():
            try:
                yield VoiceEvent("agent_transcript", "I will inform reception. I")
                yield VoiceEvent("agent_transcript", "will follow up.")
                yield VoiceEvent(
                    "tool_call",
                    ToolCall(
                        "create_action_note",
                        {"kind": "inform", "title": "Notify reception"},
                        "closing",
                    ),
                )
                yield VoiceEvent("turn_complete")
                await asyncio.Event().wait()
            finally:
                release.set()

        tools = VoiceTools(db, "cs_end", on_task=hold_result)
        session = SimpleNamespace(receive_turn=receive_turn, send_tool_result=AsyncMock())
        ws = SimpleNamespace(app=app, receive=receive)
        await asyncio.wait_for(
            media_bridge.relay(ws, session, "ms_end", tools, None, "", False, AsyncMock()), 10
        )
        session.send_tool_result.assert_not_awaited()

    asyncio.run(exercise())
    assert sorted((t.kind, t.source) for t in db.list_tasks()) == [
        ("follow_up", "transcript_intent"),
        ("inform", "ai_tool"),
    ]


@pytest.mark.parametrize("mode", ["byo_frejun", "managed"])
def test_scoped_media_whisper_telemetry_and_usage(tmp_path, monkeypatch, mode):
    import secrets

    from app.models import TelephonyUpdate
    from app.seed import DEFAULT_PLAYBOOKS
    from app.services.teler_client import update_route
    from app.services.webhook_security import issue_media_token

    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "scoped.db",
        ops_api_token=secrets.token_urlsafe(),
        teler_api_key=secrets.token_urlsafe(),
        gemini_api_key=secrets.token_urlsafe(),
        teler_webhook_secret=secrets.token_urlsafe(),
    )
    app = create_app(settings)
    number = "+12025550142"
    remote = SimpleNamespace(
        id=START["call_id"], direction="inbound", from_number="+12025550101", to_number=number
    )
    lookup = AsyncMock(return_value=remote)
    sdk = SimpleNamespace(voice=SimpleNamespace(calls=SimpleNamespace(retrieve=lookup)))
    expected = settings
    if mode == "byo_frejun":
        expected = settings.model_copy(
            update={
                key: secrets.token_urlsafe()
                for key in ("gemini_api_key", "teler_api_key", "teler_webhook_secret")
            }
        )

    @asynccontextmanager
    async def fake_teler(config):
        assert config.teler_api_key == expected.teler_api_key
        assert config.teler_from_number == number
        yield SimpleNamespace(sdk=sdk)

    async def receive_turn():
        yield VoiceEvent("interrupted")
        await asyncio.Event().wait()

    session = SimpleNamespace(
        receive_turn=receive_turn, send_text=AsyncMock(), send_audio=AsyncMock()
    )

    @asynccontextmanager
    async def fake_voice(config, prompt, **kwargs):
        assert config.gemini_api_key == expected.gemini_api_key
        yield session

    monkeypatch.setattr(media_bridge, "open_teler_client", fake_teler)
    monkeypatch.setattr(media_bridge, "open_voice", fake_voice)
    with TestClient(app) as client:
        root = app.state.database
        with root.connect() as conn:
            tenant_id = conn.execute(
                """INSERT INTO tenants(slug,business_name,industry,
                billing_mode,status,managed_did_number,terms_accepted_at,created_at,updated_at)
                VALUES('voice','Voice','Dental',?,'active',?,'now','now','now')""",
                (mode, number if mode == "managed" else None),
            ).lastrowid
        db = root.for_tenant(tenant_id)
        db.insert_playbook_if_missing(DEFAULT_PLAYBOOKS[0], is_active=True)
        if mode == "byo_frejun":
            update_route(
                db,
                settings,
                TelephonyUpdate(
                    byo_teler_api_key=expected.teler_api_key,
                    byo_teler_from_number=number,
                    byo_gemini_api_key=expected.gemini_api_key,
                    byo_teler_webhook_secret=expected.teler_webhook_secret,
                ),
            )

        def url(call_id):
            token = issue_media_token(expected.teler_webhook_secret, call_id, tenant_id)
            return "/ws/media?token=" + token

        def rejected(path, start):
            with client.websocket_connect(path) as ws:
                ws.send_json(start)
                assert ws.receive()["code"] == 1008

        path = url(START["call_id"])
        rejected(path, dict(START, call_id="other"))
        with db.connect() as conn:
            conn.execute("""UPDATE tenants SET monthly_minute_cap=2,minutes_used_this_month=2
                        WHERE id=current_tenant()""")
        rejected(path, START)
        lookup.assert_not_awaited()
        with db.connect() as conn:
            conn.execute("UPDATE tenants SET minutes_used_this_month=0 WHERE id=current_tenant()")
        hub = get_event_hub(app)
        default = hub.subscribe()
        scoped = hub.subscribe(tenant_id)
        other = client.portal.call(default.__aenter__)
        events = client.portal.call(scoped.__aenter__)
        try:
            with client.websocket_connect(path) as ws:
                ws.send_json(START)
                assert ws.receive_json() == {"type": "clear"}
                assert app.state.live_sessions == {(tenant_id, remote.id): session}
                assert db.usage() == (1, 0)
                rejected(path, START)
                rejected(url("second"), dict(START, call_id="second"))
                lookup.assert_awaited_once()
                headers = {"X-Ops-Token": settings.ops_api_token, "X-Tenant-Slug": "voice"}
                whisper = "/api/v1/ops/calls/" + remote.id + "/whisper"
                assert client.post(
                    whisper, headers=headers, json={"message": "Slow down"}
                ).is_success
                assert any(
                    "Slow down" in args.args[0] for args in session.send_text.await_args_list
                )
                ws.send_json(
                    {"type": "audio", "data": {"audio_b64": base64.b64encode(IN).decode()}}
                )
                ws.send_json({"type": "stop"})
                assert ws.receive()["code"] == 1000
            assert not app.state.live_sessions
            assert other.empty() and root.list_calls() == []
            kinds = {events.get_nowait()["type"] for _ in range(events.qsize())}
            assert {
                "stream.started",
                "operator.whisper",
                "stream.telemetry",
                "stream.closed",
            } <= kinds
            assert db.usage() == (0, 1)
            assert db.get_call(remote.id).status == "completed"
            db.close_media(remote.id, 61)
            db.close_media(remote.id, 61)
            assert db.usage() == (0, 2)
            assert root.usage() == (0, 0)
        finally:
            client.portal.call(scoped.__aexit__, None, None, None)
            client.portal.call(default.__aexit__, None, None, None)
