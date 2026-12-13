"use client";

import { PhoneForwarded, PhoneOff, Play, Radio } from "lucide-react";
import { useEffect, useState } from "react";

import {
  fetchRecordingUrl,
  hangupCall,
  updatePlaybook,
  sendDtmf,
  transferCall,
} from "@/lib/api";
import { LiveCallControls, type LegControls } from "@/components/LiveCallControls";
import { Waveform } from "@/components/VoicePipeline";
import { languageLabel, languageOptions } from "@/lib/languages";
import type { CallDetail, Playbook, VoiceOption } from "@/lib/types";

interface CallInspectorRailProps {
  legControls: LegControls;
  pinned: boolean;
  onPin: () => void;
  onResume: () => void;
  onTraceChange: () => void;
  voices: VoiceOption[];
  detail: CallDetail | null;
  activePlaybook: Playbook | null;
  onActionComplete: () => Promise<void>;
  onOpenPlaybookTab: () => void;
}

function formatPayload(payloadJson: string): string {
  try {
    const parsed = JSON.parse(payloadJson) as Record<string, unknown>;
    if (typeof parsed.text === "string") return parsed.text;
    const entries = Object.entries(parsed).map(([k, v]) => `${k}: ${String(v)}`);
    return entries.join(" · ");
  } catch {
    return payloadJson;
  }
}

export function CallInspectorRail({
  legControls,
  pinned,
  onPin,
  onResume,
  onTraceChange,
  voices,
  detail,
  activePlaybook,
  onActionComplete,
  onOpenPlaybookTab,
}: CallInspectorRailProps) {
  const [targetNumber, setTargetNumber] = useState("");
  const [dtmfDigits, setDtmfDigits] = useState("");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [profileFeedback, setProfileFeedback] = useState(false);
  const [recordingUrl, setRecordingUrl] = useState<string | null>(null);

  useEffect(() => {
    setTargetNumber(activePlaybook?.handoff_number ?? "");
  }, [activePlaybook?.slug, activePlaybook?.handoff_number]);

  useEffect(() => {
    setRecordingUrl(detail?.call.recording_url || null);
    setFeedback(null);
  }, [detail?.call.id, detail?.call.recording_url]);

  async function runAction(label: string, fn: () => Promise<void>) {
    setBusyAction(label);
    setProfileFeedback(label === "preset" || label === "language");
    setFeedback(null);
    try {
      await fn();
      await onActionComplete();
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Action failed",
      });
    } finally {
      setBusyAction(null);
    }
  }

  const call = detail?.call ?? null;
  const events = detail?.events ?? [];
  const live = call && !call.ended_at && ["initiated", "ringing", "in_progress", "answered"].includes(call.status);

  return (
    <aside aria-label="Call monitor" className="inspector flex flex-col gap-5">
      <div className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-4 flex flex-col gap-4">
        <div className="flex items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
          <div>
            <h2 className="text-base font-medium text-[var(--text-primary)]">
              Call Monitor &amp; Handoff
            </h2>
            {call && (
              <p className="mt-0.5 text-xs font-mono text-[var(--text-muted)] num">{call.id}</p>
            )}
          </div>
          {call ? (
            <span className="px-2 py-0.5 text-xs rounded bg-[var(--surface-elevated)] text-[var(--text-primary)] font-mono">
              {call.status}
            </span>
          ) : (
            <Radio className="w-4 h-4 text-[var(--text-muted)]" aria-hidden="true" />
          )}
        </div>

        <div className="follow-mode">
          {pinned ? <>Call pinned <button type="button" onClick={onResume}>Resume auto-follow</button></>
            : <>Auto-following live calls {call && <button type="button" onClick={onPin}>Pin call</button>}</>}
        </div>
        {!call ? (
          <div className="border border-dashed border-[var(--border-strong)] rounded-md p-4 text-[13px] leading-relaxed text-[var(--text-secondary)]">
            <strong className="empty-title">Waiting for a session</strong>
            Select a call to follow both speakers, inspect tool results, and control the handoff.
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2 text-[13px]">
              <div>
                <div className="text-xs text-[var(--text-muted)]">From</div>
                <div className="font-mono text-[var(--text-primary)] num">
                  {call.from_number || "—"}
                </div>
              </div>
              <div>
                <div className="text-xs text-[var(--text-muted)]">To</div>
                <div className="font-mono text-[var(--text-primary)] num">
                  {call.to_number || "—"}
                </div>
              </div>
            </div>

            {live && detail && (
              <LiveCallControls shared={legControls} key={call.id} detail={detail} onChanged={onTraceChange} />
            )}

            {live && <form
              onSubmit={(e) => {
                e.preventDefault();
                void runAction("transfer", async () => {
                  const res = await transferCall(call.id, {
                    target_number: targetNumber.trim() || undefined,
                    reason: "manual_operator_forward",
                  });
                  setFeedback({
                    kind: "ok",
                    text: `Call forwarded to ${res.target_number}`,
                  });
                });
              }}
              className="border border-[var(--border-subtle)] bg-[var(--surface-base)] rounded-md p-3 flex flex-col gap-2"
            >
              <label
                htmlFor="handoff-target-input"
                className="text-[13px] font-medium text-[var(--text-secondary)]"
              >
                Forward call to human number
              </label>
              <div className="flex gap-2">
                <input
                  id="handoff-target-input"
                  type="tel"
                  value={targetNumber}
                  onChange={(e) => setTargetNumber(e.target.value)}
                  placeholder="Uses playbook or .env default"
                  className="flex-1 h-9 px-2.5 text-[13px] font-mono bg-[var(--surface-panel)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
                />
                <button
                  type="submit"
                  disabled={busyAction !== null}
                  className="h-9 px-3 text-[13px] font-medium rounded bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] disabled:bg-[var(--surface-elevated)] disabled:text-[var(--text-secondary)] text-[var(--text-primary)] inline-flex items-center gap-1.5 whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
                >
                  <PhoneForwarded className="w-3.5 h-3.5" aria-hidden="true" />
                  {busyAction === "transfer" ? "Forwarding..." : "Forward"}
                </button>
              </div>
            </form>}

            <div className="flex flex-wrap items-center gap-2">
              {live && <><input
                type="text"
                aria-label="DTMF digits"
                value={dtmfDigits}
                onChange={(e) => setDtmfDigits(e.target.value)}
                placeholder="DTMF (12#)"
                className="w-24 h-8 px-2 text-[13px] font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
              />
              <button
                type="button"
                disabled={busyAction !== null || !dtmfDigits.trim()}
                onClick={() =>
                  void runAction("dtmf", async () => {
                    await sendDtmf(call.id, dtmfDigits.trim());
                    setFeedback({ kind: "ok", text: `Sent DTMF ${dtmfDigits.trim()}` });
                    setDtmfDigits("");
                  })
                }
                className="h-8 px-2.5 text-[13px] rounded border border-[var(--border-strong)] bg-[var(--surface-elevated)] hover:border-[var(--text-secondary)] disabled:opacity-50 text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
              >
                {busyAction === "dtmf" ? "Sending…" : "Send DTMF"}
              </button></>}

              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  void runAction("recording", async () => {
                    const res = await fetchRecordingUrl(call.id);
                    setRecordingUrl(res.recording_url);
                    setFeedback({ kind: "ok", text: "Recording URL loaded" });
                  })
                }
                className="h-8 px-2.5 text-[13px] rounded border border-[var(--border-strong)] bg-[var(--surface-elevated)] hover:border-[var(--text-secondary)] disabled:opacity-50 text-[var(--text-primary)] inline-flex items-center gap-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
              >
                <Play className="w-3 h-3" aria-hidden="true" />
                {busyAction === "recording" ? "Loading…" : "Recording"}
              </button>

              {live && <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  void runAction("hangup", async () => {
                    await hangupCall(call.id);
                    setFeedback({ kind: "ok", text: "Call terminated" });
                  })
                }
                className="h-8 px-2.5 text-[13px] rounded border border-[var(--status-danger)] text-[var(--status-danger)] hover:bg-[var(--pill-danger-bg)] disabled:opacity-50 inline-flex items-center gap-1 ml-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--status-danger)]"
              >
                <PhoneOff className="w-3 h-3" aria-hidden="true" />
                {busyAction === "hangup" ? "Ending…" : "Hangup"}
              </button>}
            </div>

            {!profileFeedback && feedback && (
              <div
                role={feedback.kind === "err" ? "alert" : "status"}
                className="font-mono tabular-nums text-[13px] px-2.5 py-2 rounded border"
                style={{
                  borderColor:
                    feedback.kind === "ok" ? "var(--status-success)" : "var(--status-danger)",
                  backgroundColor:
                    feedback.kind === "ok" ? "var(--pill-success-bg)" : "var(--pill-danger-bg)",
                  color: feedback.kind === "ok" ? "var(--status-success)" : "var(--status-danger)",
                }}
              >
                {feedback.text}
              </div>
            )}

            {recordingUrl && (
              <div className="border border-[var(--border-subtle)] bg-[var(--surface-base)] rounded p-2.5 flex flex-col gap-1.5">
                <span className="text-[13px] text-[var(--text-secondary)]">Call recording</span>
                <audio controls preload="none" aria-label="Selected call recording" src={recordingUrl} className="w-full h-8" />
              </div>
            )}

            <div>
              <div className="text-[13px] font-medium text-[var(--text-secondary)] mb-2">
                Live transcript &amp; tool trace ({events.length})
              </div>
              {events.length === 0 ? (
                <p className="text-[13px] text-[var(--text-muted)]">
                  No call events recorded yet.
                </p>
              ) : (
                <ul className="divide-y divide-[var(--border-subtle)] max-h-64 overflow-y-auto border border-[var(--border-subtle)] rounded bg-[var(--surface-base)]">
                  {events.map((ev) => (
                    <li key={ev.id} data-event={ev.event_type} className="trace-step px-2.5 py-2 text-[13px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[var(--text-primary)]">{ev.event_type === "caller_transcript" ? "Caller" : ev.event_type === "agent_transcript" ? "Agent" : ev.event_type}</span>
                        <span className="font-mono text-xs text-[var(--text-muted)] num">
                          {ev.created_at.slice(11, 19)}
                        </span>
                      </div>
                      {ev.payload_json !== "{}" && (
                        <p className="mt-1 text-[var(--text-secondary)] break-words">
                          {formatPayload(ev.payload_json)}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </div>

      {/* Active AI Voice & Human Escalation Profile */}
      <div className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-2.5">
          <h3 className="text-base font-medium text-[var(--text-primary)]">
            Active Voice &amp; Routing
          </h3>
          <button
            type="button"
            onClick={onOpenPlaybookTab}
            className="text-[13px] text-[var(--text-primary)] underline underline-offset-4 hover:text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)] rounded"
          >
            Customize
          </button>
        </div>
        <div className="voice-profile"><div><small>Speech profile</small><strong>{activePlaybook?.voice_name ?? "Unassigned"}</strong></div><Waveform/></div>
        {activePlaybook && voices.length > 0 && <div className="voice-presets" role="group" aria-label="Quick voice presets">
          {voices.map(({voice_name, tone}) => <button key={voice_name} type="button" title={tone}
            disabled={busyAction !== null} aria-pressed={activePlaybook.voice_name === voice_name}
            onClick={() => void runAction("preset", async () => {
              await updatePlaybook(activePlaybook.slug, {voice_name});
              setFeedback({kind:"ok", text:`Voice set to ${voice_name}`});
            })}>{voice_name}</button>)}
        </div>}
        {busyAction === "preset" && <p role="status">Saving voice…</p>}
        {activePlaybook && <div className="quick-language">
          <label htmlFor="quick-language">Language for new calls</label>
          <select id="quick-language" name="language_code" aria-label="Quick language for new calls"
            value={activePlaybook.language_code} disabled={busyAction !== null}
            onChange={(event) => {
              const code = event.target.value;
              void runAction("language", async () => {
                await updatePlaybook(activePlaybook.slug, { language_code: code });
                setFeedback({ kind: "ok", text: `New calls will use ${languageLabel(code)}.` });
              });
            }}>
            {languageOptions(activePlaybook.language_code).map(({ code }) =>
              <option key={code} value={code}>{languageLabel(code)}</option>)}
          </select>
        </div>}
        {busyAction === "language" && <p role="status">Saving language…</p>}
        {profileFeedback && feedback && !busyAction && (
          <p className="desk-feedback text-[13px]" role={feedback.kind === "err" ? "alert" : "status"}>
            {feedback.text}
          </p>
        )}
        <div className="text-[13px] space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[var(--text-secondary)]">Human forward</span>
            <span className="font-mono text-[var(--text-primary)] num">
              {activePlaybook?.allow_human_handoff
                ? activePlaybook.handoff_number.trim() || ".env default"
                : "Disabled"}
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
