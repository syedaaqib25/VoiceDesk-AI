import asyncio
import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient
from teler import AsyncClient, CallFlow

from app.config import Settings
from app.main import create_app
from app.models import CallRecordUpsert
from app.services.teler_client import TelerClient

BODY = b'{ "type": "call.answered", "id": "evt_test" }'
HOOK = "/api/v1/teler/webhooks"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        database_path=tmp_path / "test.db",
        teler_webhook_secret="test-only",
        public_base_url="https://example.test/base/",
        teler_from_number="+12025550101",
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def headers(body=BODY, timestamp=None):
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    digest = hmac.new(b"test-only", stamp.encode() + b"." + body, hashlib.sha256)
    return {
        "X-Teler-Event-Id": "evt_test",
        "X-Teler-Timestamp": stamp,
        "X-Teler-Signature": digest.hexdigest(),
    }


def test_signed_flow(client):
    body = b'{"call_id":"cs_test"}'
    signed = headers(body)
    response = client.post("/api/v1/teler/flow", content=body, headers=signed)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    base, token = response.json()["ws_url"].split("?token=")
    assert base == "wss://example.test/base/ws/media"
    stamp, signature = token.split(".")
    expected = hmac.digest(b"test-only", f"teler-media-v1:{stamp}:cs_test".encode(), "sha256")
    assert signature == expected.hex()
    assert response.json() == CallFlow.stream(base + "?token=" + token, chunk_size=100)
    assert client.post("/api/v1/teler/flow", content=body).status_code == 401
    assert client.post("/api/v1/teler/flow", content=b"{}", headers=signed).status_code == 401
    assert (
        client.post("/api/v1/teler/flow", content=b"{}", headers=headers(b"{}")).status_code == 400
    )


def test_flow_without_secret(client, settings):
    settings.teler_webhook_secret = ""
    response = client.post("/api/v1/teler/flow")
    assert response.status_code == 200
    assert response.json() == CallFlow.stream("wss://example.test/base/ws/media", chunk_size=100)


def test_concurrent_webhook_retries(client):
    signed = headers()
    with ThreadPoolExecutor(4) as pool:
        replies = list(
            pool.map(lambda _: client.post(HOOK, content=BODY, headers=signed), range(4))
        )
    assert all(reply.status_code == 200 for reply in replies)
    assert sorted(reply.json()["duplicate"] for reply in replies) == [False, True, True, True]
    receipts = client.app.state.database.list_webhook_receipts()
    assert [(r.event_id, r.event_type) for r in receipts] == [("evt_test", "call.answered")]


@pytest.mark.parametrize("offset", [-600, 600])
def test_timestamp_window(client, offset):
    signed = headers(timestamp=int(time.time()) + offset)
    assert client.post(HOOK, content=BODY, headers=signed).status_code == 401


def test_authentication_before_dedup_or_parsing(client):
    signed = headers()
    assert client.post(HOOK, content=BODY, headers=signed).status_code == 200
    assert client.post(HOOK, content=BODY + b" ", headers=signed).status_code == 401
    assert client.post(HOOK, content=b"invalid").status_code == 401
    assert client.post(HOOK, content=BODY, headers=headers(timestamp="bad")).status_code == 401
    assert client.post(HOOK, content=b"invalid", headers=headers(b"invalid")).status_code == 400


def test_missing_or_changed_event_id(client):
    signed = headers()
    del signed["X-Teler-Event-Id"]
    assert client.post(HOOK, content=BODY, headers=signed).status_code == 400
    signed["X-Teler-Event-Id"] = "different"
    assert client.post(HOOK, content=BODY, headers=signed).status_code == 400
    assert client.app.state.database.list_webhook_receipts() == []


def test_rest_requests(settings):
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path.endswith("/legs"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "cl_one",
                            "state": "answered",
                            "role": "caller",
                            "from_number": "+12025550101",
                            "recordings": [],
                        }
                    ]
                },
            )
        if request.method == "GET":
            return httpx.Response(307, headers={"Location": "https://example.test/recording"})
        return httpx.Response(200, json={"data": {"call_id": "cs_test"}})

    async def exercise():
        async with AsyncClient(
            api_key="offline",
            base_url="https://example.test/api/v1",
            transport=httpx.MockTransport(respond),
        ) as sdk:
            client = TelerClient(sdk, settings)
            await client.initiate("+12025550102", idempotency_key="create")
            await client.initiate("+12025550102", idempotency_key="create")
            await client.transfer_call("cs_test", "+12025550103", idempotency_key="transfer")
            await client.mute("cs_test", "leg_test", False, idempotency_key="mute")
            await client.dtmf("cs_test", "1#", idempotency_key="dtmf")
            await client.hangup("cs_test", idempotency_key="hangup")
            legs = await client.list_legs("cs_test")
            assert legs[0]["id"] == "cl_one" and legs[0]["state"] == "answered"
            assert "recordings" not in legs[0] and "from_number" not in legs[0]
            await client.play(
                "cs_test",
                "https://example.test/prompt.wav",
                leg_id="cl_one",
                idempotency_key="play",
            )
            assert await client.recording_url("rec_test") == "https://example.test/recording"

    asyncio.run(exercise())
    base = "/api/v1/voice/calls/"
    assert [(r.method, r.url.path, r.headers.get("Idempotency-Key")) for r in calls] == [
        ("POST", base + "initiate", "create"),
        ("POST", base + "initiate", "create"),
        ("POST", base + "cs_test/transfer", "transfer"),
        ("POST", base + "cs_test/mute", "mute"),
        ("POST", base + "cs_test/dtmf", "dtmf"),
        ("POST", base + "cs_test/hangup", "hangup"),
        ("GET", base + "cs_test/legs", None),
        ("POST", base + "cs_test/play", "play"),
        ("GET", "/api/v1/recordings", None),
    ]
    assert json.loads(calls[0].content) == {
        "from_number": "+12025550101",
        "to_number": "+12025550102",
        "record": True,
        "flow_url": "https://example.test/base/api/v1/teler/flow",
        "status_callback_url": "https://example.test/base/api/v1/teler/webhooks",
    }
    assert json.loads(calls[2].content) == {
        "target": {"kind": "pstn", "number": "+12025550103"},
        "mode": "cold",
    }
    assert json.loads(calls[3].content) == {"leg_id": "leg_test", "on": False}
    assert json.loads(calls[4].content) == {"digits": "1#"}
    assert json.loads(calls[-2].content) == {
        "leg_id": "cl_one",
        "media_url": "https://example.test/prompt.wav",
    }
    assert calls[-1].url.params["recording_id"] == "rec_test"


def test_webhook_updates_call_record_and_recording(client):
    completed_body = json.dumps(
        {
            "id": "evt_rec_01",
            "type": "recording.completed",
            "call_id": "cs_wh_01",
            "data": {
                "call_id": "cs_wh_01",
                "direction": "inbound",
                "from_number": "+919000000011",
                "to_number": "+919000000012",
                "recording_id": "rec_01ABC",
                "url": "https://example.test/rec_01ABC.wav",
            },
        }
    ).encode()
    signed = headers(completed_body)
    signed["X-Teler-Event-Id"] = "evt_rec_01"

    resp = client.post(HOOK, content=completed_body, headers=signed)
    assert resp.status_code == 200
    assert resp.json() == {"duplicate": False}

    call = client.app.state.database.get_call("cs_wh_01")
    assert call.recording_url == "https://example.test/rec_01ABC.wav"


def test_non_lifecycle_webhook_preserves_completed_status(client):
    done_body = json.dumps(
        {
            "id": "evt_done_01",
            "type": "call.completed",
            "call_id": "cs_wh_done",
            "data": {"call_id": "cs_wh_done", "direction": "inbound", "duration_seconds": 47},
        }
    ).encode()
    done_headers = headers(done_body)
    done_headers["X-Teler-Event-Id"] = "evt_done_01"
    assert client.post(HOOK, content=done_body, headers=done_headers).status_code == 200

    rec_body = json.dumps(
        {
            "id": "evt_rec_after",
            "type": "recording.completed",
            "call_id": "cs_wh_done",
            "data": {
                "call_id": "cs_wh_done",
                "recording_url": "https://example.test/rec_done.wav",
            },
        }
    ).encode()
    rec_headers = headers(rec_body)
    rec_headers["X-Teler-Event-Id"] = "evt_rec_after"
    assert client.post(HOOK, content=rec_body, headers=rec_headers).status_code == 200

    call = client.app.state.database.get_call("cs_wh_done")
    assert call.status == "completed"
    assert call.recording_url == "https://example.test/rec_done.wav"
    assert call.duration_seconds == 47


def test_unsigned_flow_verifies_active_call_via_teler_api(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.routers import teler as teler_router

    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "flow.db",
        teler_api_key="test-key",
        teler_webhook_secret="test-only",
        public_base_url="https://example.test",
        teler_from_number="+12025550101",
    )
    active_remote = SimpleNamespace(id="cs_live_01", ended_at=None)
    ended_remote = SimpleNamespace(id="cs_ended_01", ended_at="2026-12-12T00:00:00Z")
    retrieve = AsyncMock(
        side_effect=lambda cid: active_remote if cid == "cs_live_01" else ended_remote
    )

    @asynccontextmanager
    async def mock_teler(_settings):
        yield SimpleNamespace(
            sdk=SimpleNamespace(voice=SimpleNamespace(calls=SimpleNamespace(retrieve=retrieve)))
        )

    monkeypatch.setattr(teler_router, "open_teler_client", mock_teler)
    with TestClient(create_app(settings)) as api_client:
        ok = api_client.post(
            "/api/v1/teler/flow",
            content=b'{"call_session_id":"cs_live_01"}',
        )
        assert ok.status_code == 200
        assert "wss://example.test/ws/media?token=" in ok.json()["ws_url"]

        inactive = api_client.post(
            "/api/v1/teler/flow",
            content=b'{"call_id":"cs_ended_01"}',
        )
        assert inactive.status_code == 401

        missing_id = api_client.post("/api/v1/teler/flow", content=b"{}")
        assert missing_id.status_code == 401

        mismatched_but_live = api_client.post(
            "/api/v1/teler/flow",
            content=b'{"call_id":"cs_live_01"}',
            headers={"X-Teler-Timestamp": "123", "X-Teler-Signature": "0" * 64},
        )
        assert mismatched_but_live.status_code == 200
        assert "wss://example.test/ws/media?token=" in mismatched_but_live.json()["ws_url"]

        mismatched_ended = api_client.post(
            "/api/v1/teler/flow",
            content=b'{"call_id":"cs_ended_01"}',
            headers={"X-Teler-Timestamp": "123", "X-Teler-Signature": "0" * 64},
        )
        assert mismatched_ended.status_code == 401


def test_inbound_missed_call_webhooks_auto_queue_leads(client):
    fail_body = json.dumps(
        {
            "id": "evt_miss_01",
            "type": "call.failed",
            "call_id": "cs_miss_01",
            "data": {
                "call_id": "cs_miss_01",
                "direction": "inbound",
                "from_number": "+919876543210",
                "to_number": "+918065000001",
            },
        }
    ).encode()
    fail_headers = headers(fail_body)
    fail_headers["X-Teler-Event-Id"] = "evt_miss_01"
    assert client.post(HOOK, content=fail_body, headers=fail_headers).status_code == 200

    # Retrying/duplicate failed completion never duplicates the lead.
    leads = client.app.state.database.list_leads()
    assert len(leads) == 1
    assert leads[0].phone == "+919876543210"
    assert leads[0].last_call_id == "cs_miss_01"

    # A call that actually streamed live audio (short hangup) does NOT become a missed call.
    db = client.app.state.database
    db.upsert_call(
        CallRecordUpsert(
            id="cs_streamed_short",
            direction="inbound",
            from_number="+919876543211",
            to_number="+918065000001",
            status="in_progress",
        )
    )
    db.record_call_event("cs_streamed_short", "stream.started", {"stream_id": "st_short"})
    short_done = json.dumps(
        {
            "id": "evt_short_done",
            "type": "call.completed",
            "call_id": "cs_streamed_short",
            "data": {"call_id": "cs_streamed_short", "direction": "inbound", "duration_seconds": 2},
        }
    ).encode()
    short_headers = headers(short_done)
    short_headers["X-Teler-Event-Id"] = "evt_short_done"
    assert client.post(HOOK, content=short_done, headers=short_headers).status_code == 200
    assert len(db.list_leads()) == 1


def test_direct_dial_is_server_configured_and_signed(client, settings):
    body = b'{"call_id":"cs_test","to":"+12025550188"}'
    path = "/api/v1/teler/flow?to=untrusted&mode=dial"

    def flow():
        return client.post(path, content=body, headers=headers(body))

    assert flow().json()["action"] == "stream"
    settings.teler_flow_mode = "dial"
    assert flow().status_code == 503
    settings.human_handoff_number = settings.teler_from_number
    assert flow().status_code == 503
    settings.human_handoff_number = "+12025550199"
    assert client.post(path, content=b"{}").status_code == 401
    result = flow()
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == CallFlow.dial(settings.human_handoff_number, timeout=30)


def _workspace(client, slug, mode="managed", status="active"):
    from app.seed import DEFAULT_PLAYBOOKS

    db = client.app.state.database
    with db.connect() as conn:
        tenant_id = conn.execute(
            """INSERT INTO tenants(slug,business_name,industry,billing_mode,status,
               terms_accepted_at,created_at,updated_at)
               VALUES(?,?,'Dental',?,?,'now','now','now')""",
            (slug, slug, mode, status),
        ).lastrowid
    workspace = db.for_tenant(tenant_id)
    workspace.insert_playbook_if_missing(DEFAULT_PLAYBOOKS[0], is_active=True)
    return workspace


def _post_signed(client, path, event, key="test-only"):
    body = json.dumps(event).encode()
    stamp = str(int(time.time()))
    signature = hmac.digest(key.encode(), stamp.encode() + b"." + body, "sha256").hex()
    return client.post(
        path,
        content=body,
        headers={
            "X-Teler-Timestamp": stamp,
            "X-Teler-Signature": signature,
            "X-Teler-Event-Id": event.get("id", ""),
        },
    )


def test_managed_did_routing_and_metering(client, settings):
    import secrets

    from app.services.webhook_security import valid_media_token

    settings.ops_api_token = secrets.token_urlsafe()
    auth = {"X-Ops-Token": settings.ops_api_token}
    db = _workspace(client, "managed-one", status="pending_setup")
    _workspace(client, "managed-two")
    did = "+12025550141"
    admin = "/api/v1/admin/tenants/"
    route = admin + "managed-one/telephony"
    assert client.patch(route, headers=auth, json={"managed_did_number": did}).is_success
    assert db.route()["managed_did_number"] == db.tenant()["managed_did_number"] == did
    assert (
        client.patch(
            admin + "managed-two", headers=auth, json={"managed_did_number": did}
        ).status_code
        == 409
    )
    flow = "/api/v1/teler/flow"
    event = {"call_id": "cs_managed", "to_number": did}
    assert _post_signed(client, flow, event).status_code == 403
    assert client.patch(
        admin + "managed-one", headers=auth, json={"status": "active", "monthly_minute_cap": 2}
    ).is_success
    response = _post_signed(client, flow, event)
    assert response.status_code == 200
    token = response.json()["ws_url"].split("?token=")[1]
    assert valid_media_token(settings.teler_webhook_secret, token, "cs_managed", db.tenant_id)
    assert not valid_media_token(settings.teler_webhook_secret, token, "cs_managed", 1)
    assert not valid_media_token(settings.teler_webhook_secret, token, "other", db.tenant_id)
    assert _post_signed(client, flow, event).is_success
    other = {"call_id": "cs_other", "data": {"from_number": did, "direction": "outbound"}}
    assert _post_signed(client, flow, other).status_code == 429
    assert _post_signed(client, flow, {"call_id": "legacy"}).is_success
    done = {
        "type": "call.completed",
        "id": "complete_one",
        "data": {"call_id": "cs_managed", "duration_seconds": 61},
    }
    assert _post_signed(client, HOOK, done).json() == {"duplicate": False}
    assert _post_signed(client, HOOK, done).json() == {"duplicate": True}
    assert _post_signed(client, HOOK, dict(done, id="complete_again")).is_success
    assert db.usage() == (0, 2)
    assert db.get_call("cs_managed").status == "completed"
    assert client.app.state.database.list_calls() == []
    assert _post_signed(client, flow, other).status_code == 429
    with db.connect() as conn:
        conn.execute("UPDATE tenants SET usage_month='2001-01' WHERE id=current_tenant()")
    assert _post_signed(client, flow, other).is_success
    assert db.usage() == (1, 0)
    assert client.put(route, headers=auth, json={"managed_did_number": None}).is_success
    assert db.route()["managed_did_number"] is None


def test_byo_strict_signature_and_callback_separation(client, settings, monkeypatch):
    import secrets
    from unittest.mock import Mock

    from app.models import TelephonyUpdate
    from app.routers import teler
    from app.services.teler_client import update_route
    from app.services.webhook_security import valid_media_token

    lookup = Mock(side_effect=AssertionError("Unexpected shared lookup"))
    monkeypatch.setattr(teler, "open_teler_client", lookup)
    first = _workspace(client, "alpha", "byo_frejun")
    second = _workspace(client, "bravo", "byo_frejun")
    keys = [secrets.token_urlsafe() for _ in range(2)]
    for db, key in zip((first, second), keys, strict=True):
        update_route(
            db,
            settings,
            TelephonyUpdate(
                byo_teler_webhook_secret=key, byo_teler_api_key=secrets.token_urlsafe()
            ),
        )
    root = "/api/v1/teler/t/"
    flow = {"call_id": "cs_byo"}
    hook = {"id": "byo_evt", "type": "call.answered", "data": flow}
    for suffix, event in [("/flow", flow), ("/webhooks", hook)]:
        path = root + "alpha" + suffix
        for wrong in (keys[1], settings.teler_webhook_secret):
            assert _post_signed(client, path, event, wrong).status_code == 401
        assert client.post(path, json=event).status_code == 401
        result = _post_signed(client, path, event, keys[0])
        assert result.status_code == 200
        if suffix == "/flow":
            token = result.json()["ws_url"].split("?token=")[1]
            assert valid_media_token(keys[0], token, "cs_byo", first.tenant_id)
            assert not valid_media_token(keys[1], token, "cs_byo", second.tenant_id)
    assert first.get_call("cs_byo").status == "answered"
    assert not second.list_calls() and not second.list_webhook_receipts()
    assert not client.app.state.database.list_webhook_receipts()
    assert _post_signed(client, HOOK, hook).status_code == 403
    assert _post_signed(client, root + "bravo/webhooks", hook, keys[1]).status_code == 403
    lookup.assert_not_called()


def test_last_channel_is_reserved_atomically(client):
    from app.db import AdmissionError

    db = _workspace(client, "last-slot")

    def take(i):
        try:
            db.admit(f"out-{i}", "outbound")
        except AdmissionError as exc:
            return exc.status
        return 200

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(take, range(4))) == [200, 429, 429, 429]
    assert db.usage() == (1, 0)


def test_sip_target_sdk_wire_format(settings):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"data": {"call_id": "sip_call"}})

    async def exercise():
        async with AsyncClient(
            api_key="offline",
            base_url="https://example.test/api/v1",
            transport=httpx.MockTransport(respond),
        ) as sdk:
            client = TelerClient(sdk, settings)
            await client.transfer_call(
                "sip_call", "sip:desk@pbx.example.test", idempotency_key="sip-transfer"
            )

    asyncio.run(exercise())
    assert json.loads(calls[0].content)["target"] == {
        "kind": "sip",
        "uri": "sip:desk@pbx.example.test",
    }
    assert calls[0].headers["Idempotency-Key"] == "sip-transfer"
