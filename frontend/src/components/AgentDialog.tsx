"use client";

import { AudioLines, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { deletePlaybook, generatePlaybook } from "@/lib/api";
import type { Playbook } from "@/lib/types";

export function CreateAgentButton({ onClick }: { onClick: () => void }) {
  return <button type="button" className="agent-action primary" aria-haspopup="dialog" onClick={onClick}>
    <AudioLines aria-hidden="true" size={16} /> Create Agent with AI
  </button>;
}

export function AgentDialog({ target, onClose, onSuccess }: {
  target: Playbook | "create";
  onClose: () => void;
  onSuccess: (result: Playbook, deleted: boolean) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [prompt, setPrompt] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const creating = target === "create";

  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = new FormData(event.currentTarget);
    if (creating && prompt.trim().length < 10) {
      setError("Describe your agent in at least 10 characters.");
      return;
    }
    setError("");
    setPending(true);
    try {
      const result = creating
        ? await generatePlaybook({
            prompt: prompt.trim(),
            handoff_number: String(form.get("handoff")).trim() || undefined,
            activate: form.has("activate"),
          })
        : await deletePlaybook(target.slug);
      onSuccess(result, !creating);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save this change. Try again.");
      setPending(false);
    }
  }

  return (
    <dialog ref={dialog} className="agent-dialog" aria-labelledby="agent-heading"
      onCancel={(event) => { event.preventDefault(); if (!pending) onClose(); }}>
      <form className="operator-form" onSubmit={submit}>
        <div>
          <h2 id="agent-heading">{creating ? "Create Agent with AI" : "Delete agent?"}</h2>
          <p>{creating
            ? "Describe your business. Gemini will draft the greeting, voice, booking rules and FAQs."
            : <>Permanently delete <strong>{target.name}</strong>? {target.is_active
              ? "Another agent will take new calls." : "This cannot be undone."}</>}</p>
        </div>
        {creating && <>
          <div>
            <label htmlFor="agent-brief">Business description</label>
            <textarea id="agent-brief" name="prompt" rows={5} maxLength={2000} required
              autoComplete="off" value={prompt} onChange={(e) => setPrompt(e.target.value)}
              aria-describedby="brief-help" disabled={pending}
              placeholder="A bilingual receptionist for a bike workshop in Pune. Book 30-minute tune-ups from 9 am to 6 pm. Speak English and Hindi…" />
            <div className="brief-hint" id="brief-help">
              <span>Leave out private customer details.</span>
              <span className="font-mono tabular-nums">{prompt.length}/2000</span>
            </div>
          </div>
          <label>Human handoff number (optional)
            <input type="tel" className="font-mono tabular-nums" name="handoff" maxLength={32}
              autoComplete="off" disabled={pending} placeholder="Include country code…" />
          </label>
          <label className="activate-check">
            <input type="checkbox" name="activate" defaultChecked disabled={pending} />
            Use this agent for new calls immediately
          </label>
        </>}
        {error && <p role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="agent-action" onClick={onClose} disabled={pending}>Cancel</button>
          <button type="submit" className={creating ? "agent-action primary" : "agent-action danger"}
            disabled={pending}>
            {pending && <LoaderCircle size={16} aria-hidden="true" className="animate-spin" />}
            {creating ? (pending ? "Creating…" : "Create agent") : (pending ? "Deleting…" : "Delete agent")}
          </button>
        </div>
      </form>
    </dialog>
  );
}
