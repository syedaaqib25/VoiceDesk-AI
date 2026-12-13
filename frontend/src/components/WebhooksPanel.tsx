import { useState } from "react";
import { Check, Copy, ShieldCheck } from "lucide-react";

import type { RuntimeStatus, WebhookReceipt } from "@/lib/types";

interface WebhooksPanelProps {
  receipts: WebhookReceipt[];
  runtime?: RuntimeStatus | null;
}

export function WebhooksPanel({ receipts, runtime }: WebhooksPanelProps) {
  const [search, setSearch] = useState("");
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null);
  const term = search.trim().toLowerCase();
  const matches = receipts.filter((r) =>
    (r.event_id + " " + r.event_type).toLowerCase().includes(term)
  );

  async function copyEndpoint(label: string, value: string) {
    if (!value || typeof navigator === "undefined" || !navigator.clipboard) return;
    await navigator.clipboard.writeText(value);
    setCopiedUrl(label);
    setTimeout(() => setCopiedUrl(null), 1500);
  }

  return (
    <div className="flex flex-col gap-5">
      {runtime && (
        <section
          aria-label="Deployment integration readiness"
          className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-4 flex flex-col gap-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
            <div>
              <h2 className="text-base font-medium text-[var(--text-primary)]">
                Deployment &amp; Telephony Endpoints
              </h2>
              <p className="text-xs text-[var(--text-secondary)] mt-0.5">
                Live credential checks and FreJun Voice App callback URLs from backend configuration.
              </p>
            </div>
            <span
              className="px-2.5 py-0.5 rounded font-mono text-xs uppercase"
              style={{
                backgroundColor: runtime.ready_for_calls
                  ? "var(--pill-success-bg)"
                  : "var(--pill-warning-bg)",
                color: runtime.ready_for_calls
                  ? "var(--status-success)"
                  : "var(--status-warning)",
              }}
            >
              {runtime.environment} · {runtime.ready_for_calls ? "ready" : "setup incomplete"}
            </span>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
            {[
              { label: "Teler API Key", ok: runtime.teler_api_configured },
              { label: "Webhook HMAC Secret", ok: runtime.webhook_secret_configured },
              { label: "Gemini Live Key", ok: runtime.gemini_configured },
              {
                label: "Caller ID",
                ok: runtime.teler_from_configured,
                meta: runtime.teler_from_number || undefined,
              },
            ].map((item) => (
              <div
                key={item.label}
                className="rounded border border-[var(--border-subtle)] bg-[var(--surface-base)] px-3 py-2"
              >
                <div className="text-[var(--text-muted)]">{item.label}</div>
                <div
                  className="mt-0.5 font-mono"
                  style={{ color: item.ok ? "var(--status-success)" : "var(--status-warning)" }}
                >
                  {item.ok ? item.meta ?? "Configured" : "Missing"}
                </div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            {[
              { key: "flow", label: "Incoming Call URL", value: runtime.flow_url },
              { key: "webhooks", label: "Call Status URL", value: runtime.webhooks_url },
            ].map((ep) => (
              <div
                key={ep.key}
                className="flex items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--surface-base)] px-3 py-2"
              >
                <div className="min-w-0">
                  <div className="text-[var(--text-muted)]">{ep.label}</div>
                  <div className="font-mono text-[var(--text-primary)] truncate">{ep.value}</div>
                </div>
                <button
                  type="button"
                  aria-label={`Copy ${ep.label}`}
                  onClick={() => void copyEndpoint(ep.key, ep.value)}
                  className="h-7 px-2 rounded border border-[var(--border-strong)] bg-[var(--surface-panel)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 shrink-0"
                >
                  {copiedUrl === ep.key ? <Check size={13} /> : <Copy size={13} />}
                  <span>{copiedUrl === ep.key ? "Copied" : "Copy"}</span>
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      <div className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg overflow-hidden">
        <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex items-center justify-between">
          <div>
            <h2 className="text-base font-medium text-[var(--text-primary)]">
              HMAC-SHA256 Webhook Audit Log ({receipts.length})
            </h2>
            <p className="text-xs text-[var(--text-secondary)] mt-0.5">
              Deduplicated by X-Teler-Event-Id and verified against X-Teler-Timestamp + X-Teler-Signature.
            </p>
          </div>
        </div>
        {receipts.length > 0 && (
          <div className="audit-filter">
            <label htmlFor="receipt-search">Find delivery</label>
            <input
              id="receipt-search"
              type="search"
              placeholder="Event ID or type…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <span>
              {matches.length} of {receipts.length}
            </span>
          </div>
        )}
        {receipts.length === 0 ? (
          <div className="p-6 text-sm text-[var(--text-secondary)]">
            <ShieldCheck size={26} aria-hidden="true" className="audit-icon" />
            <strong className="empty-title">Awaiting the first delivery</strong>
            Place an outbound call or route an inbound call to your FreJun Voice App. Each signed
            webhook appears here with its verification status and receipt timestamp.
          </div>
        ) : !matches.length ? (
          <p className="p-4 text-sm" role="status">
            No matching deliveries.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="text-[var(--text-muted)] border-b border-[var(--border-subtle)]">
                  <th className="py-2.5 px-4 font-normal">Event ID</th>
                  <th className="py-2.5 px-4 font-normal">Type</th>
                  <th className="py-2.5 px-4 font-normal">Signature</th>
                  <th className="py-2.5 px-4 font-normal text-right">Received (UTC)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {matches.map((row) => (
                  <tr key={row.event_id}>
                    <td className="py-3 px-4 font-mono text-[var(--text-primary)] num">
                      {row.event_id}
                    </td>
                    <td className="py-3 px-4 font-mono text-[var(--text-secondary)]">
                      {row.event_type}
                    </td>
                    <td className="py-3 px-4">
                      <span
                        className="px-2 py-0.5 rounded font-mono text-xs"
                        style={{
                          backgroundColor: row.signature_valid
                            ? "var(--pill-success-bg)"
                            : "var(--pill-danger-bg)",
                          color: row.signature_valid
                            ? "var(--status-success)"
                            : "var(--status-danger)",
                        }}
                      >
                        {row.signature_valid ? "verified" : "rejected"}
                      </span>
                    </td>
                    <td className="py-3 px-4 font-mono text-[var(--text-muted)] text-right num">
                      {row.received_at}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
