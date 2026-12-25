import { useEffect, useId, useMemo, useRef, useState } from "react";
import { trackEvent } from "../lib/analytics";
import Flag from "./Flag";

// A compact multi-select: a button showing the facet name (and a count when
// values are picked) that opens a checkbox popover. `searchable` adds an
// inline filter box — used for the long facets (country, tech). Keyboard-
// and screen-reader-friendly; closes on outside click / Escape.

export interface MultiSelectOption {
  value: string;
  label: string;
  // When set, a small country flag renders before the label (used by the
  // Country facet — the value IS the country name).
  flagCountry?: string;
  // Lane G8 — how many results this value would yield given the other active
  // filters. Rendered muted on the right; the row dims at 0.
  count?: number;
}

interface Props {
  label: string;
  options: MultiSelectOption[];
  selected: string[];
  onChange: (next: string[]) => void;
  searchable?: boolean;
}

export default function MultiSelect({ label, options, selected, onChange, searchable }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const listId = useId();

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      // The focused option is about to unmount; don't drop focus to <body>.
      buttonRef.current?.focus();
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // Cap what actually gets rendered — a company list can be 600+ entries;
  // showing them all on open janks, and nobody scrolls a list that long.
  // Selected values always show; otherwise the first RENDER_CAP matches.
  const RENDER_CAP = 200;
  const { visible, hiddenCount } = useMemo(() => {
    const q = query.trim().toLowerCase();
    const matches = q
      ? options.filter((o) => o.label.toLowerCase().includes(q) || o.value.toLowerCase().includes(q))
      : options;
    const selectedSet = new Set(selected);
    const picked = matches.filter((o) => selectedSet.has(o.value));
    const rest = matches.filter((o) => !selectedSet.has(o.value));
    const shownRest = rest.slice(0, Math.max(0, RENDER_CAP - picked.length));
    return { visible: [...picked, ...shownRest], hiddenCount: rest.length - shownRest.length };
  }, [options, query, selected]);

  const toggle = (value: string) => {
    const adding = !selected.includes(value);
    trackEvent("filter_change", { facet: label, value, action: adding ? "add" : "remove" });
    onChange(adding ? [...selected, value] : selected.filter((v) => v !== value));
  };

  const count = selected.length;

  return (
    <div
      ref={rootRef}
      className="relative"
      // Tabbing past the last option closes the popover instead of leaving it
      // open over the content behind.
      onBlur={(e) => {
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        className={
          "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-sm transition-colors " +
          (count > 0
            ? "border-teal-600 bg-teal-50 text-teal-800 dark:border-teal-500 dark:bg-teal-950 dark:text-teal-200"
            : "border-slate-300 bg-white text-slate-700 hover:border-slate-400 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300")
        }
      >
        {label}
        {count > 0 && (
          <span className="rounded-full bg-teal-700 px-1.5 text-xs font-semibold text-white">
            {count}
          </span>
        )}
        <span aria-hidden="true" className="text-xs text-slate-500 dark:text-slate-400">{open ? "▲" : "▼"}</span>
      </button>

      {open && (
        <div
          id={listId}
          role="group"
          aria-label={label}
          className="absolute z-20 mt-1 max-h-72 w-56 overflow-auto rounded-md border border-slate-200 bg-white p-1.5 shadow-lg dark:border-slate-700 dark:bg-slate-900"
        >
          {searchable && (
            <input
              type="search"
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={`Search ${label.toLowerCase()}…`}
              aria-label={`Search ${label.toLowerCase()}`}
              className="mb-1.5 w-full rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 focus:border-teal-600 focus:outline-none dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100"
            />
          )}
          {count > 0 && (
            <button
              type="button"
              onClick={() => onChange([])}
              className="mb-1 block w-full rounded px-2 py-1 text-left text-xs text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
            >
              Clear {label.toLowerCase()}
            </button>
          )}
          {visible.length === 0 ? (
            <p className="px-2 py-1 text-xs text-slate-500 dark:text-slate-400">No matches</p>
          ) : (
            <>
            {visible.map((opt) => (
              <label
                key={opt.value}
                className={
                  "flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-sm hover:bg-slate-100 dark:hover:bg-slate-800 " +
                  (opt.count === 0 && !selected.includes(opt.value)
                    ? "text-slate-500 dark:text-slate-400"
                    : "text-slate-700 dark:text-slate-200")
                }
              >
                <input
                  type="checkbox"
                  checked={selected.includes(opt.value)}
                  onChange={() => toggle(opt.value)}
                  className="h-3.5 w-3.5 accent-teal-600"
                />
                {opt.flagCountry && <Flag country={opt.flagCountry} />}
                <span className="truncate">{opt.label}</span>
                {opt.count !== undefined && (
                  <span className="ml-auto shrink-0 text-xs tabular-nums text-slate-500 dark:text-slate-400">{opt.count.toLocaleString()}</span>
                )}
              </label>
            ))}
            {hiddenCount > 0 && (
              <p className="px-2 py-1 text-xs text-slate-500 dark:text-slate-400">
                +{hiddenCount.toLocaleString()} more — keep typing to narrow
              </p>
            )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
