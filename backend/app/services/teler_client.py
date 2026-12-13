"""Teler SDK adapter. Reuse the same idempotency key when retrying an operation."""

from contextlib import asynccontextmanager

from teler import AsyncClient

from app.config import Settings


class TelerClient:
    def __init__(self, sdk: AsyncClient, settings: Settings):
        self.sdk = sdk
        self.settings = settings

    async def initiate(self, to_number: str, *, idempotency_key: str):
        callbacks = self.settings.public_base_url.rstrip("/") + "/api/v1/teler"
        return await self.sdk.voice.calls.create(
            from_number=self.settings.teler_from_number,
            to_number=to_number,
            flow_url=f"{callbacks}/flow",
            status_callback_url=f"{callbacks}/webhooks",
            idempotency_key=idempotency_key,
        )

    async def transfer_call(self, call_id: str, number: str, *, idempotency_key: str):
        return await self.sdk.voice.operations.transfer(
            call_id,
            target={"kind": "pstn", "number": number},
            mode="cold",
            idempotency_key=idempotency_key,
        )

    async def hangup(self, call_id: str, *, idempotency_key: str):
        return await self.sdk.voice.mutations.hangup(call_id, idempotency_key=idempotency_key)

    async def list_legs(self, call_id: str) -> list[dict]:
        page = await self.sdk.voice.calls.list_legs(call_id)
        # Do not forward raw SDK objects, recording links or participant phone numbers.
        return [
            {
                "id": leg.id,
                "direction": leg.direction,
                "role": leg.role,
                "state": leg.state,
                "parent_leg_id": leg.parent_leg_id,
                "answered_at": leg.answered_at,
                "ended_at": leg.ended_at,
            }
            for leg in page.data
        ]

    async def play(
        self, call_id: str, media_url: str, *, leg_id: str | None = None, idempotency_key: str
    ):
        return await self.sdk.voice.mutations.play(
            call_id, media_url, leg_id=leg_id, idempotency_key=idempotency_key
        )

    async def mute(self, call_id: str, leg_id: str, on: bool, *, idempotency_key: str):
        return await self.sdk.voice.mutations.mute(
            call_id, leg_id, on, idempotency_key=idempotency_key
        )

    async def dtmf(self, call_id: str, digits: str, *, idempotency_key: str):
        return await self.sdk.voice.mutations.dtmf(call_id, digits, idempotency_key=idempotency_key)

    async def recording_url(self, recording_id: str) -> str:
        recording = await self.sdk.recordings.retrieve(recording_id)
        return recording.url


@asynccontextmanager
async def open_teler_client(settings: Settings):
    base_url = settings.teler_api_base_url.rstrip("/") + "/api/v1"
    async with AsyncClient(api_key=settings.teler_api_key, base_url=base_url) as sdk:
        yield TelerClient(sdk, settings)
