"""Teler SDK adapter. Reuse the same idempotency key when retrying an operation."""

from contextlib import asynccontextmanager

from fastapi import HTTPException
from pydantic import TypeAdapter
from teler import AsyncClient

from app.config import Settings
from app.db import Database, utc_now_iso
from app.models import SipUri, TelephonyUpdate, TenantOut
from app.services.secrets_vault import SECRET_FIELDS, VaultError, seal, unseal, vault_key_configured


def callback_path(route) -> str:
    suffix = "/t/" + route["slug"] if route["billing_mode"] == "byo_frejun" else ""
    return "/api/v1/teler" + suffix


def resolve_settings(db: Database, base: Settings, *, status_only: bool = False) -> Settings:
    """Create a call-local copy, never modify the platform's shared settings."""
    row = db.route()
    byo = row["billing_mode"] == "byo_frejun"

    def secret(key):
        return unseal(base, db.tenant_id, key, row[key])

    managed_number = row["managed_did_number"] or (
        base.teler_from_number if db.tenant_id == 1 else ""
    )
    overrides = {
        "callback_path": callback_path(row),
        "teler_from_number": row["byo_teler_from_number"] if byo else managed_number,
        "sip_handoff_uri": row["sip_handoff_uri"] if row["teler_mode"] == "sip_trunk" else "",
    }
    if db.tenant_id != 1:
        overrides.update(human_handoff_number="", teler_flow_mode="stream")
    if byo:
        try:
            overrides.update(
                teler_api_key=secret("byo_teler_api_key"),
                teler_webhook_secret=secret("byo_teler_webhook_secret"),
                gemini_api_key=secret("byo_gemini_api_key") or base.gemini_api_key,
            )
        except VaultError:
            if not status_only:
                raise
            # Keep readiness available during key loss. Never inherit platform BYO credentials.
            overrides.update(teler_api_key="", teler_webhook_secret="", gemini_api_key="")
    return base.model_copy(update=overrides)


def public_route(db: Database, base: Settings) -> dict:
    row = db.route()
    active, used = db.usage()
    result = TenantOut(**dict(db.tenant())).model_dump()
    root = base.public_base_url.rstrip("/") + callback_path(row)
    result.update(
        environment=base.environment,
        vault_key_configured=vault_key_configured(base),
        active_channels=active,
        minutes_used_this_month=used,
        flow_url=root + "/flow",
        webhooks_url=root + "/webhooks",
    )
    for name in (
        "teler_mode",
        "byo_teler_from_number",
        "sip_domain",
        "sip_uri",
        "sip_transport",
        "sip_auth_mode",
        "sip_username",
        "sip_handoff_uri",
    ):
        result[name] = row[name]
    for name in SECRET_FIELDS:
        result[name + "_configured"] = bool(row[name])
        result[name + "_hint"] = "••••" if row[name] else ""
    return result


def update_route(db: Database, base: Settings, payload: TelephonyUpdate) -> dict:
    fields = payload.model_dump(exclude_none=True)
    channels = fields.pop("requested_channels", None)
    mode = fields.pop("billing_mode", None)
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT billing_mode FROM tenants WHERE id=current_tenant()"
        ).fetchone()[0]
        if mode and mode != current:
            raise HTTPException(403, "Billing mode changes require provisioning.")
        if current != "byo_frejun" and any(k.startswith("byo_") for k in fields):
            raise HTTPException(403, "BYO credentials require a BYO workspace.")
        for key, value in fields.items():
            if key in SECRET_FIELDS:
                fields[key] = seal(base, db.tenant_id, key, value.get_secret_value())
        if fields:
            # Only declared, validated TelephonyUpdate fields are assignable.
            assignments = ", ".join(f"{key}=?" for key in fields)
            conn.execute(
                f"UPDATE telephony_routes SET {assignments} WHERE tenant_id=current_tenant()",
                tuple(fields.values()),
            )
        conn.execute(
            """UPDATE tenants SET requested_channels=coalesce(?,requested_channels),
                        updated_at=? WHERE id=current_tenant()""",
            (channels, utc_now_iso()),
        )
    return public_route(db, base)


class TelerClient:
    def __init__(self, sdk: AsyncClient, settings: Settings):
        self.sdk = sdk
        self.settings = settings

    async def initiate(self, to_number: str, *, idempotency_key: str):
        callbacks = self.settings.public_base_url.rstrip("/") + self.settings.callback_path
        return await self.sdk.voice.calls.create(
            from_number=self.settings.teler_from_number,
            to_number=to_number,
            flow_url=f"{callbacks}/flow",
            status_callback_url=f"{callbacks}/webhooks",
            idempotency_key=idempotency_key,
        )

    async def transfer_call(self, call_id: str, number: str, *, idempotency_key: str):
        if number.startswith(("sip:", "sips:")):
            TypeAdapter(SipUri).validate_python(number)
            target = {"kind": "sip", "uri": number}
        else:
            target = {"kind": "pstn", "number": number}
        return await self.sdk.voice.operations.transfer(
            call_id,
            target=target,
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
