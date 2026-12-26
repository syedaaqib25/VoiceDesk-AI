import type { RoiSummary } from "@/lib/types";

interface KpiStripProps {
  summary: RoiSummary | null;
  sseConnected: boolean;
}

export function formatMoney(amount: number, currency: string): string {
  const symbol = currency === "INR" ? "₹" : `${currency} `;
  return `${symbol}${Math.round(amount).toLocaleString("en-IN")}`;
}

export function KpiStrip({ summary, sseConnected }: KpiStripProps) {
  const currency = summary?.currency ?? "INR";
  const metrics = [
    {
      label: "Estimated recovered revenue",
      value: summary && formatMoney(summary.estimated_recovered_revenue, currency),
      detail: summary && `Avg. ticket ${formatMoney(summary.avg_ticket_value, currency)}`,
    },
    {
      label: "Appointments secured",
      value: summary && (summary.appointments_booked + summary.appointments_rescheduled).toLocaleString("en-IN"),
      detail: summary && `${summary.appointments_rescheduled.toLocaleString("en-IN")} rescheduled by voice`,
    },
    {
      label: "Missed-call recovery rate",
      value: summary && `${summary.recovery_rate_pct.toFixed(1)}%`,
      detail: summary && <>
        {summary.leads_recovered.toLocaleString("en-IN")} of {summary.missed_leads_total.toLocaleString("en-IN")} converted
        <progress className="conversion-meter" aria-label="Lead recovery rate" max={100} value={summary.recovery_rate_pct} />
      </>,
    },
    {
      label: "Live / total calls",
      value: summary && <>{summary.active_calls.toLocaleString("en-IN")} <span>/ {summary.total_calls.toLocaleString("en-IN")}</span></>,
      detail: <span className="stream-indicator" data-connected={sseConnected}>
        <i aria-hidden="true" />{sseConnected ? "SSE stream live" : "Event stream offline"}
      </span>,
    },
  ];

  return (
    <section aria-label="Key revenue and call metrics">
      <dl className="metric-strip num">
        {metrics.map(({ label, value, detail }) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd className="metric-value">{value ?? <span>—</span>}</dd>
            <dd className="metric-detail">{detail ?? "—"}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
