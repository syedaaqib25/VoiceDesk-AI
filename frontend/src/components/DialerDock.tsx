"use client";

import {
  Delete, Mic, MicOff, Minus, Phone, PhoneIncoming, PhoneOff, PhoneOutgoing,
  Plus, RefreshCw, X,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { hangupCall, OpsRequestError, sendDtmf, startOutboundCall, transferCall, whisperCall } from "@/lib/api";
import type { CallRecord, Playbook } from "@/lib/types";
import type { LegControls } from "./LiveCallControls";
import { SignalMeter } from "./VoicePipeline";

export type DockState = "closed" | "open" | "mini";

interface Props {
  blocked?: boolean;
  useRouteDefault?: boolean;
  call: CallRecord | null;
  live: boolean;
  calls: CallRecord[];
  playbook: Playbook | null;
  sandbox: boolean;
  state: DockState;
  onState: (state: DockState) => void;
  onDial: (call: CallRecord) => void;
  source: EventSource | null;
  legs: LegControls;
  onChanged: () => Promise<void>;
}

const e164 = /^\+[1-9]\d{4,14}$/;
const remote = (call: CallRecord) => call.direction === "inbound" ? call.from_number : call.to_number;
const mono = "font-mono tabular-nums";

function status(call: CallRecord) {
  if (call.ended_at || !["initiated", "ringing", "answered", "in_progress"].includes(call.status)) return "Ended";
  return ["initiated", "ringing"].includes(call.status) ? "Ringing" : "In Call";
}

function Duration({ call }: { call: CallRecord }) {
  const live = status(call) !== "Ended";
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!live) return;
    const interval = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(interval);
  }, [live]);
  const end = call.ended_at ? Date.parse(call.ended_at) : now;
  const elapsed = Math.floor((end - Date.parse(call.started_at)) / 1000);
  const seconds = Math.max(0, (!live && call.duration_seconds) || elapsed || 0);
  const pad = (value: number) => String(value).padStart(2, "0");
  return <span role="timer" className={mono}>{pad(Math.floor(seconds / 60))}:{pad(seconds % 60)}</span>;
}

export function DialButton({ call, state, onOpen, disabled }: Pick<Props, "call" | "state"> & { onOpen: () => void; disabled?: boolean }) {
  const slot = useRef<HTMLDivElement>(null);
  const [floating, setFloating] = useState(false);
  useEffect(() => {
    if (!slot.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => {
      setFloating(entry.boundingClientRect.top < 0 && entry.intersectionRatio < 1);
    }, { threshold: [0, 1] });
    observer.observe(slot.current);
    return () => observer.disconnect();
  }, []);
  return <div ref={slot} className="dial-slot" data-live={!!call}>
    <button type="button" id="dial-trigger" disabled={disabled} className="agent-action" data-floating={floating}
      aria-expanded={state === "open"} aria-controls={state === "closed" ? undefined : "dialer"}
      onClick={() => {
        onOpen();
        if (call || state !== "closed") {
          requestAnimationFrame(() => document.getElementById("dialer")?.focus({ preventScroll: true }));
        }
      }}>
      <Phone size={16} aria-hidden="true" />
      {call ? <>{status(call)} · <Duration key={call.id} call={call} /></> : "Dial"}
    </button>
  </div>;
}

function DialPad({ calls, playbook, sandbox, onDial, busy, setBusy }: Pick<Props, "calls" | "playbook" | "sandbox" | "onDial"> & {
  busy: boolean; setBusy: (value: boolean) => void;
}) {
  const [number, setNumber] = useState("");
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const recent = [...new Set(calls.map(remote).filter((n) => e164.test(n)))].slice(0, 3);
  useEffect(() => { input.current?.focus({ preventScroll: true }); }, []);

  function edit(value: string) {
    setNumber(value);
    setError("");
  }

  async function dial(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const destination = number.trim();
    if (!e164.test(destination)) {
      setError("Use +, the country code and up to 15 digits. Save * and # for DTMF.");
      input.current?.focus();
      return;
    }
    setBusy(true);
    setError("");
    try {
      onDial(await startOutboundCall({ to_number: destination, playbook_slug: playbook?.slug }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the call. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return <form className="dial-pad" onSubmit={dial} noValidate>
    <div className="dock-context">{playbook?.name || "Active agent"}</div>
    <label className="sr-only" htmlFor="outbound-number">Destination phone number</label>
    <div className="phone-entry">
      <button type="button" aria-label="Add country code prefix" disabled={busy || number.startsWith("+")}
        onClick={() => edit("+" + number)}><Plus size={18} aria-hidden="true" /></button>
      <input ref={input} type="tel" name="destination" id="outbound-number" className={mono}
        autoComplete="off" placeholder="+91…" aria-invalid={!!error} aria-describedby="dial-help"
        value={number} disabled={busy} onChange={(e) => edit(e.target.value)} />
      <button type="button" aria-label="Backspace" disabled={busy || !number}
        onClick={() => edit(number.slice(0, -1))}><Delete size={18} aria-hidden="true" /></button>
    </div>
    <p id="dial-help">{sandbox ? "Sandbox · Use a verified number with country code." : "Include + and the country code."}</p>
    <div className="number-keys" role="group" aria-label="Phone keypad">
      {Array.from("123456789*0#").map((digit) =>
        <button className={mono} type="button" key={digit} disabled={busy || number.length >= 16}
          onClick={() => edit(number + digit)}>{digit}</button>)}
    </div>
    {recent.length > 0 && <div className="recent-numbers">
      <span>Recent</span>
      {recent.map((n) => <button type="button" key={n} className={mono} disabled={busy}
        onClick={() => edit(n)}>{n}</button>)}
    </div>}
    {error && <p role="alert" className="desk-feedback">{error}</p>}
    <button type="submit" className="start-call" disabled={busy || !number.trim()}>
      <PhoneOutgoing size={16} aria-hidden="true" />{busy ? "Calling…" : "Start Call"}
    </button>
  </form>;
}

function QuickControls({ call, legs, playbook, onChanged, onBusy, useRouteDefault }: Pick<Props, "legs" | "playbook" | "onChanged" | "useRouteDefault"> & {
  call: CallRecord; onBusy: (value: boolean) => void;
}) {
  const [message, setMessage] = useState("");
  const [digits, setDigits] = useState("");
  const [target, setTarget] = useState(useRouteDefault ? "" : playbook?.handoff_number ?? "");
  const [legId, setLegId] = useState("");
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState<{ error: boolean; text: string } | null>(null);
  const leg = legId ? legs.active.find((item) => item.id === legId) : legs.active[0];
  const muted = leg && legs.muteState(leg.id).on;
  const disabled = !!busy || legs.muting;

  async function run(name: string, action: () => Promise<string>) {
    if (disabled) return;
    setBusy(name);
    onBusy(true);
    setFeedback(null);
    try {
      const text = await action();
      setFeedback({ error: false, text });
      void onChanged();
    } catch (err) {
      const text = name === "whisper" && err instanceof OpsRequestError && err.status === 409
        ? "No active AI stream. Wait for the media connection and retry."
        : err instanceof Error ? err.message : "Call control failed. Try again.";
      setFeedback({ error: true, text });
    } finally {
      setBusy("");
      onBusy(false);
    }
  }

  return <div className="quick-tools">
    <form onSubmit={(event) => {
      event.preventDefault();
      if (!message.trim()) return;
      void run("whisper", async () => {
        await whisperCall(call.id, message.trim());
        setMessage("");
        return "Private coaching sent to the AI.";
      });
    }}>
      <span id="quick-whisper-help" className="sr-only">Only the AI receives this message.</span>
      <input aria-label="Quick whisper to AI" aria-describedby="quick-whisper-help" placeholder="Whisper to AI…" name="whisper" autoComplete="off"
        maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)} disabled={disabled} />
      <button disabled={disabled || !message.trim()}>{busy === "whisper" ? "Sending…" : "Whisper"}</button>
    </form>
    <form onSubmit={(event) => {
      event.preventDefault();
      if (!digits) return;
      void run("tones", async () => {
        await sendDtmf(call.id, digits);
        setDigits("");
        return "DTMF tones sent.";
      });
    }}>
      <input aria-label="Quick DTMF digits" className={mono} name="digits" placeholder="DTMF · 12#…"
        inputMode="tel" pattern="[0-9*#A-Dw]+" maxLength={32} autoComplete="off" spellCheck={false}
        value={digits} onChange={(e) => setDigits(e.target.value)} disabled={disabled} />
      <button disabled={disabled || !digits}>{busy === "tones" ? "Sending…" : "DTMF"}</button>
    </form>
    <form onSubmit={(event) => {
      event.preventDefault();
      void run("transfer", async () => {
        if (target.trim() && !e164.test(target.trim())) throw new Error("Use an E.164 number or leave blank for the default.");
        await transferCall(call.id, { target_number: target.trim() || undefined, reason: "manual_operator_forward" });
        return "Human transfer requested.";
      });
    }}>
      <input type="tel" className={mono} name="handoff" autoComplete="off" aria-label="Quick transfer number"
        placeholder="SIP or phone default…" value={target} onChange={(e) => setTarget(e.target.value)} disabled={disabled} />
      <button disabled={disabled}>{busy === "transfer" ? "Forwarding…" : "Forward to Human"}</button>
    </form>
    <div className="quick-legs">
      {legs.loading ? <span role="status">Loading legs…</span> : legs.legsError
        ? <span role="alert">{legs.legsError}</span> : legs.active.length === 0 ? <span>No active legs</span>
        : <select aria-label="Quick mute leg" className={mono} value={leg?.id ?? ""} disabled={disabled}
          onChange={(e) => setLegId(e.target.value)}>
          {!leg && <option value="" disabled>Select a leg</option>}
          {legs.active.map((item) => <option key={item.id} value={item.id}>
            {item.role || item.direction || "Leg"} · {item.id}
          </option>)}
        </select>}
      <button type="button" aria-label="Reload dialer legs" disabled={disabled || legs.loading}
        onClick={() => void legs.loadLegs()}><RefreshCw size={15} aria-hidden="true" /></button>
      {leg && !legs.loading && !legs.legsError &&
        <button type="button" disabled={disabled} onClick={() => void run("mute", async () =>
          await legs.toggle(leg.id) ? "Selected leg muted." : "Selected leg unmuted.")}>
          {muted ? <MicOff size={15} aria-hidden="true" /> : <Mic size={15} aria-hidden="true" />}
          {busy === "mute" ? "Updating…" : muted ? "Unmute" : "Mute"}
        </button>}
    </div>
    {feedback && <p className="desk-feedback" role={feedback.error ? "alert" : "status"}>{feedback.text}</p>}
    <button type="button" className="end-call" disabled={disabled} onClick={() => void run("hangup", async () => {
      await hangupCall(call.id);
      return "Hangup requested.";
    })}><PhoneOff size={16} aria-hidden="true" />{busy === "hangup" ? "Ending…" : "Hangup"}</button>
  </div>;
}

export function DialerDock({ blocked, useRouteDefault, call, live, calls, source, playbook, sandbox, onDial, state, onState, legs, onChanged }: Props) {
  const [newCall, setNewCall] = useState(false);
  const [busy, setBusy] = useState(false);
  const mini = state === "mini";
  const inbound = call?.direction === "inbound";
  const dialing = !call || newCall;
  const chip = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  function minimize() {
    onState("mini");
    requestAnimationFrame(() => chip.current?.focus({ preventScroll: true }));
  }
  return <>
    {mini && <button className="dock-chip" data-status={call ? status(call) : "Idle"} aria-controls="dialer" aria-expanded={false} ref={chip} onClick={() => {
      onState("open");
      requestAnimationFrame(() => panel.current?.focus({ preventScroll: true }));
    }}>
      <Phone size={16} aria-hidden="true" />
      {call ? <>{status(call)} · <Duration call={call} /></> : "Open dialer"}
    </button>}
    <section ref={panel} id="dialer" aria-label="Phone dialer" tabIndex={-1} hidden={mini}
      className="dial-dock" data-status={dialing ? "Idle" : status(call)} onKeyDown={(e) => { if (e.key === "Escape") minimize(); }}>
      <header>
        <h2 aria-live="polite">{dialing ? "New Call" : inbound ? "Incoming call" : "Outbound call"}</h2>
        {call && <button disabled={busy || blocked} onClick={() => setNewCall(!newCall)}>
          {newCall ? "Back to call" : "New Call"}
        </button>}
        <button aria-label="Minimize dialer" onClick={minimize}><Minus size={18} aria-hidden="true" /></button>
        <button aria-label="Close dialer" title="Close without hanging up" onClick={() => onState("closed")}><X size={18} aria-hidden="true" /></button>
      </header>
      <div className="dock-body" key={dialing ? "keypad" : "call"}>
        {call && !newCall ? <>
          <div className="call-summary">
            <div>
              <span role="status" className="line-status" key={status(call)} data-status={status(call)}>
                {inbound ? <PhoneIncoming size={14} aria-hidden="true" /> : <PhoneOutgoing size={14} aria-hidden="true" />}
                {status(call)}
              </span>
              <Duration call={call} />
            </div>
            <strong className={mono}>{remote(call) || "Unknown number"}</strong>
            <p className="dock-context">{playbook?.name || call.playbook_slug}</p>
            {live && <SignalMeter prefix="Dialer " source={source} callId={call.id} />}
          </div>
          {live && <QuickControls call={call} playbook={playbook} useRouteDefault={useRouteDefault} legs={legs} onChanged={onChanged} onBusy={setBusy} />}
        </> : blocked ? <p>Outbound calling is paused.</p> : <DialPad calls={calls} playbook={playbook} sandbox={sandbox} onDial={onDial} busy={busy} setBusy={setBusy} />}
      </div>
    </section>
  </>;
}
