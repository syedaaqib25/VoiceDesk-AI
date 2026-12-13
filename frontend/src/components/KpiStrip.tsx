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
  const revenue = summary ? formatMoney(summary.estimated_recovered_revenue, currency) : "₹0";
  const booked = summary ? summary.appointments_booked + summary.appointments_rescheduled : 0;
  const rescheduled = summary?.appointments_rescheduled ?? 0;
  const recoveryPct = summary ? `${summary.recovery_rate_pct.toFixed(1)}%` : "0.0%";
  const recoveredCount = summary?.leads_recovered ?? 0;
  const totalLeads = summary?.missed_leads_total ?? 0;
  const activeCalls = summary?.active_calls ?? 0;
  const totalCalls = summary?.total_calls ?? 0;

  return (
    <section
      aria-label="Key revenue and call metrics"
      className="metric-strip grid grid-cols-2 lg:grid-cols-4 border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg divide-y lg:divide-y-0 lg:divide-x divide-[var(--border-subtle)]"
    >
      <div className="p-4 border-r border-[var(--border-subtle)] lg:border-r-0">
        <div className="text-[13px] text-[var(--text-secondary)]">Estimated recovered revenue</div>
        <div className="mt-1.5 text-[28px] leading-8 font-semibold text-[var(--text-primary)] font-mono num">
          {revenue}
        </div>
        <div className="mt-1 text-xs text-[var(--text-muted)]">
          Ticket avg {summary ? formatMoney(summary.avg_ticket_value, currency) : "—"}
        </div>
      </div>

      <div className="p-4">
        <div className="text-[13px] text-[var(--text-secondary)]">Appointments secured</div>
        <div className="mt-1.5 text-2xl leading-8 font-medium text-[var(--text-primary)] font-mono num">
          {booked}
        </div>
        <div className="mt-1 text-xs text-[var(--text-muted)] num">
          {rescheduled} rescheduled by voice
        </div>
      </div>

      <div className="p-4 border-r border-[var(--border-subtle)] lg:border-r-0">
        <div className="text-[13px] text-[var(--text-secondary)]">Missed-call recovery rate</div>
        <div className="mt-1.5 text-2xl leading-8 font-medium text-[var(--text-primary)] font-mono num">
          {recoveryPct}
        </div>
        <div className="mt-1 text-xs text-[var(--text-muted)] num">
          {recoveredCount} of {totalLeads} leads converted
          <progress className="conversion-meter" aria-label="Lead recovery rate" max={100} value={summary?.recovery_rate_pct ?? 0} />
        </div>
      </div>

      <div className="p-4">
        <div className="text-[13px] text-[var(--text-secondary)]">Live / total calls</div>
        <div className="mt-1.5 text-2xl leading-8 font-medium text-[var(--text-primary)] font-mono num">
          {activeCalls} <span className="text-base text-[var(--text-muted)]">/ {totalCalls}</span>
        </div>
        <div className="mt-1 flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
          <span
            className="inline-block h-1.5 w-1.5 rounded-full"
            style={{
              backgroundColor: sseConnected
                ? "var(--status-success)"
                : "var(--status-warning)",
            }}
          />
          {sseConnected ? "SSE stream live" : "Event stream offline"}
        </div>
      </div>
    </section>
  );
}
