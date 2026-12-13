import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ActionTask, CallEvent, CallRecord } from "@/lib/types";
import { WebhooksPanel } from "@/components/WebhooksPanel";
import { VoiceDeskConsole } from "@/components/VoiceDeskConsole";

const MOCK_PLAYBOOK = {
  id: 1,
  slug: "dental-clinic",
  name: "Dental Clinic Receptionist",
  industry: "Healthcare / Dental",
  business_name: "SmileCraft Dental Studio",
  greeting: "Thank you for calling SmileCraft Dental Studio.",
  system_prompt: "You are Mia.",
  faq_json: "{}",
  avg_ticket_value: 1500,
  currency: "INR",
  open_hour: 9,
  close_hour: 18,
  slot_minutes: 30,
  voice_name: "Aoede",
  language_code: "en-US",
  handoff_number: "+919000000099",
  allow_human_handoff: true,
  is_active: true,
  created_at: "2026-12-10T00:00:00+00:00",
};

const MOCK_SUMMARY = {
  active_playbook_slug: "dental-clinic",
  active_playbook_name: "Dental Clinic Receptionist",
  business_name: "SmileCraft Dental Studio",
  currency: "INR",
  avg_ticket_value: 1500,
  total_calls: 1,
  active_calls: 1,
  appointments_booked: 2,
  appointments_rescheduled: 0,
  appointments_cancelled: 0,
  missed_leads_total: 2,
  leads_recovered: 1,
  recovery_rate_pct: 50,
  estimated_recovered_revenue: 3000,
};

const MOCK_CALL = {
  id: "cs_demo_01",
  direction: "inbound" as const,
  from_number: "+919000000010",
  to_number: "+918065000001",
  playbook_slug: "dental-clinic",
  lead_id: null,
  status: "in_progress",
  outcome: "",
  recording_url: "",
  started_at: "2026-12-10T10:00:00+00:00",
  ended_at: null,
  duration_seconds: 42,
};

const NOTE: ActionTask = {
  id: 82, call_id: MOCK_CALL.id, playbook_slug: MOCK_PLAYBOOK.slug, kind: "inform",
  title: "Share the updated schedule", detail: "Confirm the afternoon slot.",
  target_person: "Reception", caller_name: "Example caller", caller_phone: MOCK_CALL.from_number,
  source: "ai_tool", status: "pending", created_at: MOCK_CALL.started_at, updated_at: MOCK_CALL.started_at,
};

function liveWorkspace(initial: CallRecord[] = [{ ...MOCK_CALL }]) {
  const bus = new EventTarget();
  const close = vi.fn();
  const requests: { method: string; path: string; body: Record<string, unknown> }[] = [];
  const calls = initial;
  const playbook = { ...MOCK_PLAYBOOK };
  let rejectLanguage = false;
  let notes = [NOTE];
  const trace: CallEvent[] = [];
  const legs = [{ id: "cl_a", role: "caller", state: "answered" }, { id: "cl_b", role: "agent", state: "answered" }];
  let offline = true;
  vi.stubGlobal("EventSource", class {
    addEventListener = bus.addEventListener.bind(bus);
    removeEventListener = bus.removeEventListener.bind(bus);
    close = close;
  });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "https://example.test").pathname.replace("/api/v1/ops", "");
    const method = init?.method ?? "GET";
    const body = JSON.parse(String(init?.body ?? "{}"));
    requests.push({ path, method, body });
    if (path.endsWith("/auth/me")) return Response.json({ email: "owner@example.test" });
    if (path === "/playbooks") return Response.json([playbook]);
    if (path === "/playbooks/dental-clinic" && method === "PATCH") {
      if (rejectLanguage) return Response.json({ detail: "Language update failed" }, { status: 422 });
      Object.assign(playbook, body);
      return Response.json(playbook);
    }
    if (path === "/summary") return Response.json(MOCK_SUMMARY);
    if (path === "/leads") return Response.json([{ id: 9, name: "Lead", phone: NOTE.caller_phone, status: "missed" }]);
    if (path === "/tasks" && method === "POST") {
      const task = { ...NOTE, ...body, id: 83, call_id: null };
      notes.push(task);
      return Response.json(task);
    }
    if (path === "/tasks") return Response.json(notes);
    if (path === "/tasks/82" && method === "PATCH") {
      notes[0] = { ...notes[0], ...body };
      return Response.json(notes[0]);
    }
    if (path === "/tasks/82" && method === "DELETE") {
      notes = notes.filter((note) => note.id !== 82);
      return Response.json({ deleted: 82 });
    }
    if (path === "/calls") return Response.json(calls);
    if (path === "/calls/outbound" || path.endsWith("/recover")) {
      const row: CallRecord = { ...MOCK_CALL, id: "cs_out", direction: "outbound",
        to_number: String(body.to_number || NOTE.caller_phone), status: "initiated",
        started_at: new Date().toISOString(), duration_seconds: 0 };
      calls.unshift(row);
      return Response.json(row);
    }
    if (path.endsWith("/hangup")) {
      const call = calls.find((row) => path === "/calls/" + row.id + "/hangup")!;
      Object.assign(call, { status: "completed", ended_at: new Date().toISOString(), duration_seconds: 17 });
      return Response.json({ status: "completed" });
    }
    if (path.endsWith("/legs")) return Response.json(legs);
    if (path.endsWith("/whisper") && offline) {
      offline = false;
      return Response.json({ detail: "Unavailable" }, { status: 409 });
    }
    if (path.endsWith("/mute")) return Response.json({ on: body.on });
    if (path.endsWith("/whisper") || path.endsWith("/play")) return Response.json({ status: "sent" });
    const call = calls.find((row) => path === "/calls/" + row.id);
    return Response.json(call ? { call, events: trace } : []);
  }));
  render(<VoiceDeskConsole />);
  return {
    calls, trace, requests, close, legs,
    rejectLanguageUpdate() { rejectLanguage = true; },
    replaceNotes(rows: ActionTask[]) { notes = rows; },
    emit(type: string, call_id = MOCK_CALL.id, data = {}) {
      act(() => { bus.dispatchEvent(new MessageEvent(type, { data: JSON.stringify({ type, call_id, data }) })); });
    },
  };
}

describe("VoiceDeskConsole", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders ROI KPIs, call monitor, and triggers manual human forwarding & custom voice save", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) return Response.json({ email: "owner@example.test" });
      if (url.includes("/ops/tasks?") || url.endsWith("/legs")) return Response.json([]);
      if (url.endsWith("/api/v1/ops/playbooks")) {
        return new Response(JSON.stringify([MOCK_PLAYBOOK]), { status: 200 });
      }
      if (url.endsWith("/api/v1/ops/voices")) {
        return new Response(
          JSON.stringify([
            { voice_name: "Aoede", tone: "Breezy", description: "Warm receptionist" },
            { voice_name: "Kore", tone: "Firm", description: "Clear advisor" },
          ]),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/ops/summary")) {
        return new Response(JSON.stringify(MOCK_SUMMARY), { status: 200 });
      }
      if (url.includes("/api/v1/ops/calls/cs_demo_01/transfer")) {
        return new Response(
          JSON.stringify({
            status: "submitted",
            call_id: "cs_demo_01",
            target_number: "+919000000088",
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/api/v1/ops/calls/cs_demo_01")) {
        return new Response(
          JSON.stringify({
            call: MOCK_CALL,
            events: [
              {
                id: 1,
                call_id: "cs_demo_01",
                event_type: "caller_transcript",
                payload_json: '{"text":"Can I speak to a dentist?"}',
                created_at: "2026-12-10T10:00:05+00:00",
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/ops/calls")) {
        return new Response(JSON.stringify([MOCK_CALL]), { status: 200 });
      }
      if (url.includes("/api/v1/ops/appointments")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/api/v1/ops/leads")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/api/v1/ops/webhooks")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/api/v1/ops/playbooks/dental-clinic") && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body));
        return new Response(JSON.stringify({ ...MOCK_PLAYBOOK, ...body }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    vi.stubGlobal("fetch", fetchMock);

    render(<VoiceDeskConsole />);

    await waitFor(() => {
      expect(screen.getByText("₹3,000")).toBeInTheDocument();
      expect(screen.getByText("Can I speak to a dentist?")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Gemini Live.*16 in/i }));
    expect(screen.getByText(/The agent listens at 16 kHz/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", {name: "Kore"}));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) =>
      String(url).endsWith("/playbooks/dental-clinic") && init?.body === '{"voice_name":"Kore"}'
    )).toBe(true));

    // Forward active call manually to custom human number
    const forwardInput = screen.getByLabelText("Forward call to human number");
    fireEvent.change(forwardInput, { target: { value: "+919000000088" } });
    fireEvent.click(screen.getByRole("button", { name: "Forward" }));

    await waitFor(() => {
      expect(screen.getByText("Call forwarded to +919000000088")).toBeInTheDocument();
    });

    // Switch to Playbook & Voice tab and enter custom AI voice
    fireEvent.click(screen.getAllByRole("button", { name: "Playbook & Voice" })[0]);
    await waitFor(() => {
      expect(screen.getByText(/AI Voice, Persona/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Enter custom voice" }));
    const voiceInput = screen.getByLabelText(/AI Voice/i);
    fireEvent.change(voiceInput, { target: { value: "StudioVoice-Alpha" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Playbook & Voice" }));

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          ([u, opt]) =>
            String(u).includes("/api/v1/ops/playbooks/dental-clinic") &&
            opt?.method === "PATCH" &&
            String(opt.body).includes("StudioVoice-Alpha")
        )
      ).toBe(true);
    });
  });
  it("renders real empty onboarding states without demo buttons and triggers outbound dialing or lead entry", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) return Response.json({ email: "owner@example.test" });
      if (url.endsWith("/api/v1/ops/runtime")) {
        return Response.json({
          environment: "production",
          public_base_url: "https://voice.smilecraftdental.test",
          flow_url: "https://voice.smilecraftdental.test/api/v1/teler/flow",
          webhooks_url: "https://voice.smilecraftdental.test/api/v1/teler/webhooks",
          ws_media_url: "wss://voice.smilecraftdental.test/ws/media",
          teler_from_number: "+12025550123",
          teler_api_configured: true,
          teler_from_configured: true,
          webhook_secret_configured: true,
          gemini_configured: true,
          handoff_env_configured: true,
          ops_auth_required: false,
          ready_for_calls: true,
        });
      }
      if (url.endsWith("/api/v1/ops/calls/outbound") && init?.method === "POST") {
        return Response.json({ detail: "Teler API rejected call" }, { status: 502 });
      }
      if (url.includes("/summary")) {
        return Response.json({ ...MOCK_SUMMARY, active_calls: 0, total_calls: 0 });
      }
      return Response.json(url.endsWith("/playbooks") ? [MOCK_PLAYBOOK] : []);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<VoiceDeskConsole />);
    await screen.findByText("No calls recorded yet");
    expect(screen.queryByRole("button", { name: /Load Demo Data/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Try sample workspace/i })).not.toBeInTheDocument();
    expect(screen.getByText(/production · ready/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Enter a destination →" }));
    const destInput = screen.getByLabelText("Destination phone number");
    expect(destInput).toHaveFocus();
    fireEvent.change(destInput, { target: { value: "+919000000012" } });
    fireEvent.click(screen.getByRole("button", { name: "Start Call" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Teler API rejected call");
  });
  it("gates the console, retries login, streams with cookies and signs out", async () => {
    const user = { email: "owner@example.test" };
    const denied = () => Response.json({ detail: "Invalid credentials" }, { status: 401 });
    let loggedIn = false;
    let attempts = 0;
    const stream = vi.fn();
    const close = vi.fn();
    vi.stubGlobal("EventSource", class extends EventTarget {
      constructor(url: string, options: EventSourceInit) {
        super();
        stream(url, options);
      }
      close = close;
    });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/login")) {
        loggedIn = ++attempts === 2 && init?.method === "POST";
        return loggedIn ? Response.json(user) : denied();
      }
      if (!loggedIn) return denied();
      if (url.endsWith("/auth/logout")) {
        loggedIn = false;
        return new Response(null, { status: 204 });
      }
      if (url.endsWith("/summary")) return Response.json(MOCK_SUMMARY);
      return Response.json(url.endsWith("/playbooks") ? [MOCK_PLAYBOOK] : []);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<VoiceDeskConsole />);
    await screen.findByLabelText("Email");
    expect(stream).not.toHaveBeenCalled();
    expect(screen.queryByText("Overview")).toBeNull();
    fireEvent.click(screen.getByText("Use an operator token"));
    expect(screen.getByLabelText("Operator access token")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Use email and password"));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: user.email } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: crypto.randomUUID() } });
    fireEvent.click(screen.getByText("Sign In"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid credentials");
    fireEvent.click(screen.getByText("Sign In"));
    await screen.findByText(user.email);
    expect(stream).toHaveBeenCalledWith(expect.stringMatching(/ops\/events$/), { withCredentials: true });
    fireEvent.click(screen.getByText("Sign Out"));
    await screen.findByLabelText("Email");
    expect(loggedIn).toBe(false);
    expect(close).toHaveBeenCalled();
    expect(fetchMock.mock.calls.every(([, init]) => init?.credentials === "include")).toBe(true);
  });

  it("creates and deletes an agent with explicit confirmation and handles provider errors", async () => {
    Object.defineProperties(HTMLDialogElement.prototype, {
      showModal: { configurable: true, value() { this.setAttribute("open", ""); } },
      close: { configurable: true, value() { this.removeAttribute("open"); } },
    });
    const extra = { ...MOCK_PLAYBOOK, slug: "workshop", name: "Workshop", id: 2, language_code: "es-MX" };
    const prompt = "Book tune-ups at a bike shop";
    let created = false;
    let attempts = 0;
    const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) return Response.json({ email: "owner@example.test" });
      if (url.endsWith("/playbooks/generate")) {
        if (!attempts++) return Response.json({ detail: "Try again" }, { status: 502 });
        created = true;
        return Response.json(extra);
      }
      if (url.endsWith("/playbooks/workshop") && init?.method === "DELETE") {
        created = false;
        return Response.json(MOCK_PLAYBOOK);
      }
      if (url.endsWith("/summary")) return Response.json(MOCK_SUMMARY);
      if (url.endsWith("/playbooks")) return Response.json(created
        ? [{ ...MOCK_PLAYBOOK, is_active: false }, extra] : [MOCK_PLAYBOOK]);
      return Response.json([]);
    });
    vi.stubGlobal("fetch", mock);
    render(<VoiceDeskConsole />);
    fireEvent.click(await screen.findByText("Create Agent with AI"));
    fireEvent.change(screen.getByLabelText("Business description"), { target: { value: prompt } });
    fireEvent.click(screen.getByText("Create agent"));
    await screen.findByText("Try again");
    fireEvent.click(screen.getByText("Create agent"));
    const remove = await screen.findByText("Delete agent");
    await waitFor(() => expect(screen.getByLabelText("Language / accent code")).toHaveValue("es-MX"));
    expect(mock.mock.calls.some(([url, init]) => String(url).endsWith("/generate") &&
      init?.method === "POST" && init.body === JSON.stringify({ prompt, activate: true }))).toBe(true);
    expect(screen.getAllByText("Create Agent with AI")).toHaveLength(2);
    fireEvent.click(remove);
    fireEvent.click(screen.getByText("Cancel"));
    expect(created).toBe(true);
    fireEvent.click(remove);
    fireEvent.click(within(screen.getByRole("dialog")).getByText("Delete agent"));
    await waitFor(() => expect(screen.queryByText("Delete agent")).toBeNull());
    expect(created).toBe(false);
  });

  it("manages action notes, pins the linked call and dials the task number", async () => {
    const { requests } = liveWorkspace();
    await screen.findByText(NOTE.title);
    const board = within(screen.getByRole("region", { name: "AI Tasks & Notes" }));
    for (const value of ["1 pending", "Inform", "AI Tool", "Reception", NOTE.caller_phone, NOTE.caller_name]) {
      expect(board.getByText(value)).toBeInTheDocument();
    }
    fireEvent.click(board.getByLabelText("Jump to call " + MOCK_CALL.id));
    expect(await screen.findByText("Resume auto-follow")).toBeInTheDocument();
    fireEvent.click(board.getByText("Mark Done"));
    fireEvent.click(await board.findByText("Reopen"));
    await board.findByText("Mark Done");
    expect(requests.filter((r) => r.method === "PATCH").map((r) => r.body.status)).toEqual(["done", "pending"]);
    fireEvent.click(board.getByText("Direct Call Now"));
    await board.findByText("Outbound call initiated.");
    expect(screen.getByLabelText("Phone dialer")).toHaveTextContent("Outbound call");
    expect(requests.find((r) => r.path === "/calls/outbound")?.body).toEqual({
      to_number: NOTE.caller_phone, playbook_slug: NOTE.playbook_slug,
    });
    fireEvent.click(board.getByText("Add note"));
    fireEvent.change(board.getByLabelText("Note title"), { target: { value: "Confirm next visit" } });
    fireEvent.click(board.getByText("Save note"));
    await board.findByText("Confirm next visit");
    expect(board.getByText("Operator")).toBeInTheDocument();
    fireEvent.click(board.getByLabelText("Delete note: " + NOTE.title));
    expect(requests.some((r) => r.method === "DELETE")).toBe(false);
    fireEvent.click(board.getByText("Delete note"));
    await waitFor(() => expect(board.queryByText(NOTE.title)).toBeNull());
  });

  it("refreshes created, updated and deleted tasks over SSE", async () => {
    const live = liveWorkspace();
    await screen.findByText(NOTE.title);
    live.replaceNotes([{ ...NOTE, kind: "booking" }]);
    live.emit("task.created");
    await screen.findByText("Booked");
    live.replaceNotes([{ ...NOTE, kind: "direct_call", source: "transcript_intent" }]);
    live.emit("task.updated");
    await screen.findByText("Transcript Note");
    expect(screen.getByText("Direct Call")).toBeInTheDocument();
    live.replaceNotes([]);
    live.emit("task.deleted");
    await screen.findByText("No tasks yet");
  });

  it("delivers private whispers, handles offline calls and targets the selected leg", async () => {
    const live = liveWorkspace();
    const coach = await screen.findByLabelText("Whisper to AI");
    fireEvent.change(coach, { target: { value: "  Slow down  " } });
    fireEvent.click(screen.getByText("Send whisper"));
    await screen.findByText(/No active AI stream/);
    expect(coach).toHaveValue("  Slow down  ");
    fireEvent.click(screen.getByText("Send whisper"));
    await screen.findByText("Coaching sent privately to the AI.");
    expect(coach).toHaveValue("");
    expect(live.requests.find((r) => r.path.endsWith("/whisper"))?.body).toEqual({ message: "Slow down" });
    fireEvent.click(await screen.findByLabelText("Mute cl_a"));
    fireEvent.click(await screen.findByLabelText("Unmute cl_a"));
    await screen.findByText("Leg unmuted.");
    expect(live.requests.filter((r) => r.path.endsWith("/mute")).map((r) => r.body)).toEqual([
      { leg_id: "cl_a", on: true }, { leg_id: "cl_a", on: false },
    ]);
    live.trace.push({ id: 1, event_type: "call.mute_toggled", call_id: MOCK_CALL.id,
      created_at: NOTE.created_at, payload_json: JSON.stringify({ leg_id: "cl_b", on: true }) });
    live.emit("call.mute_toggled");
    await screen.findByLabelText("Unmute cl_b");
    const url = screen.getByLabelText("Play Audio URL");
    fireEvent.change(url, { target: { value: "http://example.test/a.wav" } });
    fireEvent.click(screen.getByText("Play audio"));
    await screen.findByText(/Enter an HTTPS/);
    expect(live.requests.some((r) => r.path.endsWith("/play"))).toBe(false);
    fireEvent.change(url, { target: { value: "https://example.test/a.wav" } });
    fireEvent.change(screen.getByLabelText("Playback destination"), { target: { value: "cl_b" } });
    fireEvent.click(screen.getByText("Play audio"));
    await screen.findByText("Audio playback requested.");
    expect(live.requests.find((r) => r.path.endsWith("/play"))?.body).toEqual({
      media_url: "https://example.test/a.wav", leg_id: "cl_b",
    });
    live.legs.pop();
    fireEvent.click(screen.getByLabelText("Refresh call legs"));
    await screen.findByText("Leg unavailable");
  });

  it("tracks the selected stream only, resets meters and respects manual pins", async () => {
    const live = liveWorkspace();
    const monitor = within(await screen.findByLabelText("Call monitor"));
    await monitor.findByText(MOCK_CALL.id);
    const level = (name: string) => screen.getByLabelText(name + " RMS").getAttribute("value");
    expect(level("Caller")).toBe("0");
    const before = live.requests.length;
    live.emit("stream.telemetry", "another", { caller_rms: 1, agent_rms: 1 });
    expect(level("Caller")).toBe("0");
    live.emit("stream.telemetry", MOCK_CALL.id, { caller_rms: 0.25, agent_rms: 1.5 });
    expect(level("Caller")).toBe("0.25");
    expect(level("Agent")).toBe("1");
    expect(live.requests).toHaveLength(before);
    live.emit("stream.closed");
    expect(level("Agent")).toBe("0");
    live.calls.push({ ...MOCK_CALL, id: "cs_new" });
    live.emit("stream.started", "cs_new");
    await waitFor(() => expect(screen.getByLabelText("Call monitor")).toHaveTextContent("cs_new"));
    fireEvent.click(screen.getByLabelText("Inspect call " + MOCK_CALL.id));
    live.calls.push({ ...MOCK_CALL, id: "cs_later" });
    live.emit("call.outbound_initiated", "cs_later");
    await screen.findByLabelText("Inspect call cs_later");
    await waitFor(() => expect(screen.getByLabelText("Call monitor")).toHaveTextContent(MOCK_CALL.id));
    fireEvent.click(screen.getByText("Resume auto-follow"));
    await waitFor(() => expect(screen.getByLabelText("Call monitor")).toHaveTextContent("cs_later"));
    expect(live.close).not.toHaveBeenCalled();
  });

  it("opens from the header, validates E.164, keeps the keypad draft across tabs and starts a call", async () => {
    const live = liveWorkspace([{ ...MOCK_CALL, status: "completed", ended_at: MOCK_CALL.started_at }]);
    await screen.findByText(NOTE.title);
    fireEvent.click(screen.getByRole("button", { name: "Dial" }));
    const pad = within(screen.getByRole("region", { name: "Phone dialer" }));
    const number = pad.getByLabelText("Destination phone number");
    fireEvent.click(pad.getByText(MOCK_CALL.from_number));
    expect(number).toHaveValue(MOCK_CALL.from_number);
    fireEvent.change(number, { target: { value: "91900000001" } });
    fireEvent.click(pad.getByText("#"));
    fireEvent.click(pad.getByText("Start Call"));
    expect(pad.getByRole("alert")).toHaveTextContent("country code");
    expect(live.requests.some((r) => r.path === "/calls/outbound")).toBe(false);
    fireEvent.click(pad.getByLabelText("Backspace"));
    fireEvent.click(pad.getByLabelText("Add country code prefix"));
    fireEvent.click(pad.getByText("2"));
    fireEvent.click(screen.getByLabelText("Appointments"));
    expect(number).toHaveValue("+919000000012");
    fireEvent.click(pad.getByText("Start Call"));
    expect(await screen.findByText("Outbound call")).toBeVisible();
    expect(live.requests.filter((r) => r.path === "/calls/outbound").map((r) => r.body))
      .toEqual([{ to_number: "+919000000012", playbook_slug: MOCK_PLAYBOOK.slug }]);
    expect(screen.getByLabelText("Phone dialer")).toHaveTextContent("Ringing");
    fireEvent.click(screen.getByText("New Call"));
    expect(screen.getByLabelText("Destination phone number")).toHaveFocus();
    fireEvent.click(screen.getByText("Back to call"));
    expect(screen.getByLabelText("Phone dialer")).toHaveTextContent("+919000000012");
  });

  it("follows calls across tabs, ticks the clock, respects dismissal and expands for a new caller", async () => {
    const live = liveWorkspace([]);
    await screen.findByText(NOTE.title);
    fireEvent.click(screen.getByLabelText("Webhooks"));
    live.calls.unshift({ ...MOCK_CALL, started_at: new Date(Date.now() - 14000).toISOString() });
    live.emit("webhook.call.answered");
    const panel = await screen.findByRole("region", { name: "Phone dialer" });
    const dock = within(panel);
    expect(panel).toHaveTextContent(MOCK_CALL.from_number);
    expect(panel).toHaveTextContent(MOCK_PLAYBOOK.name);
    const timer = dock.getByRole("timer");
    const first = timer.textContent;
    expect(first).toMatch(/^00:1[45]$/);
    await waitFor(() => expect(timer.textContent).not.toBe(first), { timeout: 2100 });
    live.emit("stream.telemetry", MOCK_CALL.id, { caller_rms: .34, agent_rms: .66 });
    expect(dock.getByLabelText("Dialer Caller RMS")).toHaveAttribute("value", "0.34");
    expect(dock.getByLabelText("Dialer Agent RMS")).toHaveAttribute("value", "0.66");
    fireEvent.click(dock.getByLabelText("Minimize dialer"));
    expect(panel).not.toBeVisible();
    live.emit("stream.started");
    fireEvent.click(screen.getByLabelText("Overview"));
    await screen.findByText(NOTE.title);
    expect(panel).not.toBeVisible();
    fireEvent.click(screen.getByText(/In Call/, { selector: ".dock-chip" }));
    expect(panel).toBeVisible();
    fireEvent.click(dock.getByLabelText("Close dialer"));
    expect(panel).not.toBeInTheDocument();
    expect(live.requests.some((r) => r.path.endsWith("/hangup"))).toBe(false);
    fireEvent.click(await screen.findByLabelText("Inspect call " + MOCK_CALL.id));
    live.calls.unshift({ ...MOCK_CALL, id: "cs_other", from_number: "+919000000045" });
    live.emit("stream.started", "cs_other");
    expect(await screen.findByLabelText("Phone dialer")).toHaveTextContent("+919000000045");
    expect(screen.getByLabelText("Call monitor")).toHaveTextContent(MOCK_CALL.id);
  });

  it("shares leg mute with the inspector and routes quick controls to the live call through hangup", async () => {
    const live = liveWorkspace();
    const panel = await screen.findByLabelText("Phone dialer");
    const dock = within(panel);
    const change = (label: string, value: string) => fireEvent.change(dock.getByLabelText(label), { target: { value } });
    change("Quick whisper to AI", "Speak slowly");
    fireEvent.click(dock.getByText("Whisper"));
    await dock.findByText(/No active AI stream/);
    fireEvent.click(dock.getByText("Whisper"));
    await dock.findByText("Private coaching sent to the AI.");
    change("Quick DTMF digits", "12#");
    fireEvent.click(dock.getByText("DTMF"));
    await dock.findByText("DTMF tones sent.");
    change("Quick mute leg", "cl_b");
    fireEvent.click(dock.getByText("Mute"));
    await dock.findByText("Selected leg muted.");
    expect(await screen.findByLabelText("Unmute cl_b")).toBeEnabled();
    fireEvent.click(dock.getByText("Unmute"));
    await dock.findByText("Selected leg unmuted.");
    fireEvent.click(dock.getByText("Forward to Human"));
    await dock.findByText("Human transfer requested.");
    fireEvent.click(dock.getByText("Hangup"));
    await dock.findByText("Ended");
    expect(dock.getByRole("timer")).toHaveTextContent("00:17");
    expect(dock.queryByText("Hangup")).toBeNull();
    expect(live.requests.filter((r) => r.method === "POST").map(({ path, body }) => [path, body])).toEqual([
      ["/calls/cs_demo_01/whisper", { message: "Speak slowly" }],
      ["/calls/cs_demo_01/whisper", { message: "Speak slowly" }],
      ["/calls/cs_demo_01/dtmf", { digits: "12#" }],
      ["/calls/cs_demo_01/mute", { leg_id: "cl_b", on: true }],
      ["/calls/cs_demo_01/mute", { leg_id: "cl_b", on: false }],
      ["/calls/cs_demo_01/transfer", { target_number: MOCK_PLAYBOOK.handoff_number, reason: "manual_operator_forward" }],
      ["/calls/cs_demo_01/hangup", {}],
    ]);
  });

  it("opens for a recovered lead", async () => {
    const live = liveWorkspace([]);
    fireEvent.click(await screen.findByText("Recover Call"));
    expect(await screen.findByLabelText("Phone dialer")).toHaveTextContent("Ringing");
    expect(live.requests.some((r) => r.path === "/leads/9/recover" && r.method === "POST")).toBe(true);
  });

  it("offers multilingual first, previews the language and saves auto on the playbook", async () => {
    const { requests } = liveWorkspace([]);
    await screen.findByText(NOTE.title);
    fireEvent.click(screen.getByLabelText("Playbook & Voice"));
    const picker = screen.getByLabelText("Language / accent code");
    const options = within(picker).getAllByRole("option");
    expect(options[0]).toHaveTextContent("Auto-detect (Multilingual)");
    expect(options.map((option) => option.getAttribute("value"))).toEqual(expect.arrayContaining([
      "auto", "en-IN", "en-US", "en-GB", "hi-IN", "ta-IN", "te-IN", "bn-IN", "mr-IN",
      "gu-IN", "kn-IN", "ml-IN", "pa-IN", "ur-IN", "es-ES", "es-MX", "fr-FR", "de-DE",
      "pt-BR", "ar-XA", "ja-JP", "ko-KR", "zh-CN",
    ]));
    const preview = within(screen.getByLabelText("Agent preview"));
    fireEvent.change(picker, { target: { value: "ta-IN" } });
    expect(preview.getByText("Tamil (India)")).toBeVisible();
    fireEvent.change(picker, { target: { value: "auto" } });
    expect(preview.getByText("Auto (Multilingual)")).toBeVisible();
    fireEvent.click(screen.getByText("Save Playbook & Voice"));
    await screen.findByText(/Voice: Aoede · Auto \(Multilingual\)/);
    expect(requests.find((r) => r.method === "PATCH")?.body.language_code).toBe("auto");
  });

  it("rejects blank or malformed custom codes and preserves a custom locale across views", async () => {
    const { requests } = liveWorkspace([]);
    await screen.findByText(NOTE.title);
    fireEvent.click(screen.getByLabelText("Playbook & Voice"));
    fireEvent.click(screen.getByText("Enter custom code"));
    const input = screen.getByLabelText("Language / accent code");
    for (const value of ["   ", "en_US", "en--IN"]) {
      fireEvent.change(input, { target: { value } });
      fireEvent.click(screen.getByText("Save Playbook & Voice"));
      expect(input).toHaveFocus();
      expect(screen.getByRole("alert")).toHaveTextContent("BCP-47");
      expect(requests.some((r) => r.method === "PATCH")).toBe(false);
    }
    fireEvent.change(input, { target: { value: "  fr-CA  " } });
    fireEvent.click(screen.getByText("Use language presets"));
    expect(screen.getByLabelText("Language / accent code")).toHaveValue("fr-CA");
    fireEvent.click(screen.getByText("Save Playbook & Voice"));
    await screen.findByText(/Voice: Aoede · .*French/);
    expect(requests.find((r) => r.method === "PATCH")?.body.language_code).toBe("fr-CA");
    fireEvent.click(screen.getByLabelText("Overview"));
    expect(screen.getByLabelText("Quick language for new calls")).toHaveValue("fr-CA");
  });

  it("quick-switches only the language for future calls and recovers from a rejected update", async () => {
    const live = liveWorkspace();
    await screen.findByText(NOTE.title);
    const picker = screen.getByLabelText("Quick language for new calls");
    fireEvent.change(picker, { target: { value: "auto" } });
    await screen.findByText("New calls will use Auto (Multilingual).");
    expect(picker).toHaveValue("auto");
    fireEvent.change(picker, { target: { value: "hi-IN" } });
    await screen.findByText("New calls will use Hindi (India).");
    expect(live.requests.filter((r) => r.method === "PATCH").map((r) => r.body)).toEqual([
      { language_code: "auto" }, { language_code: "hi-IN" },
    ]);
    live.rejectLanguageUpdate();
    fireEvent.change(picker, { target: { value: "es-ES" } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Language update failed");
    expect(picker).toBeEnabled();
    expect(picker).toHaveValue("hi-IN");
    expect(live.requests.some((r) => r.path.startsWith("/calls/") && r.method === "POST")).toBe(false);
  });

  it("filters webhook deliveries by event ID or type", () => {
    render(<WebhooksPanel receipts={[{event_id:"evt_sample",event_type:"call.answered",
      signature_valid:true,received_at:"2026-12-10T10:00:00Z"}]}/>);
    const filter = screen.getByLabelText("Find delivery");
    fireEvent.change(filter, {target:{value:"absent"}});
    expect(screen.getByText("No matching deliveries.")).toBeInTheDocument();
    fireEvent.change(filter, {target:{value:"ANSWERED"}});
    expect(screen.getByText("evt_sample")).toBeInTheDocument();
  });
});
