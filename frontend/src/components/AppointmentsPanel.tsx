"use client";

import { useEffect, useState } from "react";

import {
  bookAppointment,
  cancelAppointment,
  fetchAvailability,
  rescheduleAppointment,
} from "@/lib/api";
import type { Appointment, Playbook } from "@/lib/types";

interface AppointmentsPanelProps {
  appointments: Appointment[];
  activePlaybook: Playbook | null;
  onChanged: () => Promise<void>;
}

export function AppointmentsPanel({
  appointments,
  activePlaybook,
  onChanged,
}: AppointmentsPanelProps) {
  const [dateStr, setDateStr] = useState(() => {
    const now = new Date();
    return [now.getFullYear(), String(now.getMonth()+1).padStart(2,"0"), String(now.getDate()).padStart(2,"0")].join("-");
  });
  const [booking, setBooking] = useState(false);
  const [slots, setSlots] = useState<string[]>([]);
  const [callerName, setCallerName] = useState("");
  const [callerPhone, setCallerPhone] = useState("");
  const [serviceType, setServiceType] = useState("Consultation");
  const [selectedSlot, setSelectedSlot] = useState("");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchAvailability(dateStr, activePlaybook?.slug)
      .then((res) => {
        if (!active) return;
        setSlots(res.slots);
        setSelectedSlot(res.slots[0] ?? "");
      })
      .catch(() => {
        if (active) setSlots([]);
      });
    return () => {
      active = false;
    };
  }, [dateStr, activePlaybook?.slug, appointments.length]);

  async function handleBook(e: React.FormEvent) {
    e.preventDefault();
    if (booking) return;
    setBooking(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await bookAppointment({
        playbook_slug: activePlaybook?.slug,
        caller_name: callerName,
        caller_phone: callerPhone,
        service_type: serviceType,
        slot_start: selectedSlot,
      });
      setCallerName("");
      setCallerPhone("");
      setStatusMsg(`Booked ${selectedSlot}`);
      await onChanged();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Booking failed");
    } finally {
      setBooking(false);
    }
  }

  return (
    <div className={appointments.length ? "schedule-layout" : "open-schedule"}>
      <div className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg overflow-hidden">
        <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex items-center justify-between">
          <h2 className="text-base font-medium text-[var(--text-primary)]">
            Scheduled Appointments <span className="row-count">{appointments.length}</span>
          </h2>
        </div>
        {appointments.length === 0 ? (
          <div className="p-6 text-sm text-[var(--text-secondary)]">
            <strong className="empty-title">The schedule is open</strong>
            Book an open slot below. Appointments made by the voice agent appear here too.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="ledger-table appointments-table" aria-label="Scheduled appointments">
              <thead>
                <tr className="text-[var(--text-muted)] border-b border-[var(--border-subtle)]">
                  <th className="py-2.5 px-4 font-normal">Caller</th>
                  <th className="py-2.5 px-4 font-normal">Service</th>
                  <th className="py-2.5 px-4 font-normal text-right">Slot</th>
                  <th className="py-2.5 px-4 font-normal">Status</th>
                  <th className="py-2.5 px-4 font-normal text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {appointments.map((appt) => (
                  <tr key={appt.id}>
                    <td className="py-3 px-4">
                      <div className="text-[var(--text-primary)] font-medium">
                        {appt.caller_name}
                      </div>
                      <div className="font-mono text-[var(--text-muted)] num">
                        {appt.caller_phone}
                      </div>
                    </td>
                    <td className="py-3 px-4 text-[var(--text-secondary)]">{appt.service_type}</td>
                    <td className="py-3 px-4 font-mono text-[var(--text-primary)] num">
                      <time dateTime={appt.slot_start}>{appt.slot_start.replace("T", " ")}</time>
                    </td>
                    <td className="py-3 px-4 font-mono text-[var(--text-secondary)]">
                      <span className="call-state" data-status={appt.status}>{appt.status}</span>
                    </td>
                    <td className="text-right">
                      {appt.status !== "cancelled" && slots[0] && (
                        <button
                          type="button"
                          onClick={async () => {
                            await rescheduleAppointment(appt.id, slots[0]);
                            await onChanged();
                          }}
                          className="px-2 py-1 rounded border border-[var(--border-strong)] text-[var(--text-primary)] hover:border-[var(--text-secondary)]"
                        >
                          Move to next open
                        </button>
                      )}
                      {appt.status !== "cancelled" && (
                        <button
                          type="button"
                          onClick={async () => {
                            await cancelAppointment(appt.id);
                            await onChanged();
                          }}
                          className="px-2 py-1 rounded border border-[var(--status-danger)] text-[var(--status-danger)] hover:bg-[var(--pill-danger-bg)]"
                        >
                          Cancel
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <form
        onSubmit={handleBook}
        className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-4 flex flex-col gap-3"
      >
        {activePlaybook && <div className="schedule-hours"><span>Booking hours</span><strong>{String(activePlaybook.open_hour).padStart(2,"0")}:00 – {String(activePlaybook.close_hour).padStart(2,"0")}:00</strong><small>{activePlaybook.slot_minutes}-minute slots</small></div>}
        <h3 className="text-sm font-medium text-[var(--text-primary)]">Book Open Slot</h3>
        <div>
          <label htmlFor="appt-date" className="block text-xs text-[var(--text-secondary)] mb-1">
            Date
          </label>
          <input
            id="appt-date"
            type="date"
            value={dateStr}
            onChange={(e) => setDateStr(e.target.value)}
            className="w-full h-9 px-2.5 text-xs font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
          />
        </div>
        <div>
          <label htmlFor="appt-slot" className="block text-xs text-[var(--text-secondary)] mb-1">
            Open slots ({slots.length})
          </label>
          <select
            id="appt-slot"
            value={selectedSlot}
            onChange={(e) => setSelectedSlot(e.target.value)}
            className="w-full h-9 px-2.5 text-xs font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
          >
            {slots.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="appt-name" className="block text-xs text-[var(--text-secondary)] mb-1">
            Caller name
          </label>
          <input
            id="appt-name"
            required
            type="text"
            value={callerName}
            onChange={(e) => setCallerName(e.target.value)}
            className="w-full h-9 px-2.5 text-xs bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
          />
        </div>
        <div>
          <label htmlFor="appt-phone" className="block text-xs text-[var(--text-secondary)] mb-1">
            Caller phone
          </label>
          <input
            id="appt-phone"
            required
            type="tel"
            value={callerPhone}
            onChange={(e) => setCallerPhone(e.target.value)}
            placeholder="+91..."
            className="w-full h-9 px-2.5 text-xs font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
          />
        </div>
        <div>
          <label htmlFor="appt-service" className="block text-xs text-[var(--text-secondary)] mb-1">
            Service
          </label>
          <input
            id="appt-service"
            required
            type="text"
            value={serviceType}
            onChange={(e) => setServiceType(e.target.value)}
            className="w-full h-9 px-2.5 text-xs bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
          />
        </div>
        {errorMsg && <p className="text-xs text-[var(--status-danger)]">{errorMsg}</p>}
        {statusMsg && <p className="text-xs text-[var(--status-success)]">{statusMsg}</p>}
        <button
          type="submit"
          disabled={booking || !selectedSlot}
          className="h-9 px-3 text-xs font-medium rounded bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] disabled:opacity-50 text-[var(--text-primary)]"
        >
          {booking ? "Booking…" : "Confirm Booking"}
        </button>
      </form>
    </div>
  );
}
