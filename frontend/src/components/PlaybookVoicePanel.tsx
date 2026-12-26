"use client";

import { Plus } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { CreateAgentButton } from "@/components/AgentDialog";
import { Waveform } from "@/components/VoicePipeline";
import { activatePlaybook, createPlaybook, updatePlaybook } from "@/lib/api";
import { languageLabel, languageOptions, normalizeLanguage, validLanguage } from "@/lib/languages";
import type { Playbook, VoiceOption } from "@/lib/types";

interface PlaybookVoicePanelProps {
  playbooks: Playbook[];
  activePlaybook: Playbook | null;
  voices: VoiceOption[];
  onSaved: () => Promise<void>;
  initialSlug: string;
  blocked?: boolean;
  onAgentAction: (target: Playbook | "create") => void;
}

function validateFaq(text: string) {
  try {
    const value: unknown = JSON.parse(text);
    if (value === null || typeof value !== "object") {
      return { error: "Use a JSON object or array." };
    }
    return { value };
  } catch {
    return { error: "Invalid JSON. Check quotes, commas and brackets." };
  }
}

export function PlaybookVoicePanel({
  playbooks,
  activePlaybook,
  voices,
  onSaved,
  initialSlug,
  onAgentAction, blocked,
}: PlaybookVoicePanelProps) {
  const [selectedSlug, setSelectedSlug] = useState(initialSlug || activePlaybook?.slug || "");
  const [creatingNew, setCreatingNew] = useState(false);
  const [newSlug, setNewSlug] = useState("");
  const [newName, setNewName] = useState("");
  const [newIndustry, setNewIndustry] = useState("");
  const [businessName, setBusinessName] = useState("");
  const [currency, setCurrency] = useState("INR");
  const [openHour, setOpenHour] = useState("9");
  const [closeHour, setCloseHour] = useState("18");
  const [slotMinutes, setSlotMinutes] = useState("30");
  const [faqJson, setFaqJson] = useState("{}");
  const faq = useMemo(() => validateFaq(faqJson), [faqJson]);
  const editedSlug = useRef("");
  const [voiceName, setVoiceName] = useState("Aoede");
  const [customVoiceMode, setCustomVoiceMode] = useState(false);
  const [languageCode, setLanguageCode] = useState("en-US");
  const [customLanguage, setCustomLanguage] = useState(false);
  const locale = normalizeLanguage(languageCode);
  const invalidLocale = !validLanguage(locale);
  const [handoffNumber, setHandoffNumber] = useState("");
  const [allowHandoff, setAllowHandoff] = useState(true);
  const [avgTicket, setAvgTicket] = useState("1500");
  const [greeting, setGreeting] = useState("");
  const [systemPrompt, setSystemPrompt] = useState("");
  const greetingCount = Array.from(greeting).length;
  const promptCount = Array.from(systemPrompt).length;
  const tooLong = greetingCount > 500 || promptCount > 4000;
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const current =
    playbooks.find((p) => p.slug === selectedSlug) ?? activePlaybook ?? playbooks[0] ?? null;

  useEffect(() => {
    if (activePlaybook && !selectedSlug) {
      setSelectedSlug(activePlaybook.slug);
    }
  }, [activePlaybook, selectedSlug]);

  useEffect(() => {
    // Background call events refresh playbooks even while the operator is typing.
    if (!current || creatingNew || current.slug === editedSlug.current) return;
    editedSlug.current = "";
    setBusinessName(current.business_name);
    setCurrency(current.currency);
    setOpenHour(String(current.open_hour));
    setCloseHour(String(current.close_hour));
    setSlotMinutes(String(current.slot_minutes));
    setFaqJson(current.faq_json ?? "{}");
    setVoiceName(current.voice_name);
    const known = voices.some((v) => v.voice_name === current.voice_name);
    setCustomVoiceMode(!known && voices.length > 0);
    setLanguageCode(current.language_code);
    setCustomLanguage(false);
    setHandoffNumber(current.handoff_number);
    setAllowHandoff(current.allow_human_handoff);
    setAvgTicket(String(current.avg_ticket_value));
    setGreeting(current.greeting ?? "");
    setSystemPrompt(current.system_prompt ?? "");
    setNotice(null);
  }, [current, voices, creatingNew]);

  if (!current) {
    return (
      <div className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-6 text-sm text-[var(--text-secondary)]">
        <strong className="empty-title">No playbooks loaded yet.</strong>
        Create an agent to set its voice, greeting and handoff rules.
      </div>
    );
  }

  function enterCreateMode() {
    editedSlug.current = "";
    setCreatingNew(true);
    setNewSlug("");
    setNewName("");
    setNewIndustry("Healthcare");
    setBusinessName("");
    setCurrency("INR");
    setOpenHour("9");
    setCloseHour("18");
    setSlotMinutes("30");
    setFaqJson('{\n  "hours": "Mon-Sat 9:00 AM to 6:00 PM"\n}');
    setAvgTicket("1500");
    setGreeting("Thank you for calling. How can I help you today?");
    setSystemPrompt(
      "You are the AI front-desk coordinator. Check open slots, confirm caller name and service, book appointments, and forward urgent callers to a human when requested."
    );
    setNotice(null);
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (!current || faq.error || tooLong || saving) return;
    if (invalidLocale) {
      document.getElementById("pb-lang")?.focus();
      return;
    }
    setSaving(true);
    setNotice(null);
    try {
      if (creatingNew) {
        const cleanSlug =
          newSlug
            .trim()
            .toLowerCase()
            .replace(/[^a-z0-9-]+/g, "-")
            .replace(/^-|-$/g, "") || "custom-business";
        const created = await createPlaybook({
          slug: cleanSlug,
          name: newName.trim() || businessName.trim() || cleanSlug,
          industry: newIndustry.trim() || "Service Business",
          business_name: businessName.trim(),
          greeting: greeting.trim(),
          system_prompt: systemPrompt.trim(),
          faq_json: faqJson.trim() || "{}",
          avg_ticket_value: Number(avgTicket) || 1500,
          currency: currency.trim().toUpperCase() || "INR",
          open_hour: Number(openHour),
          close_hour: Number(closeHour),
          slot_minutes: Number(slotMinutes),
          voice_name: voiceName.trim() || "Aoede",
          language_code: locale,
          handoff_number: handoffNumber.trim(),
          allow_human_handoff: allowHandoff,
          activate: true,
        });
        setCreatingNew(false);
        setSelectedSlug(created.slug);
        await onSaved();
        setNotice({ kind: "ok", text: `Created and activated ${created.business_name}` });
      } else {
        await updatePlaybook(current.slug, {
          business_name: businessName,
          currency: currency.trim().toUpperCase() || current.currency,
          open_hour: Number(openHour),
          close_hour: Number(closeHour),
          slot_minutes: Number(slotMinutes),
          faq_json: faqJson.trim() || "{}",
          voice_name: voiceName.trim() || "Aoede",
          language_code: locale,
          handoff_number: handoffNumber.trim(),
          allow_human_handoff: allowHandoff,
          avg_ticket_value: Number(avgTicket) || current.avg_ticket_value,
          greeting,
          system_prompt: systemPrompt,
        });
        editedSlug.current = "";
        await onSaved();
        setNotice({ kind: "ok", text: `Saved voice & playbook configuration for ${current.name}` });
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to save playbook",
      });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="playbook-settings">
      <form
        onSubmit={handleSave}
        onChange={() => { if (!creatingNew) editedSlug.current = current.slug; }}
        className="border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-5 flex flex-col gap-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
          <div>
            <h2 className="text-base font-medium text-[var(--text-primary)]">
              AI Voice, Persona &amp; Human Forwarding
            </h2>
            <p className="text-xs text-[var(--text-secondary)] mt-0.5">
              Choose a playbook, then set how the agent greets callers and when it transfers a call.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {!creatingNew && (
              <>
                <select
                  aria-label="Select business playbook"
                  value={current.slug}
                  onChange={(e) => setSelectedSlug(e.target.value)}
                  className="h-9 px-3 text-xs bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
                >
                  {playbooks.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      {p.name} {p.is_active ? "(Active)" : ""}
                    </option>
                  ))}
                </select>
                <CreateAgentButton disabled={blocked} onClick={() => onAgentAction("create")} />
                {playbooks.length > 1 && (
                  <button type="button" className="agent-action danger" aria-haspopup="dialog"
                    disabled={saving} onClick={() => onAgentAction(current)}>
                    Delete agent
                  </button>
                )}
                {!current.is_active && (
                  <button
                    type="button"
                    onClick={async () => {
                      await activatePlaybook(current.slug);
                      await onSaved();
                      setNotice({ kind: "ok", text: `${current.name} is now active` });
                    }}
                    className="h-9 px-3 text-xs font-medium rounded border border-[var(--border-strong)] bg-[var(--surface-elevated)] text-[var(--text-primary)] hover:border-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
                  >
                    Activate
                  </button>
                )}
              </>
            )}
            <button
              type="button"
              onClick={() => (creatingNew ? setCreatingNew(false) : enterCreateMode())}
              className="h-9 px-3 text-xs font-medium rounded border border-[var(--border-strong)] bg-[var(--surface-base)] text-[var(--text-primary)] hover:border-[var(--accent-primary)] inline-flex items-center gap-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            >
              {!creatingNew && <Plus className="w-3.5 h-3.5" aria-hidden="true" />}
              {creatingNew ? "Cancel New" : "New Business"}
            </button>
          </div>
        </div>

        {creatingNew && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 border-b border-[var(--border-subtle)] pb-4">
            <div>
              <label htmlFor="pb-new-slug" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                Slug ID
              </label>
              <input
                id="pb-new-slug"
                type="text"
                required
                placeholder="my-clinic"
                value={newSlug}
                onChange={(e) => setNewSlug(e.target.value)}
                className="w-full h-9 px-3 text-sm font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
              />
            </div>
            <div>
              <label htmlFor="pb-new-name" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                Desk title
              </label>
              <input
                id="pb-new-name"
                type="text"
                required
                placeholder="Main Reception Desk"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                className="w-full h-9 px-3 text-sm bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
              />
            </div>
            <div>
              <label htmlFor="pb-new-industry" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                Industry
              </label>
              <input
                id="pb-new-industry"
                type="text"
                required
                value={newIndustry}
                onChange={(e) => setNewIndustry(e.target.value)}
                className="w-full h-9 px-3 text-sm bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
              />
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div>
            <label htmlFor="pb-business-name" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Business name
            </label>
            <input
              id="pb-business-name"
              type="text"
              required
              value={businessName}
              onChange={(e) => setBusinessName(e.target.value)}
              className="w-full h-9 px-3 text-sm bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            />
          </div>

          <div>
            <label htmlFor="pb-currency" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Currency code
            </label>
            <input
              id="pb-currency"
              type="text"
              maxLength={8}
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
              className="w-full h-9 px-3 text-sm font-mono uppercase bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            />
          </div>

          <div>
            <label htmlFor="pb-ticket" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Average booking ticket ({currency || current.currency})
            </label>
            <input
              id="pb-ticket"
              type="number"
              min="1"
              value={avgTicket}
              onChange={(e) => setAvgTicket(e.target.value)}
              className="w-full h-9 px-3 text-sm font-mono num bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div>
            <label htmlFor="pb-open-hour" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Opening hour (0–23)
            </label>
            <input
              id="pb-open-hour"
              type="number"
              min="0"
              max="23"
              value={openHour}
              onChange={(e) => setOpenHour(e.target.value)}
              className="w-full h-9 px-3 text-sm font-mono num bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
            />
          </div>
          <div>
            <label htmlFor="pb-close-hour" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Closing hour (1–24)
            </label>
            <input
              id="pb-close-hour"
              type="number"
              min="1"
              max="24"
              value={closeHour}
              onChange={(e) => setCloseHour(e.target.value)}
              className="w-full h-9 px-3 text-sm font-mono num bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
            />
          </div>
          <div>
            <label htmlFor="pb-slot-minutes" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Slot length (minutes)
            </label>
            <input
              id="pb-slot-minutes"
              type="number"
              min="15"
              max="120"
              step="15"
              value={slotMinutes}
              onChange={(e) => setSlotMinutes(e.target.value)}
              className="w-full h-9 px-3 text-sm font-mono num bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)]"
            />
          </div>
        </div>

        {/* Customizable AI Voice */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 border-t border-[var(--border-subtle)] pt-4">
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label htmlFor="pb-voice" className="text-xs font-medium text-[var(--text-secondary)]">
                AI Voice ({customVoiceMode ? "Custom voice ID" : "Gemini Live preset"})
              </label>
              <button
                type="button"
                onClick={() => setCustomVoiceMode((prev) => !prev)}
                className="text-xs text-[var(--signal)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)] rounded"
              >
                {customVoiceMode ? "Use preset list" : "Enter custom voice"}
              </button>
            </div>
            {customVoiceMode ? (
              <input
                id="pb-voice"
                type="text"
                value={voiceName}
                onChange={(e) => setVoiceName(e.target.value)}
                placeholder="Any Gemini or custom provider voice ID"
                className="w-full h-9 px-3 text-sm font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
              />
            ) : (
              <select
                id="pb-voice"
                value={voiceName}
                onChange={(e) => setVoiceName(e.target.value)}
                className="w-full h-9 px-3 text-sm bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
              >
                {voices.map((v) => (
                  <option key={v.voice_name} value={v.voice_name}>
                    {v.voice_name} — {v.tone} ({v.description})
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="language-field">
            <div className="language-heading">
              <label htmlFor="pb-lang">Language / accent code</label>
              <button type="button" aria-controls="pb-lang" disabled={saving} onClick={() => {
                if (customLanguage) setLanguageCode(invalidLocale ? current.language_code : locale);
                setCustomLanguage(!customLanguage);
              }}>
                {customLanguage ? "Use language presets" : "Enter custom code"}
              </button>
            </div>
            {customLanguage ? (
              <input id="pb-lang" name="language_code" type="text" autoComplete="off" autoCapitalize="none"
                spellCheck={false} className="font-mono" placeholder="e.g. fr-CA…"
                aria-invalid={invalidLocale} aria-describedby="language-help" value={languageCode}
                onChange={(e) => setLanguageCode(e.target.value)} />
            ) : (
              <select id="pb-lang" name="language_code" value={locale} aria-describedby="language-help"
                onChange={(e) => setLanguageCode(e.target.value)}>
                {languageOptions(locale).map(({ code, label }) =>
                  <option key={code} value={code}>{code === "auto" ? label : `${label} · ${code}`}</option>)}
              </select>
            )}
            <p id="language-help" role={invalidLocale ? "alert" : undefined}>
              {invalidLocale ? "Enter a BCP-47 code such as fr-CA, or use auto."
                : locale === "auto" ? "Follows the caller’s language, even when they switch mid-call."
                : "Uses this language unless the caller asks to switch."}
            </p>
          </div>
        </div>

        {/* Human Forwarding */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-end">
          <div>
            <label htmlFor="pb-handoff" className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
              Human forwarding number (optional override)
            </label>
            <input
              id="pb-handoff"
              type="tel"
              value={handoffNumber}
              onChange={(e) => setHandoffNumber(e.target.value)}
              placeholder="+91... (falls back to .env HUMAN_HANDOFF_NUMBER)"
              className="w-full h-9 px-3 text-sm font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
            />
          </div>

          <label className="flex items-center gap-2.5 h-9 px-3 rounded border border-[var(--border-subtle)] bg-[var(--surface-base)] cursor-pointer text-xs text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={allowHandoff}
              onChange={(e) => setAllowHandoff(e.target.checked)}
              className="h-4 w-4 accent-[var(--status-success)]"
            />
            Allow AI to forward calls to a human operator
          </label>
        </div>

        <div>
          <div className="editor-heading">
            <label htmlFor="pb-greeting">Opening greeting</label>
            <span className="font-mono" id="greeting-count" data-error={greetingCount > 500}>{greetingCount}/500</span>
          </div>
          <input
            id="pb-greeting" aria-describedby="greeting-count" aria-invalid={greetingCount > 500}
            type="text"
            value={greeting}
            onChange={(e) => setGreeting(e.target.value)}
            className="w-full h-9 px-3 text-sm bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
          />
        </div>

        <div>
          <div className="editor-heading">
            <label htmlFor="pb-prompt">System instructions &amp; personality</label>
            <span className="font-mono" id="prompt-count" data-error={promptCount > 4000}>{promptCount}/4000</span>
          </div>
          <textarea
            id="pb-prompt" aria-describedby="prompt-count" aria-invalid={promptCount > 4000}
            rows={4}
            value={systemPrompt}
            onChange={(e) => setSystemPrompt(e.target.value)}
            className="w-full p-3 text-sm bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
          />
        </div>

        <div>
          <div className="editor-heading">
            <label htmlFor="pb-faq">Business FAQ &amp; pricing JSON</label>
            <button type="button" className="desk-btn" disabled={saving || !!faq.error}
              onClick={() => {
                if (!creatingNew) editedSlug.current = current.slug;
                setFaqJson(JSON.stringify(faq.value, null, 2));
                setNotice(null);
              }}>Format JSON</button>
          </div>
          <textarea
            id="pb-faq" aria-describedby="faq-status" aria-invalid={!!faq.error} spellCheck={false}
            rows={3}
            value={faqJson}
            onChange={(e) => setFaqJson(e.target.value)}
            className="w-full p-3 text-xs font-mono bg-[var(--surface-base)] border border-[var(--border-strong)] rounded text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
          />
          <p id="faq-status" aria-live="polite" data-error={!!faq.error}>{faq.error || "Valid JSON"}</p>
        </div>

        {notice && (
          <div
            role="status"
            className="text-xs px-3 py-2 rounded border"
            style={{
              borderColor: notice.kind === "ok" ? "var(--status-success)" : "var(--status-danger)",
              backgroundColor:
                notice.kind === "ok" ? "var(--pill-success-bg)" : "var(--pill-danger-bg)",
              color: notice.kind === "ok" ? "var(--status-success)" : "var(--status-danger)",
            }}
          >
            {notice.text}
          </div>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={saving || !!faq.error || tooLong}
            className="h-9 px-4 text-sm font-medium rounded bg-[var(--accent-primary)] hover:bg-[var(--accent-hover)] disabled:opacity-50 text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)]"
          >
            {saving
              ? "Saving..."
              : creatingNew
                ? "Create & Activate Business"
                : "Save Playbook & Voice"}
          </button>
        </div>
      </form>

      {/* Live Preview */}
      <aside aria-label="Agent preview" className="agent-preview border border-[var(--border-subtle)] bg-[var(--surface-panel)] rounded-lg p-4 flex flex-col gap-3">
        <h3 className="text-sm font-medium text-[var(--text-primary)] border-b border-[var(--border-subtle)] pb-2.5">
          Call behavior preview
        </h3>
        <div className="voice-profile"><div><small>Voice preview</small><strong>{voiceName || "Custom voice"}</strong></div><Waveform/></div>
        <div className="text-xs space-y-2.5">
          <div className="flex justify-between">
            <span className="text-[var(--text-muted)]">Business</span>
            <span className="text-right">{businessName || "—"}</span>
          </div>
          <div className="language-preview">
            <span className="text-[var(--text-muted)]">Language</span>
            <span aria-live="polite">{languageLabel(locale)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-[var(--text-muted)]">Human forwarding</span>
            <span className="font-mono text-[var(--text-primary)]">
              {allowHandoff ? handoffNumber.trim() || "Default number" : "Disabled"}
            </span>
          </div>
          <div className="pt-2 border-t border-[var(--border-subtle)]">
            <div className="text-[var(--text-muted)] mb-1">Greeting preview</div>
            <p className="text-[var(--text-secondary)] leading-relaxed bg-[var(--surface-base)] border border-[var(--border-subtle)] rounded p-2.5">
              “{greeting}”
            </p>
            {!invalidLocale && <p className="language-hint">{locale === "auto"
              ? "The agent greets as written, then follows the caller."
              : `The agent adapts this greeting to ${languageLabel(locale)}.`}</p>}
          </div>
        </div>
      </aside>
    </div>
  );
}
