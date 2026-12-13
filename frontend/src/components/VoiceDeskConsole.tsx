"use client";

import {
  Activity,
  Calendar,
  PhoneForwarded,
  RefreshCw,
  ShieldCheck,
  Sliders,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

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
import { WebhooksPanel } from "@/components/WebhooksPanel";
import {
  activatePlaybook,
  createLead,
  fetchAppointments,
  fetchCallDetail,
  fetchCalls,
  fetchLeads,
  fetchPlaybooks,
  fetchRuntimeStatus,
  fetchSummary,
  fetchVoices,
  fetchWebhooks,
  getEventsUrl,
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
} from "@/lib/types";

type NavTab = "overview" | "appointments" | "playbook" | "webhooks";

export function VoiceDeskConsole() {
  return <SessionGate>{(identity, lock) => <Workspace identity={identity} lock={lock} />}</SessionGate>;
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

function Workspace({ identity, lock }: { identity: string; lock: () => void }) {
  const [tab, setTab] = useState<NavTab>("overview");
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
        fetchVoices(),
        fetchSummary(),
        fetchRuntimeStatus().catch(() => null),
      ]);
      if (seq !== refreshId.current) return;
      const slug = sum.active_playbook_slug;
      const [callList, apptList, leadList, hookList] = await Promise.all([
        fetchCalls(slug),
        fetchAppointments(slug),
        fetchLeads(slug),
        fetchWebhooks(),
      ]);
      if (seq !== refreshId.current) return;
      if (playbookScope.current && playbookScope.current !== slug) {
        setPinned(null);
        setPreferred(null);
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
  }, []);

  useEffect(() => {
    void refreshAll();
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
      void fetchRuntimeStatus().catch(() => undefined);
    };
    return () => events.close();
  }, [refreshAll]);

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
    { id: "overview", label: "Overview", shortLabel: "Overview", icon: Activity },
    { id: "appointments", label: "Appointments", shortLabel: "Slots", icon: Calendar },
    { id: "playbook", label: "Playbook & Voice", shortLabel: "Voice", icon: Sliders },
    { id: "webhooks", label: "Webhooks", shortLabel: "Webhooks", icon: ShieldCheck },
  ];

  return (
    <div className="min-h-screen flex bg-[var(--surface-base)] text-[var(--text-primary)] pb-16 md:pb-0">
      <a className="skip-link" href="#workspace">Skip to workspace</a>
      {/* Desktop Icon Rail */}
      <nav
        aria-label="Primary navigation"
        className="workspace-nav hidden md:flex flex-col items-center w-14 shrink-0 border-r border-[var(--border-subtle)] bg-[var(--surface-base)] py-4 gap-6"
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
                className="relative h-10 w-full flex items-center justify-center hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
                style={{
                  color: active ? "var(--text-primary)" : "var(--text-muted)",
                }}
              >
                {active && (
                  <span
                    aria-hidden="true"
                    className="absolute left-0 top-1.5 bottom-1.5 w-[2px]"
                    style={{ backgroundColor: "var(--accent-primary)" }}
                  />
                )}
                <Icon className="w-[18px] h-[18px]" strokeWidth={1.5} aria-hidden="true" /><span className="nav-label">{item.label}</span>
              </button>
            );
          })}
        </div>
      </nav>

      {/* Main Content */}
      <main id="workspace" className="flex-1 min-w-0 max-w-[1200px] mx-auto px-4 md:px-7 py-5 md:py-6 flex flex-col gap-5">
        <header className="operator-bar">
          <div className="workspace-brand"><span className="mobile-mark"><BrandMark /></span> VoiceDesk AI
            <span className="environment-name">/ {runtime?.environment === "production" ? "Production" : "Workspace"}</span>
          </div>
          <div className="operator-identity">
            <span title={identity}>{identity}</span>
            <button type="button" onClick={signOut} disabled={signingOut}>
              {signingOut ? "Signing out…" : "Sign Out"}
            </button>
          </div>
        </header>
        <div className="console-heading">
          <div className="flex items-center gap-3">
            <div className="min-w-0">
              <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">
                {navItems.find((item) => item.id === tab)?.label}
              </h1>
              <p className="text-[13px] text-[var(--text-secondary)] mt-0.5">
                {activePlaybook
                  ? `${activePlaybook.business_name} · Voice: ${activePlaybook.voice_name} · ${languageLabel(activePlaybook.language_code)}`
                  : "FreJun Teler · Gemini Live"}
              </p>
            </div>
          </div>

          <div className="agent-controls">
            {runtime && (
              <button
                type="button"
                onClick={() => setTab("webhooks")}
                className="h-9 px-3 text-xs font-mono uppercase rounded border border-[var(--border-subtle)] bg-[var(--surface-panel)] hover:border-[var(--border-strong)] inline-flex items-center gap-1.5"
                style={{
                  color: runtime.ready_for_calls
                    ? "var(--status-success)"
                    : "var(--status-warning)",
                }}
              >
                {runtime.environment} · {runtime.ready_for_calls ? "ready" : "setup"}
              </button>
            )}

            {playbooks.length > 0 && (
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

            <DialButton call={liveCall} state={dock} onOpen={() => changeDock("open")} />
            <CreateAgentButton onClick={() => setAgentDialog("create")} />
            <button
              type="button"
              onClick={() => setTab("playbook")}
              className="h-9 px-3 text-[13px] font-medium rounded border border-[var(--border-strong)] bg-[var(--surface-panel)] hover:border-[var(--text-secondary)] text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            >
              Configure Business
            </button>

            <button
              type="button"
              aria-label="Refresh console data"
              onClick={() => void refreshAll()}
              className="h-9 w-9 inline-flex items-center justify-center rounded border border-[var(--border-strong)] bg-[var(--surface-panel)] hover:border-[var(--text-secondary)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        {agentDialog && (
          <AgentDialog target={agentDialog} onClose={() => setAgentDialog(null)} onSuccess={agentSaved} />
        )}

        {/* Desktop Sub-navigation bar with 1px active accent underline */}
        <div className="workspace-tabs hidden md:flex items-center gap-6 border-b border-[var(--border-subtle)]">
          {navItems.map((item) => {
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className="relative pb-2.5 text-[13px] font-medium whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)] rounded-t"
                style={{
                  color: active ? "var(--text-primary)" : "var(--text-muted)",
                }}
              >
                {item.label}
                {active && (
                  <span
                    aria-hidden="true"
                    className="absolute left-0 right-0 bottom-0 h-[1px]"
                    style={{ backgroundColor: "var(--accent-primary)" }}
                  />
                )}
              </button>
            );
          })}
        </div>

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
              onClick={() => void refreshAll()}
              className="underline font-medium shrink-0"
            >
              Retry
            </button>
          </div>
        )}

        {actionStatus && (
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

        {loading && !summary ? (
          <div role="status" aria-label="Loading workspace metrics" className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            {[1, 2, 3, 4].map((slot) => (
              <div
                key={slot}
                className="h-24 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-panel)]"
              />
            ))}
          </div>
        ) : (
          <KpiStrip summary={summary} sseConnected={sseConnected} />
        )}

        {!loading && tab === "overview" && (
          <div className="ops-columns grid grid-cols-1 lg:grid-cols-[1fr_384px] gap-6 items-start">
            <div className="flex flex-col gap-5 min-w-0">
              {summary?.active_playbook_slug && (
                <ActionTasksPanel key={summary.active_playbook_slug} slug={summary.active_playbook_slug}
                  revision={taskRevision} onInspect={handleSelectCall} onDial={followDial} />
              )}
              <VoicePipeline source={source} connected={sseConnected} lastEvent={lastEvent}
                callId={liveCalls.some((c) => c.id === selectedCallId) ? selectedCallId : null} />
              {/* Calls Ledger */}
              <section className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg overflow-hidden">
                <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex items-center justify-between">
                  <h2 className="text-base font-medium text-[var(--text-primary)]">
                    Call Sessions ({calls.length})
                  </h2>
                </div>
                {calls.length === 0 ? (
                  <div className="p-4 text-[13px] leading-relaxed text-[var(--text-secondary)]">
                    <strong className="empty-title">No calls recorded yet</strong>
                    Open the dialer to start a call, or route inbound calls to your FreJun Voice App endpoint.
                    <button type="button" className="text-action" onClick={() => changeDock("open")}>Enter a destination →</button>
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-[13px]">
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
                        {calls.map((c) => {
                          const selected = c.id === selectedCallId;
                          return (
                            <tr
                              key={c.id}
                              onClick={() => void handleSelectCall(c.id)}
                              className="cursor-pointer hover:bg-[var(--surface-elevated)]"
                              style={{
                                backgroundColor: selected
                                  ? "var(--surface-elevated)"
                                  : undefined,
                              }}
                            >
                              <td className="py-3 px-4 font-mono text-[var(--text-primary)] num">
                                <button type="button" aria-label={`Inspect call ${c.id}`} onClick={(e) => { e.stopPropagation(); void handleSelectCall(c.id); }}>{c.id}</button>
                              </td>
                              <td className="py-3 px-4 text-[var(--text-secondary)]">
                                {c.direction}
                              </td>
                              <td className="py-3 px-4 font-mono text-[var(--text-secondary)] num">
                                {c.direction === "inbound" ? c.from_number : c.to_number}
                              </td>
                              <td className="py-3 px-4 font-mono text-[var(--text-primary)]">
                                {c.status}
                              </td>
                              <td className="py-3 px-4 font-mono text-[var(--text-muted)] text-right num">
                                {c.duration_seconds}s
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {/* Missed-Call Leads Queue */}
              <section className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg overflow-hidden">
                <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-medium text-[var(--text-primary)]">
                    Missed-Call Recovery Queue ({leads.length})
                  </h2>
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
                    Add any missed caller above or let inbound webhook callbacks queue callbacks automatically.
                    <button type="button" className="text-action" onClick={() => document.getElementById("lead-name-input")?.focus()}>Add a missed caller →</button>
                  </div>
                ) : (
                  <ul className="divide-y divide-[var(--border-subtle)]">
                    {leads.map((lead) => (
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
                            {lead.source} · status: {lead.status}
                          </div>
                        </div>
                        <button
                          type="button"
                          disabled={actionBusy || lead.status === "recovered"}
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
              onOpenPlaybookTab={() => setTab("playbook")}
            />
            </div>
          </div>
        )}

        {tab === "appointments" && (
          <AppointmentsPanel
            appointments={appointments}
            activePlaybook={activePlaybook}
            onChanged={refreshAll}
          />
        )}

        {tab === "playbook" && (
          <PlaybookVoicePanel
            key={editorSlug || activePlaybook?.slug}
            initialSlug={editorSlug}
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
        <DialerDock key={dockCall?.id ?? activePlaybook?.slug ?? "dial"}
          call={dockCall} live={!!liveCall} calls={calls} source={source}
          playbook={activePlaybook} sandbox={runtime?.environment === "sandbox"}
          state={dock} onState={changeDock} onDial={followDial} legs={legControls}
          onChanged={refreshAll} />
      )}

      {/* Mobile Bottom Navigation */}
      <nav
        aria-label="Mobile navigation"
        className="md:hidden fixed bottom-0 left-0 right-0 h-12 px-2 border-t border-[var(--border-subtle)] bg-[var(--surface-panel)] grid grid-cols-4"
      >
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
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
