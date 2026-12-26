# VoiceDesk AI

**Multi-tenant AI voice receptionist and missed-call recovery for FreJun Teler**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Gemini Live](https://img.shields.io/badge/Gemini_Live-3.1_flash--live-4285F4?logo=google&logoColor=white)
![FreJun Teler](https://img.shields.io/badge/FreJun_Teler-SDK_v1.1.0-FF6B00)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-104_pytest_%7C_32_vitest-brightgreen)
![Playwright](https://img.shields.io/badge/Playwright-33_checks_at_390_768_1440_px-2E8555)

## Overview

VoiceDesk AI is a multi-tenant AI receptionist for appointment-based businesses. A caller can book or move an appointment, switch languages, or ask for a human. In the Live Ops Console, staff can coach the AI, follow up on missed calls, and review bookings and estimated recovered revenue for their own workspace.

**Create Business Account** calls `POST /api/v1/auth/signup`. It creates an isolated workspace, its first `owner`, a starter playbook and an HttpOnly session. Choose who manages the carrier account at signup.

| Plan | Who supplies telephony | What happens after signup |
|---|---|---|
| **Managed Channels** (`managed`) | Turnkey service at a higher tier. The platform handles FreJun setup, numbers (DIDs) and channel capacity. | Starts in `pending_setup`. Platform Admin assigns a unique DID, sets limits and activates the workspace. |
| **BYO-FreJun** (`byo_frejun`) | Lower SaaS tier. The customer accepts responsibility for KYC and calling liability and supplies a FreJun API key, webhook secret and caller number. | Starts `active`. The owner connects credentials and the Voice App under **Telephony & SIP**. A workspace Gemini key is optional. |

Signup accepts 1–50 concurrent channels (`requested_channels`). BYO requires explicit consent (`byo_terms_accepted=true`). The platform allocates capacity separately from the request. Provisioning is manual. The console does not process payments.

## Architecture

```mermaid
flowchart TD
    Console["Next.js Live Ops Console"] -->|"Signup and sessions"| Auth["FastAPI auth and role checks"]
    Auth -->|"Workspace access"| Ops["Operations and Team"]
    Auth -->|"Platform Admin only"| Admin["DIDs, quotas and status"]
    Admin --> DB[("SQLite WAL · tenant data and Fernet vault")]
    Ops --> DB
    Ops -->|"Dial and call controls"| Teler["FreJun Teler Voice App"]
    Caller["PSTN caller"] <--> Teler
    Teler -->|"Shared flow and webhooks"| Managed["Platform signature and DID lookup"]
    Teler -->|"Tenant flow and webhooks"| BYO["Tenant slug and workspace HMAC"]
    Managed --> Gate["Status, channel and minute limits"]
    BYO --> Gate
    Gate -->|"Status events"| DB
    Gate -->|"Stream action with scoped token"| Teler
    Teler <-->|"WSS /ws/media · PCM"| Bridge["Media bridge and resampler"]
    Bridge <-->|"Audio and tools"| AI["Gemini Live"]
    Bridge -->|"Bookings, tasks and usage"| DB
    Ops -->|"Private whisper"| Bridge
    Bridge --> Hub["Tenant-scoped EventHub"]
    Gate --> Hub
    Hub -->|"SSE"| Console
    Teler -->|"Cold SIP transfer"| Peer["Customer PBX or LiveKit"]
```

FastAPI resolves workspace credentials through `services/secrets_vault.py`. The media bridge checks the stream token against the start frame and checks capacity before opening Gemini Live. The Next.js 15 console uses React 19, TypeScript and Tailwind CSS.

## Key Features

### Workspace roles and Team management (RBAC)

| Access | Console and API permissions |
|---|---|
| `agent` | Live calls, transcripts, dialer, whisper, transfer, leg controls, DTMF, recordings, appointments, leads and AI tasks. |
| `admin` | Agent operations plus playbook creation, generation, editing, activation and deletion. Can manage agents, view webhook receipts and read non-secret telephony status. |
| `owner` | Full workspace control, including admin and agent assignments, BYO credentials and SIP settings. |
| **Platform Admin** (`is_superadmin`) | Cross-workspace inspection and provisioning. The environment admin retains `role=admin` and carries this additional flag. A configured operator token also grants platform access. |

- **Team** lists and creates users at `/api/v1/ops/team` (`GET`, `POST`). Update or disable a member at `/api/v1/ops/team/{user_id}` (`PATCH`, `DELETE`). Invites create accounts with an initial password. Role changes and deactivation immediately revoke sessions. The last active owner cannot be demoted or disabled.
- **Platform Admin** lists workspaces at `GET /api/v1/admin/tenants` and saves changes via `PATCH /api/v1/admin/tenants/{slug}` or its `/telephony` suffix. Inspecting a workspace sends `X-Tenant-Slug` on operations requests and `tenant_slug` on the SSE stream at `/api/v1/ops/events`. Other users receive `403` for overrides.
- Passwords use scrypt. Session cookies are HttpOnly, with SHA-256 digests stored in SQLite. Workspace data and live events are scoped by `tenant_id`.

### Telephony, routing and usage

| FreJun Voice App field | Managed Channels | BYO-FreJun |
|---|---|---|
| Incoming Call URL | `/api/v1/teler/flow` | `/api/v1/teler/t/{tenant_slug}/flow` |
| Call Status URL | `/api/v1/teler/webhooks` | `/api/v1/teler/t/{tenant_slug}/webhooks` |

- Managed callbacks match `managed_did_number` against the destination for inbound calls or the source for outbound calls. Sparse events can use an existing call binding. Unmatched legacy traffic falls back to tenant 1. BYO URLs require the named workspace’s signing secret.
- VoiceDesk checks `X-Teler-Timestamp` and `X-Teler-Signature` against the timestamp and raw body using HMAC-SHA256. The timestamp window is 300 seconds. Webhooks deduplicate `X-Teler-Event-Id` within the workspace.
- Signed `/ws/media` tokens expire after 60 seconds and bind the call to its workspace. Tenant 1 retains the original two-part token. New tenants include the tenant ID in the signed token.
- `pending_setup` and `suspended` block live calls, recovery and AI playbook generation (`403`). New calls exceeding `max_concurrent_calls` or an exhausted `monthly_minute_cap` receive `429`. A zero **minute cap** means unlimited. Zero **channels** prevents new calls.
- At completion, positive call durations round up to whole minutes. Stream close and provider retries only add any uncounted difference. `minutes_used_this_month` rolls over by UTC calendar month.

### Credential vault and Elastic SIP Trunking

**Telephony & SIP** reads `GET /api/v1/ops/telephony`. Owners and platform admins save changes with `PUT`. Fernet encrypts the FreJun API key, webhook secret, optional Gemini key, SIP password and trunk PIN at rest, bound to workspace and field. The caller number is routing metadata. Credential responses contain only `*_configured` flags and masked `*_hint` values. Blank inputs preserve saved secrets. **Clear** sends an empty string on save.

**Voice App + WebSocket** carries AI audio in both modes. **Elastic SIP Trunking** stores the domain, URI, transport, authentication and handoff settings for an external PBX or LiveKit peer. Configure the peer and FreJun separately. VoiceDesk has no built-in SBC and does not provision a trunk.

In SIP mode, leave the manual transfer number blank to use `sip_handoff_uri`. An entered phone number overrides that route. The Teler client requests a cold transfer with `target={"kind":"sip","uri":...}` for a SIP destination. Warm transfer, leg-target transfer and three-way PSTN merge are unsupported.

### Live calls, bookings and recovery

- **Audio** uses Kaiser-window FIR resampling between Teler’s 8 kHz mono PCM and Gemini Live’s 16 kHz input and 24 kHz output. The AI greets callers first. Pause-aligned outbound pacing and `{"type":"clear"}` support interruption.
- **Multilingual speech** supports 22 presets and custom BCP-47 tags. Auto-detect omits `SpeechConfig.language_code` so callers can switch languages mid-call.
- **AI Tasks & Notes** turns commitments into follow-ups. Live tools include `check_availability`, `book_appointment`, `reschedule_appointment`, `create_action_note`, `direct_call_human` and `request_human_transfer`.
- **Dial** opens a floating keypad with recent numbers, a live timer and RMS meters. Operators can whisper privately via `POST /api/v1/ops/calls/{call_id}/whisper`, mute individual legs, play audio or transfer.
- **Create Agent with AI** uses `POST /api/v1/ops/playbooks/generate`. Operators can recover missed calls and track estimated revenue from bookings multiplied by average ticket value. No synthetic call data is seeded.

## Project Structure

Tracked files in this repository, grouped by directory. Local environments, databases and build outputs are excluded.

```text
teler-ai-agent/
├── backend/
│   ├── app/
│   │   ├── routers/
│   │   │   └── admin.py  auth.py  ops.py  teler.py
│   │   ├── services/
│   │   │   ├── audio_codec.py  auth.py  event_hub.py  media_bridge.py
│   │   │   ├── playbook_generator.py  secrets_vault.py  teler_client.py  voice_provider.py
│   │   │   └── voice_tools.py  webhook_security.py
│   │   └── __init__.py  config.py  db.py  main.py  models.py  seed.py
│   ├── tests/
│   │   ├── test_audio_and_tools.py  test_auth_and_security.py  test_db.py  test_health.py
│   │   └── test_media_bridge.py  test_ops_api.py  test_teler_flow_and_webhooks.py
│   └── .env.example  Dockerfile  pyproject.toml  requirements.txt
├── frontend/
│   ├── scripts/
│   │   └── check-workspaces.mjs
│   ├── src/
│   │   ├── __tests__/
│   │   │   └── console.test.tsx  workspaces.test.tsx
│   │   ├── app/
│   │   │   └── globals.css  icon.svg  layout.tsx  page.tsx
│   │   ├── components/
│   │   │   ├── ActionTasksPanel.tsx  AdminTenantsPanel.tsx  AgentDialog.tsx
│   │   │   ├── AppointmentsPanel.tsx  BrandMark.tsx  CallInspectorRail.tsx  DialerDock.tsx
│   │   │   ├── KpiStrip.tsx  LiveCallControls.tsx  PlaybookVoicePanel.tsx  SignIn.tsx
│   │   │   ├── TeamPanel.tsx  TelephonyPanel.tsx  VoiceDeskConsole.tsx  VoicePipeline.tsx
│   │   │   └── WebhooksPanel.tsx  WorkspaceSettings.tsx
│   │   └── lib/
│   │       └── api.ts  languages.ts  types.ts
│   ├── Dockerfile  eslint.config.mjs  next-env.d.ts  next.config.ts  package-lock.json
│   └── package.json  postcss.config.mjs  tsconfig.json  vitest.config.ts  vitest.setup.ts
├── scripts/
│   └── start-ngrok.ps1
└── .dockerignore  .gitignore  README.md  docker-compose.yml  verify.ps1
```

## Quickstart

### 1. Install locally and verify offline

Use Python 3.11 or later, [uv](https://docs.astral.sh/uv/), Node.js 22.14.0 or later and npm. Run these PowerShell commands from the repository root on a fresh checkout. The verification gate uses mocked providers.

```powershell
cd backend
uv venv --python 3.11 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
cd ..\frontend
npm ci
cd ..
.\verify.ps1
```

### 2. Protect stored credentials

Before saving any BYO or SIP secrets, use the project virtual environment to generate **one** Fernet key for the deployment. Run this in a private terminal with logging and screen sharing off.

```powershell
.\backend\.venv\Scripts\Activate.ps1
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store the output as `APP_ENCRYPTION_KEY` in the ignored `backend/.env` or inject it from your deployment secret store. Keep a protected backup separate from SQLite. Use the same key across restarts, replicas and restores. Replacing the key alone makes existing ciphertext unreadable.

Production fails closed on encrypted writes and reads without a usable key (`503`). The deterministic local fallback depends on the database path and is for disposable development or test data only. The readiness indicator checks provider configuration separately from the vault key.

### 3. Configure the platform and public callbacks

1. Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` for the bootstrap platform admin. Set `GEMINI_API_KEY` for the default Gemini Live provider. Keep all values out of tracked files.
2. Set `PUBLIC_BASE_URL` to the public HTTPS origin of the backend, without a trailing slash. The reverse proxy or tunnel must support WSS on `/ws/media`. For a persistent ngrok tunnel, configure `NGROK_AUTHTOKEN` and `NGROK_DOMAIN` and run `.\scripts\start-ngrok.ps1` from the root. Alternatively, run `cloudflared tunnel --url http://127.0.0.1:8000 --no-autoupdate` and update the origin and callback URLs when it changes.
3. In [FreJun Teler](https://platform.frejun.ai/signup), verify the sandbox test phones (up to five). Verify a second destination for phone handoff tests. For managed service, configure `TELER_API_KEY`, `TELER_WEBHOOK_SECRET` and the default workspace’s `TELER_FROM_NUMBER` using the platform account. Customer BYO credentials belong in their workspace.
4. In the FreJun Voice App, append the [routing paths](#telephony-routing-and-usage) to `PUBLIC_BASE_URL` for the incoming and status URLs. Select the matching signing secret. Assign the number and available channels on the carrier side. For BYO, complete signup first and copy both full URLs from **Telephony & SIP**.

### 4. Launch and place an approved sandbox call

Start the two processes in separate PowerShell terminals at the repository root. The preceding verification step builds the frontend.

```powershell
# Terminal 1
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --port 8000

# Terminal 2
cd frontend
npm run start
```

Open [Live Ops](http://localhost:3000). Select **Create Business Account** for a customer workspace. For managed service, sign in separately as Platform Admin and assign the DID, channels and minutes before activation. For BYO, accept the terms and save the customer settings.

Check **Telephony & SIP → Connection status** and the live event indicator. For outbound testing, use **Dial** with a verified E.164 destination. For inbound testing, call the sandbox virtual number from a verified phone and enter the Voice App PIN privately.

## Production and Docker Compose

Compose reads `backend/.env` through the backend service’s `env_file`. Set a stable `APP_ENCRYPTION_KEY` as above **before the first secret write**. Complete carrier KYC, set `ENVIRONMENT=production`, configure platform credentials and the webhook secret, restrict `CORS_ORIGINS` and provide HTTPS for both the console and callbacks. Production sessions use secure cookies. Terminate TLS at your proxy.

```powershell
docker compose up --build -d
```

The backend publishes port `8000` and stores `/app/data/voicedesk.db` in the `voicedesk_data` volume. The frontend publishes port `3000`. Compose passes `NEXT_PUBLIC_API_BASE_URL` at frontend build time and sets `BACKEND_INTERNAL_URL` to `http://backend:8000` at runtime. Verify API and SSE connectivity from the browser. Keep the key when recreating containers or restoring the volume.

### Environment Reference

Start with [backend/.env.example](./backend/.env.example). `DATABASE_PATH` is an optional override supplied by Compose.

| Variable | Purpose |
|---|---|
| `APP_NAME`, `ENVIRONMENT` | Application label and runtime mode. Production requires authentication and checks HTTPS and webhook readiness. |
| `APP_ENCRYPTION_KEY` | Stable Fernet key for workspace secrets. Generate once using [step 2](#2-protect-stored-credentials). Required for production vault operations. |
| `TELER_API_KEY`, `TELER_WEBHOOK_SECRET` | Platform FreJun API access and shared Voice App HMAC signing secret. |
| `TELER_FROM_NUMBER` | Default workspace caller number when it has no assigned DID. |
| `TELER_API_BASE_URL` | Teler API base URL. |
| `HUMAN_HANDOFF_NUMBER` | Default workspace fallback phone target. Configure other workspaces through their playbooks or SIP routes. |
| `PUBLIC_BASE_URL` | External HTTPS backend origin for callback and media URLs. |
| `NGROK_AUTHTOKEN`, `NGROK_DOMAIN` | Tunnel authentication and optional static hostname for the launch script. |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Platform Gemini key and model. BYO uses the platform key when a workspace key is absent. Default model is `gemini-3.1-flash-live-preview`. |
| `OUTBOUND_TURN_DELAY_MS` | Outbound audio pacing delay, default 300 ms. |
| `CORS_ORIGINS` | Comma-separated allowed browser origins. |
| `OPS_API_TOKEN` | Optional privileged platform token. Keep it out of client builds and logs. |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Bootstrap Platform Admin credentials. |
| `AUTH_SESSION_TTL_HOURS` | Console session lifetime in hours. |
| `DATABASE_PATH` | SQLite path. Local default is `data/voicedesk.db`. |

## Testing Receipt

Verified with `.\verify.ps1` (exit `0`) plus standalone Playwright checks against the production build with mocked APIs and SSE.

| Check | Verified result |
|---|---|
| Ruff, `tsc --noEmit` and `eslint .` | Passed |
| Backend pytest with mocked Gemini and Teler | 104 passed |
| Frontend Vitest | 32 passed |
| `next build` | Passed |
| Playwright responsive checks | 33/33 checks across 390 / 768 / 1440 px, zero page errors or horizontal overflow |

With Playwright and Chromium available, run `node scripts/check-workspaces.mjs` from `frontend/` after building. Live carrier and SIP acceptance remains separate.
