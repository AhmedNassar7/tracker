import { countriesForItem, regionForItem, REGION_ALIASES } from "./geo";
import type { Level, Region, RemoteType, RoleType, SiteIndexEntry, SiteIndexKind } from "./types";

// The filter bar is the ONE place facets live (Lane H). Every multi-value
// facet is a string[] — empty array = "don't filter on this". `kind` stays
// single (it's the tab row); `q` is free text; `visa` is an explicit-only
// flag ("" | "yes").
export interface FilterState {
  q: string;
  kind: SiteIndexKind | "all";
  levels: string[];
  roles: string[];
  regions: string[];
  remotes: string[];
  countries: string[];
  companies: string[];
  tags: string[];
  // B4 — "yes" ⇒ only postings that *explicitly* offer visa sponsorship. No
  // "no" option: a silent posting isn't a match either way. (A "no degree
  // required" filter existed here too and was removed as low-value clutter;
  // the `degree_required` signal is still detected and shown as a chip.)
  visa: string;
}

export const DEFAULT_FILTERS: FilterState = {
  q: "",
  kind: "all",
  levels: [],
  roles: [],
  regions: [],
  remotes: [],
  countries: [],
  companies: [],
  tags: [],
  visa: "",
};

// Single source of truth for what each facet may legally hold — used to
// build FilterBar's option lists AND to validate incoming URL params, so the
// two can't drift.
export const KIND_VALUES: readonly (SiteIndexKind | "all")[] = ["all", "job", "hackathon", "event", "volunteering"];
export const LEVEL_VALUES: readonly Level[] = [
  "internship",
  "new_grad",
  "junior",
  "entry_level",
  "mid_level",
  "other",
  "unknown",
];
// The regions offered as filter options. 'unknown' is a valid stored value
// (an unclassifiable location) but is intentionally not here — it's not a
// useful thing to filter for, and the option list is data-driven anyway.
export const REGION_VALUES: readonly Region[] = [
  "north_america",
  "latam",
  "europe",
  "mena",
  "apac",
  "remote",
];
export const REMOTE_VALUES: readonly RemoteType[] = ["remote", "hybrid", "onsite", "unknown"];
// Engineering discipline (scripts/patterns.py detect_role_type). Ordered
// most-common first for the picker.
export const ROLE_VALUES: readonly RoleType[] = [
  "software_engineer",
  "full_stack",
  "backend",
  "frontend",
  "mobile",
  "platform",
  "infrastructure",
  "machine_learning",
  "security",
  "other_swe",
];
export const FACET_FLAG_VALUES: readonly string[] = ["yes"];

// The FilterState keys that are string[] facets — iterated by the URL
// (de)serializer and by hasActiveFilters so adding a facet is one line.
export const ARRAY_FACET_KEYS = ["levels", "roles", "regions", "remotes", "countries", "companies", "tags"] as const;
type ArrayFacetKey = (typeof ARRAY_FACET_KEYS)[number];

// URL param name per FilterState key. Arrays serialize as a comma-joined
// list (`?levels=internship,new_grad`) — readable in a shared link.
const PARAM_KEYS: Record<keyof FilterState, string> = {
  q: "q",
  kind: "kind",
  levels: "levels",
  roles: "role",
  regions: "regions",
  remotes: "remote",
  countries: "country",
  companies: "company",
  tags: "tag",
  visa: "visa",
};

// Fixed-enum facets get their incoming values filtered to the known set, so
// a stale/hand-edited `?levels=foo,internship` keeps `internship` and drops
// `foo` instead of matching nothing with no visible reason. country/tag are
// free-form (whatever's in the data) so they pass through as-is — the
// FilterBar only ever offers real values, so a bad one just matches zero.
const ENUM_FOR_FACET: Partial<Record<ArrayFacetKey, readonly string[]>> = {
  levels: LEVEL_VALUES,
  roles: ROLE_VALUES,
  regions: REGION_VALUES,
  remotes: REMOTE_VALUES,
};

function splitParam(raw: string | null, allowed?: readonly string[]): string[] {
  if (!raw) return [];
  const parts = raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const seen = new Set<string>();
  const out: string[] = [];
  for (const p of parts) {
    if (allowed && !allowed.includes(p)) continue;
    if (seen.has(p)) continue;
    seen.add(p);
    out.push(p);
  }
  return out;
}

function pickValid(raw: string | null, valid: readonly string[], fallback: string): string {
  return raw && valid.includes(raw) ? raw : fallback;
}

export function filtersFromSearchParams(params: URLSearchParams): FilterState {
  const next: FilterState = {
    ...DEFAULT_FILTERS,
    levels: [],
    roles: [],
    regions: [],
    remotes: [],
    countries: [],
    companies: [],
    tags: [],
  };
  next.q = params.get(PARAM_KEYS.q) ?? "";
  next.kind = pickValid(params.get(PARAM_KEYS.kind), KIND_VALUES, DEFAULT_FILTERS.kind) as FilterState["kind"];
  next.visa = pickValid(params.get(PARAM_KEYS.visa), FACET_FLAG_VALUES, "");
  for (const key of ARRAY_FACET_KEYS) {
    if (key === "regions") {
      // Remap pre-taxonomy values (?regions=us,emea) *before* the enum filter,
      // else they'd be silently dropped as unknown.
      next.regions = splitParam(params.get(PARAM_KEYS.regions))
        .map((r) => REGION_ALIASES[r] ?? r)
        .filter((r) => (REGION_VALUES as readonly string[]).includes(r));
    } else {
      next[key] = splitParam(params.get(PARAM_KEYS[key]), ENUM_FOR_FACET[key]);
    }
  }
  return next;
}

// Only non-default values reach the URL, so "no filters" is a clean path.
export function searchParamsFromFilters(filters: FilterState): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.q) params.set(PARAM_KEYS.q, filters.q);
  if (filters.kind !== DEFAULT_FILTERS.kind) params.set(PARAM_KEYS.kind, filters.kind);
  if (filters.visa) params.set(PARAM_KEYS.visa, filters.visa);
  for (const key of ARRAY_FACET_KEYS) {
    if (filters[key].length > 0) params.set(PARAM_KEYS[key], filters[key].join(","));
  }
  return params;
}

// Case-insensitive, word-boundary company-name match — mirrors the Python
// pipeline's is_allowed_company() in scripts/fetch.py. A plain substring
// check would let a company filter for "Meta" match "Metadata"/"Metamorph"
// in some OTHER company's title text, or a filter for "Arm" match "Pharmacy
// Systems" — the exact class of false positive that check was written to
// avoid. Bounded so "Meta" still matches "Meta Platforms" (not just an exact
// full-string equal), just not a word it's merely a substring of.
export function companyNameMatches(company: string, target: string): boolean {
  const c = company.toLowerCase();
  const t = target.trim().toLowerCase();
  if (!t) return false;
  if (c === t) return true;
  const escaped = t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?<![a-z0-9])${escaped}(?![a-z0-9])`, "i").test(c);
}

export function applyFilters(items: SiteIndexEntry[], filters: FilterState): SiteIndexEntry[] {
  const q = filters.q.trim().toLowerCase();
  return items.filter((item) => {
    if (filters.kind !== "all" && item.kind !== filters.kind) return false;
    if (filters.levels.length > 0 && !(item.level && filters.levels.includes(item.level))) return false;
    if (filters.roles.length > 0 && !(item.role_type && filters.roles.includes(item.role_type))) return false;
    if (filters.regions.length > 0 && !filters.regions.includes(regionForItem(item))) return false;
    if (filters.remotes.length > 0 && !(item.remote_type && filters.remotes.includes(item.remote_type))) return false;
    if (filters.countries.length > 0) {
      if (!countriesForItem(item).some((c) => filters.countries.includes(c))) return false;
    }
    if (filters.companies.length > 0 && !filters.companies.some((c) => companyNameMatches(item.company, c))) return false;
    if (filters.tags.length > 0) {
      const tags = item.tech_tags ?? [];
      if (!filters.tags.some((t) => tags.includes(t))) return false;
    }
    // `=== true` / `=== false` (not truthy) so a silent posting is excluded.
    if (filters.visa === "yes" && item.visa_sponsorship !== true) return false;
    if (q && !`${item.company} ${item.title} ${item.location} ${(item.locations ?? []).join(" ")}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

export interface FacetCounts {
  kind: Record<string, number>;
  levels: Record<string, number>;
  roles: Record<string, number>;
  regions: Record<string, number>;
  remotes: Record<string, number>;
  countries: Record<string, number>;
  companies: Record<string, number>;
  tags: Record<string, number>;
}

// Faceted-search counts (Lane G8): for each facet, how many items match if
// every OTHER active filter stays but this one facet is cleared — the "OR
// within a facet, AND across facets" behaviour every real job board has. So
// with Level=internship picked, the Region dropdown shows how many
// internships sit in each region. O(items × facets), recomputed per change.
export function computeFacetCounts(items: SiteIndexEntry[], filters: FilterState): FacetCounts {
  const tally = (list: SiteIndexEntry[], pick: (i: SiteIndexEntry) => string | string[] | undefined) => {
    const m: Record<string, number> = {};
    for (const it of list) {
      const v = pick(it);
      if (v == null) continue;
      for (const key of Array.isArray(v) ? v : [v]) {
        if (key) m[key] = (m[key] ?? 0) + 1;
      }
    }
    return m;
  };
  const without = (key: ArrayFacetKey) => applyFilters(items, { ...filters, [key]: [] });

  return {
    kind: tally(applyFilters(items, { ...filters, kind: "all" }), (i) => i.kind),
    levels: tally(without("levels"), (i) => i.level),
    roles: tally(without("roles"), (i) => i.role_type),
    regions: tally(without("regions"), (i) => regionForItem(i)),
    remotes: tally(without("remotes"), (i) => i.remote_type),
    countries: tally(without("countries"), (i) => countriesForItem(i)),
    companies: tally(without("companies"), (i) => i.company || undefined),
    tags: tally(without("tags"), (i) => i.tech_tags ?? []),
  };
}

export function hasActiveFilters(filters: FilterState): boolean {
  return (
    filters.q !== "" ||
    filters.kind !== "all" ||
    filters.visa !== "" ||
    ARRAY_FACET_KEYS.some((k) => filters[k].length > 0)
  );
}

/** Toggle one value in a string[] facet — the primitive the MultiSelect and
 *  the hero quick-chips both use. */
export function toggleFacetValue(filters: FilterState, key: ArrayFacetKey, value: string): FilterState {
  const current = filters[key];
  const next = current.includes(value) ? current.filter((v) => v !== value) : [...current, value];
  return { ...filters, [key]: next };
}
