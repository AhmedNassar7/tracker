import { useEffect, useRef, useState } from "react";
import { trackEvent } from "../lib/analytics";
import {
  clearAiSettings,
  diffWords,
  estimateTokens,
  loadAiSettings,
  OLLAMA_URL,
  polishParagraphs,
  providerInfo,
  PROVIDERS,
  rewriteWarnings,
  saveAiSettings,
  settingsReady,
  type AiSettings,
  type ProviderId,
} from "../lib/aiPolish";

// Phase 4b — bring-your-own-key polish. Collapsed to one button until opened.
// Suggestions are shown as a diff and applied one paragraph at a time; nothing
// in the letter changes on its own.

const TIMEOUT_MS = 120_000;
const inputCls =
  "mt-1 w-full rounded-md border border-slate-300 bg-white p-2 text-sm shadow-sm focus:border-teal-500 focus:outline-none focus:ring-1 focus:ring-teal-500 dark:border-slate-700 dark:bg-slate-900";
const secondaryBtn =
  "rounded-md border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
const primaryBtn =
  "rounded-md bg-teal-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-50";

interface Props {
  /** The template's own paragraphs, before any accepted rewrite. */
  paragraphs: string[];
  jd: string;
  /** original paragraph → accepted rewrite */
  accepted: Record<string, string>;
  onAcceptedChange: (next: Record<string, string>) => void;
}

function Diff({ before, after }: { before: string; after: string }) {
  return (
    <p className="font-serif text-[13px] leading-relaxed">
      {diffWords(before, after).map((part, i) =>
        part.type === "removed" ? (
          <del key={i} className="rounded bg-rose-50 text-rose-700 dark:bg-rose-950 dark:text-rose-300">
            {part.text}
          </del>
        ) : part.type === "added" ? (
          <ins key={i} className="rounded bg-emerald-50 text-emerald-800 no-underline dark:bg-emerald-950 dark:text-emerald-300">
            {part.text}
          </ins>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </p>
  );
}

export default function AiPolish({ paragraphs, jd, accepted, onAcceptedChange }: Props) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(true);
  const [settings, setSettings] = useState<AiSettings | null>(null);
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [suggestions, setSuggestions] = useState<{ original: string; revised: string; draft: string }[] | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const saved = loadAiSettings();
    if (saved) {
      setSettings(saved.settings);
      setRemember(saved.remembered);
      setEditing(!settingsReady(saved.settings));
    }
    return () => abortRef.current?.abort();
  }, []);

  const info = settings && providerInfo(settings.provider);
  const ready = !!settings && settingsReady(settings);

  function pickProvider(id: string) {
    // A key belongs to one provider: never carry it over to another.
    setSettings(
      id
        ? { provider: id as ProviderId, model: providerInfo(id as ProviderId).defaultModel, key: "", baseUrl: OLLAMA_URL }
        : null,
    );
  }

  function saveSettings() {
    if (!settings || !ready) return;
    saveAiSettings(settings, remember);
    setEditing(false);
    setError("");
  }

  function forget() {
    clearAiSettings();
    setSettings(null);
    setRemember(false);
    setEditing(true);
    setError("");
  }

  async function polish() {
    if (!settings || !ready) return;
    const controller = new AbortController();
    abortRef.current = controller;
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, TIMEOUT_MS);
    setBusy(true);
    setError("");
    setSuggestions(null);
    trackEvent("cover_letter_polish", { provider: settings.provider });
    try {
      const revised = await polishParagraphs(settings, paragraphs, jd, controller.signal);
      const draft = paragraphs.join("\n");
      setSuggestions(
        paragraphs
          .map((original, i) => ({ original, revised: revised[i], draft }))
          .filter((s) => s.original !== s.revised),
      );
    } catch (e) {
      if (timedOut) setError("No reply after two minutes, so the request was stopped.");
      else if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      clearTimeout(timer);
      setBusy(false);
    }
  }

  function setAccepted(original: string, revised: string | null) {
    const next = { ...accepted };
    if (revised === null) delete next[original];
    else next[original] = revised;
    onAcceptedChange(next);
  }

  if (!open) {
    return (
      <button type="button" className={secondaryBtn} aria-expanded={false} onClick={() => setOpen(true)}>
        <span aria-hidden="true">✨</span> Polish with AI <span className="text-slate-500 dark:text-slate-400">(optional, your own key)</span>
      </button>
    );
  }

  // Editing the inputs changes the draft; suggestions for old text drop out.
  const current = suggestions?.filter((s) => paragraphs.includes(s.original)) ?? null;
  const outdated = suggestions && current ? suggestions.length - current.length : 0;

  return (
    <section aria-label="Polish with AI" className="space-y-3 rounded-lg border border-slate-200 p-4 text-sm dark:border-slate-800">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold">
          <span aria-hidden="true">✨</span> Polish with AI
        </h2>
        <button type="button" className="text-xs text-slate-500 underline dark:text-slate-400" onClick={() => setOpen(false)}>
          Close
        </button>
      </div>

      {editing ? (
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            saveSettings();
          }}
        >
          <label className="block font-medium">
            AI provider
            <select className={inputCls} value={settings?.provider ?? ""} onChange={(e) => pickProvider(e.target.value)}>
              <option value="">— choose one —</option>
              {PROVIDERS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          {settings && info && (
            <>
              <p className={`text-xs ${info.warn ? "text-amber-700 dark:text-amber-300" : "text-slate-500 dark:text-slate-400"}`}>
                {info.note}
              </p>
              {settings.provider === "ollama" ? (
                <label className="block font-medium">
                  Ollama address
                  <input className={inputCls} value={settings.baseUrl} onChange={(e) => setSettings({ ...settings, baseUrl: e.target.value })} />
                </label>
              ) : (
                <label className="block font-medium">
                  API key{" "}
                  <a className="font-normal text-teal-700 underline dark:text-teal-400" href={info.keyUrl} target="_blank" rel="noopener noreferrer">
                    get one
                  </a>
                  <input
                    className={inputCls}
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    value={settings.key}
                    onChange={(e) => setSettings({ ...settings, key: e.target.value })}
                  />
                </label>
              )}
              <label className="block font-medium">
                Model
                <input
                  className={inputCls}
                  spellCheck={false}
                  placeholder={settings.provider === "ollama" ? "a model you've pulled" : undefined}
                  value={settings.model}
                  onChange={(e) => setSettings({ ...settings, model: e.target.value })}
                />
              </label>
              <label className="flex items-start gap-2 text-xs text-slate-600 dark:text-slate-300">
                <input type="checkbox" className="mt-0.5" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
                <span>Remember on this device. Otherwise it's forgotten when you close this tab. Leave it off on a shared computer.</span>
              </label>
              <button type="submit" className={primaryBtn} disabled={!ready}>
                Save
              </button>
            </>
          )}
        </form>
      ) : (
        settings &&
        info && (
          <>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Sends the letter's paragraphs and the job description to{" "}
              <strong className="font-medium">
                {info.label}, {settings.model}
              </strong>{" "}
              (roughly {estimateTokens(paragraphs, jd).toLocaleString()} tokens or more). Your signature with name, email and phone isn't sent.
            </p>
            {info.warn && <p className="text-xs text-amber-700 dark:text-amber-300">{info.note}</p>}
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className={primaryBtn} disabled={busy} onClick={polish}>
                {busy ? "Polishing…" : current ? "Polish again" : "Send and polish"}
              </button>
              {busy ? (
                <button type="button" className={secondaryBtn} onClick={() => abortRef.current?.abort()}>
                  Cancel
                </button>
              ) : (
                <>
                  <button type="button" className={secondaryBtn} onClick={() => setEditing(true)}>
                    Change settings
                  </button>
                  <button type="button" className={secondaryBtn} onClick={forget}>
                    Forget key
                  </button>
                </>
              )}
            </div>
          </>
        )
      )}

      <div aria-live="polite" className="space-y-3">
        {error && <p className="text-xs text-rose-700 dark:text-rose-300">{error}</p>}
        {current?.length === 0 && !busy && (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {outdated ? "Your draft changed, so those suggestions no longer apply." : "No changes suggested."}
          </p>
        )}
        {current && current.length > 0 && (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Check that every claim is still true, then accept the paragraphs you like.
          </p>
        )}
        {current?.map((s) => {
          const isAccepted = accepted[s.original] === s.revised;
          return (
            <div key={s.original} className="space-y-2 rounded-md border border-slate-200 p-3 dark:border-slate-800">
              <Diff before={s.original} after={s.revised} />
              {rewriteWarnings(s.original, s.revised, s.draft).map((w) => (
                <p key={w} className="text-xs font-medium text-amber-700 dark:text-amber-300">
                  ⚠ {w}
                </p>
              ))}
              <button
                type="button"
                className={secondaryBtn}
                aria-pressed={isAccepted}
                onClick={() => setAccepted(s.original, isAccepted ? null : s.revised)}
              >
                {isAccepted ? "✓ Accepted — undo" : "Accept"}
              </button>
            </div>
          );
        })}
      </div>
    </section>
  );
}
