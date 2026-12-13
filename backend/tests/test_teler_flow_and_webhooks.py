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
