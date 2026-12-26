"use client";

import {
  Activity,
  Building2,
  Users,
  Calendar,
  Download,
  Search,
  PhoneForwarded,
  RefreshCw,
  ShieldCheck,
  Sliders,
} from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { DialButton, DialerDock, type DockState } from "@/components/DialerDock";
import { languageLabel } from "@/lib/languages";
import { useCallLegs } from "@/components/LiveCallControls";
import { ActionTasksPanel } from "@/components/ActionTasksPanel";
import { AgentDialog, CreateAgentButton } from "@/components/AgentDialog";
import { SessionGate } from "@/components/SignIn";
import { AppointmentsPanel } from "@/components/AppointmentsPanel";
import { BrandMark } from "@/components/BrandMark";
import { CallInspectorRail } from "@/components/CallInspectorRail";
import { KpiStrip } from "@/components/KpiStrip";
import { PlaybookVoicePanel } from "@/components/PlaybookVoicePanel";
import { VoicePipeline } from "@/components/VoicePipeline";
import { TeamPanel } from "@/components/TeamPanel";
import { TelephonyPanel } from "@/components/TelephonyPanel";
import { AdminTenantsPanel } from "@/components/AdminTenantsPanel";
import { WebhooksPanel } from "@/components/WebhooksPanel";
import {
  activatePlaybook,
  changePassword,
  createLead,
  fetchAppointments,
  fetchCallDetail,
  fetchCalls,
  fetchLeads,
  fetchMe,
  fetchTelephony,
  fetchPlaybooks,
  fetchRuntimeStatus,
  fetchSummary,
  fetchVoices,
  fetchWebhooks,
  getEventsUrl,
  inspectWorkspace,
  logout,
  recoverLead,
} from "@/lib/api";
import type {
  Appointment,
  CallDetail,
  CallRecord,
  Lead,
  Playbook,
  RoiSummary,
  RuntimeStatus,
  VoiceOption,
  WebhookReceipt,
  Tenant,
  UserProfile,
} from "@/lib/types";

type NavTab = "overview" | "appointments" | "playbook" | "webhooks" | "team" | "telephony" | "admin";

export function VoiceDeskConsole() {
  return <SessionGate>{(identity, profile, lock) =>
    <ConsoleSession identity={identity} profile={profile} lock={lock} />}
  </SessionGate>;
}

interface SessionProps {
  identity: string;
  profile: UserProfile | null;
  lock: () => void;
}

function PasswordDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await changePassword({
        current_password: String(fields.get("current_password")),
        new_password: String(fields.get("new_password")),
      });
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update your password.");
    } finally {
      setBusy(false);
    }
  }

  return <dialog ref={dialog} className="agent-dialog password-dialog" aria-labelledby="password-title"
    onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}>
    <form className="operator-form" onSubmit={submit}>
      <div>
        <h2 id="password-title">Change Password</h2>
        {done ? <p role="status">Password changed. All other sessions ended.</p> :
          <p>Use at least 8 non-space characters. Other devices will be signed out.</p>}
      </div>
      {!done && <>
        <label>Current password
          <input type="password" name="current_password" autoComplete="current-password" required disabled={busy} />
        </label>
        <label>New password
          <input type="password" name="new_password" autoComplete="new-password" required disabled={busy}
            pattern="(?:\s*\S){8,}\s*" minLength={8} maxLength={256} />
        </label>
        {error && <p role="alert">{error}</p>}
      </>}
      <div className="dialog-actions">
        <button className="agent-action" type="button" onClick={onClose} disabled={busy}>{done ? "Done" : "Cancel"}</button>
        {!done && <button className="agent-action primary" disabled={busy}>{busy ? "Saving…" : "Update password"}</button>}
      </div>
    </form>
  </dialog>;
}

const callColumns = ["id", "direction", "from_number", "to_number", "status", "duration_seconds",
  "started_at", "ended_at", "outcome", "playbook_slug"] as const;
const leadColumns = ["id", "name", "phone", "source", "status", "last_call_id", "created_at",
  "updated_at", "playbook_slug", "notes"] as const;

function csvCell(value: unknown) {
  const text = String(value ?? "");
  // Quote delimiters and mark formula-like values (including E.164 numbers) as text.
  const prefix = /^\s*[=+\-@\t\r\n＝＋－＠]/u.test(text) ? "'" : "";
  return '"' + prefix + text.replaceAll('"', '""') + '"';
}

function downloadCsv<T>(name: string, columns: readonly (keyof T & string)[], rows: T[]) {
  const lines = [columns.join(","), ...rows.map(row => columns.map(key => csvCell(row[key])).join(","))];
  const url = URL.createObjectURL(new Blob([lines.join("\r\n") + "\r\n"], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function matches(query: string, fields: (string | number | null)[]) {
  const normalize = (value: string) => value.toLowerCase().replaceAll("_", " ");
  const term = normalize(query.trim());
  return !term || fields.some(value => normalize(String(value ?? "")).includes(term));
}

function LedgerTools({ label, hint, query, onQuery, count, onExport }: {
  label: string;
  hint: string;
  query: string;
  onQuery: (value: string) => void;
  count: number;
  onExport: () => void;
}) {
  return <div className="ledger-tools">
    <label>
      <Search size={15} aria-hidden="true" />
      <input type="search" aria-label={"Search " + label} placeholder={hint}
        autoComplete="off" value={query} onChange={(event) => onQuery(event.target.value)} />
    </label>
    <button type="button" className="desk-btn" disabled={!count} onClick={onExport}
      aria-label={"Export CSV for " + label} title={"Export " + count + " matching rows"}>
      <Download size={15} aria-hidden="true" /> Export CSV
    </button>
  </div>;
}

function ConsoleSession(props: SessionProps) {
  const [inspecting, setInspecting] = useState<Tenant | null>(null);
  const [home, setHome] = useState(props.profile?.tenant);
  const platform = props.profile?.is_superadmin === true || (!props.profile && props.identity === "Operator token");
  const scope = platform ? inspecting?.slug ?? "" : "";
  useLayoutEffect(() => {
    inspectWorkspace(scope);
    return () => inspectWorkspace("");
  }, [scope]);

  // A token session has no /auth/me profile. Only the default route identifies its home.
  useEffect(() => {
    if (props.profile || !platform || scope) return;
    let current = true;
    void fetchTelephony().then((route) => {
      if (current) setHome(route);
    }).catch(() => {
      // The console still exposes connection and authentication errors.
    });
    return () => { current = false; };
  }, [props.profile, platform, scope]);

  return <Workspace key={scope} {...props} platform={platform}
    tenant={inspecting ?? home} inspecting={!!scope}
    inspect={setInspecting} updateTenant={(row) => {
      if (row.slug === home?.slug) setHome(row);
      if (row.slug === inspecting?.slug) setInspecting(row);
    }} />;
}

function useCallDetail(selectedCallId: string | null, traceRevision: number) {
  const [selectedDetail, setSelectedDetail] = useState<CallDetail | null>(null);
  const [traceError, setTraceError] = useState("");
  useEffect(() => {
    let current = true;
    setTraceError("");
    if (!selectedCallId) {
      setSelectedDetail(null);
      return;
    }
    void fetchCallDetail(selectedCallId).then((detail) => {
      if (current) setSelectedDetail(detail);
    }).catch(() => {
      if (current) {
        setSelectedDetail(null);
        setTraceError("Could not load the selected call.");
      }
    });
    return () => { current = false; };
  }, [selectedCallId, traceRevision]);

  return { detail: selectedDetail?.call?.id === selectedCallId ? selectedDetail : null, traceError };
}

function Workspace({ identity, profile, lock, tenant, platform, inspecting, inspect, updateTenant }: SessionProps & {
  tenant?: Tenant;
  platform: boolean;
  inspecting: boolean;
  inspect: (tenant: Tenant | null) => void;
  updateTenant: (tenant: Tenant) => void;
}) {
  const owner = platform || profile?.role === "owner";
  const manager = owner || profile?.role === "admin";
  // Sandbox and pre-tenant sessions retain the original operations and webhook views.
  const canEdit = manager || (!tenant && !profile?.role);
  const blocked = !!tenant && tenant.status !== "active";
  const [tab, setTab] = useState<NavTab>("overview");
  const settings = tab === "team" || tab === "telephony" || tab === "admin";
  const [summary, setSummary] = useState<RoiSummary | null>(null);
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null);
  const [playbooks, setPlaybooks] = useState<Playbook[]>([]);
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [calls, setCalls] = useState<CallRecord[]>([]);
  const [pinned, setPinned] = useState<string | null>(null);
  const [preferred, setPreferred] = useState<string | null>(null);
  const [source, setSource] = useState<EventSource | null>(null);
  const [taskRevision, setTaskRevision] = useState(0);
  const [traceRevision, setTraceRevision] = useState(0);
  const refreshId = useRef(0);
  const playbookScope = useRef("");
  const liveCalls = calls.filter((c) => !c.ended_at && ["initiated", "ringing", "in_progress", "answered"].includes(c.status));
  const liveCall = liveCalls.find((c) => c.id === preferred) ?? liveCalls[0] ?? null;
  const autoCallId = liveCall?.id ?? calls[0]?.id ?? null;
  const selectedCallId = pinned ?? autoCallId;
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [webhooks, setWebhooks] = useState<WebhookReceipt[]>([]);

  const { detail: selectedDetail, traceError } = useCallDetail(selectedCallId, traceRevision);
  // A pinned inspector must never redirect the floating phone's controls.
  const other = useCallDetail(liveCall && liveCall.id !== selectedCallId ? liveCall.id : null, traceRevision);
  const legControls = useCallLegs(liveCall, liveCall?.id === selectedCallId ? selectedDetail : other.detail);
  const [dock, setDock] = useState<DockState>("closed");
  const [dockId, setDockId] = useState<string | null>(null);
  const dockCall = liveCall ?? calls.find((c) => c.id === dockId) ?? null;
  const liveId = liveCall?.id;
  useEffect(() => {
    if (liveId) {
      setDockId(liveId);
      setDock("open");
    }
  }, [liveId]);

  function changeDock(state: DockState) {
    setDock(state);
    if (state === "closed") {
      setDockId(null);
      document.getElementById("dial-trigger")?.focus({ preventScroll: true });
    }
  }

  const [passwordOpen, setPasswordOpen] = useState(false);
  const [callQuery, setCallQuery] = useState("");
  const [leadQuery, setLeadQuery] = useState("");
  const visibleCalls = useMemo(() => calls.filter(c =>
    matches(callQuery, [c.id, c.from_number, c.to_number, c.direction, c.status])), [calls, callQuery]);
  const visibleLeads = useMemo(() => leads.filter(l =>
    matches(leadQuery, [l.id, l.name, l.phone, l.source, l.status, l.last_call_id])), [leads, leadQuery]);
  const [leadName, setLeadName] = useState("");
  const [leadPhone, setLeadPhone] = useState("");
  const [agentDialog, setAgentDialog] = useState<Playbook | "create" | null>(null);
  const [signingOut, setSigningOut] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [editorSlug, setEditorSlug] = useState("");
  const [lastEvent, setLastEvent] = useState<{name: string; at: string} | null>(null);
  const [sseConnected, setSseConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [actionBusy, setActionBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [actionStatus, setActionStatus] = useState<string | null>(null);

  const activePlaybook = useMemo(
    () => playbooks.find((p) => p.is_active) ?? playbooks[0] ?? null,
    [playbooks]
  );

  const refreshAll = useCallback(async () => {
    const seq = ++refreshId.current;
    try {
      const [pbList, voiceList, sum, rt] = await Promise.all([
        fetchPlaybooks(),
        canEdit ? fetchVoices() : [],
        fetchSummary(),
        canEdit ? fetchRuntimeStatus().catch(() => null) : null,
      ]);
      if (seq !== refreshId.current) return;
      const slug = sum.active_playbook_slug;
      const [callList, apptList, leadList, hookList] = await Promise.all([
        fetchCalls(slug),
        fetchAppointments(slug),
        fetchLeads(slug),
        canEdit ? fetchWebhooks() : [],
      ]);
      if (seq !== refreshId.current) return;
      if (playbookScope.current && playbookScope.current !== slug) {
        setPinned(null);
        setPreferred(null);
        setCallQuery("");
        setLeadQuery("");
      }
      playbookScope.current = slug;
      setPlaybooks(pbList);
      setVoices(voiceList);
      setSummary(sum);
      if (rt && typeof rt.environment === "string") setRuntime(rt);
      setCalls(callList);
      setTaskRevision((v) => v + 1);
      setTraceRevision((v) => v + 1);
      setAppointments(apptList);
      setLeads(leadList);
      setWebhooks(hookList);
      setErrorBanner(null);

    } catch (err) {
      if (seq === refreshId.current) {
        setErrorBanner(err instanceof Error ? err.message : "Unable to reach VoiceDesk AI backend");
      }
    } finally {
      if (seq === refreshId.current) setLoading(false);
    }
  }, [canEdit]);

  useEffect(() => {
    const generation = refreshId;
    void refreshAll();
    return () => { generation.current++; };
  }, [refreshAll]);

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const events = new EventSource(getEventsUrl(), { withCredentials: true });
    setSource(events);
    let connectedOnce = false;
    events.addEventListener("ready", () => {
      setSseConnected(true);
      if (connectedOnce) void refreshAll();
      connectedOnce = true;
    });
    events.onmessage = () => { void refreshAll(); };
    const arrivals = ["stream.started", "call.outbound_initiated", "webhook.call.initiated", "webhook.call.answered"];
    const trace = ["caller_transcript", "agent_transcript", "tool.result",
      "operator.whisper", "call.play_requested", "call.mute_toggled", "webhook.recording.completed"];
    const reloadTypes = [
      ...arrivals, ...trace, "stream.closed", "call.transferred", "call.hangup_requested",
      "appointment.booked", "appointment.rescheduled", "appointment.cancelled", "lead.created",
      "playbook.created", "playbook.deleted", "playbook.activated", "playbook.updated",
      "webhook.call.completed", "webhook.call.failed", "webhook.call.no_answer", "webhook.call.busy",
      "task.created", "task.updated", "task.deleted",
    ];
    for (const name of reloadTypes) {
      events.addEventListener(name, (event) => {
        setLastEvent({ name, at: new Date().toISOString() });
        if (arrivals.includes(name)) {
          try {
            const { call_id } = JSON.parse((event as MessageEvent).data);
            setPreferred(typeof call_id === "string" ? call_id : null);
          } catch { setPreferred(null); }
        }
        if (trace.includes(name)) {
          setTraceRevision((v) => v + 1);
        } else if (name === "task.updated" || name === "task.deleted") {
          setTaskRevision((v) => v + 1);
        } else {
          void refreshAll();
        }
      });
    }
    events.onerror = () => {
      setSseConnected(false);
      void fetchSummary().catch(() => undefined);
    };
    return () => events.close();
  }, [refreshAll]);

  async function refreshWorkspace() {
    try {
      if (inspecting || (platform && !profile)) updateTenant(await fetchTelephony());
      else if (profile?.tenant) updateTenant((await fetchMe()).tenant);
      await refreshAll();
    } catch {
      setErrorBanner("Could not refresh the workspace. Try again.");
    }
  }

  function handleSelectCall(callId: string) {
    setPinned(callId);
    setTraceRevision((v) => v + 1);
    document.getElementById("call-monitor")?.focus();
  }

  function followDial(call: CallRecord) {
    setPreferred(call.id);
    setCalls((rows) => [call, ...rows.filter((row) => row.id !== call.id)]);
    setDockId(call.id);
    setDock("open");
    void refreshAll();
  }

  async function signOut() {
    setSigningOut(true);
    try {
      await logout();
      lock();
    } catch {
      setErrorBanner("Sign out failed. Check your connection and try again.");
      setSigningOut(false);
    }
  }

  async function switchAgent(slug: string) {
    setSwitching(true);
    try {
      await activatePlaybook(slug);
      setEditorSlug(slug);
      await refreshAll();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Unable to switch agents.");
    } finally {
      setSwitching(false);
    }
  }

  function agentSaved(result: Playbook, deleted: boolean) {
    setAgentDialog(null);
    setEditorSlug(result.slug);
    setActionStatus(deleted ? `Agent deleted. ${result.name} is active.`
      : `${result.name} created${result.is_active ? " and activated" : ""}. Review the playbook and booking rules.`);
    setTab("playbook");
    void refreshAll();
  }

  async function handleAddLead(e: React.FormEvent) {
    e.preventDefault();
    if (!leadName.trim() || !leadPhone.trim()) return;
    setActionBusy(true);
    setErrorBanner(null);
    try {
      await createLead({
        playbook_slug: activePlaybook?.slug,
        name: leadName.trim(),
        phone: leadPhone.trim(),
        source: "missed_call",
      });
      setLeadName("");
      setLeadPhone("");
      await refreshAll();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to log missed-call lead");
    } finally {
      setActionBusy(false);
    }
  }

  const navItems: Array<{
    id: NavTab;
    label: string;
    shortLabel: string;
    icon: typeof Activity;
  }> = [
    { id: "overview", label: "Overview", shortLabel: manager ? "Ops" : "Overview", icon: Activity },
    { id: "appointments", label: "Appointments", shortLabel: "Slots", icon: Calendar },
  ];
  if (canEdit) navItems.push({ id: "playbook", label: "Playbook & Voice", shortLabel: "Voice", icon: Sliders });
  if (manager) {
    navItems.push({ id: "team", label: "Team", shortLabel: "Team", icon: Users },
      { id: "telephony", label: "Telephony & SIP", shortLabel: "Phone", icon: ShieldCheck });
  } else if (canEdit) {
    navItems.push({ id: "webhooks", label: "Webhooks", shortLabel: "Webhooks", icon: ShieldCheck });
  }
  if (platform) navItems.push({ id: "admin", label: "Platform Admin", shortLabel: "Admin", icon: Building2 });

  return (
    <div className="min-h-screen flex bg-[var(--surface-base)] text-[var(--text-primary)] pb-16 md:pb-0">
      <a className="skip-link" href="#workspace">Skip to workspace</a>
      {/* Desktop Icon Rail */}
      <nav
        aria-label="Primary navigation"
        className="workspace-nav"
      >
        <div className="flex items-center justify-center w-9 h-9">
          <BrandMark /><span className="nav-wordmark">VoiceDesk AI</span>
        </div>
        <div className="w-5 border-t border-[var(--border-subtle)]" />
        <div className="flex flex-col gap-2 w-full">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-label={item.label}
                aria-current={active ? "page" : undefined}
                title={item.label}
                onClick={() => setTab(item.id)}
              >
                <Icon className="w-[18px] h-[18px]" strokeWidth={1.5} aria-hidden="true" /><span className="nav-label">{item.label}</span>
              </button>
            );
          })}
        </div>
      </nav>

      {/* Main Content */}
      <main id="workspace" className="workspace">
        <header className="operator-bar">
          <div className="workspace-brand">
            <span className="mobile-mark"><BrandMark /> VoiceDesk AI</span>
            <span className="environment-name">Live Ops Console</span>
            {runtime && (
              <button type="button" className="runtime-link" data-ready={runtime.ready_for_calls}
                onClick={() => setTab(manager ? "telephony" : "webhooks")}>
                {runtime.environment} · {runtime.ready_for_calls ? "ready" : "setup"}
              </button>
            )}
          </div>
          <div className="operator-identity">
            <span title={identity}>{identity}</span>
            {profile && !platform && <button type="button" aria-haspopup="dialog"
              onClick={() => setPasswordOpen(true)}>Change Password</button>}
            <button type="button" onClick={signOut} disabled={signingOut}>
              {signingOut ? "Signing out…" : "Sign Out"}
            </button>
          </div>
        </header>
        {passwordOpen && <PasswordDialog onClose={() => setPasswordOpen(false)} />}
        {inspecting && <div className="inspection">
          <span>Inspecting <strong>{tenant?.business_name}</strong> · {tenant?.slug}</span>
          <button type="button" className="desk-btn" onClick={() => inspect(null)}>Exit inspection</button>
        </div>}
        {blocked && <div role="status" className="setup-notice">
          <strong>{tenant.status === "pending_setup" ? "Pending setup" : "Workspace suspended"}</strong>
          {tenant.status === "pending_setup" ? "We’re provisioning your FreJun number and channels." : "Contact the platform team to restore service."}
          {" "}Outbound calls, lead recovery and AI generation are paused.
        </div>}
        <div className="console-heading">
          <div className="flex items-center gap-3">
            <div className="min-w-0">
              <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">
                {navItems.find((item) => item.id === tab)?.label}
              </h1>
              <p className="text-[13px] text-[var(--text-secondary)] mt-0.5">
                {tenant ? tenant.business_name + " · " + (platform ? "Platform admin" : profile?.role) : activePlaybook
                  ? `${activePlaybook.business_name} · Voice: ${activePlaybook.voice_name} · ${languageLabel(activePlaybook.language_code)}`
                  : "FreJun Teler · Gemini Live"}
              </p>
            </div>
          </div>

          {!settings && <div className="agent-controls">
            {canEdit && playbooks.length > 0 && (
              <select
                aria-label="Switch active business playbook"
                value={activePlaybook?.slug ?? ""}
                onChange={(e) => void switchAgent(e.target.value)}
                disabled={switching}
                className="h-9 px-2.5 text-[13px] bg-[var(--surface-panel)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
              >
                {playbooks.map((pb) => (
                  <option key={pb.slug} value={pb.slug}>
                    {pb.name}
                  </option>
                ))}
              </select>
            )}

            <DialButton disabled={blocked && !liveCall} call={liveCall} state={dock} onOpen={() => changeDock("open")} />
            {canEdit && <>
            <CreateAgentButton disabled={blocked} onClick={() => setAgentDialog("create")} />
            <button
              type="button"
              onClick={() => setTab("playbook")}
              className="h-9 px-3 text-[13px] font-medium rounded border border-[var(--border-strong)] bg-[var(--surface-panel)] hover:border-[var(--text-secondary)] text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            >
              Configure Business
            </button></>}

            <button
              type="button"
              aria-label="Refresh console data"
              onClick={() => void refreshWorkspace()}
              className="h-9 w-9 inline-flex items-center justify-center rounded border border-[var(--border-strong)] bg-[var(--surface-panel)] hover:border-[var(--text-secondary)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>}
        </div>

        {canEdit && agentDialog && (!blocked || agentDialog !== "create") && (
          <AgentDialog target={agentDialog} onClose={() => setAgentDialog(null)} onSuccess={agentSaved} />
        )}

        {errorBanner && (
          <div
            role="alert"
            className="text-[13px] px-3 py-2.5 rounded border flex items-center justify-between gap-2"
            style={{
              borderColor: "var(--status-danger)",
              backgroundColor: "var(--pill-danger-bg)",
              color: "var(--status-danger)",
            }}
          >
            <span>{errorBanner}</span>
            <button
              type="button"
              onClick={() => void refreshWorkspace()}
              className="underline font-medium shrink-0"
            >
              Retry
            </button>
          </div>
        )}

        {!settings && actionStatus && (
          <div
            role="status"
            className="text-[13px] px-3 py-2 rounded border"
            style={{
              borderColor: "var(--status-success)",
              backgroundColor: "var(--pill-success-bg)",
              color: "var(--status-success)",
            }}
          >
            {actionStatus}
          </div>
        )}

        {!settings && (loading && !summary ? (
          <div role="status" aria-label="Loading workspace metrics" className="metric-strip">
            {[1, 2, 3, 4].map((slot) => (
              <div
                key={slot}
                className="metric-skeleton"
              />
            ))}
          </div>
        ) : (
          <KpiStrip summary={summary} sseConnected={sseConnected} />
        ))}

        {tab === "team" && manager && <TeamPanel owner={owner} />}
        {tab === "telephony" && manager && <>
          <TelephonyPanel owner={owner} runtime={runtime} onSaved={(route) => { updateTenant(route); void refreshAll(); }} />
          <WebhooksPanel receipts={webhooks} runtime={runtime} hideEndpoints />
        </>}
        {tab === "admin" && platform && <AdminTenantsPanel onInspect={inspect} onSaved={updateTenant} />}

        {!loading && tab === "overview" && (
          <div className="ops-columns">
            <div className="ops-stack">
              {summary?.active_playbook_slug && (
                <ActionTasksPanel key={summary.active_playbook_slug} slug={summary.active_playbook_slug}
                  blocked={blocked} revision={taskRevision} onInspect={handleSelectCall} onDial={followDial} />
              )}
              <VoicePipeline source={source} connected={sseConnected} lastEvent={lastEvent}
                callId={liveCalls.some((c) => c.id === selectedCallId) ? selectedCallId : null} />
              {/* Calls Ledger */}
              <section className="ops-panel call-ledger">
                <div className="ledger-heading">
                  <h2>Call Sessions <span className="row-count" aria-live="polite">{visibleCalls.length}</span></h2>
                  <LedgerTools label="call sessions" hint="ID, phone, direction or status…" query={callQuery}
                    onQuery={setCallQuery} count={visibleCalls.length}
                    onExport={() => downloadCsv("calls", callColumns, visibleCalls)} />
                </div>
                {calls.length === 0 ? (
                  <div className="p-4 text-[13px] leading-relaxed text-[var(--text-secondary)]">
                    <strong className="empty-title">No calls recorded yet</strong>
                    Start a call or connect your FreJun number to see sessions here.
                    <button type="button" disabled={blocked} className="text-action" onClick={() => changeDock("open")}>Enter a destination →</button>
                  </div>
                ) : !visibleCalls.length ? (
                  <p role="status" className="ledger-empty">No calls match your search.</p>
                ) : (
                  <div className="ledger-scroll">
                    <table className="ledger-table" aria-label="Call sessions">
                      <thead>
                        <tr className="text-xs text-[var(--text-muted)] border-b border-[var(--border-subtle)]">
                          <th className="py-2.5 px-4 font-normal">Call ID</th>
                          <th className="py-2.5 px-4 font-normal">Direction</th>
                          <th className="py-2.5 px-4 font-normal">Caller / Target</th>
                          <th className="py-2.5 px-4 font-normal">Status</th>
                          <th className="py-2.5 px-4 font-normal text-right">Duration</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-subtle)]">
                        {visibleCalls.map((c) => {
                          const selected = c.id === selectedCallId;
                          return (
                            <tr
                              key={c.id}
                              onClick={() => void handleSelectCall(c.id)}
                              data-selected={selected}
                            >
                              <td>
                                <button type="button" className="session-link font-mono" title={c.id}
                                  aria-label={`Inspect call ${c.id}`} aria-pressed={selected}
                                  onClick={(e) => { e.stopPropagation(); handleSelectCall(c.id); }}>
                                  {c.id}
                                </button>
                              </td>
                              <td>{c.direction}</td>
                              <td className="font-mono">
                                {(c.direction === "inbound" ? c.from_number : c.to_number) || "—"}
                              </td>
                              <td><span className="call-state" data-status={c.status}>{c.status.replaceAll("_", " ")}</span></td>
                              <td className="font-mono text-right">{c.duration_seconds}s</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

            </div>

            <div className="monitor-column" id="call-monitor" tabIndex={-1}>
              {traceError && <p role="alert" className="desk-feedback">{traceError}
                <button className="underline ml-2" onClick={() => setTraceRevision((v) => v + 1)}>Retry call</button>
              </p>}
              {selectedCallId && !traceError && selectedDetail?.call?.id !== selectedCallId &&
                <p role="status" className="desk-feedback">Loading call…</p>}
              <CallInspectorRail
                key={selectedCallId ?? "no-call"}
                legControls={legControls}
                pinned={pinned !== null}
                onPin={() => setPinned(selectedCallId)}
                onResume={() => setPinned(null)}
                onTraceChange={() => setTraceRevision((v) => v + 1)}
                voices={voices}
                detail={selectedDetail}
                activePlaybook={activePlaybook}
                onActionComplete={refreshAll}
                onOpenPlaybookTab={canEdit ? () => setTab("playbook") : undefined}
                useRouteDefault={!!tenant || platform}
              />
            </div>

            {/* Missed-Call Leads Queue */}
            <section className="ops-panel recovery-queue">
              <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-medium text-[var(--text-primary)]">
                  Missed-Call Recovery Queue <span className="row-count" aria-live="polite">{visibleLeads.length}</span>
                </h2>
                <LedgerTools label="leads" hint="Name, phone, source or status…" query={leadQuery}
                  onQuery={setLeadQuery} count={visibleLeads.length}
                  onExport={() => downloadCsv("leads", leadColumns, visibleLeads)} />
                <form onSubmit={handleAddLead} className="flex flex-wrap items-center gap-2">
                  <input
                    id="lead-name-input"
                    type="text"
                    aria-label="Lead name"
                    value={leadName}
                    onChange={(e) => setLeadName(e.target.value)}
                    placeholder="Lead name"
                    className="w-28 h-8 px-2 text-[13px] bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
                  />
                  <input
                    type="tel"
                    aria-label="Lead phone"
                    value={leadPhone}
                    onChange={(e) => setLeadPhone(e.target.value)}
                    placeholder="+91..."
                    className="w-32 h-8 px-2 text-[13px] font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
                  />
                  <button
                    type="submit"
                    disabled={actionBusy}
                    className="h-8 px-2.5 text-[13px] rounded border border-[var(--border-strong)] bg-[var(--surface-elevated)] text-[var(--text-primary)] hover:border-[var(--text-secondary)]"
                  >
                    Add Lead
                  </button>
                </form>
              </div>
              {leads.length === 0 ? (
                <div className="p-4 text-[13px] text-[var(--text-secondary)]">
                  <strong className="empty-title">No missed callers in queue</strong>
                  Missed inbound calls appear here automatically. You can also add a caller manually.
                  <button type="button" className="text-action" onClick={() => document.getElementById("lead-name-input")?.focus()}>Add a missed caller →</button>
                </div>
              ) : !visibleLeads.length ? (
                <p role="status" className="ledger-empty">No leads match your search.</p>
              ) : (
                <ul className="divide-y divide-[var(--border-subtle)]">
                  {visibleLeads.map((lead) => (
                    <li
                      key={lead.id}
                      className="px-4 py-3 flex items-center justify-between gap-3 text-[13px]"
                    >
                      <div className="min-w-0">
                        <div className="text-[var(--text-primary)] font-medium">
                          {lead.name}{" "}
                          <span className="font-mono text-[var(--text-muted)] num ml-1.5">
                            {lead.phone}
                          </span>
                        </div>
                        <div className="text-xs text-[var(--text-muted)] mt-0.5 truncate">
                          {lead.source} · {lead.status.replaceAll("_", " ")}
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={blocked || actionBusy || lead.status === "recovered"}
                        onClick={async () => {
                          setActionBusy(true);
                          setErrorBanner(null);
                          try {
                            const call = await recoverLead(lead.id);
                            followDial(call);
                            setActionStatus(`Recovery call triggered for ${lead.name}`);
                          } catch (err) {
                            setErrorBanner(
                              err instanceof Error ? err.message : "Recovery call failed"
                            );
                          } finally {
                            setActionBusy(false);
                          }
                        }}
                        className="h-8 px-3 text-[13px] rounded border border-[var(--border-strong)] bg-[var(--surface-base)] hover:border-[var(--accent-primary)] disabled:opacity-40 text-[var(--text-primary)] inline-flex items-center gap-1.5 shrink-0"
                      >
                        <PhoneForwarded className="w-3.5 h-3.5" aria-hidden="true" />
                        Recover Call
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        )}

        {tab === "appointments" && (
          <AppointmentsPanel
            appointments={appointments}
            activePlaybook={activePlaybook}
            onChanged={refreshAll}
          />
        )}

        {tab === "playbook" && canEdit && (
          <PlaybookVoicePanel
            key={editorSlug || activePlaybook?.slug}
            blocked={blocked} initialSlug={editorSlug}
            onAgentAction={setAgentDialog}
            playbooks={playbooks}
            activePlaybook={activePlaybook}
            voices={voices}
            onSaved={refreshAll}
          />
        )}

        {tab === "webhooks" && <WebhooksPanel receipts={webhooks} runtime={runtime} />}
      </main>

      {dock !== "closed" && (
        <DialerDock blocked={blocked} useRouteDefault={!!tenant || platform} key={dockCall?.id ?? activePlaybook?.slug ?? "dial"}
          call={dockCall} live={!!liveCall} calls={calls} source={source}
          playbook={activePlaybook} sandbox={runtime?.environment === "sandbox"}
          state={dock} onState={changeDock} onDial={followDial} legs={legControls}
          onChanged={refreshAll} />
      )}

      {/* Mobile Bottom Navigation */}
      <nav
        aria-label="Mobile navigation"
        className="mobile-nav fixed bottom-0 left-0 right-0 h-12 px-2 border-t border-[var(--border-subtle)] bg-[var(--surface-panel)] grid"
        style={{ gridTemplateColumns: "repeat(" + navItems.length + ", minmax(0, 1fr))" }}
      >
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              aria-current={active ? "page" : undefined}
              className="relative flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium"
              style={{
                color: active ? "var(--text-primary)" : "var(--text-secondary)",
              }}
            >
              {active && (
                <span
                  aria-hidden="true"
                  className="absolute top-0 left-3 right-3 h-[2px]"
                  style={{ backgroundColor: "var(--accent-primary)" }}
                />
              )}
              <Icon className="w-4 h-4" strokeWidth={1.5} aria-hidden="true" />
              <span>{item.shortLabel}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
