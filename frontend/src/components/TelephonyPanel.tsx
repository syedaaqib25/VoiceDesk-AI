import { useState, type FormEvent } from "react";

import { fetchTelephony, saveTelephony } from "@/lib/api";
import type { Credential, RouteUpdate, RuntimeStatus, Telephony } from "@/lib/types";
import { EndpointLinks } from "./WebhooksPanel";
import { Feedback, useSettings } from "./WorkspaceSettings";

const credentials = {
  byo_teler_api_key: "FreJun API key",
  byo_teler_webhook_secret: "Webhook secret",
  byo_gemini_api_key: "Gemini API key (optional)",
  sip_password: "SIP password",
  sip_trunk_pin: "SIP trunk PIN",
} satisfies Record<Credential, string>;

function SecretField({ route, name, owner }: { route: Telephony; name: Credential; owner: boolean }) {
  const [clear, setClear] = useState(false);
  const configured = route[`${name}_configured`];
  const hint = route[`${name}_hint`];
  const label = credentials[name];
  return <div className="secret-field">
    <div><label htmlFor={name}>{label}</label>
      <small data-active={configured && !clear}>{clear ? "Will clear on save" :
        configured ? (hint || "••••") + " Configured" : "Not configured"}</small>
    </div>
    {owner && <div className="secret-control">
      {clear && <input type="hidden" name={"clear_" + name} value="yes" />}
      <input id={name} name={name} type="password" autoComplete="new-password" spellCheck={false}
        maxLength={name === "sip_trunk_pin" ? 64 : name === "sip_password" ? 512 : 4096}
        disabled={clear} placeholder={clear ? "Removal pending" : configured ? "Keep existing" : "Enter value"} />
      {configured && <button type="button" className="desk-btn" aria-label={(clear ? "Undo clear " : "Clear ") + label}
        onClick={() => setClear(!clear)}>{clear ? "Undo" : "Clear"}</button>}
    </div>}
  </div>;
}

function Usage({ name, used, limit, unlimited }: { name: string; used: number; limit: number; unlimited?: boolean }) {
  return <div><small>{name}</small>
    <strong className="font-mono">{used.toLocaleString()} / {unlimited ? "Unlimited" : limit.toLocaleString()}</strong>
    {!unlimited && <progress className="conversion-meter" aria-label={name} value={Math.min(used, limit)} max={limit || 1} />}
  </div>;
}

function changedFields(route: Telephony, fields: FormData): RouteUpdate {
  const patch: RouteUpdate = {};
  for (const name of Object.keys(credentials) as Credential[]) {
    const value = String(fields.get(name) ?? "");
    if (fields.has("clear_" + name)) patch[name] = "";
    else if (value.trim()) patch[name] = value;
  }
  for (const name of ["byo_teler_from_number", "sip_domain", "sip_uri", "sip_username", "sip_handoff_uri"] as const) {
    const value = String(fields.get(name) ?? "").trim();
    if (fields.has(name) && value !== route[name]) patch[name] = value;
  }
  const mode = fields.get("teler_mode");
  const transport = fields.get("sip_transport");
  const auth = fields.get("sip_auth_mode");
  if (mode !== route.teler_mode && (mode === "voice_app" || mode === "sip_trunk")) patch.teler_mode = mode;
  if (transport !== route.sip_transport && (transport === "udp" || transport === "tcp" || transport === "tls")) {
    patch.sip_transport = transport;
  }
  if (auth !== route.sip_auth_mode && (auth === "ip_acl" || auth === "credentials")) patch.sip_auth_mode = auth;
  return patch;
}

export function TelephonyPanel({ owner, runtime, onSaved }: {
  owner: boolean;
  runtime: RuntimeStatus | null;
  onSaved: (route: Telephony) => void;
}) {
  const { data: route, setData, pending } = useSettings(fetchTelephony);
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  if (!route) return pending;
  const byo = route.billing_mode === "byo_frejun";
  const production = (route.environment ?? runtime?.environment)?.trim().toLowerCase() === "production";
  const vaultBlocked = production && !(route.vault_key_configured ?? runtime?.vault_key_configured);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!route || !owner || busy) return;
    const patch = changedFields(route, new FormData(event.currentTarget));
    setSuccess("");
    setError("");
    if (!Object.keys(patch).length) return setSuccess("No changes to save.");
    setBusy(true);
    try {
      const saved = await saveTelephony(patch);
      setData(saved);
      setVersion((v) => v + 1);
      setSuccess("Telephony settings saved.");
      onSaved(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save telephony settings.");
    } finally {
      setBusy(false);
    }
  }

  return <>
    {vaultBlocked && <div role="alert" className="setup-notice">
      <strong>Credential storage unavailable</strong>
      Ask the platform administrator to configure a valid APP_ENCRYPTION_KEY in production.
      You can still review the connection and update routing settings.
    </div>}
    <section className="settings-sheet">
      <header className="settings-heading">
        <h2>{byo ? "BYO-FreJun" : "Managed Channels"}</h2>
        <span data-active={route.status === "active"}>{route.status.replace("_", " ")}{!owner && " · Read only"}</span>
      </header>
      <div className="route-usage">
        <div><small>{byo ? "Caller number" : "Managed DID"}</small>
          <strong className="font-mono">{byo ? route.byo_teler_from_number || "Not set" : route.managed_did_number || "Pending allocation"}</strong>
        </div>
        <Usage name="Concurrent channels" used={route.active_channels} limit={route.max_concurrent_calls} />
        <Usage name="Minutes this month" used={route.minutes_used_this_month} limit={route.monthly_minute_cap} unlimited={!route.monthly_minute_cap} />
      </div>
      <p>{byo ? "Use these workspace URLs in your FreJun Voice App." : "The platform routes these shared endpoints by assigned number."}</p>
      <EndpointLinks urls={route} />
    </section>
    <form key={version} className="settings-sheet" onSubmit={submit} onChange={() => setSuccess("")}>
      {owner && !vaultBlocked && <p>Leave secrets blank to keep them. Clear removes a stored value when you save.</p>}
      <fieldset disabled={busy || !owner} className="settings-fields">
        {byo && <>
          <h2>FreJun credentials</h2>
          {owner && <label className="secret-field">Caller number
            <input name="byo_teler_from_number" type="tel" placeholder="E.164 with country code"
              pattern="[+][1-9][0-9]{5,14}" defaultValue={route.byo_teler_from_number} />
          </label>}
          <SecretField name="byo_teler_api_key" route={route} owner={owner && !vaultBlocked} />
          <SecretField name="byo_teler_webhook_secret" route={route} owner={owner && !vaultBlocked} />
          <SecretField name="byo_gemini_api_key" route={route} owner={owner && !vaultBlocked} />
        </>}
        <h2>Call routing</h2>
        <div className="mode-choice">
          <label><input type="radio" name="teler_mode" value="voice_app" defaultChecked={route.teler_mode === "voice_app"} />Voice App</label>
          <label><input type="radio" name="teler_mode" value="sip_trunk" defaultChecked={route.teler_mode === "sip_trunk"} />Elastic SIP Trunking</label>
        </div>
        <p>Voice App uses the callback URLs above. For SIP, configure FreJun and your PBX or LiveKit trunk with matching transport and authentication. VoiceDesk stores the configuration and requests cold transfers. It does not run an SBC or provision a peer.</p>
        <div className="settings-pair">
          <label>SIP domain<input name="sip_domain" pattern="[a-zA-Z0-9.\-]*" maxLength={253} placeholder="Your PBX hostname" defaultValue={route.sip_domain} /></label>
          <label>SIP URI<input name="sip_uri" maxLength={256} placeholder="sip:user@host" defaultValue={route.sip_uri} /></label>
          <label>Transport<select name="sip_transport" defaultValue={route.sip_transport}>
            <option value="tls">TLS</option><option value="tcp">TCP</option><option value="udp">UDP</option>
          </select></label>
          <label>Authentication<select name="sip_auth_mode" defaultValue={route.sip_auth_mode}>
            <option value="ip_acl">IP ACL</option><option value="credentials">Credentials</option>
          </select></label>
          <label>SIP username<input name="sip_username" maxLength={128} autoComplete="off" defaultValue={route.sip_username} /></label>
          <label>SIP handoff URI<input name="sip_handoff_uri" maxLength={256} placeholder="sip:help@host" defaultValue={route.sip_handoff_uri} /></label>
        </div>
        <p>In SIP mode, leave the live transfer number blank to use the handoff URI. An entered number takes priority.</p>
        <SecretField name="sip_password" route={route} owner={owner && !vaultBlocked} />
        <SecretField name="sip_trunk_pin" route={route} owner={owner && !vaultBlocked} />
        {owner && <div className="settings-heading">
          <button className="agent-action primary">{busy ? "Saving…" : "Save telephony"}</button>
          <Feedback error={error} success={success} />
        </div>}
      </fieldset>
    </form>
  </>;
}
