"use client";

import { ArrowRight, LoaderCircle } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { BrandMark } from "@/components/BrandMark";
import { Waveform } from "@/components/VoicePipeline";
import { fetchMe, fetchRuntimeStatus, getOpsToken, login, OpsAuthError, setOpsToken } from "@/lib/api";

export function SessionGate({ children }: {
  children: (identity: string, lock: () => void) => ReactNode;
}) {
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
      setIdentity("");
      setError("Your session expired. Sign in again.");
    }
    window.addEventListener("voicedesk:unauthorized", expire);
    return () => window.removeEventListener("voicedesk:unauthorized", expire);
  }, [identity]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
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
        const profile = await login(String(fields.get("email")).trim(), String(fields.get("password")));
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

  if (checking) return <main className="login-screen"><p role="status">Checking session…</p></main>;
  if (identity) return children(identity, () => {
    setOpsToken("");
    setIdentity("");
    setError("");
    setTokenMode(false);
  });

  return (
    <main className="login-screen">
      <section className="signin-card" aria-labelledby="signin-heading">
        <div className="signin-brand"><BrandMark /> VoiceDesk AI <Waveform /></div>
        <form className="operator-form" onSubmit={submit}>
          <div>
            <h1 id="signin-heading">Sign in</h1>
            <p>Manage your voice agents, calls and bookings.</p>
          </div>
          {tokenMode ? (
            <label>Operator access token
              <input name="token" type="password" autoComplete="off" spellCheck={false} required />
            </label>
          ) : (
            <>
              <label>Email
                <input name="email" type="email" autoComplete="username" spellCheck={false}
                  maxLength={320} required placeholder="you@company.com" />
              </label>
              <label>Password
                <input name="password" type="password" autoComplete="current-password" required />
              </label>
            </>
          )}
          {error && <p role="alert">{error}</p>}
          <button className="agent-action primary" disabled={busy}>
            {busy ? <>Signing in… <LoaderCircle className="animate-spin" size={16} aria-hidden="true" /></>
              : <>Sign In <ArrowRight size={16} aria-hidden="true" /></>}
          </button>
          <button className="switch-method" type="button" disabled={busy}
            onClick={() => { setTokenMode(!tokenMode); setError(""); }}>
            {tokenMode ? "Use email and password" : "Use an operator token"}
          </button>
          {sandbox && <button className="agent-action" type="button" disabled={busy}
            onClick={() => setIdentity("Local sandbox")}>Open local sandbox</button>}
        </form>
      </section>
    </main>
  );
}
