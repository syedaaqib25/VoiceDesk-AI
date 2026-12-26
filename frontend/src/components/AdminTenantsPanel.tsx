import { useState, type FormEvent } from "react";

import { fetchTenants, provisionTenant } from "@/lib/api";
import type { AdminTenant, TenantPatch } from "@/lib/types";
import { Feedback, useSettings } from "./WorkspaceSettings";

interface Props {
  onInspect: (tenant: AdminTenant) => void;
  onSaved: (tenant: AdminTenant) => void;
}

export function AdminTenantsPanel({ onInspect, onSaved }: Props) {
  const { data, setData, pending } = useSettings(fetchTenants);
  const [slug, setSlug] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  if (!data) return pending;
  const current = data.find((row) => row.slug === slug) ?? data[0];
  if (!current) return <p>No workspaces registered.</p>;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !data) return;
    const form = new FormData(event.currentTarget);
    const patch: TenantPatch = {};
    const did = String(form.get("did") ?? "").trim() || null;
    if (current.billing_mode === "managed" && did !== current.managed_did_number) patch.managed_did_number = did;
    const status = form.get("status");
    if (status !== current.status && (status === "active" || status === "suspended" || status === "pending_setup")) {
      patch.status = status;
    }
    const notes = String(form.get("notes")).trim();
    if (notes !== current.notes) patch.notes = notes;
    for (const key of ["max_concurrent_calls", "monthly_minute_cap"] as const) {
      if (Number(form.get(key)) !== current[key]) patch[key] = Number(form.get(key));
    }
    setError("");
    setSuccess("");
    if (!Object.keys(patch).length) return setSuccess("No changes to save.");
    setBusy(true);
    try {
      const saved = await provisionTenant(current.slug, patch);
      setData(data.map((row) => row.slug === saved.slug ? saved : row));
      onSaved(saved);
      setSuccess(saved.business_name + " updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not provision this workspace.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="settings-layout platform-layout">
    <section className="settings-sheet">
      <h2>Workspaces <span className="row-count">{data.length}</span></h2>
      <div className="tenant-list">{data.map((row) =>
        <button key={row.slug} disabled={busy} aria-pressed={row.slug === current.slug}
          onClick={() => { setSlug(row.slug); setError(""); setSuccess(""); }}>
          <strong>{row.business_name}</strong>
          <small>{row.slug} · <span data-active={row.status === "active"}>{row.status.replace("_", " ")}</span></small>
        </button>)}</div>
    </section>
    <form key={current.slug} onSubmit={save} className="settings-sheet">
      <header className="settings-heading">
        <div><h2>{current.business_name}</h2><small>{current.industry} · {current.billing_mode === "managed" ? "Managed Channels" : "BYO-FreJun"}</small></div>
        <button type="button" className="desk-btn" disabled={busy} onClick={() => onInspect(current)}>Inspect workspace</button>
      </header>
      <fieldset className="settings-fields" disabled={busy}>
        <div className="settings-pair">
          <label>Workspace status<select name="status" defaultValue={current.status}>
            <option value="pending_setup">Pending setup</option>
            <option value="active">Active</option>
            <option value="suspended">Suspended</option>
          </select></label>
          {current.billing_mode === "managed" && <label>Managed DID number
            <input name="did" type="tel" pattern="[+][1-9][0-9]{5,14}" placeholder="E.164 with country code"
              title="Enter a unique number with + and country code" defaultValue={current.managed_did_number ?? ""} />
          </label>}
        </div>
        <div className="settings-pair">
          <label>Concurrent channels<input name="max_concurrent_calls" aria-label="Concurrent channels" aria-describedby="requested" type="number" min={0} max={1000000}
            required defaultValue={current.max_concurrent_calls} /><small id="requested">{current.requested_channels} requested</small></label>
          <label>Monthly minute cap<input name="monthly_minute_cap" aria-label="Monthly minute cap" aria-describedby="unlimited" type="number" min={0} max={2147483647}
            required defaultValue={current.monthly_minute_cap} /><small id="unlimited">0 means unlimited</small></label>
        </div>
        <label>Founder notes<textarea name="notes" rows={4} maxLength={4000} defaultValue={current.notes} /></label>
        <div className="settings-heading">
          <button className="agent-action primary">{busy ? "Saving…" : "Save workspace"}</button>
          <Feedback error={error} success={success} />
        </div>
      </fieldset>
    </form>
  </div>;
}
