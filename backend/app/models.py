"""Domain and API schemas for VoiceDesk AI persistence and operations."""

from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: SecretStr


BillingMode = Literal["managed", "byo_frejun"]
WorkspaceStatus = Literal["pending_setup", "active", "suspended"]
TeamRole = Literal["owner", "admin", "agent"]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]


def _validate_new_password(value: SecretStr) -> SecretStr:
    if sum(not char.isspace() for char in value.get_secret_value()) < 8:
        raise ValueError("Use at least 8 non-whitespace characters.")
    return value


NewPassword = Annotated[
    SecretStr, Field(min_length=8, max_length=256), AfterValidator(_validate_new_password)
]


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr
    new_password: NewPassword


class NewUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email
    full_name: PersonName
    password: SecretStr = Field(min_length=8, max_length=256)

    @field_validator("password")
    @classmethod
    def password_required(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("Password cannot be blank.")
        return value


class SignupRequest(NewUser):
    business_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)
    ]
    industry: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    billing_mode: BillingMode
    requested_channels: int = Field(strict=True, ge=1, le=50)
    byo_terms_accepted: StrictBool = False

    @model_validator(mode="after")
    def require_terms(self):
        if self.billing_mode == "byo_frejun" and not self.byo_terms_accepted:
            raise ValueError("Accept the BYO FreJun terms to continue.")
        return self


class TenantOut(BaseModel):
    id: int
    slug: str
    business_name: str
    industry: str
    billing_mode: BillingMode
    plan_tier: str
    status: WorkspaceStatus
    requested_channels: int
    max_concurrent_calls: int
    monthly_minute_cap: int
    minutes_used_this_month: int
    terms_accepted_at: str | None
    created_at: str
    updated_at: str

    managed_did_number: str | None


SipUri = Annotated[
    str,
    StringConstraints(
        max_length=256,
        pattern=(
            r"^(?:sips?:(?:[a-zA-Z0-9_.+~-]+@)?[a-zA-Z0-9.-]+"
            r"(?::[0-9]{1,5})?(?:;transport=(?:tls|tcp|udp))?)?$"
        ),
    ),
]


class TelephonyUpdate(BaseModel):
    """Partial updates. Send an empty string to remove a stored credential."""

    model_config = ConfigDict(extra="forbid")
    requested_channels: int | None = Field(None, strict=True, ge=1, le=50)
    billing_mode: BillingMode | None = None
    teler_mode: Literal["voice_app", "sip_trunk"] | None = None
    byo_teler_from_number: str | None = Field(
        None,
        pattern=r"^(?:\+[1-9][0-9]{5,14})?$",
        validation_alias=AliasChoices(
            "byo_teler_from_number", "byo_from_number", "teler_from_number"
        ),
    )
    byo_teler_api_key: SecretStr | None = Field(None, max_length=4096)
    byo_teler_webhook_secret: SecretStr | None = Field(None, max_length=4096)
    byo_gemini_api_key: SecretStr | None = Field(None, max_length=4096)
    sip_domain: str | None = Field(None, max_length=253, pattern=r"^[a-zA-Z0-9.-]*$")
    sip_uri: SipUri | None = None
    sip_transport: Literal["tls", "tcp", "udp"] | None = None
    sip_auth_mode: Literal["ip_acl", "credentials"] | None = None
    sip_username: str | None = Field(None, max_length=128)
    sip_password: SecretStr | None = Field(None, max_length=512)
    sip_trunk_pin: SecretStr | None = Field(None, max_length=64)
    sip_handoff_uri: SipUri | None = None


class AdminTenantOut(TenantOut):
    notes: str


class TenantPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: WorkspaceStatus | None = None
    plan_tier: str | None = Field(None, min_length=1, max_length=60)
    max_concurrent_calls: int | None = Field(None, strict=True, ge=0, le=1000000)
    monthly_minute_cap: int | None = Field(None, strict=True, ge=0, le=2**31 - 1)
    managed_did_number: str | None = Field(None, pattern=r"^\+[1-9]\d{5,14}$")
    notes: str | None = Field(None, max_length=4000)


class TeamCreate(NewUser):
    role: TeamRole = "agent"


class TeamPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: PersonName | None = None
    role: TeamRole | None = None
    is_active: StrictBool | None = None
    password: NewPassword | None = None


class TeamMember(BaseModel):
    id: int
    email: str
    full_name: str
    role: TeamRole
    is_active: bool
    created_at: str
    tenant_id: int


class UserProfile(TeamMember):
    is_superadmin: bool
    tenant: TenantOut


AppointmentStatus = Literal["booked", "rescheduled", "cancelled", "completed"]
LeadSource = Literal["missed_call", "after_hours", "web_form"]
LeadStatus = Literal["pending", "calling", "recovered", "handoff", "lost"]
CallDirection = Literal["inbound", "outbound"]
TaskKind = Literal["booking", "inform", "direct_call", "follow_up"]
TaskStatus = Literal["pending", "in_progress", "done"]
TaskSource = Literal["ai_tool", "transcript_intent", "operator"]


def _normalize_language(value: object) -> object:
    if not isinstance(value, str):
        return value
    code = value.strip()
    return "auto" if code.lower() == "auto" else code


LanguageCode = Annotated[
    str,
    StringConstraints(pattern=r"^(?:auto|[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*)$"),
    BeforeValidator(_normalize_language),
]


class PlaybookBase(BaseModel):
    """Configurable vertical playbook for an appointment business."""

    slug: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    industry: str = Field(..., min_length=2, max_length=80)
    business_name: str = Field(..., min_length=2, max_length=120)
    greeting: str = Field(..., min_length=5, max_length=500)
    system_prompt: str = Field(..., min_length=10, max_length=4000)
    faq_json: str = "{}"
    avg_ticket_value: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=1, max_length=8)
    open_hour: int = Field(default=9, ge=0, le=23)
    close_hour: int = Field(default=18, ge=1, le=24)
    slot_minutes: int = Field(default=30, ge=15, le=120)
    voice_name: str = Field(default="Aoede", min_length=1, max_length=80)
    language_code: LanguageCode = "en-US"
    handoff_number: str = Field(default="", max_length=32)
    allow_human_handoff: bool = True


class PlaybookCreate(PlaybookBase):
    """Payload to create a new business vertical playbook."""

    slug: str = Field(..., pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    activate: bool = True


class PlaybookGenerateRequest(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]
    handoff_number: str | None = Field(default=None, max_length=32)
    activate: bool = True


class PlaybookUpdate(BaseModel):
    """Partial update payload for an existing vertical playbook."""

    business_name: str | None = Field(default=None, min_length=2, max_length=120)
    greeting: str | None = Field(default=None, min_length=5, max_length=500)
    system_prompt: str | None = Field(default=None, min_length=10, max_length=4000)
    faq_json: str | None = None
    avg_ticket_value: float | None = Field(default=None, gt=0)
    currency: str | None = Field(default=None, min_length=1, max_length=8)
    open_hour: int | None = Field(default=None, ge=0, le=23)
    close_hour: int | None = Field(default=None, ge=1, le=24)
    slot_minutes: int | None = Field(default=None, ge=15, le=120)
    voice_name: str | None = Field(default=None, min_length=1, max_length=80)
    language_code: LanguageCode | None = None
    handoff_number: str | None = Field(default=None, max_length=32)
    allow_human_handoff: bool | None = None


class PlaybookOut(PlaybookBase):
    """Stored playbook record."""

    id: int
    is_active: bool
    created_at: str


class AppointmentCreate(BaseModel):
    """Input payload for booking an appointment slot."""

    playbook_slug: str | None = None
    caller_name: str = Field(..., min_length=1, max_length=120)
    caller_phone: str = Field(..., min_length=6, max_length=32)
    service_type: str = Field(..., min_length=2, max_length=120)
    slot_start: str = Field(..., description="ISO-8601 local slot timestamp, e.g. 2026-12-11T10:00")
    notes: str = ""
    call_id: str | None = None
    lead_id: int | None = None


class AppointmentReschedule(BaseModel):
    """Payload to move an active appointment to a new slot."""

    new_slot_start: str
    notes: str | None = None


class AppointmentOut(BaseModel):
    """Stored appointment record."""

    id: int
    playbook_slug: str
    caller_name: str
    caller_phone: str
    service_type: str
    slot_start: str
    status: AppointmentStatus
    notes: str
    call_id: str | None
    created_at: str
    updated_at: str


class LeadCreate(BaseModel):
    """Input payload for logging a missed-call or callback lead."""

    playbook_slug: str | None = None
    name: str = Field(..., min_length=1, max_length=120)
    phone: str = Field(..., min_length=6, max_length=32)
    source: LeadSource = "missed_call"
    notes: str = ""


class LeadOut(BaseModel):
    """Stored missed-call or inbound lead record."""

    id: int
    playbook_slug: str
    name: str
    phone: str
    source: LeadSource
    status: LeadStatus
    notes: str
    last_call_id: str | None
    created_at: str
    updated_at: str


class CallRecordUpsert(BaseModel):
    """Payload to insert or update a telephony call record."""

    id: str = Field(..., min_length=2, max_length=128)
    direction: CallDirection
    from_number: str = ""
    to_number: str = ""
    playbook_slug: str | None = None
    lead_id: int | None = None
    status: str = "initiated"
    outcome: str = ""
    recording_url: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    duration_seconds: int = 0


class CallRecordOut(BaseModel):
    """Stored call metadata."""

    id: str
    direction: CallDirection
    from_number: str
    to_number: str
    playbook_slug: str
    lead_id: int | None
    status: str
    outcome: str
    recording_url: str
    started_at: str
    ended_at: str | None
    duration_seconds: int


class CallEventOut(BaseModel):
    """Stored per-call timeline or tool event."""

    id: int
    call_id: str
    event_type: str
    payload_json: str
    created_at: str


class WebhookReceiptOut(BaseModel):
    """Stored webhook signature and idempotency audit row."""

    event_id: str
    event_type: str
    signature_valid: bool
    received_at: str


class RoiSummaryOut(BaseModel):
    """Aggregated conversion and recovered revenue KPIs."""

    active_playbook_slug: str
    active_playbook_name: str
    business_name: str
    currency: str
    avg_ticket_value: float
    total_calls: int
    active_calls: int
    appointments_booked: int
    appointments_rescheduled: int
    appointments_cancelled: int
    missed_leads_total: int
    leads_recovered: int
    recovery_rate_pct: float
    estimated_recovered_revenue: float


class OutboundCallRequest(BaseModel):
    """Request payload to trigger a sandbox outbound AI call."""

    to_number: str = Field(..., min_length=6, max_length=32)
    playbook_slug: str | None = None
    lead_id: int | None = None


class TransferCallRequest(BaseModel):
    """Request payload to forward an active call to a human number."""

    target_number: str | None = Field(default=None, min_length=6, max_length=32)
    reason: str = ""


class WhisperRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class PlayCallRequest(BaseModel):
    media_url: HttpUrl
    leg_id: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=128)]
        | None
    ) = None

    @field_validator("media_url")
    @classmethod
    def validate_media_url(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or url.username or url.password:
            raise ValueError("Use an HTTPS media URL without embedded credentials.")
        return url


class MuteCallRequest(BaseModel):
    """Request payload to mute or unmute a call leg."""

    leg_id: str = Field(..., min_length=2, max_length=128)
    on: bool = True


class DtmfCallRequest(BaseModel):
    """Request payload to send DTMF digits into a live call."""

    digits: str = Field(..., pattern=r"^[0-9*#A-Dw]{1,32}$")


class CallDetailOut(BaseModel):
    """Single call metadata bundled with its chronological events."""

    call: CallRecordOut
    events: list[CallEventOut]


class VoiceOptionOut(BaseModel):
    """Selectable AI voice preset."""

    voice_name: str
    tone: str
    description: str


class RuntimeStatusOut(BaseModel):
    """Non-secret runtime readiness and integration URLs for deployment verification."""

    environment: str
    vault_key_configured: bool
    public_base_url: str
    flow_url: str
    webhooks_url: str
    ws_media_url: str
    teler_from_number: str
    teler_api_configured: bool
    teler_from_configured: bool
    webhook_secret_configured: bool
    gemini_configured: bool
    handoff_env_configured: bool
    ops_auth_required: bool
    ready_for_calls: bool


class ActionTaskCreate(BaseModel):
    """Input payload to record an AI or operator action note / follow-up task."""

    playbook_slug: str | None = None
    call_id: str | None = Field(default=None, min_length=2, max_length=128)
    kind: TaskKind = "follow_up"
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=140)]
    detail: str = Field(default="", max_length=1000)
    target_person: str = Field(default="", max_length=120)
    caller_name: str = Field(default="", max_length=120)
    caller_phone: str = Field(default="", max_length=32)
    source: TaskSource = "operator"


class ActionTaskUpdate(BaseModel):
    """Partial update for an existing AI action note or task."""

    status: TaskStatus | None = None
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=140)]
        | None
    ) = None
    detail: str | None = Field(default=None, max_length=1000)
    target_person: str | None = Field(default=None, max_length=120)


class ActionTaskOut(BaseModel):
    """Persisted AI action note / follow-up task record."""

    id: int
    playbook_slug: str
    call_id: str | None
    kind: TaskKind
    title: str
    detail: str
    target_person: str
    caller_name: str
    caller_phone: str
    status: TaskStatus
    source: TaskSource
    created_at: str
    updated_at: str
