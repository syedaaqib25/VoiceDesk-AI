import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from google.genai import types

from app.db import Database
from app.models import CallRecordUpsert
from app.seed import seed_defaults
from app.services.audio_codec import PCMResampler
from app.services.voice_provider import GeminiLiveProvider, ToolCall, VoiceEvent
from app.services.voice_tools import TOOLS, VoiceTools


def tone(rate, hz):
    return np.rint(12000 * np.sin(2 * np.pi * hz * np.arange(rate // 5) / rate)).astype("<i2")


@pytest.mark.parametrize("source,target", [(8000, 16000), (16000, 8000), (24000, 8000)])
def test_codec_stream_continuity_and_passband(source, target):
    samples = tone(source, 1000)
    expected = PCMResampler(source, target).convert(samples.tobytes())
    codec = PCMResampler(source, target)
    frames = [codec.convert(samples[i : i + 73].tobytes()) for i in range(0, len(samples), 73)]
    assert len(frames[0]) == 2 * ((73 * target + source - 1) // source)
    assert b"".join(frames) == expected
    result = np.frombuffer(expected, dtype="<i2")
    assert len(result) == target // 5
    # The linear-phase FIR delays speech by half its length at the intermediate rate.
    delay = 16 * max(source, target) // min(source, target) * target // max(source, target)
    np.testing.assert_allclose(result[100:], tone(target, 1000)[100 - delay : -delay], atol=8)
    assert codec.convert(b"") == b""
    with pytest.raises(ValueError):
        codec.convert(b"x")


def test_downsampling_rejects_out_of_band_audio():
    result = PCMResampler(24000, 8000).convert(tone(24000, 7000).tobytes())
    assert np.max(np.abs(np.frombuffer(result, dtype="<i2")[100:])) < 10


def test_call_scoped_tools(tmp_path):
    db = Database(tmp_path / "test.db")
    seed_defaults(db)
    for call_id, phone in [("call_1", "+12025550101"), ("call_2", "+12025550102")]:
        db.upsert_call(CallRecordUpsert(id=call_id, direction="inbound", from_number=phone))
    published = []
    tools = VoiceTools(db, "call_1", on_task=published.append)
    slots = tools.execute("check_availability", {"date": "2026-12-16"})["slots"]
    args = {"caller_name": "Example", "service_type": "checkup", "slot_start": slots[0]}
    booked = tools.execute("book_appointment", args)
    with pytest.raises(ValueError):
        tools.execute("book_appointment", args)
    move = {"appointment_id": booked["appointment_id"], "slot_start": slots[1]}
    with pytest.raises(LookupError):
        VoiceTools(db, "call_2").execute("reschedule_appointment", move)
    assert tools.execute("reschedule_appointment", move)["status"] == "rescheduled"
    (row,) = db.list_appointments()
    assert (row.slot_start, row.call_id, row.caller_phone) == (slots[1], "call_1", "+12025550101")
    assert tools.execute("request_human_transfer", {"reason": "caller asked"}) == {
        "status": "requested"
    }
    (event,) = db.list_call_events("call_1")
    assert event.event_type == "human_transfer_requested"
    assert [t.kind for t in published] == ["booking", "booking", "direct_call"]
    assert all(t.source == "ai_tool" and t.call_id == "call_1" for t in published)
    assert published[0].caller_name == args["caller_name"]
    assert slots[1] in published[1].detail
    assert len(db.list_tasks()) == 3
    assert not any(t.call_id == "call_2" for t in db.list_tasks())


def test_live_provider_offline():
    messages = [
        types.LiveServerMessage(
            server_content={
                "model_turn": {
                    "parts": [{"inline_data": {"mime_type": "audio/pcm;rate=24000", "data": b"ab"}}]
                },
                "input_transcription": {"text": "hello"},
                "output_transcription": {"text": "hi"},
            }
        ),
        types.LiveServerMessage(
            tool_call={
                "function_calls": [
                    {"name": "check_availability", "args": {"date": "2026-12-16"}, "id": "f1"}
                ]
            }
        ),
        types.LiveServerMessage(server_content={"interrupted": True, "turn_complete": True}),
    ]

    async def receive():
        for message in messages:
            yield message

    wire = SimpleNamespace(
        receive=receive, send_realtime_input=AsyncMock(), send_tool_response=AsyncMock()
    )
    closed = []

    @asynccontextmanager
    async def connect(*, model, config):
        assert model == "offline-model"
        assert config.system_instruction == "Receptionist"
        assert config.response_modalities == ["AUDIO"]
        assert {f.name for f in config.tools[0].function_declarations} == set(TOOLS)
        assert {"create_action_note", "direct_call_human"} <= set(TOOLS)
        try:
            yield wire
        finally:
            closed.append(True)

    async def run():
        client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=connect)))
        provider = GeminiLiveProvider(client, "offline-model")
        async with provider.connect("Receptionist") as session:
            await session.send_audio(b"xy")
            await session.send_text("Private session guidance")
            await provider.send_text("Private provider guidance")
            events = [event async for event in session.receive_turn()]
            call = ToolCall("check_availability", {"date": "2026-12-16"}, "f1")
            assert events == [
                VoiceEvent("caller_transcript", "hello"),
                VoiceEvent("agent_transcript", "hi"),
                VoiceEvent("audio", b"ab"),
                VoiceEvent("tool_call", call),
                VoiceEvent("interrupted"),
                VoiceEvent("turn_complete"),
            ]
            await session.send_tool_result(call, {"slots": []})

        with pytest.raises(RuntimeError):
            await provider.send_text("Session closed")

    asyncio.run(run())
    assert closed == [True]
    calls = wire.send_realtime_input.await_args_list
    assert calls[1].kwargs == {"text": "Private session guidance"}
    assert calls[2].kwargs == {"text": "Private provider guidance"}
    blob = calls[0].kwargs["audio"]
    assert (blob.data, blob.mime_type) == (b"xy", "audio/pcm;rate=16000")
    (response,) = wire.send_tool_response.await_args.kwargs["function_responses"]
    assert (response.id, response.name, response.response) == (
        "f1",
        "check_availability",
        {"slots": []},
    )


@pytest.mark.parametrize("mode", ["auto", " AUTO ", "multi", "", None])
def test_multilingual_speech_config_keeps_voice_without_locale(mode):
    from app.services.voice_provider import build_speech_config

    config = build_speech_config(" Kore ", mode)
    assert config.language_code is None
    assert "language_code" not in config.model_dump(exclude_unset=True)
    assert config.voice_config.prebuilt_voice_config.voice_name == "Kore"
    assert build_speech_config(None, mode) is None
    assert build_speech_config("Kore", " hi-IN ").language_code == "hi-IN"


def test_live_provider_custom_voice_and_language():
    async def empty_receive():
        if False:
            yield None

    wire = SimpleNamespace(
        receive=empty_receive, send_realtime_input=AsyncMock(), send_tool_response=AsyncMock()
    )
    captured = {}

    @asynccontextmanager
    async def connect(*, model, config):
        captured["model"] = model
        captured["config"] = config
        yield wire

    async def run():
        client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=connect)))
        provider = GeminiLiveProvider(client, "offline-model")
        async with provider.connect("Receptionist", voice_name="Kore", language_code="en-IN"):
            pass

    asyncio.run(run())
    sc = captured["config"].speech_config
    assert sc is not None
    assert sc.language_code == "en-IN"
    assert sc.voice_config.prebuilt_voice_config.voice_name == "Kore"


def test_task_scope_validation_and_booking_rollback(tmp_path, monkeypatch):
    db = Database(tmp_path / "notes.db")
    seed_defaults(db)
    db.upsert_call(CallRecordUpsert(id="cs_note", direction="outbound", to_number="+12025550102"))
    tools = VoiceTools(db, "cs_note")
    db.set_active_playbook("auto-service")
    for kind in ("inform", "follow_up", "direct_call"):
        result = tools.execute(
            "create_action_note",
            {
                "kind": kind,
                "title": "Update the team",
                "target_person": "Reception",
                "detail": "Call tomorrow",
                "callback_number": "+12025550119",
            },
        )
        task = db.get_task(result["task_id"])
        assert (task.kind, task.caller_phone, task.target_person) == (
            kind,
            "+12025550119",
            "Reception",
        )
        assert task.detail == "Call tomorrow"
        assert task.playbook_slug == "dental-clinic" and task.call_id == "cs_note"
    tools.execute("direct_call_human", {"reason": "Requested human contact"})
    assert db.list_tasks()[0].caller_phone == "+12025550102"
    for args in (
        {"kind": "booking", "title": "Fake booking"},
        {"kind": "inform", "title": "  "},
        {"kind": "inform", "title": "Wrong call", "call_id": "other"},
    ):
        with pytest.raises(ValueError):
            tools.execute("create_action_note", args)
    assert len(db.list_tasks()) == 4

    def fail(*args, **kwargs):
        raise RuntimeError("Cannot persist task")

    monkeypatch.setattr(db, "create_task", fail)
    with pytest.raises(RuntimeError):
        tools.execute(
            "book_appointment",
            {"caller_name": "Example", "service_type": "Checkup", "slot_start": "2026-12-16T10:00"},
        )
    assert not db.list_appointments("dental-clinic")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I'll book that. I’ll book it now.", {"booking"}),
        ("I will inform reception and I'll follow up.", {"inform", "follow_up"}),
        ("I'll arrange a direct call.", {"direct_call"}),
        ("I will direct call the office.", {"direct_call"}),
        ("I will not book it. Would you like a follow-up?", set()),
    ],
)
def test_commitment_kinds(text, expected):
    from app.services.voice_tools import commitments

    assert commitments(text) == expected
