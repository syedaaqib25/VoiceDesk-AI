import type {
  AdminTenant, Invite, PasswordChange, RouteUpdate, Signup, TeamMember, TeamPatch, Telephony, TenantPatch,
  ActionTask,
  ActionTaskCreate,
  ActionTaskUpdate,
  CallLeg,
  Appointment,
  CallDetail,
  CallRecord,
  Lead,
  Playbook,
  PlaybookCreate,
  PlaybookGenerateRequest,
  UserProfile,
  PlaybookPatch,
  RoiSummary,
  RuntimeStatus,
  VoiceOption,
  WebhookReceipt,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const OPS_TOKEN_STORAGE_KEY = "voicedesk_ops_token";

export class OpsRequestError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

export class OpsAuthError extends Error {
  constructor(message = "Sign in to continue.") {
    super(message);
    this.name = "OpsAuthError";
  }
}

export function getOpsToken(): string {
  if (typeof window === "undefined") return "";
  try {
    return window.sessionStorage.getItem(OPS_TOKEN_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setOpsToken(token: string): void {
  if (typeof window === "undefined") return;
  try {
    const clean = token.trim();
    if (clean) {
      window.sessionStorage.setItem(OPS_TOKEN_STORAGE_KEY, clean);
    } else {
      window.sessionStorage.removeItem(OPS_TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors in restricted contexts
  }
}

// One mounted console per browser tab. Scope expires with its workspace.
let inspection = "";
export function inspectWorkspace(slug: string) {
  inspection = slug;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const isOps = path.startsWith("/api/v1/ops/");
  const secured = isOps || path.startsWith("/api/v1/admin/");
  const scope = isOps ? inspection : "";
  const token = secured ? getOpsToken() : "";
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { "X-Ops-Token": token } : {}),
      ...(scope ? { "X-Tenant-Slug": scope } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (isOps && scope !== inspection) throw new Error("Workspace changed.");
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const errBody = (await response.json()) as { detail?: unknown };
      if (typeof errBody.detail === "string") {
        message = errBody.detail;
      } else if (response.status === 422 && Array.isArray(errBody.detail)) {
        // Validation details can include raw credential inputs. Only surface the field name.
        const field = errBody.detail[0]?.loc?.at(-1);
        message = typeof field === "string" && /^[a-z_]+$/.test(field) && field !== "body"
          ? "Check the value for " + field.replaceAll("_", " ") + "."
          : "Check the supplied values and try again.";
      }
    } catch {
      // ignore non-JSON error body
    }
    if (response.status === 401) {
      if (secured && typeof window !== "undefined") {
        window.dispatchEvent(new Event("voicedesk:unauthorized"));
      }
      throw new OpsAuthError(message);
    }
    throw new OpsRequestError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function fetchMe() {
  return requestJson<UserProfile>("/api/v1/auth/me");
}

export function login(email: string, password: string) {
  return requestJson<UserProfile>("/api/v1/auth/login", {
    method: "POST", body: JSON.stringify({ email, password }),
  });
}

export function changePassword(payload: PasswordChange) {
  return requestJson<UserProfile>("/api/v1/auth/password", {
    method: "POST", body: JSON.stringify(payload),
  });
}

export function logout() {
  return requestJson<void>("/api/v1/auth/logout", { method: "POST" });
}

export function generatePlaybook(payload: PlaybookGenerateRequest) {
  return requestJson<Playbook>("/api/v1/ops/playbooks/generate", {
    method: "POST", body: JSON.stringify(payload),
  });
}

export function deletePlaybook(slug: string) {
  return requestJson<Playbook>(`/api/v1/ops/playbooks/${encodeURIComponent(slug)}`, {
    method: "DELETE",
  });
}

export function getEventsUrl(): string {
  const token = getOpsToken();
  // Native EventSource cannot send X-Tenant-Slug.
  const query = new URLSearchParams();
  if (token) query.set("token", token);
  if (inspection) query.set("tenant_slug", inspection);
  const suffix = query.size ? "?" + query.toString() : "";
  if (API_BASE) {
    return `${API_BASE}/api/v1/ops/events${suffix}`;
  }
  if (typeof window !== "undefined" && window.location.port === "3000") {
    return `${window.location.protocol}//${window.location.hostname}:8000/api/v1/ops/events${suffix}`;
  }
  return `/api/v1/ops/events${suffix}`;
}

export function fetchRuntimeStatus(): Promise<RuntimeStatus> {
  return requestJson<RuntimeStatus>("/api/v1/ops/runtime");
}

export function fetchSummary(playbookSlug?: string): Promise<RoiSummary> {
  const qs = playbookSlug ? `?playbook_slug=${encodeURIComponent(playbookSlug)}` : "";
  return requestJson<RoiSummary>(`/api/v1/ops/summary${qs}`);
}

export function fetchVoices(): Promise<VoiceOption[]> {
  return requestJson<VoiceOption[]>("/api/v1/ops/voices");
}

export function fetchPlaybooks(): Promise<Playbook[]> {
  return requestJson<Playbook[]>("/api/v1/ops/playbooks");
}

export function createPlaybook(payload: PlaybookCreate): Promise<Playbook> {
  return requestJson<Playbook>("/api/v1/ops/playbooks", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function activatePlaybook(slug: string): Promise<Playbook> {
  return requestJson<Playbook>(`/api/v1/ops/playbooks/${encodeURIComponent(slug)}/activate`, {
    method: "POST",
  });
}

export function updatePlaybook(slug: string, patch: PlaybookPatch): Promise<Playbook> {
  return requestJson<Playbook>(`/api/v1/ops/playbooks/${encodeURIComponent(slug)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export function fetchCalls(playbookSlug?: string): Promise<CallRecord[]> {
  const qs = playbookSlug ? `?playbook_slug=${encodeURIComponent(playbookSlug)}` : "";
  return requestJson<CallRecord[]>(`/api/v1/ops/calls${qs}`);
}

export function fetchCallDetail(callId: string): Promise<CallDetail> {
  return requestJson<CallDetail>(`/api/v1/ops/calls/${encodeURIComponent(callId)}`);
}

export function startOutboundCall(payload: {
  to_number: string;
  playbook_slug?: string;
  lead_id?: number;
}): Promise<CallRecord> {
  return requestJson<CallRecord>("/api/v1/ops/calls/outbound", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function transferCall(
  callId: string,
  payload: { target_number?: string; reason?: string }
): Promise<{ status: string; call_id: string; target_number: string }> {
  return requestJson(`/api/v1/ops/calls/${encodeURIComponent(callId)}/transfer`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function hangupCall(callId: string): Promise<{ status: string; call_id: string }> {
  return requestJson(`/api/v1/ops/calls/${encodeURIComponent(callId)}/hangup`, {
    method: "POST",
  });
}

export function sendDtmf(
  callId: string,
  digits: string
): Promise<{ status: string; call_id: string; digits: string }> {
  return requestJson(`/api/v1/ops/calls/${encodeURIComponent(callId)}/dtmf`, {
    method: "POST",
    body: JSON.stringify({ digits }),
  });
}

export function fetchRecordingUrl(
  callId: string
): Promise<{ call_id: string; recording_url: string }> {
  return requestJson(`/api/v1/ops/calls/${encodeURIComponent(callId)}/recording`);
}

export function fetchAvailability(
  date: string,
  playbookSlug?: string
): Promise<{ date: string; slots: string[] }> {
  const params = new URLSearchParams({ date });
  if (playbookSlug) params.set("playbook_slug", playbookSlug);
  return requestJson(`/api/v1/ops/availability?${params.toString()}`);
}

export function fetchAppointments(playbookSlug?: string): Promise<Appointment[]> {
  const qs = playbookSlug ? `?playbook_slug=${encodeURIComponent(playbookSlug)}` : "";
  return requestJson<Appointment[]>(`/api/v1/ops/appointments${qs}`);
}

export function bookAppointment(payload: {
  playbook_slug?: string;
  caller_name: string;
  caller_phone: string;
  service_type: string;
  slot_start: string;
  notes?: string;
}): Promise<Appointment> {
  return requestJson<Appointment>("/api/v1/ops/appointments", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function rescheduleAppointment(
  appointmentId: number,
  newSlotStart: string
): Promise<Appointment> {
  return requestJson<Appointment>(`/api/v1/ops/appointments/${appointmentId}/reschedule`, {
    method: "POST",
    body: JSON.stringify({ new_slot_start: newSlotStart }),
  });
}

export function cancelAppointment(appointmentId: number): Promise<Appointment> {
  return requestJson<Appointment>(`/api/v1/ops/appointments/${appointmentId}/cancel`, {
    method: "POST",
  });
}

export function fetchLeads(playbookSlug?: string): Promise<Lead[]> {
  const qs = playbookSlug ? `?playbook_slug=${encodeURIComponent(playbookSlug)}` : "";
  return requestJson<Lead[]>(`/api/v1/ops/leads${qs}`);
}

export function createLead(payload: {
  playbook_slug?: string;
  name: string;
  phone: string;
  source: "missed_call" | "after_hours" | "web_form";
  notes?: string;
}): Promise<Lead> {
  return requestJson<Lead>("/api/v1/ops/leads", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function recoverLead(leadId: number): Promise<CallRecord> {
  return requestJson<CallRecord>(`/api/v1/ops/leads/${leadId}/recover`, {
    method: "POST",
  });
}

export function fetchWebhooks(): Promise<WebhookReceipt[]> {
  return requestJson<WebhookReceipt[]>("/api/v1/ops/webhooks");
}


export function fetchTasks(playbookSlug?: string) {
  const query = new URLSearchParams({ limit: "200" });
  if (playbookSlug) query.set("playbook_slug", playbookSlug);
  return requestJson<ActionTask[]>(`/api/v1/ops/tasks?${query}`);
}

export function createTask(payload: ActionTaskCreate) {
  return requestJson<ActionTask>("/api/v1/ops/tasks", {
    method: "POST", body: JSON.stringify(payload),
  });
}

export function updateTask(id: number, patch: ActionTaskUpdate) {
  return requestJson<ActionTask>(`/api/v1/ops/tasks/${id}`, {
    method: "PATCH", body: JSON.stringify(patch),
  });
}

export function deleteTask(id: number) {
  return requestJson<{ deleted: number }>(`/api/v1/ops/tasks/${id}`, { method: "DELETE" });
}

function callPath(id: string, action: string) {
  return `/api/v1/ops/calls/${encodeURIComponent(id)}/${action}`;
}

type ControlResult = { call_id: string; status: string };

export function whisperCall(callId: string, message: string) {
  return requestJson<ControlResult>(callPath(callId, "whisper"), {
    method: "POST", body: JSON.stringify({ message }),
  });
}

export function fetchCallLegs(callId: string) {
  return requestJson<CallLeg[]>(callPath(callId, "legs"));
}

export function muteCall(callId: string, legId: string, on: boolean) {
  return requestJson<ControlResult & { on: boolean }>(callPath(callId, "mute"), {
    method: "POST", body: JSON.stringify({ leg_id: legId, on }),
  });
}

export function playCallAudio(callId: string, mediaUrl: string, legId?: string) {
  return requestJson<ControlResult & { leg_id: string | null }>(callPath(callId, "play"), {
    method: "POST", body: JSON.stringify({ media_url: mediaUrl, leg_id: legId }),
  });
}

export function signup(payload: Signup) {
  return requestJson<UserProfile>("/api/v1/auth/signup", { method: "POST", body: JSON.stringify(payload) });
}

export function fetchTeam() {
  return requestJson<TeamMember[]>("/api/v1/ops/team");
}

export function inviteMember(payload: Invite) {
  return requestJson<TeamMember>("/api/v1/ops/team", { method: "POST", body: JSON.stringify(payload) });
}

export function changeMember(id: number, patch: TeamPatch) {
  return requestJson<TeamMember>("/api/v1/ops/team/" + id, { method: "PATCH", body: JSON.stringify(patch) });
}

export function fetchTelephony() {
  return requestJson<Telephony>("/api/v1/ops/telephony");
}

export function saveTelephony(patch: RouteUpdate) {
  return requestJson<Telephony>("/api/v1/ops/telephony", { method: "PUT", body: JSON.stringify(patch) });
}

export function fetchTenants() {
  return requestJson<AdminTenant[]>("/api/v1/admin/tenants");
}

export function provisionTenant(slug: string, patch: TenantPatch) {
  const suffix = "managed_did_number" in patch ? "/telephony" : "";
  return requestJson<AdminTenant>("/api/v1/admin/tenants/" + encodeURIComponent(slug) + suffix, {
    method: "PATCH", body: JSON.stringify(patch),
  });
}
