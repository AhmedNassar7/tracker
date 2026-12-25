import type { SiteIndexEntry } from "./types";

// Mirrors scripts/public_sources.py's _deadline_days exactly (same unit
// table, same "about N unit(s) left" shape) — a hackathon/event's `age`
// field is a countdown to its own deadline, not a posting age, and Devpost's
// own free-text duration (`time_left_to_submission`) isn't always in days
// ("about 3 hours left", "about 1 month left"). Used to force hackathons/
// events into soonest-deadline-first order regardless of the selected job
// sort mode — "Newest" / "Top companies" don't mean anything for a
// time-limited opportunity, and every organizer not on the tier list ties
// at the same bucket there, which used to fall through to a plain
// alphabetical-by-organizer sort instead of anything about urgency.
const DEADLINE_UNIT_TO_DAYS: Record<string, number> = { hour: 1 / 24, day: 1, month: 30, year: 365 };
export function deadlineDays(item: SiteIndexEntry): number {
  const hint = (item.age || "").trim().toLowerCase();
  if (hint === "closed" || hint === "ended" || hint === "concluded") return -1;
  if (hint === "last day" || hint === "today" || hint === "happening now") return 0;
  let m = hint.match(/^(\d+)\s*(?:d|days?)(?:\s+left)?$/);
  if (m) return +m[1];
  m = hint.match(/^(?:about\s+)?(\d+)\s*(hour|day|month|year)s?(?:\s+left)?$/);
  if (m) return +m[1] * DEADLINE_UNIT_TO_DAYS[m[2]];
  m = hint.match(/(\d+)\s*days?\s+left/);
  if (m) return +m[1];
  return Number.MAX_SAFE_INTEGER;
}

export type DeadlineUrgency = "last-day" | "soon" | null;

// "last-day" = closes today / within hours, "soon" = within 48h. Coarse on
// purpose: the feed carries rounded text refreshed a few times a day, not a
// timestamp, so a ticking countdown would claim precision we don't have.
export function deadlineUrgency(item: SiteIndexEntry): DeadlineUrgency {
  if (item.kind !== "hackathon" && item.kind !== "event") return null;
  const days = deadlineDays(item);
  if (days < 0 || days > 2) return null;
  return days < 1 ? "last-day" : "soon";
}
