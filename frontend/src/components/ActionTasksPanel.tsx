"use client";

import { ArrowUpRight, Check, ClipboardList, PhoneCall, Plus, Trash2, Undo2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { createTask, deleteTask, fetchTasks, startOutboundCall, updateTask } from "@/lib/api";
import type { ActionTask, CallRecord, TaskKind } from "@/lib/types";

const kinds = { booking: "Booked", inform: "Inform", direct_call: "Direct Call", follow_up: "Follow-Up" };
const sources = { ai_tool: "AI Tool", transcript_intent: "Transcript Note", operator: "Operator" };
const stamp = new Intl.DateTimeFormat(undefined, {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
});

interface Props {
  slug: string;
  revision: number;
  onInspect: (id: string) => void;
  onDial: (call: CallRecord) => void;
}

export function ActionTasksPanel({ slug, revision, onInspect, onDial }: Props) {
  const [tasks, setTasks] = useState<ActionTask[] | null>(null);
  const [failure, setFailure] = useState("");
  const [adding, setAdding] = useState(false);
  const [confirm, setConfirm] = useState<number | null>(null);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState<{ error: boolean; text: string } | null>(null);
  const request = useRef(0);

  const reload = useCallback(async () => {
    const seq = ++request.current;
    try {
      const list = await fetchTasks(slug);
      if (seq !== request.current) return;
      if (!Array.isArray(list)) throw new Error("Invalid task response.");
      setTasks(list);
      setFailure("");
    } catch (err) {
      if (seq === request.current) setFailure(err instanceof Error ? err.message : "Could not load tasks.");
    }
  }, [slug]);

  useEffect(() => {
    void reload();
  }, [reload, revision]);

  async function run(key: string, action: () => Promise<string>) {
    if (busy) return;
    setBusy(key);
    setNotice(null);
    try {
      const text = await action();
      setNotice({ text, error: false });
      setConfirm(null);
      await reload();
    } catch (err) {
      setNotice({ text: err instanceof Error ? err.message : "Action failed. Try again.", error: true });
    } finally {
      setBusy("");
    }
  }

  function addNote(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const value = (name: string) => String(data.get(name) ?? "").trim();
    if (value("title").length < 2) {
      setNotice({ error: true, text: "Enter at least two characters for the note." });
      return;
    }
    void run("add", async () => {
      await createTask({
        playbook_slug: slug, kind: value("kind") as TaskKind, title: value("title"),
        detail: value("detail"), target_person: value("target_person"), caller_name: value("caller_name"),
        caller_phone: value("caller_phone"), source: "operator",
      });
      setAdding(false);
      return "Note added.";
    });
  }

  const pending = tasks?.filter((t) => t.status === "pending").length;
  return (
    <section className="task-board" aria-labelledby="task-heading">
      <header>
        <h2 id="task-heading"><ClipboardList size={18} aria-hidden="true" />AI Tasks &amp; Notes</h2>
        {pending !== undefined && <span className="pending-count font-mono tabular-nums" data-open={pending > 0}>
          {pending} pending
        </span>}
        <button type="button" className="desk-btn note-new" aria-expanded={adding} disabled={!!busy}
          onClick={() => { setAdding(!adding); setNotice(null); setConfirm(null); }}>
          {!adding && <Plus size={15} aria-hidden="true" />}{adding ? "Cancel" : "Add note"}
        </button>
      </header>
      {adding && (
        <form onSubmit={addNote} className="note-form">
          <label>Note type
            <select name="kind" defaultValue="follow_up">
              <option value="follow_up">Follow-Up</option>
              <option value="inform">Inform</option>
              <option value="direct_call">Direct Call</option>
            </select>
          </label>
          <label>Note title<input name="title" required maxLength={140} autoComplete="off" /></label>
          <label>Caller name<input name="caller_name" maxLength={120} autoComplete="off" /></label>
          <label>Callback number<input className="font-mono tabular-nums" type="tel"
            name="caller_phone" maxLength={32} autoComplete="off" /></label>
          <label>Target person<input name="target_person" maxLength={120} autoComplete="off" /></label>
          <label>Details<textarea name="detail" rows={2} maxLength={1000} /></label>
          <button className="desk-btn primary" disabled={!!busy}>{busy === "add" ? "Saving…" : "Save note"}</button>
        </form>
      )}
      {notice && <p role={notice.error ? "alert" : "status"} className="desk-feedback">{notice.text}</p>}
      {failure && <p className="desk-feedback" role="alert">{failure}
        <button className="underline ml-2" onClick={() => void reload()}>Retry tasks</button></p>}
      {!failure && !tasks && <p className="note-empty" role="status">Loading notes…</p>}
      {!failure && tasks?.length === 0 && <p className="note-empty">
        <strong className="empty-title">No tasks yet</strong>
        Bookings and promises from calls appear here. Add a note to track a follow-up.
      </p>}
      {!!tasks?.length && <ul className="task-list">
        {tasks.map((task) => {
          const done = task.status === "done";
          const id = task.id;
          return (
            <li key={id} data-done={done}>
              <div className="note-meta">
                <span className="note-kind" data-kind={task.kind}>
                  {task.kind === "booking" && task.source !== "ai_tool" ? "Booking request" : kinds[task.kind]}
                </span>
                <span className="note-source">{sources[task.source]}</span>
                {task.status !== "pending" && <span>{done ? "Done" : "In progress"}</span>}
                <time className="font-mono tabular-nums" dateTime={task.created_at}>
                  {stamp.format(new Date(task.created_at))}
                </time>
              </div>
              <h3>{task.title}</h3>
              {task.detail && <p className="note-detail">{task.detail}</p>}
              <div className="note-people">
                {task.caller_name && <span>{task.caller_name}</span>}
                {task.caller_phone && <span className="font-mono tabular-nums">{task.caller_phone}</span>}
                {task.target_person && <span>For <strong>{task.target_person}</strong></span>}
              </div>
              <div className="note-actions">
                <button className="desk-btn" disabled={!!busy} onClick={() => void run("status"+id, async () => {
                  await updateTask(id, { status: done ? "pending" : "done" });
                  return done ? "Task reopened." : "Task marked done.";
                })}>
                  {done ? <Undo2 size={14} aria-hidden="true"/> : <Check size={14} aria-hidden="true"/>}
                  {busy === "status"+id ? "Updating…" : done ? "Reopen" : "Mark Done"}
                </button>
                {task.caller_phone.trim() && (
                  <button className="desk-btn dial-now" disabled={!!busy}
                    onClick={() => void run("dial"+id, async () => {
                      const call = await startOutboundCall({ to_number: task.caller_phone, playbook_slug: slug });
                      onDial(call);
                      return "Outbound call initiated.";
                    })}>
                    <PhoneCall size={14} aria-hidden="true" />
                    {busy === "dial"+id ? "Calling…" : "Direct Call Now"}
                  </button>
                )}
                {task.call_id && <button className="note-jump font-mono tabular-nums"
                  aria-label={`Jump to call ${task.call_id}`} onClick={() => onInspect(task.call_id!)}>
                  {task.call_id}<ArrowUpRight size={14} aria-hidden="true" />
                </button>}
                <button className="desk-btn note-delete" disabled={!!busy}
                  aria-label={`Delete note: ${task.title}`} onClick={() => setConfirm(id)}>
                  <Trash2 size={15} aria-hidden="true" />
                </button>
              </div>
              {confirm === id && <div className="note-actions confirm-delete" role="group" aria-label="Confirm deletion">
                Delete this note permanently?
                <button className="desk-btn" disabled={!!busy} onClick={() => setConfirm(null)}>Cancel</button>
                <button className="desk-btn danger" disabled={!!busy} onClick={() => void run("delete"+id, async () => {
                  await deleteTask(id);
                  return "Note deleted.";
                })}>{busy === "delete"+id ? "Deleting…" : "Delete note"}</button>
              </div>}
            </li>
          );
        })}
      </ul>}
      {tasks?.length === 200 && <p className="note-empty">Showing the first 200 tasks. Counts apply to this list.</p>}
    </section>
  );
}
