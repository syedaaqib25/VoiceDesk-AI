# VoiceDesk AI

**FreJun Teler AI Voice Receptionist, Multilingual Support Desk & Missed-Call Revenue Recovery Platform**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Gemini Live](https://img.shields.io/badge/Gemini_Live-3.1_flash--live-4285F4?logo=google&logoColor=white)
![FreJun Teler](https://img.shields.io/badge/FreJun_Teler-SDK_v1.1.0-FF6B00)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-82_pytest_%7C_16_vitest-brightgreen)

VoiceDesk AI answers inbound phone calls with a real-time voice AI, speaks first, switches language mid-call, books and reschedules appointments through live tool calls, and tracks recovered revenue in a login-gated operator console. Operators can dial out, whisper coaching to the AI during a call, mute or transfer legs, and generate new AI agents from a plain-language prompt.

Built on **FastAPI**, the **Google Gemini Live API** (`gemini-3.1-flash-live-preview`, `google-genai` v1beta), the **FreJun Teler SDK** (`teler` v1.1.0), **SQLite (WAL)** and a **Next.js 15 / React 19 / TypeScript / Tailwind CSS** dashboard.

## Architecture

```mermaid
flowchart LR
    Caller["Caller (PSTN)"] <-->|"Voice App"| Teler["FreJun Teler Cloud"]
    Teler -->|"POST /api/v1/teler/flow"| Flow["CallFlow + 60s call-bound WS token"]
    Teler -->|"POST /api/v1/teler/webhooks (HMAC-SHA256)"| Hooks["Webhook verifier + event-id dedupe"]
    Teler <-->|"WSS /ws/media (PCM + clear)"| Bridge["Media Bridge + Kaiser FIR resampler"]
    Bridge <-->|"Audio + tool calls"| Gemini["Gemini Live API"]
    Bridge -->|"Book / reschedule / notes / handoff"| DB[("SQLite WAL")]
    Bridge -->|"Transfer / mute / hangup"| Teler
    Hooks --> Hub["Async EventHub"]
    Bridge --> Hub
    Hub -->|"SSE"| UI["Next.js 15 Operator Console"]
    UI -->|"Auth + /api/v1/ops/*"| API["FastAPI Ops Router"]
    API --> DB
    API -->|"Whisper coaching"| Bridge
```

## Key Features

### 1. Full-Duplex Telephony & Barge-In
- Incoming call flow at `/api/v1/teler/flow` and signed webhooks at `/api/v1/teler/webhooks`: HMAC-SHA256, 300 s timestamp window, `X-Teler-Event-Id` deduplication.
- Bidirectional `WSS /ws/media` secured by a 60 s call-bound HMAC token.
- Pause-aligned outbound audio pacing (`OUTBOUND_TURN_DELAY_MS=300`) and an immediate spoken greeting on connect (`[CALL CONNECTED]`).
- Barge-in: `{"type": "clear"}` flushes queued AI audio when the caller interrupts.
- Kaiser-window FIR PCM resampling with `scipy` (8 kHz to/from 16/24 kHz).

### 2. Multilingual & Auto-Detect AI Voice
- Shared `auto` mode (Multilingual Auto-Detect): English, Hindi and regional code-switching, plus mid-call language switching, by omitting Gemini `SpeechConfig.language_code`.
- 22 language presets and custom BCP-47 locale tags.

### 3. AI Action Notes & Live Tool Calling
- In-call Gemini tools: `check_availability`, `book_appointment`, `reschedule_appointment`, `create_action_note`, `direct_call_human`, `request_human_transfer`.
- A per-turn commitment detector feeds the real-time **AI Tasks & Notes Box** (`Booked`, `Inform`, `Direct Call`, `Follow-Up`) over SSE.

### 4. Operator Console, Soft-Phone Dialer & Live Coaching
- Login-gated Next.js 15 dark-mode dashboard: scrypt-hashed users and SHA-256 HttpOnly sessions, bootstrapped from `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
- ROI analytics (`booked * avg_ticket`).
- Top-header **Dial** pop-up HUD (`DialerDock.tsx`): keypad, recent numbers, live timer, RMS telemetry.
- **Live Whisper Coaching**: `POST /api/v1/ops/calls/{call_id}/whisper`.
- Per-leg **Mute/Unmute**, **Play Audio** and cold transfer.
- **Create Agent with AI**: `POST /api/v1/ops/playbooks/generate`.
- Known limitation: 3-way PSTN merge and leg-target transfer are not supported in FreJun Teler v1.1.0.

### 5. Persistent Tunnel & Production Packaging
- `scripts/start-ngrok.ps1` with static ngrok domain support.
- `docker-compose.yml` with a persistent `voicedesk_data` volume.
- Zero synthetic demo data.

## Project Structure

```text
teler-ai-agent/
├── backend/
│   ├── app/
│   │   ├── main.py  config.py  db.py  models.py  seed.py
│   │   ├── routers/    auth.py  ops.py  teler.py
│   │   └── services/   audio_codec.py  auth.py  event_hub.py  media_bridge.py
│   │                   playbook_generator.py  teler_client.py  voice_provider.py
│   │                   voice_tools.py  webhook_security.py
│   ├── tests/          # offline pytest (mocked Gemini / Teler)
│   └── .env.example
├── frontend/src/
│   ├── app/            globals.css  icon.svg  layout.tsx  page.tsx
│   ├── components/     VoiceDeskConsole  DialerDock  LiveCallControls  ActionTasksPanel
│   │                   AgentDialog  PlaybookVoicePanel  AppointmentsPanel  CallInspectorRail
│   │                   KpiStrip  VoicePipeline  WebhooksPanel  SignIn  BrandMark
│   ├── lib/            api.ts  languages.ts  types.ts
│   └── __tests__/      console.test.tsx
├── scripts/            start-ngrok.ps1
├── docker-compose.yml
└── verify.ps1          # full-stack verification gate
```

## Quickstart & DIY Setup Guide

Anyone cloning this repository can run **VoiceDesk AI** end-to-end with their own FreJun Teler Sandbox account, Google Gemini API key, and a free `ngrok` static domain (zero hardcoded phone numbers, PINs, or credentials).

### Prerequisites

- **Python 3.11+** + [`uv`](https://docs.astral.sh/uv/)
- **Node.js >= 22.14.0** + `npm`
- **Google Gemini API key** from Google AI Studio (`aistudio.google.com`)
- **FreJun Teler account** (`platform.frejun.ai/signup`, Sandbox mode works free with up to 5 verified numbers)
- **ngrok CLI v3.20+** (`ngrok.com/download`, free static domain so your webhook URLs never rotate) — *or Cloudflare Tunnel (`cloudflared`) / a reverse-proxied public server*

### Step 1: Clone, Install & Run Offline Checks

```powershell
git clone <your-repo-url>
cd teler-ai-agent

# Backend setup
cd backend
uv venv --python 3.11 .venv
.\.venv\Scripts\uv pip install -r requirements.txt   # Linux/macOS: source .venv/bin/activate && uv pip install -r requirements.txt
Copy-Item .env.example .env                          # Linux/macOS: cp .env.example .env

# Frontend setup
cd ..\frontend
npm install

# Run offline verification gate (Ruff, pytest, tsc, eslint, Vitest, next build)
cd ..
.\verify.ps1
```

### Step 2: Set Up Persistent Ngrok (Free Static Domain)

Using a static domain prevents FreJun webhook URLs from changing every time you restart your laptop:

1. Create a free account at [dashboard.ngrok.com](https://dashboard.ngrok.com/).
2. Copy your **Authtoken** under **Your Authtoken**.
3. Under **Cloud Edge -> Domains** (or **Universal Gateway -> Domains**), claim your 1 free static domain (for example, `your-name.ngrok-free.dev`).
4. Add those values to `backend/.env`:
   ```ini
   NGROK_AUTHTOKEN=your_ngrok_authtoken
   NGROK_DOMAIN=your-name.ngrok-free.dev
   PUBLIC_BASE_URL=https://your-name.ngrok-free.dev
   ```
5. Start the tunnel in a dedicated terminal pointing to port `8000`:
   - **Windows (PowerShell):**
     ```powershell
     .\scripts\start-ngrok.ps1
     ```
   - **macOS / Linux:**
     ```bash
     ngrok http 8000 --domain=your-name.ngrok-free.dev
     ```
   - **Alternative (`cloudflared` quick tunnel, URL changes on each restart):**
     ```bash
     cloudflared tunnel --url http://127.0.0.1:8000 --no-autoupdate
     ```
     *(If using a quick tunnel, copy the generated `https://...` URL into `PUBLIC_BASE_URL` and update FreJun after each restart.)*

### Step 3: Configure FreJun Teler Dashboard

1. Sign in at [platform.frejun.ai](https://platform.frejun.ai/signup) (new accounts start in **Sandbox** mode).
2. **Developers -> API Keys**: Generate/copy your **Test API key** -> set `TELER_API_KEY=` in `backend/.env`.
3. **Developers -> Secrets**: Create a webhook signing secret -> set `TELER_WEBHOOK_SECRET=` in `backend/.env`.
4. **Developers -> Verified numbers**: Add and OTP-verify the phone number(s) you will call/answer from (Sandbox supports up to **5 verified numbers**). If testing AI-to-human call forwarding, verify a second number and put it in `HUMAN_HANDOFF_NUMBER=`.
5. **Voice apps -> Create app**:
   - **App name**: `VoiceDesk AI`
   - **Incoming call URL**: `https://your-name.ngrok-free.dev/api/v1/teler/flow`
   - **Call status URL**: `https://your-name.ngrok-free.dev/api/v1/teler/webhooks`
   - **Webhook Secret**: Select the secret you created in step 3
   - **Channels**: `2` (or your sandbox channel cap) and pin API version `2026-06-01` if prompted
   - Save and note **your own 4-digit Voice App PIN** shown in the FreJun dashboard *(required only for inbound calls in Sandbox mode)*.
6. **Virtual numbers**:
   - Copy your **Sandbox reference number** into `TELER_FROM_NUMBER=` in `backend/.env`.
   - Assign that number to your `VoiceDesk AI` Voice App.
   - Note your dashboard's **Sandbox virtual number** for inbound phone test dialing.
7. **Going Live (Production)**: Complete KYC verification in FreJun, switch `ENVIRONMENT=production`, replace `TELER_API_KEY` & `TELER_FROM_NUMBER` with your live credentials, and configure `OPS_API_TOKEN` & `CORS_ORIGINS`.

### Step 4: Configure Gemini Key & Operator Login in `backend/.env`

Fill in your Google Gemini key (`GEMINI_API_KEY=` from Google AI Studio, model defaults to `gemini-3.1-flash-live-preview`) and bootstrap your dashboard login credentials:

```ini
GEMINI_API_KEY=your_google_ai_studio_key
ADMIN_EMAIL=admin@yourdomain.com
ADMIN_PASSWORD=choose-a-strong-password
```

### Step 5: Launch Backend, Frontend & Place Your First Call

```powershell
# Terminal 1 — FastAPI backend (port 8000)
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --port 8000

# Terminal 2 — Next.js frontend (port 3000)
cd frontend
npm run build
npm run start
```

Open **`http://localhost:3000`**, sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`, check **Webhooks** shows **ready**, then:
- **Outbound call**: Click **Dial** in the top bar and enter one of your verified numbers in E.164 format.
- **Inbound call**: Dial your FreJun Sandbox virtual number from a verified phone and enter **your own 4-digit Voice App PIN** when prompted.

## Production / Docker

```powershell
docker compose up --build -d
```

SQLite persists in the `voicedesk_data` Docker volume. Set `ENVIRONMENT=production` to enforce HTTPS and webhook-secret checks.

### Environment Reference (`backend/.env.example`)

| Variable | Purpose |
|---|---|
| `APP_NAME`, `ENVIRONMENT` | App label and runtime mode (`production` enforces HTTPS + webhook secret) |
| `TELER_API_KEY` | FreJun Teler API key |
| `TELER_WEBHOOK_SECRET` | HMAC secret shared with your FreJun Voice App |
| `TELER_FROM_NUMBER` | FreJun E.164 number used for calls |
| `TELER_API_BASE_URL` | Teler API base URL |
| `HUMAN_HANDOFF_NUMBER` | Default number for human transfer |
| `PUBLIC_BASE_URL` | Public HTTPS origin, no trailing slash |
| `NGROK_AUTHTOKEN`, `NGROK_DOMAIN` | Tunnel auth token and optional static domain |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Google AI Studio key and Gemini Live model |
| `OUTBOUND_TURN_DELAY_MS` | Outbound audio pacing delay (300 ms) |
| `CORS_ORIGINS` | Comma-separated allowed browser origins |
| `OPS_API_TOKEN` | Operator token protecting `/api/v1/ops/*` when exposed |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Bootstrap operator account |
| `AUTH_SESSION_TTL_HOURS` | Console session lifetime |
| `DATABASE_PATH` | SQLite database path |

## Testing Receipt

Last full gate (T-023): `.\verify.ps1` exited `0`.

| Check | Result |
|---|---|
| Ruff lint | passed |
| Backend `pytest` (offline, mocked Gemini/Teler) | 82 passed |
| TypeScript `tsc --noEmit` | passed |
| ESLint | passed |
| Vitest | 16 passed |
| Playwright responsive (390 / 768 / 1440 px) | passed |
| `next build` | passed |
