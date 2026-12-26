import { useState, type FormEvent } from "react";

import { changeMember, fetchTeam, inviteMember } from "@/lib/api";
import type { TeamMember } from "@/lib/types";
import { Feedback, useSettings } from "./WorkspaceSettings";

export function TeamPanel({ owner }: { owner: boolean }) {
  const { data, setData, pending } = useSettings(fetchTeam);
  const [resetId, setResetId] = useState<number | null>(null);
  const [inviting, setInviting] = useState(false);
  const [busy, setBusy] = useState<number | "invite" | null>(null);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  if (!data) return pending;
  const members = data.filter((m) => owner || m.role === "agent");
  const owners = members.filter((m) => m.is_active && m.role === "owner").length;

  async function save(id: number | "invite", action: () => Promise<TeamMember>, reset = false) {
    if (busy !== null) return;
    setBusy(id);
    setInviting(id === "invite");
    setError("");
    setSuccess("");
    try {
      const saved = await action();
      setData(id === "invite" ? [...members, saved] : members.map((m) => m.id === id ? saved : m));
      setResetId(null);
      setSuccess(reset ? "Password reset for " + saved.full_name + ". All previous sessions ended."
        : saved.full_name + (id === "invite" ? " can now sign in." : " updated."));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save this member.");
    } finally {
      setBusy(null);
    }
  }

  function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    void save("invite", async () => {
      const saved = await inviteMember({
        full_name: String(fields.get("full_name")).trim(),
        email: String(fields.get("email")).trim(),
        password: String(fields.get("password")),
        role: owner && fields.get("role") === "admin" ? "admin" : "agent",
      });
      form.reset();
      return saved;
    });
  }

  return <div className="settings-layout">
    <section className="settings-sheet">
      <h2>Team &amp; roles <span className="row-count">{members.length}</span></h2>
      <p>{owner ? "Manage admins and agents." : "You can view and manage agents."} Changing a role or deactivating a member signs them out.</p>
      {!inviting && <Feedback error={error} success={success} />}
      {!members.length && <p>No members yet. Invite an agent to handle calls.</p>}
      <ul>{members.map((m) => {
        const last = owners === 1 && m.role === "owner" && m.is_active;
        const disabled = busy !== null || last;
        const canReset = m.role === "agent" || (owner && m.role === "admin");
        const expanded = resetId === m.id;
        return <li className="member-line" key={m.id}>
          <div><strong>{m.full_name}</strong><small>{m.email}</small>
            <small data-active={m.is_active}>{m.is_active ? "Active" : "Inactive"}{last && " · Last active owner"}</small>
            {canReset && <button type="button" className="reset-trigger" disabled={busy !== null}
              aria-expanded={expanded} aria-label={"Reset password for " + m.full_name}
              onClick={() => {
                setResetId(expanded ? null : m.id);
                setError("");
                setSuccess("");
              }}>Reset password</button>}
          </div>
          {owner ? <select value={m.role} aria-label={"Role for " + m.full_name} disabled={disabled}
            onChange={(event) => {
              const role = event.target.value === "admin" ? "admin" : "agent";
              void save(m.id, () => changeMember(m.id, { role }));
            }}>
            {m.role === "owner" && <option value="owner">Owner</option>}
            <option value="admin">Admin</option><option value="agent">Agent</option>
          </select> : <span>Agent</span>}
          <button className="desk-btn" disabled={disabled}
            aria-label={(m.is_active ? "Deactivate " : "Reactivate ") + m.full_name}
            onClick={() => void save(m.id, () => changeMember(m.id, { is_active: !m.is_active }))}>
            {busy === m.id ? "Saving…" : m.is_active ? "Deactivate" : "Reactivate"}
          </button>
          {canReset && expanded && <form className="member-reset" onSubmit={(event) => {
            event.preventDefault();
            const password = String(new FormData(event.currentTarget).get("password"));
            void save(m.id, () => changeMember(m.id, { password }), true);
          }}>
            <label>New password for {m.full_name}
              <input name="password" type="password" required minLength={8} maxLength={256}
                autoComplete="new-password" disabled={busy !== null} pattern="(?:\s*\S){8,}\s*" />
            </label>
            <button className="desk-btn primary" disabled={busy !== null}>
              {busy === m.id ? "Resetting…" : "Confirm reset"}
            </button>
            <p>Use at least 8 non-space characters. Resetting signs this member out on all devices.</p>
          </form>}
        </li>;
      })}</ul>
    </section>
    <form className="settings-sheet" onSubmit={invite}>
      <h2>Invite member</h2>
      <p>Share the initial password securely. No email is sent.</p>
      <fieldset disabled={busy !== null} className="settings-fields">
        <label>Full name<input name="full_name" autoComplete="off" maxLength={120} required /></label>
        <label>Work email<input name="email" type="email" maxLength={320} autoComplete="off" required /></label>
        <label>Initial password<input name="password" type="password" placeholder="At least 8 characters"
          autoComplete="new-password" minLength={8} maxLength={256} required /></label>
        <label>Member role<select name="role" disabled={!owner} defaultValue="agent">
          <option value="agent">Agent</option>{owner && <option value="admin">Admin</option>}
        </select></label>
        <button className="agent-action primary">{busy === "invite" ? "Inviting…" : "Invite member"}</button>
      </fieldset>
      {inviting && <Feedback error={error} success={success} />}
    </form>
  </div>;
}
