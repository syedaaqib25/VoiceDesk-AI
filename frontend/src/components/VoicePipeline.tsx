"use client";

import { AudioLines, Cable, Headphones, PhoneIncoming, Route, Workflow } from "lucide-react";
import { useEffect, useState } from "react";
import type { StreamLevels } from "@/lib/types";

const stages = [
  { name: "Call source", meta: "Inbound / outbound", icon: PhoneIncoming, detail: "A caller dials your FreJun number, or an operator starts an outbound call." },
  { name: "FreJun Teler", meta: "WebSocket · 8 kHz", icon: Cable, detail: "Teler opens a bidirectional WebSocket and streams mono PCM audio to the bridge." },
  { name: "PCM resampler", meta: "8 → 16 kHz", icon: AudioLines, detail: "The bridge converts caller audio to 16 kHz for Gemini and downsamples the reply to 8 kHz for playback." },
  { name: "Gemini Live", meta: "16 in / 24 kHz out", icon: Headphones, detail: "The agent listens at 16 kHz and responds at 24 kHz using the selected playbook and voice." },
  { name: "Call outcome", meta: "Booking / handoff", icon: Route, detail: "The agent can book an available slot or request a transfer to the configured human number." },
];

export function Waveform() {
  return <svg className="waveform" viewBox="0 0 232 42" preserveAspectRatio="none" aria-hidden="true">
    {Array.from({ length: 58 }, (_, i) => {
      const height = 3 + 33 * Math.abs(Math.sin(i * 0.29) * Math.cos(i * 0.73)) * Math.sin(Math.PI * i / 58);
      return <rect key={i} x={i * 4} y={(42-height)/2} width="2" height={height} rx="1" />;
    })}
  </svg>;
}

const silence: StreamLevels = { caller_rms: 0, agent_rms: 0 };

export function SignalMeter({ source, callId, prefix = "" }: { prefix?: string; source: EventSource | null; callId: string | null }) {
  const [levels, setLevels] = useState(silence);

  useEffect(() => {
    if (!source || !callId) return;
    let timeout: ReturnType<typeof setTimeout>;
    function reset() {
      clearTimeout(timeout);
      setLevels(silence);
    }
    function receive(event: Event) {
      try {
        const packet = JSON.parse((event as MessageEvent).data);
        if (packet.call_id !== callId) return;
        if (event.type === "stream.closed") return reset();
        const { caller_rms, agent_rms } = packet.data;
        if (![caller_rms, agent_rms].every(Number.isFinite)) return;
        const clamp = (n: number) => Math.min(1, Math.max(0, n));
        setLevels({ caller_rms: clamp(caller_rms), agent_rms: clamp(agent_rms) });
        clearTimeout(timeout);
        timeout = setTimeout(reset, 650);
      } catch { /* Ignore malformed telemetry. */ }
    }
    source.addEventListener("stream.telemetry", receive);
    source.addEventListener("stream.closed", receive);
    source.addEventListener("error", reset);
    return () => {
      clearTimeout(timeout);
      source.removeEventListener("stream.telemetry", receive);
      source.removeEventListener("stream.closed", receive);
      source.removeEventListener("error", reset);
    };
  }, [callId, source]);

  return <div className="rms" role="group" aria-label={prefix + "Selected call audio levels"}>
    {(["Caller", "Agent"] as const).map((label) => {
      const level = label === "Caller" ? levels.caller_rms : levels.agent_rms;
      return <div key={label}>
        <span>{label}</span>
        <meter min={0} max={1} value={level} aria-label={prefix + label + " RMS"} />
        <span className="font-mono tabular-nums">{Math.round(level * 100)}%</span>
      </div>;
    })}
  </div>;
}

interface PipelineProps {
  connected: boolean;
  source: EventSource | null;
  callId: string | null;
  lastEvent: {name: string; at: string} | null;
}

export function VoicePipeline({ connected, source, callId, lastEvent }: PipelineProps) {
  const [selected, setSelected] = useState(2);
  return <section className="pipeline" aria-labelledby="pipeline-title">
    <header className="pipeline-heading"><h2 id="pipeline-title"><Workflow aria-hidden="true" size={19}/>Voice pipeline</h2>
      <span className="stream-indicator" data-connected={connected}><i aria-hidden="true"/>{connected ? "Event stream live" : "Event stream offline"}</span>
    </header>
    <div className="signal-path" role="group" aria-label="Inspect a pipeline stage">
      {stages.map(({ name, meta, icon: Icon }, i) =>
        <button key={name} type="button" aria-pressed={selected === i} aria-controls="stage-detail" onClick={() => setSelected(i)}>
          <Icon size={18} strokeWidth={1.5} aria-hidden="true"/><strong>{name}</strong><small>{meta}</small>
        </button>)}
    </div>
    <div id="stage-detail" className="stage-detail"><div><span aria-live="polite">{stages[selected].detail}</span>
      {lastEvent && <p className="event-stamp">Last event · {lastEvent.name} · <time dateTime={lastEvent.at}>{lastEvent.at.slice(11,19)} UTC</time></p>}</div>
      <SignalMeter key={callId ?? "idle"} source={source} callId={callId} />
    </div>
  </section>;
}
