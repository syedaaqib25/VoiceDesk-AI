"use client";

import { ArrowRight, CalendarCheck, Headphones, KeyRound, LoaderCircle, Mail, PhoneForwarded } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { BrandMark } from "@/components/BrandMark";
import { Waveform } from "@/components/VoicePipeline";
import { fetchMe, fetchRuntimeStatus, getOpsToken, login, OpsAuthError, setOpsToken, signup } from "@/lib/api";
import type { UserProfile } from "@/lib/types";

export function SessionGate({ children }: {
  children: (identity: string, profile: UserProfile | null, lock: () => void) => ReactNode;
}) {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [creating, setCreating] = useState(false);
  const [byo, setByo] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [identity, setIdentity] = useState("");
  const [checking, setChecking] = useState(true);
  const [tokenMode, setTokenMode] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sandbox, setSandbox] = useState(false);

  useEffect(() => {
    let current = true;
    async function check() {
      try {
        const user = await fetchMe();
        if (!current) return;
        setOpsToken("");
        setProfile(user);
        setIdentity(user.email);
      } catch (err) {
        if (!current) return;
        if (!(err instanceof OpsAuthError)) {
          setError("Could not check your session. Check the connection and sign in again.");
          return;
        }
        try {
          const runtime = await fetchRuntimeStatus();
          if (!current) return;
          if (!runtime.ops_auth_required && runtime.environment === "sandbox") {
            setOpsToken("");
            setSandbox(true);
          } else if (getOpsToken()) {
            setIdentity("Operator token");
          }
        } catch (failed) {
          if (current && failed instanceof OpsAuthError) setOpsToken("");
        }
      } finally {
        if (current) setChecking(false);
      }
    }
    void check();
    return () => { current = false; };
  }, []);

  useEffect(() => {
    if (!identity) return;
    function expire() {
      setOpsToken("");
      setProfile(null);
      setIdentity("");
      setCreating(false);
      setError("Your session expired. Sign in again.");
    }
    window.addEventListener("voicedesk:unauthorized", expire);
    return () => window.removeEventListener("voicedesk:unauthorized", expire);
  }, [identity]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || (creating && byo && !accepted)) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      if (tokenMode) {
        setOpsToken(String(fields.get("token")).trim());
        if (!getOpsToken()) throw new Error("Allow session storage and enter a valid token.");
        const runtime = await fetchRuntimeStatus();
        if (!runtime.ops_auth_required) throw new Error("This workspace does not require a token.");
        setIdentity("Operator token");
      } else {
        const email = String(fields.get("email")).trim();
        const password = String(fields.get("password"));
        const profile = creating ? await signup({
          email, password,
          full_name: String(fields.get("full_name")).trim(),
          industry: String(fields.get("industry")).trim(),
          business_name: String(fields.get("business_name")).trim(),
          requested_channels: Number(fields.get("requested_channels")),
          billing_mode: byo ? "byo_frejun" : "managed",
          byo_terms_accepted: byo && accepted,
        }) : await login(email, password);
        setProfile(profile);
        setAccepted(false);
        setOpsToken("");
        setIdentity(profile.email);
      }
    } catch (err) {
      setOpsToken("");
      setError(err instanceof Error ? err.message : "Could not sign in. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (checking) return <main className="session-check"><p role="status">Checking session…</p></main>;
  if (identity) return children(identity, profile, () => {
    setProfile(null);
    setCreating(false);
    setOpsToken("");
    setIdentity("");
    setError("");
    setTokenMode(false);
  });

  return (
    <main className="login-screen" data-signup={creating}>
      <section className="signin-intro" aria-label="VoiceDesk AI">
        <div className="signin-brand"><BrandMark /> VoiceDesk AI</div>
        <div className="signin-story">
          <h2>From the first ring to the follow-up.</h2>
          <p>Run your AI receptionist and manage the calls that need a human response.</p>
          <div className="signin-signal" aria-hidden="true">
            <Waveform />
            <div><span>FreJun Teler</span><span>Gemini Live</span></div>
          </div>
          <ul>
            <li><Headphones aria-hidden="true" /><div><strong>Monitor live calls</strong>
              Follow the transcript, coach the agent privately or take over.</div></li>
            <li><CalendarCheck aria-hidden="true" /><div><strong>Manage bookings</strong>
              Review appointments and move callers to an open slot.</div></li>
            <li><PhoneForwarded aria-hidden="true" /><div><strong>Return missed calls</strong>
              Start a callback from the queue and track the outcome.</div></li>
          </ul>
        </div>
      </section>
      <section className="signin-card" aria-labelledby="signin-heading">
        <form key={creating ? "signup" : "signin"} className="operator-form" onSubmit={submit} aria-busy={busy}>
          <div>
            <h1 id="signin-heading">{creating ? "Create Business Account" : "Sign in"}</h1>
            <p>{creating ? "Choose who manages your phone service." : tokenMode ? "Enter your operator token to open Live Ops." : "Use your work account to open Live Ops."}</p>
          </div>
          {creating && <fieldset className="plans" disabled={busy}>
            <legend className="sr-only">Phone service</legend>
            {["Managed Channels", "BYO-FreJun"].map((name, index) => (
              <label key={name}>
                <input type="radio" name="billing_mode" checked={byo === Boolean(index)}
                  value={index ? "byo_frejun" : "managed"}
                  onChange={() => { setByo(Boolean(index)); setAccepted(false); }} />
                <span><strong>{name}</strong>
                  <small>{index ? "Lower SaaS tier" : "Turnkey · Higher tier"}</small>
                  {index ? "Connect your FreJun API key, webhook secret and caller number after signup. Gemini key optional."
                    : "We set up the carrier, FreJun numbers and channels. Calls stay paused until provisioning."}
                </span>
              </label>
            ))}
          </fieldset>}
          {tokenMode ? (
            <label>Operator access token
              <input key="token" name="token" type="password" autoComplete="off" spellCheck={false} required />
            </label>
          ) : (
            <div className={creating ? "account-fields" : "grid gap-4"}>
              {creating && <>
                <label>Business name<input name="business_name" autoComplete="organization" minLength={2} maxLength={120} required /></label>
                <label>Industry<input name="industry" placeholder="e.g. Healthcare" minLength={2} maxLength={80} required /></label>
                <label>Full name<input name="full_name" autoComplete="name" maxLength={120} required /></label>
                <label>Requested channels (1–50)<input name="requested_channels" type="number" min={1} max={50} defaultValue={1} required /></label>
              </>}
              <label>Email
                <input name="email" type="email" autoCapitalize="none" autoComplete="username" spellCheck={false}
                  maxLength={320} required placeholder="you@company.com" />
              </label>
              <label>Password
                <input name="password" type="password" autoComplete={creating ? "new-password" : "current-password"}
                  minLength={creating ? 8 : undefined} maxLength={256} placeholder={creating ? "At least 8 characters" : undefined} required />
              </label>
            </div>
          )}
          {creating && byo && <label className="terms">
            <input type="checkbox" name="byo_terms_accepted" checked={accepted} required
              onChange={(e) => setAccepted(e.target.checked)} />
            I accept responsibility for FreJun KYC, carrier charges, lawful calling and liability for my account.
          </label>}
          {error && <p role="alert">{error}</p>}
          <button className="agent-action primary" disabled={busy || (creating && byo && !accepted)}>
            {busy ? <>{creating ? "Creating account…" : "Signing in…"} <LoaderCircle className="animate-spin" size={16} aria-hidden="true" /></>
              : <>{creating ? "Create Business Account" : "Sign In"} <ArrowRight size={16} aria-hidden="true" /></>}
          </button>
          {!creating && <button className="switch-method" type="button" disabled={busy}
            onClick={() => { setTokenMode(!tokenMode); setError(""); }}>
            {tokenMode ? <Mail size={16} aria-hidden="true" /> : <KeyRound size={16} aria-hidden="true" />}
            {tokenMode ? "Use email and password" : "Use an operator token"}
          </button>}
          <button className="switch-method account-switch" type="button" disabled={busy} onClick={() => {
            setCreating(!creating); setTokenMode(false); setError(""); setByo(false); setAccepted(false);
          }}>{creating ? "Back to Sign In" : "Create Business Account"}</button>
          {!creating && sandbox && <div className="sandbox-access"><button className="agent-action" type="button" disabled={busy}
            onClick={() => setIdentity("Local sandbox")}>Open local sandbox</button></div>}
        </form>
      </section>
    </main>
  );
}
