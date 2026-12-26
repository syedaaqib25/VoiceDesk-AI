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


AUTH = "/api/v1/auth"
OPS = "/api/v1/ops"
ADMIN = "/api/v1/admin/tenants"
TEAM = OPS + "/team"


def member(name, role="agent"):
    return {
        "full_name": name,
        "email": name + "@example.test",
        "password": "local-fixture-only",
        "role": role,
    }


def business(name, mode="managed"):
    data = member(name)
    data.pop("role")
    return {
        **data,
        "business_name": "Clinic Group",
        "industry": "Dental",
        "requested_channels": 3,
        "billing_mode": mode,
        "byo_terms_accepted": mode == "byo_frejun",
    }


def register(client, name, mode="managed"):
    result = client.post(AUTH + "/signup", json=business(name, mode))
    assert result.status_code == 201
    assert "httponly" in result.headers["set-cookie"].lower()
    profile = result.json()
    assert profile["role"] == "owner" and not profile["is_superadmin"]
    assert profile["tenant_id"] == profile["tenant"]["id"] != 1
    assert client.get(AUTH + "/me").json() == profile
    return profile


def sign_in(client, name):
    data = member(name)
    result = client.post(AUTH + "/login", json={k: data[k] for k in ("email", "password")})
    assert result.status_code == 200
    return result.json()


def test_signup_validation_rate_limit_and_atomicity(client):
    data = business("byo", "byo_frejun")
    for invalid in (
        {"byo_terms_accepted": False},
        {"byo_terms_accepted": "true"},
        {"requested_channels": 0},
        {"requested_channels": 51},
        {"requested_channels": True},
        {"role": "admin"},
        {"is_superadmin": True},
    ):
        result = client.post(AUTH + "/signup", json={**data, **invalid})
        assert result.status_code == 422
        assert data["password"] not in result.text
    data.pop("byo_terms_accepted")
    assert client.post(AUTH + "/signup", json=data).status_code == 422
    profile = register(client, "byo", "byo_frejun")
    assert profile["tenant"]["status"] == "active"
    assert profile["tenant"]["terms_accepted_at"]
    assert "notes" not in profile["tenant"]
    books = client.get(OPS + "/playbooks").json()
    assert len(books) == 1 and books[0]["is_active"]
    assert books[0]["business_name"] == "Clinic Group" and books[0]["industry"] == "Dental"
    assert "SmileCraft" not in str(books)
    for _ in range(4):
        assert client.post(AUTH + "/signup", json=business("BYO")).status_code == 409
    assert client.post(AUTH + "/signup", json=business("byo")).status_code == 429
    with client.app.state.database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    assert client.get(AUTH + "/me").json() == profile


def test_platform_provisioning_override_and_spend_guards(client, settings, monkeypatch):
    import secrets
    from unittest.mock import Mock

    settings.ops_api_token = secrets.token_urlsafe()
    platform = {"X-Ops-Token": settings.ops_api_token}
    profile = register(client, "managed")
    tenant = profile["tenant"]
    slug = tenant["slug"]
    assert tenant["status"] == "pending_setup" and not tenant["terms_accepted_at"]
    override = {"X-Tenant-Slug": slug}
    for path in ["/summary", "/events", "/team", "/playbooks"]:
        assert client.get(OPS + path, headers=override).status_code == 403
        assert client.get(OPS + path, params={"tenant_slug": slug}).status_code == 403
    assert client.get(ADMIN).status_code == 403
    assert client.patch(ADMIN + "/" + slug, json={"status": "active"}).status_code == 403
    assert len(client.get(ADMIN, headers=platform).json()) == 2
    for params, headers in [({}, platform | override), ({"tenant_slug": slug}, platform)]:
        summary = client.get(OPS + "/summary", params=params, headers=headers).json()
        assert summary["business_name"] == "Clinic Group"
    assert (
        client.get(OPS + "/summary", headers=platform | {"X-Tenant-Slug": "missing"}).status_code
        == 404
    )
    lead = client.post(OPS + "/leads", json={"name": "Test", "phone": "+12025550101"}).json()
    provider = Mock(side_effect=AssertionError("provider called"))
    monkeypatch.setattr(ops_router, "open_teler_client", provider)
    monkeypatch.setattr(ops_router, "generate_playbook", provider)
    for status in ("pending_setup", "suspended"):
        if status == "suspended":
            updated = client.patch(
                ADMIN + "/" + slug,
                headers=platform,
                json={"status": status, "monthly_minute_cap": 300, "max_concurrent_calls": 2},
            )
            assert updated.status_code == 200 and updated.json()["monthly_minute_cap"] == 300
        assert client.get(AUTH + "/me").json()["tenant"]["status"] == status
        assert (
            client.post(OPS + "/calls/outbound", json={"to_number": "+12025550101"}).status_code
            == 403
        )
        assert client.post(OPS + "/leads/" + str(lead["id"]) + "/recover").status_code == 403
        assert (
            client.post(
                OPS + "/playbooks/generate", json={"prompt": "Book dental visits"}
            ).status_code
            == 403
        )
    provider.assert_not_called()
    assert client.patch(ADMIN + "/1", headers=platform, json={"status": "suspended"}).is_success
    assert client.post("/api/v1/teler/flow", json={}).status_code == 403
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/media"):
            pytest.fail("Suspended workspace connected.")


def test_team_permissions_and_immediate_revocation(client):
    from app.services.auth import COOKIE

    owner = register(client, "chief")
    owner_path = TEAM + "/" + str(owner["id"])
    assert client.delete(owner_path).status_code == 409
    assert client.patch(owner_path, json={"role": "admin"}).status_code == 409
    assert client.put(OPS + "/telephony", json={"requested_channels": 4}).status_code == 200
    manager = client.post(TEAM, json=member("manager", "admin")).json()
    manager_path = TEAM + "/" + str(manager["id"])
    # Independent sessions: login rotation must not be the reason for revocation.
    client.cookies.clear()
    assert sign_in(client, "manager")["role"] == "admin"
    original = client.cookies.get(COOKIE)
    assert client.get(ADMIN).status_code == 403
    assert client.get(OPS + "/telephony").status_code == 200
    assert client.put(OPS + "/telephony", json={"requested_channels": 1}).status_code == 403
    assert client.post(OPS + "/playbooks/dental-clinic/activate").is_success
    for role in ("admin", "owner"):
        assert client.post(TEAM, json=member("someone", role)).status_code == 403
    for path in (owner_path, manager_path):
        assert client.patch(path, json={"role": "agent"}).status_code == 403
        assert client.delete(path).status_code == 403
    agent = client.post(TEAM, json=member("operator")).json()
    agent_path = TEAM + "/" + str(agent["id"])
    assert client.get(TEAM).json() == [agent]
    assert client.patch(agent_path, json={"role": "admin"}).status_code == 403
    assert client.patch(agent_path, json={"full_name": "Operator"}).is_success
    client.cookies.clear()
    sign_in(client, "operator")
    agent_session = client.cookies.get(COOKIE)
    for path in [TEAM, ADMIN, OPS + "/telephony", OPS + "/runtime", OPS + "/webhooks"]:
        assert client.get(path).status_code == 403
    for verb, path in [
        ("post", "/playbooks"),
        ("post", "/playbooks/generate"),
        ("patch", "/playbooks/dental-clinic"),
        ("delete", "/playbooks/dental-clinic"),
        ("post", "/playbooks/dental-clinic/activate"),
        ("post", "/team"),
        ("put", "/telephony"),
    ]:
        assert client.request(verb, OPS + path, json={}).status_code == 403
    assert client.post(OPS + "/tasks", json={"title": "Call back"}).is_success
    client.cookies.clear()
    client.cookies.set(COOKIE, original)
    assert client.delete(agent_path).status_code == 204
    assert client.patch(agent_path, json={"is_active": True}).is_success
    client.cookies.clear()
    client.cookies.set(COOKIE, agent_session)
    assert client.get(AUTH + "/me").status_code == 401
    client.cookies.clear()
    sign_in(client, "chief")
    assert client.patch(manager_path, json={"role": "agent"}).is_success
    client.cookies.clear()
    client.cookies.set(COOKIE, original)
    assert client.get(OPS + "/summary").status_code == 401
    assert sign_in(client, "manager")["role"] == "agent"


def test_ops_tenant_boundaries_and_fanout(client, settings, monkeypatch):
    import secrets
    from unittest.mock import Mock

    from app.models import CallRecordUpsert
    from app.services.event_hub import get_event_hub

    first = register(client, "first", "byo_frejun")
    db = client.app.state.database.for_tenant(first["tenant_id"])
    call_id = "scope-first"
    db.upsert_call(CallRecordUpsert(id=call_id, direction="inbound"))
    db.record_call_event(call_id, "private")
    db.record_webhook_receipt("first", "private", signature_valid=True)
    client.app.state.live_sessions[(db.tenant_id, call_id)] = SimpleNamespace(send_text=AsyncMock())
    lead = client.post(OPS + "/leads", json={"name": "Test", "phone": "+12025550101"}).json()
    appointment = {
        "caller_name": "Test",
        "caller_phone": "+12025550101",
        "service_type": "Visit",
        "slot_start": "2030-01-02T10:00",
    }
    booked = client.post(OPS + "/appointments", json=appointment).json()
    task = client.post(OPS + "/tasks", json={"title": "Private"}).json()
    second = register(client, "second", "byo_frejun")
    assert first["tenant"]["slug"] != second["tenant"]["slug"]
    for path in ("calls", "appointments", "tasks", "leads", "webhooks"):
        assert client.get(OPS + "/" + path).json() == []
    assert client.get(OPS + "/summary").json()["total_calls"] == 0
    assert client.get(OPS + "/calls/" + call_id).status_code == 404
    assert client.get(OPS + "/calls/" + call_id + "/recording").status_code == 404
    assert client.get(OPS + "/calls/" + call_id + "/legs").status_code == 404
    assert client.delete(TEAM + "/" + str(first["id"])).status_code == 404
    assert client.delete(OPS + "/tasks/" + str(task["id"])).status_code == 404
    assert (
        client.post(OPS + "/tasks", json={"title": "Other", "call_id": call_id}).status_code == 404
    )
    assert client.post(OPS + "/appointments/" + str(booked["id"]) + "/cancel").status_code == 404
    assert (
        client.post(OPS + "/appointments", json=appointment | {"lead_id": lead["id"]}).status_code
        == 400
    )
    assert client.post(OPS + "/appointments", json=appointment).is_success
    assert db.list_appointments()[0].status == "booked"
    provider = Mock(side_effect=AssertionError("provider called"))
    monkeypatch.setattr(ops_router, "open_teler_client", provider)
    assert client.post(OPS + "/leads/" + str(lead["id"]) + "/recover").status_code == 404
    dial = {"to_number": "+12025550101", "lead_id": lead["id"]}
    assert client.post(OPS + "/calls/outbound", json=dial).status_code == 404
    assert (
        client.post(OPS + "/calls/outbound", json={"to_number": dial["to_number"]}).status_code
        == 503
    )
    for action, data in [
        ("hangup", {}),
        ("transfer", {}),
        ("play", {"media_url": "https://example.test/a"}),
        ("dtmf", {"digits": "1"}),
        ("mute", {"leg_id": "cl_one"}),
        ("whisper", {"message": "Private"}),
    ]:
        response = client.post(OPS + "/calls/" + call_id + "/" + action, json=data)
        assert response.status_code in (404, 409)
    provider.assert_not_called()
    client.app.state.live_sessions[(db.tenant_id, call_id)].send_text.assert_not_awaited()

    hub = get_event_hub(client.app)
    subscriptions = [hub.subscribe(i) for i in (1, first["tenant_id"], second["tenant_id"])]
    default, left, right = [client.portal.call(sub.__aenter__) for sub in subscriptions]
    try:
        assert client.post(OPS + "/tasks", json={"title": "Second workspace"}).is_success
        assert right.get_nowait()["type"] == "task.created"
        assert left.empty() and default.empty()
        settings.ops_api_token = secrets.token_urlsafe()
        headers = {"X-Ops-Token": settings.ops_api_token, "X-Tenant-Slug": first["tenant"]["slug"]}
        assert client.post(OPS + "/tasks", headers=headers, json={"title": "Inspected"}).is_success
        assert left.get_nowait()["type"] == "task.created"
        client.portal.call(hub.publish, {"type": "legacy"})
        assert default.get_nowait()["type"] == "legacy"
        assert right.empty() and left.empty()
    finally:
        for sub in subscriptions:
            client.portal.call(sub.__aexit__, None, None, None)


def test_env_platform_and_provisioned_agent_call_controls(settings, monkeypatch):
    from app.models import CallRecordUpsert

    settings.admin_email = member("platform")["email"]
    settings.admin_password = member("platform")["password"]
    teler = SimpleNamespace(
        initiate=AsyncMock(return_value=SimpleNamespace(id="outbound-demo")),
        transfer_call=AsyncMock(),
        mute=AsyncMock(),
        play=AsyncMock(),
        dtmf=AsyncMock(),
        list_legs=AsyncMock(return_value=[]),
        hangup=AsyncMock(),
    )
    assigned = "+12025550178"

    @asynccontextmanager
    async def fake(config):
        assert config.teler_from_number == assigned
        yield teler

    monkeypatch.setattr(ops_router, "open_teler_client", fake)
    with TestClient(create_app(settings)) as tc:
        owner = register(tc, "founder")
        assert tc.post(TEAM, json=member("caller")).status_code == 201
        platform = sign_in(tc, "platform")
        assert (
            platform["tenant_id"] == 1 and platform["role"] == "admin" and platform["is_superadmin"]
        )
        assert tc.get(ADMIN).is_success
        update = tc.patch(
            ADMIN + "/" + str(owner["tenant_id"]),
            json={"managed_did_number": assigned, "status": "active", "notes": "platform only"},
        )
        assert update.status_code == 200
        identity = sign_in(tc, "caller")
        assert identity["role"] == "agent" and not identity["is_superadmin"]
        assert "platform only" not in str(identity)
        call = tc.post(OPS + "/calls/outbound", json={"to_number": "+12025550101"})
        assert call.status_code == 200 and call.json()["from_number"] == assigned
        db = tc.app.state.database.for_tenant(owner["tenant_id"])
        assert tc.app.state.database.list_calls() == []
        db.upsert_call(
            CallRecordUpsert(
                id="outbound-demo", direction="outbound", recording_url="https://example.test/rec"
            )
        )
        base = OPS + "/calls/outbound-demo/"
        session = SimpleNamespace(send_text=AsyncMock())
        tc.app.state.live_sessions[(db.tenant_id, "outbound-demo")] = session
        assert tc.get(base + "recording").is_success and tc.get(base + "legs").is_success
        for action, data in [
            ("whisper", {"message": "Use short phrases"}),
            ("mute", {"leg_id": "cl_one"}),
            ("play", {"media_url": "https://example.test/a"}),
            ("dtmf", {"digits": "1"}),
            ("transfer", {"target_number": "+12025550102"}),
            ("hangup", {}),
        ]:
            assert tc.post(base + action, json=data).is_success
        session.send_text.assert_awaited_once()
        for method in vars(teler).values():
            method.assert_awaited_once()


def test_byo_vault_masking_and_owner_only_writes(client, settings, caplog):
    import secrets

    from cryptography.fernet import Fernet

    from app.services.secrets_vault import SECRET_FIELDS, VaultError, unseal

    profile = register(client, "vault", "byo_frejun")
    db = client.app.state.database.for_tenant(profile["tenant_id"])
    url = OPS + "/telephony"
    credentials = {key: secrets.token_urlsafe() for key in SECRET_FIELDS}
    payload = {
        **credentials,
        "byo_teler_from_number": "+12025550144",
        "teler_mode": "sip_trunk",
        "sip_domain": "pbx.example.test",
        "sip_username": "desk",
        "sip_auth_mode": "credentials",
        "sip_uri": "sip:desk@pbx.example.test",
        "sip_transport": "tls",
        "sip_handoff_uri": "sip:help@pbx.example.test",
    }
    settings.app_encryption_key = Fernet.generate_key().decode()
    saved = client.put(url, json=payload)
    assert saved.status_code == 200
    assert saved.json()["flow_url"].endswith("/t/clinic-group/flow")
    assert client.put(url, json={"sip_transport": "tcp"}).is_success
    result = client.get(url)
    assert result.json()["sip_transport"] == "tcp"
    stored = db.route()
    bad = client.put(url, json={**payload, "sip_transport": "invalid"})
    assert bad.status_code == 422
    for key in SECRET_FIELDS:
        assert stored[key] and stored[key] != credentials[key]
        assert unseal(settings, db.tenant_id, key, stored[key]) == credentials[key]
        assert result.json()[key + "_configured"] and result.json()[key + "_hint"]
        assert key not in result.json()
        assert credentials[key] not in result.text + saved.text + bad.text + caplog.text
    with pytest.raises(VaultError):
        unseal(settings, 1, "sip_password", stored["sip_password"])
    with pytest.raises(VaultError):
        unseal(settings, db.tenant_id, "byo_gemini_api_key", stored["sip_password"])
    assert client.put(url, json={"sip_password": ""}).json()["sip_password_configured"] is False
    assert client.put(url, json={"managed_did_number": "+12025550144"}).status_code == 422
    assert client.post(TEAM, json=member("viewer", "admin")).is_success
    sign_in(client, "viewer")
    assert client.get(url).is_success
    assert client.put(url, json=payload).status_code == 403
    assert client.get(url).json()["sip_password_configured"] is False


def test_missing_production_vault_key_fails_closed(settings):
    import secrets

    settings.environment = "production"
    settings.app_encryption_key = ""
    with TestClient(create_app(settings), base_url="https://example.test") as tc:
        register(tc, "prod", "byo_frejun")
        value = secrets.token_urlsafe()
        url = OPS + "/telephony"
        result = tc.put(url, json={"byo_teler_api_key": value, "sip_username": "unused"})
        assert result.status_code == 503 and value not in result.text
        public = tc.get(url).json()
        assert not public["byo_teler_api_key_configured"] and not public["sip_username"]
        settings.app_encryption_key = "invalid"
        assert tc.put(url, json={"sip_password": value}).status_code == 503


def test_byo_controls_recordings_and_recovery_use_workspace_credentials(
    client, settings, monkeypatch
):
    import secrets
    from unittest.mock import Mock

    from app.services.playbook_generator import GenerationError
    from app.services.teler_client import TelerClient

    profile = register(client, "custom", "byo_frejun")
    db = client.app.state.database.for_tenant(profile["tenant_id"])
    route = {
        key: secrets.token_urlsafe()
        for key in ("byo_teler_api_key", "byo_teler_webhook_secret", "byo_gemini_api_key")
    }
    route.update(
        byo_teler_from_number="+12025550143",
        teler_mode="sip_trunk",
        sip_handoff_uri="sip:help@pbx.example.test",
    )
    assert client.put(OPS + "/telephony", json=route).is_success
    assert client.get(OPS + "/runtime").json()["webhooks_url"].endswith("/t/clinic-group/webhooks")
    generate = Mock(side_effect=GenerationError("offline"))
    monkeypatch.setattr(ops_router, "generate_playbook", generate)
    assert (
        client.post(
            OPS + "/playbooks/generate", json={"prompt": "Book visits at our clinic"}
        ).status_code
        == 502
    )
    assert generate.call_args.args[0] == route["byo_gemini_api_key"]
    create = AsyncMock(return_value=SimpleNamespace(id="byo_call"))
    calls = SimpleNamespace(
        create=create, list_legs=AsyncMock(return_value=SimpleNamespace(data=[]))
    )
    operations = SimpleNamespace(transfer=AsyncMock())
    mutations = SimpleNamespace(
        hangup=AsyncMock(), mute=AsyncMock(), play=AsyncMock(), dtmf=AsyncMock()
    )
    recording = AsyncMock(return_value=SimpleNamespace(url="https://example.test/signed"))
    sdk = SimpleNamespace(
        voice=SimpleNamespace(calls=calls, operations=operations, mutations=mutations),
        recordings=SimpleNamespace(retrieve=recording),
    )

    @asynccontextmanager
    async def mock_provider(config):
        assert config.teler_api_key == route["byo_teler_api_key"]
        assert config.gemini_api_key == route["byo_gemini_api_key"]
        assert config.teler_from_number == route["byo_teler_from_number"]
        yield TelerClient(sdk, config)

    monkeypatch.setattr(ops_router, "open_teler_client", mock_provider)
    lead = client.post(OPS + "/leads", json={"name": "Test", "phone": "+12025550101"}).json()
    path = OPS + "/leads/" + str(lead["id"]) + "/recover"
    assert client.post(path).is_success
    assert create.await_args.kwargs["status_callback_url"].endswith("/t/clinic-group/webhooks")
    assert create.await_args.kwargs["flow_url"].endswith("/t/clinic-group/flow")
    assert client.post(path).status_code == 429
    assert (
        client.post(OPS + "/calls/outbound", json={"to_number": "+12025550101"}).status_code == 429
    )
    create.assert_awaited_once()
    db.record_call_event("byo_call", "webhook.recording.completed", {"recording_id": "rec_byo"})
    base = OPS + "/calls/byo_call/"
    assert client.get(base + "recording").json()["recording_url"] == "https://example.test/signed"
    recording.assert_awaited_once_with("rec_byo")
    assert client.get(base + "legs").is_success
    for action, data in [
        ("play", {"media_url": "https://example.test/clip"}),
        ("mute", {"leg_id": "leg"}),
        ("dtmf", {"digits": "1"}),
        ("transfer", {}),
        ("hangup", {}),
    ]:
        assert client.post(base + action, json=data).is_success
    assert operations.transfer.await_args.kwargs["target"] == {
        "kind": "sip",
        "uri": route["sip_handoff_uri"],
    }
    for method in vars(mutations).values():
        method.assert_awaited_once()
    assert not db.usage()[0]
    with db.connect() as conn:
        conn.execute("""UPDATE tenants SET monthly_minute_cap=1,minutes_used_this_month=1
                       WHERE id=current_tenant()""")
    assert client.post(path).status_code == 429
    create.assert_awaited_once()
    assert settings.teler_api_key != route["byo_teler_api_key"]


def test_team_reset_roles_isolation_and_revocation(client, caplog):
    import secrets

    from app.services.auth import COOKIE

    owner = register(client, "first-owner")
    manager = client.post(TEAM, json=member("lead", "admin")).json()
    agent = client.post(TEAM, json=member("desk")).json()
    owner_url, manager_url, agent_url = [
        f"{TEAM}/{user['id']}" for user in (owner, manager, agent)
    ]
    reset = {"password": secrets.token_urlsafe()}
    assert client.patch(owner_url, json=reset).status_code == 403
    assert client.patch(agent_url, json={**reset, "role": "owner"}).status_code == 403
    for value in ("short", "       a", " " * 9):
        assert client.patch(agent_url, json={"password": value}).status_code == 422
    client.cookies.clear()
    sign_in(client, "desk")
    assert client.patch(agent_url, json=reset).status_code == 403
    old_agent = client.cookies[COOKIE]
    client.cookies.clear()
    sign_in(client, "lead")
    old_manager = client.cookies[COOKIE]
    assert client.patch(owner_url, json=reset).status_code == 403
    assert client.patch(manager_url, json=reset).status_code == 403
    assert client.patch(agent_url, json={**reset, "role": "admin"}).status_code == 403
    changed = client.patch(agent_url, json=reset)
    assert changed.json() == agent and "password" not in changed.text
    assert reset["password"] not in changed.text + caplog.text
    assert client.get(AUTH + "/me").json()["id"] == manager["id"]
    client.cookies.clear()
    client.cookies.set(COOKIE, old_agent)
    assert client.get(OPS + "/summary").status_code == 401
    client.cookies.clear()
    login = {"email": agent["email"], "password": member("desk")["password"]}
    assert client.post(AUTH + "/login", json=login).status_code == 401
    assert client.post(AUTH + "/login", json={**login, **reset}).is_success
    client.cookies.clear()
    register(client, "elsewhere")
    assert client.patch(manager_url, json=reset).status_code == 404
    sign_in(client, "first-owner")
    assert client.patch(manager_url, json={"password": secrets.token_urlsafe()}).json() == manager
    assert client.patch(agent_url, json={"password": secrets.token_urlsafe()}).json() == agent
    client.cookies.clear()
    client.cookies.set(COOKIE, old_manager)
    assert client.get(AUTH + "/me").status_code == 401


def test_explicit_vault_key_status_survives_key_loss(client, settings):
    import secrets

    from cryptography.fernet import Fernet

    register(client, "preflight", "byo_frejun")
    url = OPS + "/telephony"
    runtime = OPS + "/runtime"

    def check(expected):
        for endpoint in (url, runtime):
            result = client.get(endpoint)
            assert result.status_code == 200
            assert result.json()["vault_key_configured"] is expected
            if settings.app_encryption_key:
                assert settings.app_encryption_key not in result.text

    settings.app_encryption_key = ""
    check(False)
    settings.app_encryption_key = Fernet.generate_key().decode()
    check(True)
    saved = client.put(url, json={"byo_teler_api_key": secrets.token_urlsafe()})
    assert saved.json()["vault_key_configured"] is True
    settings.environment = "production"
    for value in ("", "invalid-key-format"):
        settings.app_encryption_key = value
        check(False)
        assert not client.get(runtime).json()["ready_for_calls"]
        assert client.put(url, json={"sip_password": secrets.token_urlsafe()}).status_code == 503
