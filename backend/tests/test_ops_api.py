"""Offline API tests for VoiceDesk AI Operations, Recovery, ROI, and SSE endpoints."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.routers import ops as ops_router


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        database_path=tmp_path / "ops_test.db",
        teler_api_key="test-key",
        teler_from_number="+910000000001",
        human_handoff_number="+910000000099",
        public_base_url="https://example.test",
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_voices_playbook_switch_and_voice_customization(client):
    voices = client.get("/api/v1/ops/voices")
    assert voices.status_code == 200
    assert any(v["voice_name"] == "Aoede" for v in voices.json())

    playbooks = client.get("/api/v1/ops/playbooks")
    assert playbooks.status_code == 200
    assert len(playbooks.json()) == 3

    switched = client.post("/api/v1/ops/playbooks/auto-service/activate")
    assert switched.status_code == 200
    assert switched.json()["is_active"] is True

    patched = client.patch(
        "/api/v1/ops/playbooks/auto-service",
        json={
            "voice_name": "Kore",
            "language_code": "en-IN",
            "handoff_number": "+919000000055",
            "allow_human_handoff": True,
            "avg_ticket_value": 4000.0,
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["voice_name"] == "Kore"
    assert body["language_code"] == "en-IN"
    assert body["handoff_number"] == "+919000000055"
    assert body["avg_ticket_value"] == 4000.0


def test_appointments_tasks_and_demo_removed(client):
    assert client.post("/api/v1/ops/demo/seed").status_code == 404

    avail = client.get("/api/v1/ops/availability", params={"date": "2026-12-20"})
    assert avail.status_code == 200
    first_slot = avail.json()["slots"][0]
    second_slot = avail.json()["slots"][1]

    created = client.post(
        "/api/v1/ops/appointments",
        json={
            "caller_name": "Meera Shah",
            "caller_phone": "+919000000031",
            "service_type": "Cleaning",
            "slot_start": first_slot,
        },
    )
    assert created.status_code == 200
    appt_id = created.json()["id"]

    task_resp = client.post(
        "/api/v1/ops/tasks",
        json={
            "kind": "inform",
            "title": "Inform Reception about Meera insurance doc",
            "detail": "Call before visit.",
            "target_person": "Front Desk",
            "caller_name": "Meera Shah",
            "caller_phone": "+919000000031",
        },
    )
    assert task_resp.status_code == 200
    task_id = task_resp.json()["id"]
    assert len(client.get("/api/v1/ops/tasks").json()) == 1
    done = client.patch(f"/api/v1/ops/tasks/{task_id}", json={"status": "done"})
    assert done.status_code == 200 and done.json()["status"] == "done"
    assert len(client.get("/api/v1/ops/tasks", params={"status": "pending"}).json()) == 0
    assert client.delete(f"/api/v1/ops/tasks/{task_id}").status_code == 200
    assert client.get("/api/v1/ops/tasks").json() == []

    conflict = client.post(
        "/api/v1/ops/appointments",
        json={
            "caller_name": "Duplicate",
            "caller_phone": "+919000000032",
            "service_type": "Cleaning",
            "slot_start": first_slot,
        },
    )
    assert conflict.status_code == 409

    moved = client.post(
        f"/api/v1/ops/appointments/{appt_id}/reschedule",
        json={"new_slot_start": second_slot, "notes": "Updated via console"},
    )
    assert moved.status_code == 200
    assert moved.json()["status"] == "rescheduled"

    cancelled = client.post(f"/api/v1/ops/appointments/{appt_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_outbound_lead_recovery_and_manual_call_controls(client, monkeypatch):
    fake_teler = SimpleNamespace(
        initiate=AsyncMock(return_value=SimpleNamespace(id="cs_out_01")),
        transfer_call=AsyncMock(),
        hangup=AsyncMock(),
        mute=AsyncMock(),
        dtmf=AsyncMock(),
        recording_url=AsyncMock(return_value="https://example.test/signed.wav"),
        sdk=SimpleNamespace(
            voice=SimpleNamespace(
                calls=SimpleNamespace(
                    retrieve=AsyncMock(
                        return_value=SimpleNamespace(legs=[{"recordings": [{"id": "rec_99"}]}])
                    )
                )
            )
        ),
    )

    @asynccontextmanager
    async def mock_open(_settings):
        yield fake_teler

    monkeypatch.setattr(ops_router, "open_teler_client", mock_open)

    lead = client.post(
        "/api/v1/ops/leads",
        json={"name": "Kiran Rao", "phone": "+919000000044", "source": "missed_call"},
    )
    assert lead.status_code == 200
    lead_id = lead.json()["id"]

    recovered = client.post(f"/api/v1/ops/leads/{lead_id}/recover")
    assert recovered.status_code == 200
    assert recovered.json()["id"] == "cs_out_01"
    assert recovered.json()["lead_id"] == lead_id
    fake_teler.initiate.assert_awaited_once()

    # Manual human call forward with explicit number override
    transferred = client.post(
        "/api/v1/ops/calls/cs_out_01/transfer",
        json={"target_number": "+919000000077", "reason": "operator_escalate"},
    )
    assert transferred.status_code == 200
    assert transferred.json()["target_number"] == "+919000000077"
    fake_teler.transfer_call.assert_awaited_once()

    muted = client.post(
        "/api/v1/ops/calls/cs_out_01/mute",
        json={"leg_id": "cl_01", "on": True},
    )
    assert muted.status_code == 200
    fake_teler.mute.assert_awaited_once()

    toned = client.post(
        "/api/v1/ops/calls/cs_out_01/dtmf",
        json={"digits": "12#"},
    )
    assert toned.status_code == 200
    fake_teler.dtmf.assert_awaited_once()

    rec = client.get("/api/v1/ops/calls/cs_out_01/recording")
    assert rec.status_code == 200
    assert rec.json()["recording_url"] == "https://example.test/signed.wav"

    hungup = client.post("/api/v1/ops/calls/cs_out_01/hangup")
    assert hungup.status_code == 200
    fake_teler.hangup.assert_awaited_once()

    detail = client.get("/api/v1/ops/calls/cs_out_01")
    assert detail.status_code == 200
    event_types = [e["event_type"] for e in detail.json()["events"]]
    assert "call.outbound_initiated" in event_types
    assert "call.transferred" in event_types
    assert "call.hangup_requested" in event_types


def test_outbound_call_requires_teler_credentials(tmp_path):
    empty_settings = Settings(_env_file=None, database_path=tmp_path / "empty.db")
    with TestClient(create_app(empty_settings)) as test_client:
        resp = test_client.post(
            "/api/v1/ops/calls/outbound",
            json={"to_number": "+919000000012"},
        )
        assert resp.status_code == 503


def test_sse_stream_emits_ready_header(client):
    with client.stream("GET", "/api/v1/ops/events") as stream:
        assert stream.status_code == 200
        lines = []
        for line in stream.iter_lines():
            lines.append(line)
            if line.startswith("data:"):
                break
        assert "event: ready" in lines
        assert any('"status":"connected"' in item for item in lines)


def test_runtime_custom_playbook_and_production_guards(tmp_path):
    prod_settings = Settings(
        _env_file=None,
        database_path=tmp_path / "prod.db",
        environment="production",
        teler_api_key="live-key",
        teler_from_number="+910000000001",
        teler_webhook_secret="live-secret",
        gemini_api_key="gem-key",
        public_base_url="https://voice.example.com",
        ops_api_token="operator-pass-123",
    )
    with TestClient(create_app(prod_settings)) as prod_client:
        # Unauthenticated requests to /api/v1/ops/* must fail closed when OPS_API_TOKEN is set.
        assert prod_client.get("/api/v1/ops/runtime").status_code == 401
        assert prod_client.get("/api/v1/ops/summary").status_code == 401
        # Query token is rejected outside SSE /events.
        assert prod_client.get("/api/v1/ops/summary?token=operator-pass-123").status_code == 401

        auth = {"Authorization": "Bearer operator-pass-123"}
        runtime = prod_client.get("/api/v1/ops/runtime", headers=auth)
        assert runtime.status_code == 200
        rt_data = runtime.json()
        assert rt_data["environment"] == "production"
        assert rt_data["flow_url"] == "https://voice.example.com/api/v1/teler/flow"
        assert rt_data["webhooks_url"] == "https://voice.example.com/api/v1/teler/webhooks"
        assert rt_data["ws_media_url"] == "wss://voice.example.com/ws/media"
        assert rt_data["ready_for_calls"] is True
        assert rt_data["ops_auth_required"] is True

        # Demo seeding endpoint was permanently removed (no dummy data in prod or sandbox).
        assert prod_client.post("/api/v1/ops/demo/seed", headers=auth).status_code == 404

        # SSE accepts query token when authenticated.
        with prod_client.stream("GET", "/api/v1/ops/events?token=operator-pass-123") as stream:
            assert stream.status_code == 200

        # Custom business playbook creation & full hours/FAQ editing work cleanly.
        created = prod_client.post(
            "/api/v1/ops/playbooks",
            headers=auth,
            json={
                "slug": "physio-center",
                "name": "Physiotherapy Desk",
                "industry": "Healthcare",
                "business_name": "Align Physio Care",
                "greeting": "Hello from Align Physio Care. How can I help?",
                "system_prompt": "You are Tara, the AI coordinator for Align Physio Care.",
                "faq_json": '{"session_fee": "USD 85"}',
                "avg_ticket_value": 85.0,
                "currency": "usd",
                "open_hour": 8,
                "close_hour": 17,
                "slot_minutes": 30,
                "voice_name": "Kore",
                "language_code": "en-US",
                "handoff_number": "+12025550155",
                "allow_human_handoff": True,
                "activate": True,
            },
        )
        assert created.status_code == 200
        pb = created.json()
        assert pb["slug"] == "physio-center"
        assert pb["currency"] == "USD"
        assert pb["is_active"] is True

        invalid_patch = prod_client.patch(
            "/api/v1/ops/playbooks/physio-center",
            headers=auth,
            json={"open_hour": 18, "close_hour": 9},
        )
        assert invalid_patch.status_code == 422

        bad_json = prod_client.patch(
            "/api/v1/ops/playbooks/physio-center",
            headers=auth,
            json={"faq_json": "{not-json"},
        )
        assert bad_json.status_code == 422


def test_playbook_language_create_and_update(client):
    base = "/api/v1/ops/playbooks"
    payload = {**client.get(base).json()[0], "slug": "languages", "language_code": " AuTo "}
    created = client.post(base, json=payload)
    assert created.status_code == 200 and created.json()["language_code"] == "auto"
    url = base + "/languages"
    for code in ("zh-Hant-TW", "ta-IN", "fr-FR", "ar-XA", "en", "fil-PH", "auto"):
        saved = client.patch(url, json={"language_code": "  " + code + " "})
        assert saved.status_code == 200 and saved.json()["language_code"] == code
    for code in ("", "   ", "multi", "h", "en_US", "en--US", "en-A", "en-123456789", "en-US!"):
        invalid = {**payload, "slug": "invalid", "language_code": code}
        assert client.post(base, json=invalid).status_code == 422
        assert client.patch(url, json={"language_code": code}).status_code == 422
    assert client.patch(url, json={"voice_name": "Kore"}).json()["language_code"] == "auto"


@pytest.mark.parametrize(
    ("brief", "code", "greeting"),
    [
        ("Speak English and Hindi", "auto", "Hello, how can I help you?"),
        ("Speak Mexican Spanish only", "es-MX", "Hola, ¿cómo puedo ayudarle?"),
    ],
)
def test_generate_language(client, settings, monkeypatch, brief, code, greeting):
    import json
    import secrets
    from unittest.mock import MagicMock

    from app.services import playbook_generator as generator

    settings.gemini_api_key = secrets.token_urlsafe()
    mock_client = MagicMock()
    monkeypatch.setattr(generator.genai, "Client", mock_client)
    create = mock_client.return_value.__enter__.return_value.models.generate_content
    base = "/api/v1/ops/playbooks"
    data = client.get(base).json()[0]
    prompt = "Follow the caller's language." if code == "auto" else "Habla español de México."
    data.update(language_code=code, greeting=greeting, system_prompt=prompt)
    create.return_value.text = json.dumps(data)
    result = client.post(base + "/generate", json={"prompt": brief})
    assert result.status_code == 200
    assert result.json()["language_code"] == code
    assert result.json()["greeting"] == greeting and result.json()["system_prompt"] == prompt
    config = create.call_args.kwargs["config"]
    assert "bilingual" in config.system_instruction and "'auto'" in config.system_instruction
    assert "exact BCP-47" in config.system_instruction


def test_generate_and_delete_agent(client, settings, monkeypatch):
    import json
    import secrets
    from unittest.mock import MagicMock

    from app.services import playbook_generator as generator
    from app.services.event_hub import get_event_hub

    settings.gemini_api_key = secrets.token_urlsafe()
    mock_client = MagicMock()
    monkeypatch.setattr(generator.genai, "Client", mock_client)
    create = mock_client.return_value.__enter__.return_value.models.generate_content
    hub = get_event_hub(client.app)
    publish = MagicMock()
    monkeypatch.setattr(hub, "publish", publish)
    base = "/api/v1/ops/playbooks"
    generated = client.get(base).json()[0]
    generated.update(business_name="A" * 80, handoff_number="ignore", activate=False)
    create.return_value.text = json.dumps(generated)
    prompt = {"prompt": "Schedule visits for an animal hospital."}
    first = client.post(base + "/generate", json=prompt)
    assert first.status_code == 200
    assert first.json()["slug"] == "a" * 63
    assert first.json()["handoff_number"] == ""
    assert first.json()["is_active"]
    assert publish.call_args.args[0]["type"] == "playbook.created"
    args = create.call_args.kwargs
    assert args["model"] == "gemini-2.5-flash"
    assert args["contents"] == prompt["prompt"]
    assert args["config"].response_mime_type == "application/json"
    assert "voice_name" in args["config"].response_json_schema["required"]

    second = client.post(
        base + "/generate", json={**prompt, "activate": False, "handoff_number": "+12025550101"}
    ).json()
    assert second["slug"] == "a" * 61 + "-2"
    assert second["handoff_number"] == "+12025550101"
    assert not second["is_active"]
    deleted = client.delete(base + "/" + first.json()["slug"])
    assert deleted.json()["is_active"]
    assert publish.call_args.args[0]["type"] == "playbook.deleted"
    assert client.delete(base + "/missing").status_code == 404
    for item in client.get(base).json()[1:]:
        assert client.delete(base + "/" + item["slug"]).status_code == 200
    assert client.delete(base + "/dental-clinic").status_code == 409


def test_generation_errors_leave_storage_unchanged(client, settings, monkeypatch):
    import json
    import secrets

    from app.services import playbook_generator as generator

    base = "/api/v1/ops/playbooks"
    original = client.get(base).json()
    url = base + "/generate"
    for value in (" " * 20, "x" * 9, "x" * 2001):
        assert client.post(url, json={"prompt": value}).status_code == 422
    payload = {"prompt": "Build a spa receptionist."}
    settings.gemini_api_key = ""
    assert client.post(url, json=payload).status_code == 503
    settings.gemini_api_key = secrets.token_urlsafe()
    for raw in (
        "invalid",
        "{}",
        "null",
        json.dumps({**original[0], "language_code": "en_US"}),
        json.dumps({**original[0], "voice_name": "unknown"}),
        json.dumps({**original[0], "close_hour": 1}),
        json.dumps({**original[0], "faq_json": "broken"}),
    ):
        monkeypatch.setattr(generator, "generate_json", lambda *args, data=raw: data)
        assert client.post(url, json=payload).status_code == 502

    def fail(*args):
        raise RuntimeError("upstream details")

    monkeypatch.setattr(generator, "generate_json", fail)
    error = client.post(url, json=payload)
    assert error.status_code == 502 and "upstream details" not in error.text
    assert client.get(base).json() == original


def test_leg_controls_and_private_whisper_errors(client, monkeypatch, settings):
    import secrets

    from app.models import CallRecordUpsert
    from app.services.event_hub import get_event_hub

    fake = SimpleNamespace(
        list_legs=AsyncMock(return_value=[{"id": "cl_first", "state": "answered"}]),
        play=AsyncMock(),
    )

    @asynccontextmanager
    async def open_fake(_settings):
        yield fake

    monkeypatch.setattr(ops_router, "open_teler_client", open_fake)
    base = "/api/v1/ops/calls/cs_live"
    media = {"media_url": "https://example.test/audio.wav", "leg_id": "cl_first"}
    whisper = {"message": "Speak more slowly"}
    settings.ops_api_token = secrets.token_urlsafe()
    assert client.post(base + "/whisper", json=whisper).status_code == 401
    assert client.get(base + "/legs").status_code == 401
    assert client.post(base + "/play", json=media).status_code == 401
    client.headers["X-Ops-Token"] = settings.ops_api_token
    assert client.get(base + "/legs").status_code == 404
    assert client.post(base + "/play", json=media).status_code == 404
    assert client.post(base + "/whisper", json=whisper).status_code == 409
    assert client.post(base + "/whisper", json={"message": "   "}).status_code == 422
    db = client.app.state.database
    db.upsert_call(CallRecordUpsert(id="cs_live", direction="inbound"))
    assert client.get(base + "/legs").json() == fake.list_legs.return_value
    fake.list_legs.assert_awaited_once_with("cs_live")
    for url in ("file:///invalid", "ftp://example.test/clip", "not a URL"):
        assert client.post(base + "/play", json={"media_url": url}).status_code == 422
    assert client.post(base + "/play", json={**media, "leg_id": "  "}).status_code == 422
    fake.play.assert_not_awaited()
    sub = get_event_hub(client.app).subscribe()
    events = client.portal.call(sub.__aenter__)
    assert client.post(base + "/play", json=media).json()["status"] == "submitted"
    args = fake.play.await_args
    assert args.args == ("cs_live", media["media_url"])
    assert args.kwargs["leg_id"] == "cl_first" and args.kwargs["idempotency_key"]
    assert client.post(base + "/play", json={"media_url": media["media_url"]}).is_success
    assert fake.play.await_args.kwargs["leg_id"] is None
    assert fake.play.await_args.kwargs["idempotency_key"] != args.kwargs["idempotency_key"]
    fake.play.side_effect = RuntimeError("provider details")
    fake.list_legs.side_effect = RuntimeError("provider details")
    client.app.state.live_sessions["cs_live"] = SimpleNamespace(
        send_text=AsyncMock(side_effect=RuntimeError("private text"))
    )
    for error in (
        client.get(base + "/legs"),
        client.post(base + "/play", json=media),
        client.post(base + "/whisper", json=whisper),
    ):
        assert error.status_code == 502
        assert "provider details" not in error.text and "private text" not in error.text
    client.portal.call(sub.__aexit__, None, None, None)
    assert [events.get_nowait()["type"] for _ in range(events.qsize())] == [
        "call.play_requested"
    ] * 2
    assert [e.event_type for e in db.list_call_events("cs_live")] == ["call.play_requested"] * 2
