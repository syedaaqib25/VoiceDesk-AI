import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { VoiceDeskConsole } from "@/components/VoiceDeskConsole";

const tenant = {
  id: 2, slug: "field", business_name: "Field Studio", billing_mode: "byo_frejun", industry: "Design",
  status: "active", max_concurrent_calls: 4, requested_channels: 3, monthly_minute_cap: 400,
  minutes_used_this_month: 55, managed_did_number: null, notes: "",
};
const managed = { ...tenant, id: 3, slug: "north", business_name: "North", billing_mode: "managed", status: "pending_setup" };
const members = [
  { id: 1, role: "owner", full_name: "Studio owner", email: "owner@example.test", is_active: true },
  { id: 2, role: "agent", full_name: "Desk agent", email: "agent@example.test", is_active: true },
];
const summary = {
  active_playbook_slug: "desk", active_calls: 0, total_calls: 0, appointments_booked: 0, appointments_rescheduled: 0,
  recovery_rate_pct: 0, leads_recovered: 0, missed_leads_total: 0, estimated_recovered_revenue: 0, avg_ticket_value: 50,
};
function mount(role: string, workspace = tenant, signedOut = false, live = false,
  override?: (path: string, scope: string | null, method: string) => Response | undefined) {
  const profile = { ...members[0], role: role === "platform" ? "admin" : role, is_superadmin: role === "platform", tenant: workspace };
  const stream = vi.fn();
  const close = vi.fn();
  vi.stubGlobal("EventSource", class extends EventTarget {
    constructor(url: string) { super(); stream(url); }
    close = close;
  });
  const root = "https://voice.example.test/api/v1/teler" + (workspace.billing_mode === "managed" ? "" : "/t/" + workspace.slug);
  const route = { ...workspace, active_channels: 1, flow_url: root + "/flow", webhooks_url: root + "/webhooks",
    byo_teler_api_key_configured: true, byo_teler_api_key_hint: "••••", byo_teler_webhook_secret_configured: true,
    sip_password_configured: true, sip_trunk_pin_configured: true, sip_domain: "", sip_uri: "", sip_username: "",
    sip_handoff_uri: "", sip_auth_mode: "ip_acl", sip_transport: "tls", teler_mode: "voice_app", byo_teler_from_number: "",
  };
  const requests: { path: string; method: string; scope: string | null; body: Record<string, unknown> }[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.split("?")[0].replace("/api/v1", "");
    const body = JSON.parse(String(init.body ?? "{}"));
    const method = init.method ?? "GET";
    requests.push({ path, body, method, scope: new Headers(init.headers).get("X-Tenant-Slug") });
    const response = override?.(path, new Headers(init.headers).get("X-Tenant-Slug"), method);
    if (response) return response;
    if (signedOut && path !== "/auth/signup") return Response.json({}, { status: 401 });
    if (path === "/auth/signup" || path === "/auth/me") {
      signedOut = false;
      return Response.json(profile);
    }
    const call = { id: "live", direction: "inbound", status: "in_progress", duration_seconds: 22,
      playbook_slug: "desk", started_at: "2026-12-01T00:00:00Z", ended_at: null };
    if (live && path === "/ops/calls") return Response.json([call]);
    if (live && path === "/ops/calls/live") return Response.json({ call, events: [] });
    if (path === "/ops/calls/live/transfer") return Response.json({ target_number: "sip:desk@pbx.example.test" });
    if (path === "/ops/summary") return Response.json(summary);
    if (path === "/ops/playbooks") return Response.json([{ name: "Reception", slug: "desk", is_active: true,
      handoff_number: "+12025550110", voice_name: "Aoede", language_code: "en-US", allow_human_handoff: false }]);
    if (path === "/ops/leads") return Response.json([{ id: 2, name: "Caller", status: "missed" }]);
    if (path === "/ops/tasks") return Response.json([{ id: 1, title: "Callback", status: "pending", kind: "inform",
      caller_phone: "+12025550111", target_person: "", caller_name: "", created_at: "2026-12-01T00:00:00Z" }]);
    if (path === "/ops/team") return Response.json(method === "POST" ? { ...members[1], id: 4, full_name: body.full_name } : members);
    if (path === "/ops/team/2") return Response.json({ ...members[1], ...body });
    if (path === "/ops/telephony") return Response.json(route);
    if (path === "/admin/tenants") return Response.json([tenant, managed]);
    if (path.startsWith("/admin/tenants/north")) return Response.json({ ...managed, ...body });
    return Response.json([]);
  });
  render(<VoiceDeskConsole />);
  return { requests, stream, close };
}
const field = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });
const open = async (name: string) => fireEvent.click(await screen.findByLabelText(name));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each([false, true])("creates a business with explicit plan and terms (BYO %s)", async (byo) => {
  const { requests } = mount("owner", byo ? tenant : managed, true);
  fireEvent.click(await screen.findByText("Create Business Account"));
  field("Business name", "Field Studio");
  field("Industry", "Design");
  field("Full name", "Studio owner");
  field("Email", members[0].email);
  field("Password", crypto.randomUUID());
  field("Requested channels (1–50)", "51");
  expect(screen.getByLabelText("Requested channels (1–50)")).toBeInvalid();
  field("Requested channels (1–50)", "3");
  const submit = screen.getByRole("button", { name: "Create Business Account" });
  if (byo) {
    fireEvent.click(screen.getByRole("radio", { name: /BYO-FreJun/ }));
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /FreJun KYC/ }));
  }
  fireEvent.click(submit);
  await screen.findByText("Sign Out");
  expect(requests.find((r) => r.path === "/auth/signup")).toMatchObject({ method: "POST",
    body: { billing_mode: byo ? "byo_frejun" : "managed", requested_channels: 3, byo_terms_accepted: byo,
      business_name: "Field Studio", industry: "Design", full_name: "Studio owner" } });
  if (!byo) {
    expect(screen.getByText("Pending setup")).toBeVisible();
    for (const action of ["Dial", "Create Agent with AI", "Recover Call", "Direct Call Now", "Enter a destination →"]) {
      expect(await screen.findByText(action)).toBeDisabled();
    }
  }
});

it("restricts agents to operations and bookings without privileged requests", async () => {
  const { requests } = mount("agent");
  await screen.findByText("Direct Call Now");
  const nav = within(screen.getByLabelText("Primary navigation"));
  expect(nav.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Overview", "Appointments"]);
  expect(screen.queryByText("Customize")).toBeNull();
  expect(screen.queryByLabelText("Switch active business playbook")).toBeNull();
  expect(screen.queryByText("Create Agent with AI")).toBeNull();
  expect(requests.some((r) => /runtime|webhooks|team|telephony|admin/.test(r.path))).toBe(false);
});

it("limits admins to agent management and masked, read-only telephony", async () => {
  const { requests } = mount("admin");
  await open("Team");
  await screen.findByText("Desk agent");
  expect(screen.queryByText("Studio owner")).toBeNull();
  expect(screen.getByLabelText("Member role")).toBeDisabled();
  await open("Deactivate Desk agent");
  await screen.findByLabelText("Reactivate Desk agent");
  expect(requests.find((r) => r.method === "PATCH")?.body).toEqual({ is_active: false });
  await open("Telephony & SIP");
  expect(await screen.findByLabelText("Elastic SIP Trunking")).toBeDisabled();
  expect(screen.queryByText("Save telephony")).toBeNull();
  expect(document.querySelector("input[type=password]")).toBeNull();
  expect(screen.getByLabelText("Playbook & Voice")).toBeInTheDocument();
  expect(screen.queryByLabelText("Platform Admin")).toBeNull();
});

it("protects the last active owner and lets an owner invite admins and assign roles", async () => {
  const { requests } = mount("owner");
  await open("Team");
  expect(await screen.findByLabelText("Role for Studio owner")).toBeDisabled();
  expect(screen.getByLabelText("Deactivate Studio owner")).toBeDisabled();
  field("Role for Desk agent", "admin");
  await screen.findByText("Desk agent updated.");
  expect(requests.find((r) => r.method === "PATCH")?.body).toEqual({ role: "admin" });
  field("Full name", "New member");
  field("Work email", "new@example.test");
  field("Initial password", crypto.randomUUID());
  field("Member role", "admin");
  fireEvent.click(screen.getByRole("button", { name: "Invite member" }));
  await screen.findByText("New member");
  expect(requests.find((r) => r.method === "POST")?.body.role).toBe("admin");
  expect(screen.queryByLabelText("Platform Admin")).toBeNull();
});

it("uses scoped endpoints and sends only changed SIP settings and explicit clears", async () => {
  const { requests } = mount("owner");
  await open("Telephony & SIP");
  await screen.findByText("https://voice.example.test/api/v1/teler/t/field/flow");
  expect(screen.getByText("https://voice.example.test/api/v1/teler/t/field/webhooks")).toBeVisible();
  expect(screen.getAllByText(/•••• Configured/)).toHaveLength(4);
  expect(screen.getByLabelText("FreJun API key")).toHaveValue("");
  await open("Clear Webhook secret");
  await open("Elastic SIP Trunking");
  field("SIP handoff URI", "sip:desk@pbx.example.test");
  field("Transport", "tcp");
  field("Authentication", "credentials");
  fireEvent.click(screen.getByText("Save telephony"));
  await screen.findByText("Telephony settings saved.");
  expect(requests.find((r) => r.method === "PUT")?.body).toEqual({
    byo_teler_webhook_secret: "", sip_transport: "tcp", sip_auth_mode: "credentials",
    teler_mode: "sip_trunk", sip_handoff_uri: "sip:desk@pbx.example.test",
  });
});

it("shows managed capacity and disables calling for suspended workspaces", async () => {
  mount("owner", { ...managed, status: "suspended" });
  expect(await screen.findByText("Dial")).toBeDisabled();
  await open("Telephony & SIP");
  await screen.findByText("Pending allocation");
  expect(screen.getByLabelText("Minutes this month")).toHaveAttribute("value", "55");
  expect(screen.queryByLabelText("FreJun API key")).toBeNull();
});

it("provisions and inspects as superadmin, scoping REST and events until exit", async () => {
  const { requests, stream, close } = mount("platform");
  await open("Platform Admin");
  fireEvent.click(await screen.findByText("North"));
  field("Managed DID number", "+12025550123");
  field("Workspace status", "active");
  field("Concurrent channels", "8");
  field("Monthly minute cap", "500");
  field("Founder notes", "Ready");
  fireEvent.click(screen.getByText("Save workspace"));
  await screen.findByText("North updated.");
  expect(requests.find((r) => r.method === "PATCH")).toMatchObject({ path: "/admin/tenants/north/telephony",
    body: { managed_did_number: "+12025550123", status: "active", max_concurrent_calls: 8, monthly_minute_cap: 500, notes: "Ready" } });
  fireEvent.click(screen.getByText("Inspect workspace"));
  await waitFor(() => expect(requests.some((r) => r.path === "/ops/summary" && r.scope === "north")).toBe(true));
  expect(stream).toHaveBeenLastCalledWith(expect.stringContaining("tenant_slug=north"));
  expect(close).toHaveBeenCalled();
  fireEvent.click(await screen.findByText("Exit inspection"));
  await waitFor(() => expect(stream).toHaveBeenLastCalledWith(expect.stringMatching(/events$/)));
  expect(requests.at(-1)?.scope).toBeNull();
});

it("lets the server resolve the tenant SIP target instead of overriding it with a playbook number", async () => {
  const { requests } = mount("agent", tenant, false, true);
  expect(await screen.findByLabelText("Quick transfer number")).toHaveValue("");
  expect(await screen.findByLabelText("Forward call to human number")).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Forward" }));
  await screen.findByText("Call forwarded to sip:desk@pbx.example.test");
  expect(requests.find((r) => r.path.endsWith("/transfer"))?.body).toEqual({ reason: "manual_operator_forward" });
});

it("keeps the session on a password mismatch and closes the form after rotation", async () => {
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value() { this.setAttribute("open", ""); } },
    close: { configurable: true, value() { this.removeAttribute("open"); } },
  });
  let mismatch = true;
  const { requests } = mount("agent", tenant, false, false, path => {
    if (path === "/auth/password") return mismatch
      ? Response.json({ detail: "Current password is incorrect." }, { status: 401 })
      : Response.json(members[1]);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Change Password" }));
  const current = crypto.randomUUID();
  const next = crypto.randomUUID();
  field("Current password", current);
  field("New password", "       x");
  expect(screen.getByLabelText("New password")).toBeInvalid();
  field("New password", next);
  fireEvent.click(screen.getByText("Update password"));
  await screen.findByText("Current password is incorrect.");
  expect(screen.getByText("Sign Out")).toBeVisible();
  mismatch = false;
  fireEvent.click(screen.getByText("Update password"));
  await screen.findByText(/Password changed/);
  expect(screen.queryByLabelText("New password")).toBeNull();
  expect(requests.filter(r => r.path === "/auth/password")).toEqual(Array(2).fill({
    path: "/auth/password", scope: null, method: "POST", body: { current_password: current, new_password: next },
  }));
  fireEvent.click(screen.getByText("Done"));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it.each(["admin", "owner"])("offers resets only for eligible %s targets", async role => {
  const manager = { ...members[1], id: 3, full_name: "Studio admin", role: "admin" };
  const target = role === "owner" ? manager : members[1];
  const { requests } = mount(role, tenant, false, false, path => {
    if (path === "/ops/team") return Response.json([...members, manager]);
    if (path === "/ops/team/" + target.id) return Response.json(target);
  });
  await screen.findByText("Change Password");
  await open("Team");
  await screen.findByText("Desk agent");
  expect(screen.queryByLabelText("Reset password for Studio owner")).toBeNull();
  if (role === "admin") expect(screen.queryByLabelText("Reset password for Studio admin")).toBeNull();
  await open("Reset password for " + target.full_name);
  const password = crypto.randomUUID();
  field("New password for " + target.full_name, password);
  fireEvent.click(screen.getByText("Confirm reset"));
  await screen.findByText(/All previous sessions ended/);
  expect(screen.queryByText("Confirm reset")).toBeNull();
  expect(requests.find(r => r.method === "PATCH")).toMatchObject({
    path: "/ops/team/" + target.id, body: { password },
  });
});

it.each([true, false])("reports production vault readiness before saving secrets (%s)", async configured => {
  const workspace = { ...tenant, environment: "production", vault_key_configured: configured };
  mount("owner", workspace);
  await open("Telephony & SIP");
  await screen.findByText("FreJun credentials");
  expect(!!screen.queryByText(/APP_ENCRYPTION_KEY/)).toBe(!configured);
  expect(!!screen.queryByLabelText("FreJun API key")).toBe(configured);
  expect(screen.getByLabelText("Caller number")).toBeEnabled();
});

it("validates and formats FAQ drafts locally and counts Unicode characters", async () => {
  const { requests } = mount("owner", tenant, false, false, path => {
    if (path === "/ops/playbooks") return Response.json([{
      name: "Reception", slug: "desk", is_active: true, business_name: "Studio", currency: "INR",
      greeting: "Hello", system_prompt: "Book visits", faq_json: "{}", open_hour: 9, close_hour: 16,
      slot_minutes: 30, voice_name: "Aoede", avg_ticket_value: 10, language_code: "en-US",
      allow_human_handoff: false, handoff_number: "",
    }]);
  });
  await open("Playbook & Voice");
  await screen.findByText("5/500");
  field("Opening greeting", "Hello 🙌");
  field("System instructions & personality", "a".repeat(4001));
  expect(screen.getByText("7/500")).toBeVisible();
  expect(screen.getByText("4001/4000")).toBeVisible();
  const save = screen.getByText("Save Playbook & Voice");
  expect(save).toBeDisabled();
  field("System instructions & personality", "a".repeat(4000));
  const label = "Business FAQ & pricing JSON";
  field(label, "{");
  expect(screen.getByText(/Invalid JSON/)).toBeVisible();
  expect(screen.getByText("Format JSON")).toBeDisabled();
  field(label, "true");
  expect(screen.getByText(/Use a JSON object or array/)).toBeVisible();
  expect(save).toBeDisabled();
  field(label, '{"price":50}');
  fireEvent.click(screen.getByText("Format JSON"));
  expect(screen.getByLabelText(label)).toHaveValue('{\n  "price": 50\n}');
  expect(screen.getByText("Valid JSON")).toBeVisible();
  expect(save).toBeEnabled();
  expect(requests.every(r => r.method === "GET")).toBe(true);
});

it("filters both lists and exports only matching workspace rows as quoted spreadsheet text", async () => {
  const downloads: Blob[] = [];
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL(blob: Blob) { downloads.push(blob); return "blob:fixture"; }
    static revokeObjectURL() {}
  });
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const read = (blob: Blob) => new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsText(blob);
  });
  const call = { id: "=desk", direction: "outbound", status: "completed", from_number: "+12025550110",
    to_number: "+12025550116", outcome: 'said "yes", twice', duration_seconds: 9, recording_url: "private" };
  const lead = { id: 4, name: " @desk", phone: "+12025550111", source: "after_hours", status: "pending",
    notes: "\tline one\r\nline two", last_call_id: "-1+1", playbook_slug: "\rtest" };
  try {
    mount("platform", tenant, false, false, (path, scope) => {
      if (path === "/ops/calls") return Response.json(scope ? [{ ...call, id: "north-only" }] :
        [call, { ...call, id: "other", direction: "inbound", status: "failed", to_number: "" }]);
      if (path === "/ops/calls/=desk" || path === "/ops/calls/%3Ddesk") return Response.json({ call, events: [] });
      if (path === "/ops/leads") return Response.json([lead,
        { ...lead, id: 6, name: "Unrelated", status: "lost", source: "web_form", phone: "" }]);
    });
    await screen.findByLabelText("Inspect call other");
    expect(screen.queryByText("Change Password")).toBeNull();
    for (const term of ["DESK", "50116", "Outbound", "completed"]) {
      field("Search call sessions", term);
      expect(screen.getByLabelText("Inspect call =desk")).toBeVisible();
      expect(screen.queryByLabelText("Inspect call other")).toBeNull();
    }
    for (const term of ["@DESK", "50111", "after hours", "pending"]) {
      field("Search leads", term);
      expect(screen.getByText("@desk")).toBeVisible();
      expect(screen.queryByText("Unrelated")).toBeNull();
    }
    await open("Export CSV for call sessions");
    await open("Export CSV for leads");
    expect(click).toHaveBeenCalledTimes(2);
    const [calls, leads] = await Promise.all(downloads.map(read));
    expect(calls).toContain("\r\n\"'=desk\",\"outbound\",\"'+12025550110\",\"'+12025550116\"");
    expect(calls).toContain('"said ""yes"", twice"');
    expect(calls).not.toMatch(/other|private/);
    expect(leads).toContain("\"' @desk\"");
    expect(leads).toContain("\"'-1+1\"");
    expect(leads).toContain("\"'\rtest\"");
    expect(leads).toContain("\"'\tline one\r\nline two\"\r\n");
    expect(leads).not.toContain("Unrelated");
    field("Search leads", "none");
    expect(screen.getByLabelText("Export CSV for leads")).toBeDisabled();
    await open("Platform Admin");
    fireEvent.click(await screen.findByText("North"));
    fireEvent.click(screen.getByText("Inspect workspace"));
    await screen.findByLabelText("Inspect call north-only");
    expect(screen.getByLabelText("Search call sessions")).toHaveValue("");
    await open("Export CSV for call sessions");
    const inspected = await read(downloads[2]);
    expect(inspected).toContain("north-only");
    expect(inspected).not.toContain("=desk");
  } finally {
    click.mockRestore();
  }
});
