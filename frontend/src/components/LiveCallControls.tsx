"use client";

import { Mic, MicOff, RefreshCw, Send } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { fetchCallLegs, muteCall, OpsRequestError, playCallAudio, whisperCall } from "@/lib/api";
import type { CallDetail, CallLeg, CallRecord } from "@/lib/types";

type Control = "whisper" | "mute" | "play";
type Feedback = { control: Control; error: boolean; text: string };

function lastMute(detail: CallDetail, legId: string) {
  for (let i = detail.events.length - 1; i >= 0; i--) {
    const event = detail.events[i];
    if (event.event_type !== "call.mute_toggled") continue;
    try {
      const data = JSON.parse(event.payload_json);
      if (data.leg_id === legId && typeof data.on === "boolean") {
        return { id: event.id, on: data.on as boolean };
      }
    } catch { /* Ignore malformed historic payloads. */ }
  }
  return { id: -1, on: false };
}

// The rail and dock share one leg snapshot and one mute transaction per live call.
export function useCallLegs(call: CallRecord | null, detail: CallDetail | null) {
  const id = call?.id;
  const status = call?.status;
  const [muting, setMuting] = useState(false);
  const [legs, setLegs] = useState<CallLeg[]>([]);
  const [legsError, setLegsError] = useState("");
  const [loading, setLoading] = useState(true);
  const [mutations, setMutations] = useState<Record<string, { id: number; on: boolean }>>({});
  const seq = useRef(0);

  const session = useRef(0);
  const loadLegs = useCallback(async () => {
    const version = ++seq.current;
    if (!id) return;
    setLoading(true);
    setLegsError("");
    try {
      const rows = await fetchCallLegs(id);
      if (version !== seq.current) return;
      if (!Array.isArray(rows)) throw new Error("Invalid call leg response.");
      setLegs(rows);
    } catch (error) {
      if (version === seq.current) setLegsError(error instanceof Error ? error.message : "Unable to load legs.");
    } finally {
      if (version === seq.current) setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    setLegs([]);
    setMutations({});
    setMuting(false);
    session.current++;
  }, [id]);

  useEffect(() => { void loadLegs(); }, [loadLegs, status]);

  function muteState(legId: string) {
    const latest = detail && detail.call.id === id ? lastMute(detail, legId) : { id: -1, on: false };
    const local = mutations[legId];
    return local && local.id >= latest.id ? local : latest;
  }

  async function toggle(legId: string) {
    if (!id || muting || loading || legsError) throw new Error("Refresh call legs and try again.");
    const previous = muteState(legId);
    const version = session.current;
    setMuting(true);
    try {
      const result = await muteCall(id, legId, !previous.on);
      if (version === session.current) {
        setMutations((prior) => ({ ...prior, [legId]: { id: previous.id, on: result.on } }));
      }
      return result.on;
    } finally {
      if (version === session.current) setMuting(false);
    }
  }

  const active = legs.filter((leg) => !leg.ended_at && !["ended", "completed", "failed"].includes(leg.state ?? ""));
  return { id, legs, active, loading, legsError, loadLegs, muting, muteState, toggle };
}

export type LegControls = ReturnType<typeof useCallLegs>;

export function LiveCallControls({ detail, onChanged, shared }: {
  detail: CallDetail;
  shared: LegControls;
  onChanged: () => void;
}) {
  const id = detail.call.id;
  const [message, setMessage] = useState("");
  const [url, setUrl] = useState("");
  const [legId, setLegId] = useState("");
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const pinned = useCallLegs(shared.id === id ? null : detail.call, detail);
  const { legs, active, loading, legsError, loadLegs, muteState, muting, toggle } =
    shared.id === id ? shared : pinned;

  async function run(control: Control, action: () => Promise<string>, key: string = control) {
    if (busy) return;
    setBusy(key);
    setFeedback(null);
    try {
      const text = await action();
      setFeedback({ control, text, error: false });
      onChanged();
    } catch (err) {
      const text = control === "whisper" && err instanceof OpsRequestError && err.status === 409
        ? "No active AI stream for this call. Wait for the media connection and try again."
        : err instanceof Error ? err.message : "Unable to submit the request.";
      setFeedback({ control, text, error: true });
    } finally {
      setBusy("");
    }
  }

  function status(control: Control) {
    return feedback?.control === control &&
      <p className="desk-feedback" role={feedback.error ? "alert" : "status"}>{feedback.text}</p>;
  }

  const staleLeg = legId && !active.some((leg) => leg.id === legId);

  function play(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const media = url.trim();
    let parsed: URL | undefined;
    try { parsed = new URL(media); } catch { /* Show the same actionable validation below. */ }
    if (!parsed || parsed.protocol !== "https:" || parsed.username || parsed.password || !/^https:\/\//i.test(media)) {
      setFeedback({ control: "play", error: true, text: "Enter an HTTPS audio URL without embedded credentials." });
      return;
    }
    if (staleLeg) return;
    void run("play", async () => {
      await playCallAudio(id, media, legId || undefined);
      setUrl("");
      return "Audio playback requested.";
    });
  }

  return (
    <div className="live-tools">
      <form onSubmit={(event) => {
        event.preventDefault();
        if (!message.trim()) return;
        void run("whisper", async () => {
          await whisperCall(id, message.trim());
          setMessage("");
          return "Coaching sent privately to the AI.";
        });
      }}>
        <label htmlFor="coach">Whisper to AI</label>
        <p id="coach-help">Only the AI receives this guidance. The caller hears its response.</p>
        <textarea id="coach" name="message" rows={2} value={message} maxLength={2000}
          placeholder="Offer the next available morning slot…" autoComplete="off"
          aria-describedby="coach-help" disabled={!!busy} onChange={(e) => setMessage(e.target.value)} />
        <button className="desk-btn primary" disabled={!!busy || !message.trim()}>
          <Send size={14} aria-hidden="true" />{busy === "whisper" ? "Sending…" : "Send whisper"}
        </button>
        {status("whisper")}
      </form>

      <section aria-labelledby="legs-title">
        <div className="legs-head">
          <h3 id="legs-title">Call Legs</h3>
          <button type="button" className="desk-btn" aria-label="Refresh call legs" disabled={loading || !!busy || muting}
            onClick={() => void loadLegs()}><RefreshCw size={13} aria-hidden="true" />Refresh</button>
        </div>
        {loading ? <p role="status">Loading call legs…</p> : legsError
          ? <p className="desk-feedback" role="alert">{legsError}</p>
          : legs.length === 0 ? <p>No legs reported yet. Refresh after the call connects.</p>
          : legs.map((leg) => {
            const muted = muteState(leg.id).on;
            const key = "mute:" + leg.id;
            return <div className="leg-row" key={leg.id}>
              <div>
                <strong>{leg.role || leg.direction || "Participant"}</strong> · {leg.state || "Unknown"}
                <span className="font-mono tabular-nums">{leg.id}</span>
              </div>
              {active.includes(leg) && (
                <button type="button" className="desk-btn" disabled={!!busy || muting}
                  aria-label={`${muted ? "Unmute" : "Mute"} ${leg.id}`}
                  onClick={() => void run("mute", async () => {
                    return await toggle(leg.id) ? "Leg muted." : "Leg unmuted.";
                  }, key)}>
                  {muted ? <MicOff size={14} aria-hidden="true" /> : <Mic size={14} aria-hidden="true" />}
                  {busy === key ? "Updating…" : muted ? "Unmute" : "Mute"}
                </button>
              )}
            </div>;
          })}
        {status("mute")}
      </section>

      <form onSubmit={play} noValidate>
        <label htmlFor="audio-url">Play Audio URL</label>
        <input id="audio-url" name="media_url" type="url" inputMode="url" autoComplete="off" spellCheck={false}
          placeholder="https://example.com/greeting.wav" value={url}
          disabled={!!busy} onChange={(e) => setUrl(e.target.value)} />
        <div className="play-target">
          <select aria-label="Playback destination" name="leg_id" value={legId}
            disabled={!!busy || loading} onChange={(e) => setLegId(e.target.value)}>
            <option value="">Entire call</option>
            {staleLeg && <option value={legId} disabled>Leg unavailable</option>}
            {active.map((leg) => <option value={leg.id} key={leg.id}>{leg.role || "Leg"} · {leg.id}</option>)}
          </select>
          <button className="desk-btn" disabled={!!busy || !!staleLeg || !url.trim() || (!!legId && (loading || !!legsError))}>
            {busy === "play" ? "Requesting…" : "Play audio"}
          </button>
        </div>
        {status("play")}
      </form>
      <p className="capability">FreJun Teler supports cold transfer and 1:1 direct bridging. Three-way merge is unavailable.</p>
    </div>
  );
}
