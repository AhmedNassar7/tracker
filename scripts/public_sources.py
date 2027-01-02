#!/usr/bin/env python3
"""Fetch public opportunity sources: hackathons/events and public job boards.

This layer is separate from the main jobs snapshot. It uses public feeds/APIs
to widen coverage:
- Devpost hackathons
- Unstop hackathons
- Devfolio hackathons
- HackerEarth hackathons / hiring challenges
- Luma discovery pages
- Curated tech/career events (hand-maintained in config/events.yml)
- confs.tech's open conference-data JSON (github.com/tech-conferences/conference-data) —
  OSS/dev-community conferences across a curated set of topics
- Greenhouse public job board API (auto-discovered from existing job URLs)
- Lever public postings JSON (auto-discovered from existing job URLs)
- Workday CXS jobs API (auto-discovered from existing job URLs)
- Ashby public job board API (companies listed in config/extra_job_boards.yml)
- SmartRecruiters public postings API (companies listed in config/extra_job_boards.yml)
- PinpointHQ public postings (companies listed in config/extra_job_boards.yml)
- Workable public job board widget API (companies listed in config/extra_job_boards.yml)
- Recruitee public offers API (companies listed in config/extra_job_boards.yml)
- BambooHR public careers board (companies listed in config/extra_job_boards.yml)
- Freshteam public careers page — HTML scrape, no JSON API exists (companies listed in
  config/extra_job_boards.yml)
- Recruitera public careers API (companies listed in config/extra_job_boards.yml)
- iCIMS Jibe career-site API (hosts listed in config/extra_job_boards.yml)
- Zoho Recruit careers pages — the job list embedded in the page (hosts listed in
  config/extra_job_boards.yml)
- Avature career sites — server-rendered search results, e.g. Siemens (listed in
  config/extra_job_boards.yml)
- Workable's own cross-company job search, one country at a time (countries listed in
  config/extra_job_boards.yml)
"""

from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from patterns import (
    PUBLIC_LEVEL_PATTERNS,
    PUBLIC_NON_SOFTWARE_TITLE_PATTERNS,
    PUBLIC_SOFTWARE_ROLE_TYPES,
    detect_level as _detect_level,
    detect_region,
    country_from_iso2,
    detect_country,
    is_wider_tech_title,
    detect_role_type,
    extract_job_facets,
)
from simplify_jobs_parser import format_location_display
from company_names import prettify_company_name
from public_outputs import PUBLIC_ENTRY_SCHEMA, write_public_outputs
from schema_validator import validate_records
from net import check_url_alive, fetch_with_retry, run_and_collect
from source_health import SourceHealth


ROOT = Path(__file__).parent.parent
DATA_OUT = ROOT / "data"

DATA_OUT.mkdir(parents=True, exist_ok=True)

NOW_ISO = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
TODAY = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")

LEVEL_PATTERNS = PUBLIC_LEVEL_PATTERNS
SOFTWARE_ROLE_TYPES = PUBLIC_SOFTWARE_ROLE_TYPES
NON_SOFTWARE_TITLE_PATTERNS = PUBLIC_NON_SOFTWARE_TITLE_PATTERNS

SOURCE_HEALTH_PATH = DATA_OUT / "source-health.json"

# Job-board fetchers report a failed fetch here, keyed by the `source_url` their
# rows carry (unique per board), so main() can keep that board's last-known rows
# instead of publishing the outage as "every job closed". See source_health.py.
HEALTH = SourceHealth("public")


def log_info(msg):
    print(f"[INFO] {msg}", file=sys.stdout, flush=True)


def log_warn(msg):
    print(f"[WARN] {msg}", file=sys.stderr, flush=True)


def log_error(msg):
    print(f"[ERROR] {msg}", file=sys.stderr, flush=True)


def fetch_url(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "tracker-bot/1.0"})
    _status, data = fetch_with_retry(req, timeout)
    return data.decode("utf-8", errors="replace")


def clean_text(value):
    value = re.sub(r"<br\s*/?>", " ", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def make_id(*parts):
    raw = "|".join((part or "").lower() for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# Cap the description text handed to the regex detectors — a few ATS
# descriptions run to tens of KB and the facet regexes scan the whole blob
# per job; the signals we look for (skills list, a "visa sponsorship" line, a
# pay range) are always near the top of a posting anyway.
_FACET_DESC_CAP = 20000


def job_facets(title, location, description=""):
    """Merge-ready dict of the B3/B4/B5 facets (tech_tags / visa_sponsorship /
    degree_required / relocation / salary) from whatever posting text a source
    exposes. Strict-positive — see scripts/patterns.py. ``record.update(...)``
    is always safe: only keys the text is explicit about are returned."""
    return extract_job_facets(title, location, (description or "")[:_FACET_DESC_CAP])


def parse_iso_date(value):
    if not value:
        return ""
    try:
        return datetime.date.fromisoformat(value[:10]).isoformat()
    except Exception:
        return ""


def format_age_from_date(date_text):
    if not date_text:
        return ""
    try:
        date_obj = datetime.date.fromisoformat(date_text[:10])
    except Exception:
        return ""
    age_days = max((datetime.datetime.now(datetime.UTC).date() - date_obj).days, 0)
    return f"{age_days}d"


def detect_level(title):
    # Shared, senior-aware resolver (scripts/patterns.py). Public layer's
    # unmatched default is "other" (not "unknown"), per PublicEntry's enum.
    return _detect_level(title, LEVEL_PATTERNS, default="other")


def is_software_job(title, *locations):
    """Whether this layer publishes a title. `locations` only ever widens the
    answer: a posting in Egypt also counts if it's another tech discipline
    (data, AI, security, testing, …) — see patterns.is_wider_tech_title."""
    title_text = title or ""
    if any(detect_country(loc) == "Egypt" for loc in locations) and is_wider_tech_title(title_text):
        return True
    for pattern in NON_SOFTWARE_TITLE_PATTERNS:
        if pattern.search(title_text):
            return False
    role_type = detect_role_type(title_text)
    return role_type in SOFTWARE_ROLE_TYPES


def merge_locations(primary, extras):
    """(display string, de-duplicated list) for a posting with a main location
    and maybe others. Both halves matter: a role listed as "Paris" that is also
    open in Cairo must still be found as a Cairo role."""
    locations = []
    for raw in [primary, *extras]:
        text = clean_text(raw or "")
        if text and text not in locations:
            locations.append(text)
    if len(locations) > 1:
        return format_location_display(locations[0], locations), locations
    return (locations[0] if locations else ""), locations


def split_display_location(location):
    """The single places inside a stored location, undoing merge_locations."""
    return [part for part in (clean_text(p) for p in re.split(r"<[^>]+>", location or "")) if part]


def first_known_region(locations):
    return next((r for r in map(detect_region, locations) if r != "unknown"), "unknown")


def fetch_json(url):
    return json.loads(fetch_url(url))


def fetch_json_post(url, payload, timeout=25):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "tracker-bot/1.0",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    _status, data = fetch_with_retry(req, timeout)
    return json.loads(data.decode("utf-8", errors="replace"))


def extract_greenhouse_board_token(job_url):
    parsed = urlparse(job_url)
    host = parsed.netloc.lower()
    path_parts = [part for part in parsed.path.split("/") if part]
    if "greenhouse.io" not in host:
        return ""
    if host.startswith("job-boards.greenhouse.io") and path_parts:
        return path_parts[0]
    if host.startswith("boards.greenhouse.io") and path_parts:
        return path_parts[0]
    if host.startswith("boards-api.greenhouse.io"):
        try:
            board_index = path_parts.index("boards")
            return path_parts[board_index + 1]
        except Exception:
            return ""
    return ""


def extract_lever_slug(job_url):
    parsed = urlparse(job_url)
    host = parsed.netloc.lower()
    if "lever.co" not in host:
        return ""
    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) >= 1:
        return path_parts[0]
    return ""


WORKDAY_LOCALE_RE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2})?$")


def extract_workday_site(job_url):
    """Return (host, site) for a Workday-hosted job URL, e.g.
    "nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/..." ->
    ("nvidia.wd5.myworkdayjobs.com", "NVIDIAExternalCareerSite"). The tenant
    used by the CXS API is the host's first label ("nvidia").

    Some tenants (observed on Intel, Sony) prefix the site with a locale
    segment instead, e.g. ".../en-US/SonyGlobalCareers/job/..." — treating
    "en-US" itself as the site 404s, so a locale-shaped first segment is
    skipped in favor of the one after it.
    """
    parsed = urlparse(job_url)
    host = parsed.netloc.lower()
    if "workdayjobs.com" not in host:
        return "", ""
    path_parts = [part for part in parsed.path.split("/") if part]
    if not path_parts:
        return "", ""
    site = path_parts[0]
    if WORKDAY_LOCALE_RE.match(site) and len(path_parts) > 1:
        site = path_parts[1]
    return host, site


def load_seed_jobs():
    path = DATA_OUT / "jobs-global.json"
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    jobs = payload.get("jobs", [])
    return jobs if isinstance(jobs, list) else []


def discover_job_board_sources(seed_jobs):
    greenhouse = {}
    lever = {}
    workday = {}
    for row in seed_jobs:
        url = row.get("url") or ""
        company = row.get("company") or ""
        greenhouse_token = extract_greenhouse_board_token(url)
        if greenhouse_token:
            greenhouse[greenhouse_token] = company
            continue
        lever_slug = extract_lever_slug(url)
        if lever_slug:
            lever[lever_slug] = company
            continue
        workday_host, workday_site = extract_workday_site(url)
        if workday_host and workday_site:
            workday[(workday_host, workday_site)] = company
    return greenhouse, lever, workday


def fetch_greenhouse_board_jobs(board_token, company_name):
    api_url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Greenhouse fetch failed for {board_token}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    jobs = []
    for item in payload.get("jobs", []):
        title = clean_text(item.get("title") or "")
        location = clean_text((item.get("location") or {}).get("name") or "")
        url = item.get("absolute_url") or ""
        posted_at = parse_iso_date(item.get("updated_at") or "")
        if not (title and url) or not is_software_job(title, location):
            continue
        # `?content=true` gives HTML-entity-encoded HTML — unescape then strip.
        description = clean_text(html.unescape(item.get("content") or ""))
        job = {
            "id": make_id("greenhouse", board_token, title, url),
            "kind": "job",
            "company": company_name or board_token,
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": detect_region(location),
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"greenhouse:{board_token}",
            "source_url": api_url,
        }
        job.update(job_facets(title, location, description))
        jobs.append(job)
    return jobs


def fetch_lever_jobs(company_slug, company_name):
    api_url = f"https://api.lever.co/v0/postings/{company_slug}?mode=json"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Lever fetch failed for {company_slug}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    jobs = []
    for item in payload:
        title = clean_text(item.get("text") or item.get("title") or "")
        categories = item.get("categories") or {}
        location, locations = merge_locations(categories.get("location"), categories.get("allLocations") or [])
        url = item.get("hostedUrl") or item.get("applyUrl") or item.get("url") or ""
        created_at = item.get("createdAt") or item.get("created_at") or 0
        try:
            posted_at = datetime.datetime.fromtimestamp(int(created_at) / 1000, tz=datetime.UTC).date().isoformat()
        except Exception:
            posted_at = ""
        if not (title and url) or not is_software_job(title, *locations):
            continue
        # Lever gives plain-text `descriptionPlain` plus structured `lists`
        # (requirements / responsibilities) with HTML `content`.
        desc_parts = [item.get("descriptionPlain") or clean_text(item.get("description") or "")]
        for lst in item.get("lists") or []:
            desc_parts.append(clean_text(lst.get("text") or ""))
            desc_parts.append(clean_text(lst.get("content") or ""))
        description = " ".join(p for p in desc_parts if p)
        job = {
            "id": make_id("lever", company_slug, title, url),
            "kind": "job",
            "company": company_name or company_slug,
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": first_known_region(locations),
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"lever:{company_slug}",
            "source_url": api_url,
        }
        job.update(job_facets(title, locations[0] if locations else "", description))
        jobs.append(job)
    return jobs


def fetch_ashby_board_jobs(board_token, company_name):
    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{board_token}"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Ashby fetch failed for {board_token}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    jobs = []
    for item in payload.get("jobs", []):
        if item.get("isListed") is False:
            continue
        title = clean_text(item.get("title") or "")
        location, locations = merge_locations(
            item.get("location"),
            [loc.get("location") for loc in item.get("secondaryLocations") or [] if isinstance(loc, dict)],
        )
        url = item.get("jobUrl") or item.get("applyUrl") or ""
        posted_at = parse_iso_date(item.get("publishedAt") or "")
        if not (title and url) or not is_software_job(title, *locations):
            continue
        description = item.get("descriptionPlain") or clean_text(item.get("descriptionHtml") or "")
        job = {
            "id": make_id("ashby", board_token, title, url),
            "kind": "job",
            "company": company_name or board_token,
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": first_known_region(locations),
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"ashby:{board_token}",
            "source_url": api_url,
        }
        job.update(job_facets(title, locations[0] if locations else "", description))
        jobs.append(job)
    return jobs


def _pinpoint_company_from_host(host):
    """'tabby.pinpointhq.com' -> 'tabby';  'careers.moneyfellows.com' ->
    'moneyfellows' (the registrable domain's second-level label)."""
    parts = host.split(".")
    if "pinpointhq" in parts:
        return parts[0]
    return parts[-2] if len(parts) >= 2 else parts[0]


def _pinpoint_location(item):
    """Location string from a PinpointHQ posting. Pinpoint doesn't put a
    single flat 'location' on the posting — it's nested under `job` (an object
    or a custom-group), and shapes vary between tenants — so try the paths
    seen in the wild and take the first non-empty one. An empty result just
    means region/country stay 'unknown' for that row, not that it's dropped.
    """
    job = item.get("job") or {}
    candidates = [
        item.get("location_name"), item.get("location"),
        job.get("location_name"), job.get("location"),
        (job.get("location") or {}).get("name") if isinstance(job.get("location"), dict) else None,
        (item.get("location") or {}).get("name") if isinstance(item.get("location"), dict) else None,
    ]
    # Pinpoint tenants often stash the office in a "structure_custom_group_*"
    # slot titled "Location" / "Office" / "City".
    for grp in ("structure_custom_group_one", "structure_custom_group_two", "structure_custom_group_three"):
        g = job.get(grp) or item.get(grp) or {}
        if isinstance(g, dict) and (g.get("title") or "").lower() in ("location", "office", "city", "country"):
            candidates.append(g.get("name"))
    for locs_key in ("locations", "job_locations"):
        arr = item.get(locs_key) or job.get(locs_key)
        if isinstance(arr, list) and arr:
            names = [x.get("name") if isinstance(x, dict) else x for x in arr]
            candidates.append(", ".join(n for n in names if n))
    for c in candidates:
        if isinstance(c, str) and c.strip():
            return clean_text(c)
    return ""


def fetch_pinpoint_jobs(host, company_name):
    """PinpointHQ public postings — `https://<host>/postings.json` returns a
    bare list of posting objects (confirmed 2026-09-06 against tabby.pinpointhq
    .com / careers.moneyfellows.com). `host` is either `<company>.pinpointhq
    .com` or a custom careers domain.

    Known posting fields: id, title, url, employment_type[_text],
    workplace_type[_text] (onsite|remote|hybrid), description / key_
    responsibilities / skills_knowledge_expertise (HTML), compensation_* ,
    job:{department:{name}, division:{name}}. Location + posted-date field
    names still vary — see _pinpoint_location and the date fallbacks below.
    """
    api_url = f"https://{host}/postings.json"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Pinpoint fetch failed for {host}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    postings = payload if isinstance(payload, list) else (payload.get("data") or payload.get("postings") or [])
    jobs = []
    for item in postings:
        title = clean_text(item.get("title") or "")
        url = item.get("url") or ""
        if not (title and url) or not is_software_job(title, _pinpoint_location(item)):
            continue
        location = _pinpoint_location(item)
        posted_at = ""
        for date_key in ("first_published_at", "published_at", "created_at", "live_at", "updated_at"):
            posted_at = parse_iso_date(item.get(date_key) or "")
            if posted_at:
                break
        # Region from the office location itself (so a Dubai-based "remote"
        # role still counts as MENA); the "(Remote)" tag is display-only.
        region = detect_region(location)
        wt = (item.get("workplace_type") or "").lower()
        if wt == "remote" and "remote" not in location.lower():
            location = (location + " (Remote)").strip() if location else "Remote"
            if region == "unknown":
                region = "remote"
        description = clean_text(html.unescape(" ".join(filter(None, (
            item.get("description"), item.get("key_responsibilities"), item.get("skills_knowledge_expertise"),
        )))))
        job = {
            "id": make_id("pinpoint", host, title, url),
            "kind": "job",
            "company": company_name or _pinpoint_company_from_host(host),
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"pinpoint:{host}",
            "source_url": api_url,
        }
        job.update(job_facets(title, location, description))
        jobs.append(job)
    return jobs


def _workable_locations(item):
    """De-duped 'City, Country' strings for a Workable posting. A job has flat
    country/city/state fields plus a `locations` array (each {country, city,
    region, countryCode}); the array is authoritative for multi-location
    postings, the flat fields are the fallback. Returns the ordered list
    (first = primary) — [] just means region/country stay 'unknown'."""
    entries = item.get("locations") or []
    if not entries:
        entries = [{"city": item.get("city"), "country": item.get("country")}]
    out = []
    for loc in entries:
        if not isinstance(loc, dict):
            continue
        text = clean_text(", ".join(p for p in (loc.get("city"), loc.get("country")) if p))
        if text and text not in out:
            out.append(text)
    return out


def _workable_api_url(account_token):
    return f"https://apply.workable.com/api/v1/widget/accounts/{account_token}?details=true"


def fetch_workable_jobs(account_token, company_name):
    """Workable public job board — `https://apply.workable.com/api/v1/widget/
    accounts/<account>?details=true` returns {name, description, jobs:[...]}
    with the full HTML job description inline (one keyless GET, no pagination
    for typical board sizes; confirmed 2026-09-07 against foodics / lucidya /
    salla). `account_token` is the apply.workable.com account slug, taken from
    an `apply.workable.com/<account>` careers URL.

    Job fields used: title, shortcode, url, published_on / created_at,
    country/city/state + locations[], telecommuting (the remote flag),
    description (HTML — feeds the B3/B4/B5 facet detectors).
    """
    api_url = _workable_api_url(account_token)
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Workable fetch failed for {account_token}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    # The board's own name beats one guessed from a slug ("advansys-esc-1").
    board_name = prettify_company_name((payload.get("name") if isinstance(payload, dict) else "") or account_token)
    jobs = []
    for item in (payload.get("jobs") or []) if isinstance(payload, dict) else []:
        title = clean_text(item.get("title") or "")
        shortcode = item.get("shortcode") or ""
        url = item.get("url") or item.get("shortlink") or (
            f"https://apply.workable.com/{account_token}/j/{shortcode}/" if shortcode else ""
        )
        if not (title and url) or not is_software_job(title, *_workable_locations(item)):
            continue
        locs = _workable_locations(item)
        primary = locs[0] if locs else ""
        location = format_location_display(primary, locs) if len(locs) > 1 else primary
        # Region from the office location(s), before the "(Remote)" tag — a
        # Cairo-based remote role is still MENA (same rule as PinpointHQ).
        region = "unknown"
        for loc in locs:
            region = detect_region(loc)
            if region != "unknown":
                break
        if item.get("telecommuting") and "remote" not in primary.lower():
            location = (location + " (Remote)").strip() if location else "Remote"
            if region == "unknown":
                region = "remote"
        posted_at = parse_iso_date(item.get("published_on") or item.get("created_at") or "")
        description = clean_text(item.get("description") or "")
        job = {
            "id": make_id("workable", account_token, title, url),
            "kind": "job",
            "company": company_name or board_name,
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"workable:{account_token}",
            "source_url": api_url,
        }
        job.update(job_facets(title, primary, description))
        jobs.append(job)
    return jobs


# Workable's own job search (jobs.workable.com) covers every company on the
# platform, 20 jobs a page whatever `limit` says. Cloudflare allows an address
# roughly 30 requests, then answers 429 for minutes (measured 2027-01-02), so a
# search has to be narrow enough to finish inside that; there is no point in
# waiting the block out.
WORKABLE_SEARCH_API = "https://jobs.workable.com/api/v1/jobs"
WORKABLE_SEARCH_DELAY_SECONDS = 1.0
WORKABLE_SEARCH_MAX_PAGES = 28
WORKABLE_SEARCH_SOURCE = "workable-search"


def fetch_workable_country_jobs(country, search_text):
    """Software jobs in one country from any company on Workable — how an
    employer nobody has listed by hand still gets in. Keyless, paged by
    `nextPageToken`. It matches the posting's text, so it misses jobs that
    never say "software": a company worth following belongs in `workable:` too.
    A walk that is cut short records a failure, so the jobs it didn't reach
    are carried over from the last run instead of reading as closed."""
    search_url = f"{WORKABLE_SEARCH_API}?location={quote(country)}&query={quote(search_text)}"
    jobs, seen, token = [], set(), ""
    for page_number in range(WORKABLE_SEARCH_MAX_PAGES):
        if page_number:
            time.sleep(WORKABLE_SEARCH_DELAY_SECONDS)
        try:
            payload = fetch_json(search_url + (f"&pageToken={quote(token)}" if token else ""))
        except Exception as exc:
            log_warn(f"Workable search for {country} stopped after {len(seen)} postings: {exc}")
            HEALTH.record_failure(search_url, exc)
            break
        page = [item for item in payload.get("jobs") or [] if item.get("id") not in seen]
        seen.update(item.get("id") for item in page)
        jobs += filter(None, (_workable_search_row(item, country, search_url) for item in page))
        token = payload.get("nextPageToken") or ""
        if not token or not page:
            break
    else:
        HEALTH.record_failure(search_url, RuntimeError(f"more than {WORKABLE_SEARCH_MAX_PAGES} pages; narrow the search"))
    log_info(f"Workable search for {country}: {len(jobs)} software jobs of {len(seen)} postings")
    return jobs


def _workable_search_row(item, country, search_url):
    title = clean_text(item.get("title") or "")
    url = item.get("url") or ""
    company = clean_text((item.get("company") or {}).get("title") or "")
    # "TELECOMMUTE" is a schema.org marker mixed into the place list.
    places = [p for p in item.get("locations") or [] if p != "TELECOMMUTE"]
    location, locations = merge_locations("", places)
    if not (title and url and company) or item.get("state") != "published" or not is_software_job(title, *locations):
        return None
    region = first_known_region(locations)
    if item.get("workplace") == "remote":
        location = f"{location} (Remote)" if location else "Remote"
        region = "remote" if region == "unknown" else region
    posted_at = parse_iso_date(item.get("created") or "")
    description = clean_text(f"{item.get('description') or ''} {item.get('requirementsSection') or ''}")
    row = {
        "id": make_id(WORKABLE_SEARCH_SOURCE, company, title, url),
        "kind": "job",
        "company": prettify_company_name(company),
        "title": title,
        "location": location,
        "level": detect_level(title),
        "region": region,
        "role_type": detect_role_type(title),
        "date": format_age_from_date(posted_at),
        "posted_at": posted_at,
        "url": url,
        "source": f"{WORKABLE_SEARCH_SOURCE}:{country.lower()}",
        "source_url": search_url,
    }
    row.update(job_facets(title, locations[0] if locations else "", description))
    return row


def drop_workable_search_repeats(rows):
    """A company on our own `workable:` list is also in Workable's country-wide
    search, under a different URL. Keep the company-board copy."""
    def key(row):
        return row["company"].lower(), row["title"].lower()

    listed = {key(row) for row in rows if row["source"].startswith("workable:")}
    return [row for row in rows
            if not (row["source"].startswith(f"{WORKABLE_SEARCH_SOURCE}:") and key(row) in listed)]


def _recruitee_locations(offer):
    """Recruitee gives a `locations[]` of address objects plus flat
    city/country fields — render each as "City, Country", de-duped in order."""
    out = []
    raw = offer.get("locations") or []
    if not raw and (offer.get("city") or offer.get("country")):
        raw = [{"city": offer.get("city"), "country": offer.get("country")}]
    for loc in raw:
        city = clean_text(loc.get("city") or loc.get("name") or "")
        country = clean_text(loc.get("country") or "")
        disp = f"{city}, {country}" if city and country and country.lower() not in city.lower() else (city or country)
        if disp and disp not in out:
            out.append(disp)
    return out


def fetch_recruitee_jobs(slug, company_name):
    """Recruitee public job board — one keyless GET on
    `https://<slug>.recruitee.com/api/offers/` returns `{offers:[...]}` with
    every published posting (no pagination for normal board sizes). `slug` is
    the `<slug>.recruitee.com` subdomain, taken from a company's Recruitee
    careers URL. Verified 2026-09-10 against `sahl` (Cairo insurtech).

    Fields used: title, careers_url, locations[] / city+country, remote /
    hybrid flags, published_at / created_at, description + requirements (HTML —
    feeds the B3/B4/B5 facet detectors). Only `status == "published"` rows.
    """
    api_url = f"https://{slug}.recruitee.com/api/offers/"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Recruitee fetch failed for {slug}: {exc}")
        HEALTH.record_failure(f"https://{slug}.recruitee.com/", exc)
        return []

    jobs = []
    for offer in (payload.get("offers") or []) if isinstance(payload, dict) else []:
        if (offer.get("status") or "published") != "published":
            continue
        title = clean_text(offer.get("title") or "")
        url = offer.get("careers_url") or offer.get("careers_apply_url") or ""
        if not (title and url) or not is_software_job(title, *_recruitee_locations(offer)):
            continue
        locs = _recruitee_locations(offer)
        primary = locs[0] if locs else ""
        location = format_location_display(primary, locs) if len(locs) > 1 else primary
        # Region from the office location(s), before any "(Remote)" suffix.
        region = "unknown"
        for loc in locs:
            region = detect_region(loc)
            if region != "unknown":
                break
        if offer.get("remote") and "remote" not in primary.lower():
            location = (location + " (Remote)").strip() if location else "Remote"
            if region == "unknown":
                region = "remote"
        posted_at = parse_iso_date(offer.get("published_at") or offer.get("created_at") or "")
        description = clean_text(
            html.unescape(" ".join(filter(None, (offer.get("description"), offer.get("requirements")))))
        )
        job = {
            "id": make_id("recruitee", slug, title, url),
            "kind": "job",
            "company": company_name or offer.get("company_name") or slug,
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"recruitee:{slug}",
            "source_url": f"https://{slug}.recruitee.com/",
        }
        job.update(job_facets(title, primary, description))
        jobs.append(job)
    return jobs


def _bamboohr_location(loc):
    if not isinstance(loc, dict):
        return ""
    parts = [loc.get("city"), loc.get("state"), loc.get("addressCountry") or loc.get("country")]
    return clean_text(", ".join(p for p in parts if p))


def fetch_bamboohr_job_detail(token, job_id):
    """BambooHR's list endpoint (see fetch_bamboohr_jobs) gives no
    description, precise location, or posted date — a second per-job GET at
    /careers/<id>/detail returns all three. Every posting needs this call
    (unlike Workday's "only multi-location rows" case), but a BambooHR
    board is typically a handful of postings, so the extra request per job
    is cheap. Confirmed live 2026-09-15 against instabug.bamboohr.com."""
    try:
        payload = fetch_json(f"https://{token}.bamboohr.com/careers/{job_id}/detail")
    except Exception as exc:
        log_warn(f"BambooHR detail fetch failed for {token}/{job_id}: {exc}")
        return {}
    return (payload.get("result") or {}).get("jobOpening") or {}


def fetch_bamboohr_jobs(token, company_name):
    """BambooHR public careers board — https://<token>.bamboohr.com/careers/list
    is a keyless GET returning {"result": [...]}, one bare {id, jobOpeningName,
    location} per posting. `token` is the BambooHR subdomain, NOT necessarily
    the company's current brand name (Instabug rebranded to Luciq but the
    board is still instabug.bamboohr.com). Confirmed live 2026-09-15.
    """
    list_url = f"https://{token}.bamboohr.com/careers/list"
    try:
        payload = fetch_json(list_url)
    except Exception as exc:
        log_warn(f"BambooHR fetch failed for {token}: {exc}")
        HEALTH.record_failure(list_url, exc)
        return []

    jobs = []
    for row in (payload.get("result") or []) if isinstance(payload, dict) else []:
        title = clean_text(row.get("jobOpeningName") or "")
        job_id = str(row.get("id") or "")
        if not (title and job_id) or not is_software_job(title, _bamboohr_location(row.get("location"))):
            continue
        url = f"https://{token}.bamboohr.com/careers/{job_id}"
        detail = fetch_bamboohr_job_detail(token, job_id)
        base_location = _bamboohr_location(detail.get("location")) or _bamboohr_location(row.get("location"))
        # Region from the office location BEFORE any "(Remote)" suffix, same
        # rule as PinpointHQ/Workable/Recruitee.
        region = detect_region(base_location) if base_location else "unknown"
        location = base_location
        if detail.get("isRemote") and "remote" not in base_location.lower():
            location = f"{base_location} (Remote)".strip() if base_location else "Remote"
            if region == "unknown":
                region = "remote"
        posted_at = parse_iso_date(detail.get("datePosted") or "")
        description = clean_text(detail.get("description") or "")
        job = {
            "id": make_id("bamboohr", token, title, url),
            "kind": "job",
            "company": company_name or prettify_company_name(token),
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"bamboohr:{token}",
            "source_url": list_url,
        }
        job.update(job_facets(title, location, description))
        jobs.append(job)
    return jobs


FRESHTEAM_ANCHOR_RE = re.compile(r'<a\s+([^>]*class="heading"[^>]*)>(.*?)</a>', re.DOTALL)
FRESHTEAM_ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
FRESHTEAM_TITLE_RE = re.compile(r'<div\s+class="job-title">(.*?)</div>', re.DOTALL)
FRESHTEAM_DESC_RE = re.compile(r'<div\s+class="job-desc text">(.*?)</div>', re.DOTALL)
FRESHTEAM_REMOTE_RE = re.compile(r'data-portal-remote-location="?true"?')


def fetch_freshteam_jobs(slug, company_name):
    """Freshteam public careers page — https://<slug>.freshteam.com/jobs is
    fully server-rendered HTML with no JSON API behind it (confirmed
    2026-09-15: the page's own job_filter JS bundle only shows/hides the
    already-rendered DOM by its data-portal-* attributes — no fetch call
    anywhere in it). An HTML scrape, same category as
    community_board_parser.py, is the only option here, not a shortcut
    around a JSON API that doesn't exist.

    Each posting is one `<a class="heading" href="/jobs/<id>/<slug>"
    data-portal-location="..." data-portal-remote-location=true|false>`
    wrapping a `.job-title` div and a short `.job-desc text` excerpt — that
    excerpt is NOT the full JD (Freshteam doesn't render one on the list
    page, and there's no separate per-job detail endpoint to fall back to
    the way BambooHR has), so facet detection here has less text to work
    with than a source with a real description; it still only reports what
    that excerpt actually says, never fabricating the rest. `slug` is the
    <slug>.freshteam.com subdomain. Confirmed live 2026-09-15 against
    locus.freshteam.com, sequoiaat.freshteam.com, and pricelabs.freshteam.com
    (the last one a real board with 0 open roles — the empty-state case).
    """
    list_url = f"https://{slug}.freshteam.com/jobs"
    try:
        page = fetch_url(list_url)
    except Exception as exc:
        log_warn(f"Freshteam fetch failed for {slug}: {exc}")
        HEALTH.record_failure(list_url, exc)
        return []

    jobs = []
    for attrs_blob, body in FRESHTEAM_ANCHOR_RE.findall(page):
        attrs = dict(FRESHTEAM_ATTR_RE.findall(attrs_blob))
        href = attrs.get("href") or ""
        if not href:
            continue
        url = href if href.startswith("http") else f"https://{slug}.freshteam.com{href}"
        title_match = FRESHTEAM_TITLE_RE.search(body)
        title = clean_text(title_match.group(1)) if title_match else ""
        if not (title and url) or not is_software_job(title, attrs.get("data-portal-location")):
            continue
        base_location = clean_text(attrs.get("data-portal-location") or "")
        region = detect_region(base_location) if base_location else "unknown"
        location = base_location
        if FRESHTEAM_REMOTE_RE.search(attrs_blob) and "remote" not in base_location.lower():
            location = f"{base_location} (Remote)".strip() if base_location else "Remote"
            if region == "unknown":
                region = "remote"
        desc_match = FRESHTEAM_DESC_RE.search(body)
        description = clean_text(desc_match.group(1)) if desc_match else ""
        job = {
            "id": make_id("freshteam", slug, title, url),
            "kind": "job",
            "company": company_name or prettify_company_name(slug),
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": "",
            "posted_at": "",
            "url": url,
            "source": f"freshteam:{slug}",
            "source_url": list_url,
        }
        job.update(job_facets(title, location, description))
        jobs.append(job)
    return jobs


def _teamtailor_company_from_host(host):
    """'axisapp.teamtailor.com' -> 'axisapp'; a custom domain (e.g.
    careers.naseej.com) has no reliable company-name segment, so it's
    returned as-is and left for the caller's company_name to override."""
    parts = host.split(".")
    if "teamtailor" in parts:
        return parts[0]
    return host


def _teamtailor_locations(jobposting):
    """Teamtailor's JSON Feed embeds a full schema.org JobPosting per item
    under `_jobposting` — `jobLocation` is a list of {address:
    {addressLocality, addressCountry}} Place objects. Render each as
    'City, Country', de-duped in order."""
    out = []
    for place in jobposting.get("jobLocation") or []:
        if not isinstance(place, dict):
            continue
        address = place.get("address") or {}
        city = clean_text(address.get("addressLocality") or "")
        # Teamtailor's own JobPosting markup puts the human-readable country
        # name in addressRegion and the ISO alpha-2 code in addressCountry
        # (confirmed live on axisapp.teamtailor.com: addressRegion "Egypt" vs
        # addressCountry "EG") — prefer the readable name, code as fallback.
        country = clean_text(address.get("addressRegion") or address.get("addressCountry") or "")
        disp = f"{city}, {country}" if city and country and country.lower() not in city.lower() else (city or country)
        if disp and disp not in out:
            out.append(disp)
    return out


def fetch_teamtailor_jobs(host, company_name):
    """Teamtailor public careers site — every Teamtailor board (a
    <company>.teamtailor.com subdomain, or a custom domain fronting one,
    like Naseej's careers.naseej.com) publishes a keyless JSON Feed
    (jsonfeed.org v1.1) at https://<host>/jobs.json, no auth, no pagination
    observed. `host` is either the bare *.teamtailor.com subdomain or the
    full custom host. Confirmed live 2026-09-19 against axisapp.teamtailor.com
    (Cairo fintech) and careers.naseej.com (Cairo/Riyadh ed-tech).

    Each feed item carries title/url/date_published plus a `_jobposting` key
    — a full schema.org JobPosting object Teamtailor renders for SEO — with
    a real `description` and a structured `jobLocation` array of {address:
    {addressLocality, addressCountry}} Place objects, richer than the bare
    JSON Feed fields alone. No jobLocationType/remote flag was observed on
    either verified board, so unlike Recruitee/Workable/BambooHR this fetcher
    has no explicit remote signal to key off — a job only reads "(Remote)"
    if the office location text itself says so.
    """
    api_url = f"https://{host}/jobs.json"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"Teamtailor fetch failed for {host}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    board_name = clean_text(payload.get("title") or "") if isinstance(payload, dict) else ""
    jobs = []
    for item in (payload.get("items") or []) if isinstance(payload, dict) else []:
        title = clean_text(item.get("title") or "")
        url = item.get("url") or ""
        if not (title and url) or not is_software_job(title, *_teamtailor_locations(item.get("_jobposting") or {})):
            continue
        jobposting = item.get("_jobposting") or {}
        locs = _teamtailor_locations(jobposting)
        primary = locs[0] if locs else ""
        location = format_location_display(primary, locs) if len(locs) > 1 else primary
        region = "unknown"
        for loc in locs:
            region = detect_region(loc)
            if region != "unknown":
                break
        posted_at = parse_iso_date(jobposting.get("datePosted") or item.get("date_published") or "")
        description = clean_text(jobposting.get("description") or item.get("content_html") or "")
        job = {
            "id": make_id("teamtailor", host, title, url),
            "kind": "job",
            "company": company_name or board_name or _teamtailor_company_from_host(host),
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"teamtailor:{host}",
            "source_url": api_url,
        }
        job.update(job_facets(title, primary, description))
        jobs.append(job)
    return jobs


RECRUITERA_API = "https://app.recruitera.ai/api/public/v1"
# Recruitera's own rich-text markup — [b]…[b], [ml][li indent=0 align=left]…[li]
# — not HTML, so clean_text() leaves it in; strip the bracket tags first.
RECRUITERA_MARKUP_RE = re.compile(r"\[/?[a-z]+(?:\s[^\]]*)?\]", re.I)
# Hard stop on the cursor walk — a page is 12 rows, so 50 pages is 600
# postings, far past any real board; guards a cursor that never ends.
RECRUITERA_MAX_PAGES = 50


def fetch_recruitera_job_detail(slug, job_slug):
    """Recruitera's list rows carry only an excerpt, a free-text location
    label ("Paymob Head Office") and a nullable days_since_posting — the
    per-job GET at /{slug}/jobs/{job_slug} has the full description,
    published_at, an ISO country code, and an `available` flag. Only called
    for rows that already passed is_software_job. Confirmed live 2026-09-29."""
    try:
        payload = fetch_json(f"{RECRUITERA_API}/{slug}/jobs/{quote(job_slug)}")
    except Exception as exc:
        log_warn(f"Recruitera detail fetch failed for {slug}/{job_slug}: {exc}")
        return {}
    return (payload.get("data") or {}) if isinstance(payload, dict) else {}


def _recruitera_location(detail, fallback):
    """'City, Country' from the detail's location_details, else the country
    alone, else the list row's own label (which may be just "UAE"/"KSA")."""
    loc = detail.get("location_details") or {}
    city = clean_text(loc.get("city") or "")
    country = country_from_iso2(loc.get("country")) or clean_text(loc.get("country") or "")
    if city and country and country.lower() not in city.lower():
        return f"{city}, {country}"
    return city or country or clean_text(fallback or "")


def fetch_recruitera_jobs(slug, company_name):
    """Recruitera (app.recruitera.ai) careers site — a Nuxt SPA backed by a
    keyless public API: GET {RECRUITERA_API}/<slug>/opportunities returns
    {data:[…], meta:{found, per_page:12, next_cursor}}, paged by passing
    ?cursor=<next_cursor> until it comes back null. `slug` is the company
    segment of app.recruitera.ai/careers/<slug>/. An unknown slug 404s, so
    tokens are verifiable. Confirmed live 2026-09-29 against `paymob` (Cairo
    fintech, 73 postings). One shared host for every company — main() caps
    concurrency like Greenhouse/Lever.
    """
    list_url = f"{RECRUITERA_API}/{slug}/opportunities"
    rows, cursor = [], None
    for _ in range(RECRUITERA_MAX_PAGES):
        try:
            payload = fetch_json(list_url + (f"?cursor={quote(cursor)}" if cursor else ""))
        except Exception as exc:
            log_warn(f"Recruitera fetch failed for {slug}: {exc}")
            HEALTH.record_failure(f"https://app.recruitera.ai/careers/{slug}/", exc)
            break
        if not isinstance(payload, dict):
            break
        rows.extend(payload.get("data") or [])
        cursor = (payload.get("meta") or {}).get("next_cursor")
        if not cursor:
            break

    jobs = []
    for row in rows:
        title = clean_text(row.get("title") or "")
        job_slug = row.get("slug") or ""
        if not (title and job_slug) or not is_software_job(title, _recruitera_location({}, row.get("location"))):
            continue
        detail = fetch_recruitera_job_detail(slug, job_slug)
        if detail.get("available") is False:
            continue
        url = f"https://app.recruitera.ai/careers/{slug}/{quote(job_slug)}"
        base_location = _recruitera_location(detail, row.get("location"))
        # Region from the office location BEFORE any "(Remote)" suffix, same
        # rule as PinpointHQ/Workable/Recruitee/BambooHR.
        region = detect_region(base_location) if base_location else "unknown"
        location = base_location
        work_model = detail.get("work_model") or row.get("work_model") or ""
        if work_model == "remote" and "remote" not in base_location.lower():
            location = f"{base_location} (Remote)".strip() if base_location else "Remote"
            if region == "unknown":
                region = "remote"
        posted_at = parse_iso_date(detail.get("published_at") or "")
        description = clean_text(RECRUITERA_MARKUP_RE.sub(" ", " ".join(filter(None, (
            detail.get("description"), detail.get("requirements"), detail.get("responsibilities"),
        )))))
        job = {
            "id": make_id("recruitera", slug, title, url),
            "kind": "job",
            "company": company_name or prettify_company_name(slug),
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"recruitera:{slug}",
            "source_url": f"https://app.recruitera.ai/careers/{slug}/",
        }
        job.update(job_facets(title, base_location, description))
        jobs.append(job)
    return jobs


# iCIMS "Jibe" career sites (careers.se.com, …) sit behind Akamai, which 403s
# the shared tracker-bot User-Agent but serves a browser one.
JIBE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
# The API caps a page at 100 rows (limit=200 returns an error body) and
# answers an out-of-range page with an empty `jobs` list. Schneider's board is
# ~3.6k rows across six languages = 36 pages, so 60 is a runaway guard only.
JIBE_PAGE_SIZE = 100
JIBE_MAX_PAGES = 60
JIBE_MAX_CONSECUTIVE_FAILURES = 3


def _jibe_posted_date(data):
    """Jibe's `posted_date` is display text ("October 6, 2026"); `create_date`
    is ISO. Prefer the former (what the careers page shows), fall back."""
    text = (data.get("posted_date") or "").strip()
    if text:
        try:
            return datetime.datetime.strptime(text, "%B %d, %Y").date().isoformat()
        except ValueError:
            pass
    return parse_iso_date(data.get("create_date") or "")


def fetch_jibe_jobs(host):
    """iCIMS Jibe career site — a custom-domain SPA (`ng-app="jibeapply"`)
    backed by a keyless JSON API: GET https://<host>/api/jobs?limit=100&page=N
    returns {jobs:[{data:{…}}], totalCount, count}; walk pages until one comes
    back empty. `host` is the full careers host, e.g. careers.se.com. Confirmed
    live 2026-10-07 against careers.se.com (Schneider Electric, 3,582 rows).

    Each row carries slug/req_id, title, a full HTML-free `description`,
    `full_location`/`country_code`, `posted_date`, and a work-mode tag in
    `tags7` ("Onsite"/"Hybrid"/"Remote", localized on non-English rows). The
    feed mixes every language the company posts in; translations are separate
    postings with their own slug, so none are dropped here — the software
    title filter alone decides. The public job page is https://<host>/jobs/<slug>.
    """
    api_url = f"https://{host}/api/jobs"
    headers = {"User-Agent": JIBE_USER_AGENT, "Accept": "application/json"}
    rows, seen = [], set()
    failed_pages, consecutive_failures = [], 0
    for page in range(1, JIBE_MAX_PAGES + 1):
        try:
            req = urllib.request.Request(f"{api_url}?limit={JIBE_PAGE_SIZE}&page={page}", headers=headers)
            _status, body = fetch_with_retry(req, 25)
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except Exception as exc:
            # A page is ~1.8MB on a big board and one can drop mid-download
            # even after retries (seen live: IncompleteRead on page 20 of 36).
            # Skip it rather than abandon every later page; only a run of
            # consecutive failures means the host is really down.
            log_warn(f"Jibe fetch failed for {host} (page {page}): {exc}")
            HEALTH.record_failure(f"https://{host}/jobs", exc)
            failed_pages.append(page)
            consecutive_failures += 1
            if consecutive_failures >= JIBE_MAX_CONSECUTIVE_FAILURES:
                break
            continue
        consecutive_failures = 0
        page_rows = (payload.get("jobs") or []) if isinstance(payload, dict) else []
        if not page_rows:
            break
        for item in page_rows:
            data = item.get("data") or {}
            slug = str(data.get("slug") or data.get("req_id") or "")
            if slug and slug not in seen:
                seen.add(slug)
                rows.append(data)
    if failed_pages:
        log_warn(f"Jibe {host}: skipped {len(failed_pages)} failed page(s) {failed_pages} — those rows are missing this run")

    jobs = []
    for data in rows:
        title = clean_text(data.get("title") or "")
        slug = str(data.get("slug") or data.get("req_id") or "")
        if not (title and slug) or not is_software_job(title, data.get("full_location") or data.get("location_name")):
            continue
        url = f"https://{host}/jobs/{quote(slug)}"
        base_location = clean_text(data.get("full_location") or data.get("location_name") or "")
        # Region from the office location BEFORE any "(Remote)" suffix, same
        # rule as PinpointHQ/Workable/Recruitee/BambooHR/Recruitera.
        region = detect_region(base_location) if base_location else "unknown"
        location = base_location
        work_mode = " ".join(data.get("tags7") or []).lower()
        if "remote" in work_mode and "remote" not in base_location.lower():
            location = f"{base_location} (Remote)".strip() if base_location else "Remote"
            if region == "unknown":
                region = "remote"
        posted_at = _jibe_posted_date(data)
        description = clean_text(" ".join(filter(None, (
            data.get("description"), data.get("responsibilities"), data.get("qualifications"),
        ))))
        job = {
            "id": make_id("jibe", host, title, url),
            "kind": "job",
            "company": clean_text(data.get("hiring_organization") or "") or prettify_company_name(host.split(".")[-2]),
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"jibe:{host}",
            "source_url": f"https://{host}/jobs",
        }
        job.update(job_facets(title, base_location, description))
        jobs.append(job)
    return jobs


# A Zoho Recruit careers page ships its whole job list as HTML-escaped JSON in
# a hidden <input>; a job's own page ships one job as a JS string literal.
ZOHO_INPUT_RE = re.compile(r'<input\b[^>]*?\bvalue="([^"]*)"\s+id="jobs"')
ZOHO_DETAIL_RE = re.compile(r"JSON\.parse\('(\[\{[^']*?Job_Opening_Name[^']*)'\)")
JS_ESCAPE_RE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|(.))", re.S)


def _zoho_company_from_host(host):
    """'egabi.zohorecruit.com' -> 'egabi'; 'careers.nowpay.cash' -> 'nowpay'."""
    parts = host.split(".")
    return parts[0] if "zohorecruit" in parts else parts[-2]


def _unescape_js(text):
    """Undo the \\x22 / \\u0022 / \\- escapes of a JS string literal."""
    return JS_ESCAPE_RE.sub(lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else m[3], text)


def _parse_zoho_rows(text):
    """The job dicts inside one (already unescaped) JSON list, else None."""
    try:
        rows = json.loads(text)
    except ValueError:
        return None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else None


def fetch_zoho_job_detail(url):
    """Opening date and description for one posting. Needed because each
    company chooses which fields its list carries; some leave both out."""
    try:
        match = ZOHO_DETAIL_RE.search(fetch_url(url))
    except Exception as exc:
        log_warn(f"Zoho Recruit detail fetch failed for {url}: {exc}")
        return {}
    rows = _parse_zoho_rows(_unescape_js(match[1])) if match else None
    return rows[0] if rows else {}


def fetch_zoho_jobs(host, company_name):
    """Zoho Recruit careers site — `https://<host>/jobs/Careers`, where host is
    <token>.zohorecruit.com or a company's own domain (careers.nowpay.cash).
    There is no keyless JSON API, but the page is server-rendered with every
    posting in it (robots.txt allows /jobs/). Confirmed live 2027-01-02 on
    NowPay, Al Ahly Momkn, egabi and others. A page is ~1.7MB, so the per-job
    page is read only for a kept job whose list row has no date or text."""
    list_url = f"https://{host}/jobs/Careers"
    try:
        match = ZOHO_INPUT_RE.search(fetch_url(list_url))
        rows = _parse_zoho_rows(html.unescape(match[1])) if match else None
        if rows is None:
            # The input is there even with nothing open, so this is a changed
            # page (or a wrong host), not "every job closed".
            raise ValueError("no job list found in the page")
    except Exception as exc:
        log_warn(f"Zoho Recruit fetch failed for {host}: {exc}")
        HEALTH.record_failure(list_url, exc)
        return []

    jobs = []
    for row in rows:
        title = clean_text(row.get("Posting_Title") or row.get("Job_Opening_Name") or "")
        job_id = str(row.get("id") or "")
        place = clean_text(", ".join(p for p in (row.get("City"), row.get("Country")) if p))
        if not (title and job_id) or row.get("Publish") is False or not is_software_job(title, place):
            continue
        url = f"{list_url}/{job_id}"
        if not (row.get("Date_Opened") and row.get("Job_Description")):
            row = {**row, **{k: v for k, v in fetch_zoho_job_detail(url).items() if v}}
        posted_at = parse_iso_date(row.get("Date_Opened") or "")
        remote = row.get("Remote_Job") is True
        region = detect_region(place)
        job = {
            "id": make_id("zoho", host, title, url),
            "kind": "job",
            "company": company_name or prettify_company_name(_zoho_company_from_host(host)),
            "title": title,
            "location": (f"{place} (Remote)" if place else "Remote") if remote else place,
            "level": detect_level(title),
            "region": "remote" if remote and region == "unknown" else region,
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"zoho:{host}",
            "source_url": list_url,
        }
        job.update(job_facets(title, place, clean_text(row.get("Job_Description") or "")))
        jobs.append(job)
    return jobs


AVATURE_ROW_RE = re.compile(r'<article class="article article--result.*?</article>', re.S)
AVATURE_LINK_RE = re.compile(r'<a\b[^>]*?\shref="(https://[^"?]*/(?:Job|Pipeline)Detail/[^"?]+)"[^>]*>(.*?)</a>', re.S)
AVATURE_FIELD_RE = re.compile(
    r'view__field__label"\s*>(.*?)</div>\s*<div class="article__content__view__field__value">(.*?)</div>', re.S)
AVATURE_MAX_PAGES = 60  # runaway guard; Siemens' Egypt search is 12 pages


def fetch_avature_job_detail(url):
    """(locations, posted_at, description) from one Avature job page."""
    page = fetch_url(url)
    fields = {clean_text(k).lower(): v for k, v in AVATURE_FIELD_RE.findall(page)}
    locations = []
    for label, value in fields.items():
        # "Location(s)": "Cairo - Al Qahirah - Egypt"; "Any Siemens location in": "Egypt"
        if "location" in label:
            locations += [", ".join(p.strip() for p in clean_text(item).split(" - "))
                          for item in re.findall(r"<li\b[^>]*>(.*?)</li>", value, re.S) or [value]]
    text = clean_text(re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S))
    # Siemens: "Posted since 23-Oct-2026" · Deloitte: "Posted on 15-Jul-2026"
    posted = re.search(r"\bPosted (?:since|on):? (\d{1,2}-[A-Z][a-z]{2}-\d{4})\b", text)
    posted_at = datetime.datetime.strptime(posted[1], "%d-%b-%Y").date().isoformat() if posted else ""
    return locations, posted_at, text[posted.end():] if posted else text


def fetch_avature_jobs(company_name, portal_url, search_text):
    """Avature career site (Siemens: jobs.siemens.com/en_US/externaljobs).
    Server-rendered: {portal}/SearchJobs/<text>/?folderOffset=N (a portal that
    lists "pipelines", like Deloitte's, calls it pipelineOffset), 6 rows a page
    whatever page size is asked for, so the search text must be narrow. The
    list row says "Multiple Locations" for some roles, so locations come from
    the job's own page. Confirmed live 2027-01-02 (70 rows for "Egypt")."""
    search_url = f"{portal_url}/SearchJobs/{quote(search_text)}/"
    links, offset = {}, 0
    for _ in range(AVATURE_MAX_PAGES):
        try:
            page = fetch_url(f"{search_url}?folderOffset={offset}&pipelineOffset={offset}")
        except Exception as exc:
            log_warn(f"Avature {company_name} stopped at offset {offset}: {exc}")
            HEALTH.record_failure(search_url, exc)
            break
        articles = AVATURE_ROW_RE.findall(page)
        found = [m for m in map(AVATURE_LINK_RE.search, articles) if m]
        new = {html.unescape(m[1]): clean_text(m[2]) for m in found if html.unescape(m[1]) not in links}
        if not new:
            if offset == 0 and not re.search(r"\b0 results\b|no results", page, re.I):
                HEALTH.record_failure(search_url, ValueError("no job rows found in the page"))
            break
        links.update(new)
        offset += len(articles)

    jobs = []
    for url, title in links.items():
        # Judge the title as if it matched the search's country, to decide
        # whether the page is worth reading; the real places decide after.
        if not is_software_job(title, search_text):
            continue
        try:
            locations, posted_at, description = fetch_avature_job_detail(url)
        except Exception as exc:
            log_warn(f"Avature detail fetch failed for {url}: {exc}")
            HEALTH.record_failure(search_url, exc)
            continue
        location, locations = merge_locations("", locations)
        if not is_software_job(title, *locations):
            continue
        job = {
            "id": make_id("avature", portal_url, title, url),
            "kind": "job",
            "company": company_name,
            "title": title,
            "location": location,
            "level": detect_level(title),
            "region": first_known_region(locations),
            "role_type": detect_role_type(title),
            "date": format_age_from_date(posted_at),
            "posted_at": posted_at,
            "url": url,
            "source": f"avature:{urlparse(portal_url).netloc}",
            "source_url": search_url,
        }
        job.update(job_facets(title, locations[0] if locations else "", description))
        jobs.append(job)
    return jobs


def _workday_api_url(host, site):
    return f"https://{host}/wday/cxs/{host.split('.')[0]}/{site}/jobs"


def _poll_workday_boards(boards, previous_failures):
    """Poll `(host, site, company, search_text, facet)` walks one after another.

    Facet walks go first: they're a handful of requests for the postings we
    most want, and the deep walks behind them are what draws the throttle.
    Then boards that failed last run, longest-failing first, so throttling or
    the time budget can't starve the same tenants every run. After those, the
    short plain walks run before the deep search walks.
    """
    def order(board):
        host, site, _company, search_text, facet = board
        entry = previous_failures.get(_workday_api_url(host, site)) or {}
        return (not facet, entry.get("failing_since") or "9999", bool(search_text), host, site)

    rows = []
    deadline = time.monotonic() + WORKDAY_TIME_BUDGET_SECONDS
    for host, site, company, search_text, facet in sorted(boards, key=order):
        if time.monotonic() > deadline:
            log_warn(f"Workday time budget used up, skipping {host}/{site} this run")
            HEALTH.record_failure(_workday_api_url(host, site), "skipped: Workday time budget used up")
            continue
        try:
            rows.extend(fetch_workday_jobs(host, site, company, search_text=search_text, facet=facet))
        except Exception as exc:
            log_warn(f"Workday poll failed for {host}/{site}: {exc}")
            HEALTH.record_failure(_workday_api_url(host, site), exc)
    return rows


def fetch_smartrecruiters_jobs(company_slug, company_name):
    api_url = f"https://api.smartrecruiters.com/v1/companies/{company_slug}/postings?limit=100"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"SmartRecruiters fetch failed for {company_slug}: {exc}")
        HEALTH.record_failure(api_url, exc)
        return []

    jobs = []
    for item in payload.get("content", []):
        title = clean_text(item.get("name") or "")
        location_info = item.get("location") or {}
        full_location = location_info.get("fullLocation") or ""
        location = clean_text(", ".join(part.strip() for part in full_location.split(",") if part.strip()))
        if not location:
            location_parts = [location_info.get("city"), location_info.get("region"), location_info.get("country")]
            location = clean_text(", ".join(part for part in location_parts if part))
        if location_info.get("remote") and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        posting_id = item.get("id") or ""
        url = f"https://jobs.smartrecruiters.com/{company_slug}/{posting_id}" if posting_id else ""
        posted_at = parse_iso_date(item.get("releasedDate") or "")
        if not (title and url) or not is_software_job(title, location):
            continue
        jobs.append(
            {
                "id": make_id("smartrecruiters", company_slug, title, url),
                "kind": "job",
                "company": company_name or company_slug,
                "title": title,
                "location": location,
                "level": detect_level(title),
                "region": detect_region(location),
                "role_type": detect_role_type(title),
                "date": format_age_from_date(posted_at),
                "posted_at": posted_at,
                "url": url,
                "source": f"smartrecruiters:{company_slug}",
                "source_url": api_url,
            }
        )
    return jobs


def parse_workday_posted_on(text):
    """Workday only exposes fuzzy relative dates ("Posted Today", "Posted
    3 Days Ago", "Posted 30+ Days Ago") rather than a timestamp, so this
    returns an age string directly instead of a parseable date.
    """
    text = (text or "").strip().lower()
    if not text:
        return ""
    if "today" in text:
        return "0d"
    if "yesterday" in text:
        return "1d"
    match = re.search(r"(\d+)\+?\s*day", text)
    if match:
        return f"{match.group(1)}d"
    return ""


WORKDAY_LOCATION_COUNT_RE = re.compile(r"^\d+\s+locations?$", re.I)

# A hand-seeded Workday line may carry a 4th field, a search term, for a
# tenant too big for the default walk: the newest 100 rows of an unfiltered
# board can be under a day of postings (Hitachi's group-wide tenant has 2,000+
# open), so a role posted last week is never seen. With a search term the walk
# narrows server-side and goes deeper — up to the whole result set.
WORKDAY_SEARCH_MAX_PAGES = 60

# Workday's throttle spans tenants, and only about 1 request/second was seen to
# run clean. Polling boards in parallel got most tenants 429'd on most runs
# (Dec 2026: Cisco, PayPal, Visa, … at zero rows in ~3 of every 4 runs), so all
# Workday requests go out one at a time at that pace. The time budget keeps the
# job well inside its 25-minute limit; boards it doesn't reach keep their
# last-known rows and go first next run (see _poll_workday_boards).
WORKDAY_REQUEST_DELAY_SECONDS = 1.0
WORKDAY_TIME_BUDGET_SECONDS = 600
WORKDAY_MAX_LOOKUP_FAILURES = 2  # consecutive, per board


def fetch_workday_job_locations(host, tenant, site, external_path):
    """Workday's job *listing* endpoint only ever gives a bare count like
    "2 Locations" for a multi-location posting — the actual location names
    live behind a separate per-job detail call. Only worth making for
    postings that hit that bare-count case (most postings are single-location
    and already have a real name from the listing). None means the lookup
    itself failed, as opposed to a posting with no locations.
    """
    detail_url = f"https://{host}/wday/cxs/{tenant}/{site}{external_path}"
    try:
        detail = fetch_json(detail_url)
    except Exception as exc:
        log_warn(f"Workday location detail fetch failed for {external_path}: {exc}")
        return None

    info = detail.get("jobPostingInfo") or {}
    locations = []
    primary = clean_text(info.get("location") or "")
    if primary:
        locations.append(primary)
    for extra in info.get("additionalLocations") or []:
        extra_clean = clean_text(extra or "")
        if extra_clean:
            locations.append(extra_clean)
    return locations


def fetch_workday_jobs(host, site, company_name, max_pages=5, max_location_lookups=25, search_text="", facet=""):
    """Page through the Workday CXS jobs API. The endpoint hard-caps `limit`
    at 20 per request (larger values 400), so wide coverage needs pagination
    rather than one big page like the other board fetchers use.

    `search_text` (from a hand-seeded config line's 4th field) filters
    server-side and switches to a deeper walk — see
    WORKDAY_SEARCH_MAX_PAGES. `facet` (the 5th field, "parameter=id[,id]")
    narrows it further, e.g. to one country. Every request is paced; see
    WORKDAY_REQUEST_DELAY_SECONDS.
    """
    facet_name, _, facet_ids = facet.partition("=")
    applied_facets = {facet_name: facet_ids.split(",")} if facet else {}
    tenant = host.split(".")[0]
    api_url = _workday_api_url(host, site)
    page_size = 20
    location_lookups = lookup_failures = 0
    if search_text:
        max_pages = max(max_pages, WORKDAY_SEARCH_MAX_PAGES)

    jobs = []
    for page in range(max_pages):
        time.sleep(WORKDAY_REQUEST_DELAY_SECONDS)
        payload = {"appliedFacets": applied_facets, "limit": page_size, "offset": page * page_size, "searchText": search_text}
        try:
            result = fetch_json_post(api_url, payload)
        except Exception as exc:
            log_warn(f"Workday {host}/{site} (search {search_text!r}) stopped at page {page}: {exc}")
            HEALTH.record_failure(api_url, exc)
            break

        postings = result.get("jobPostings", [])
        if not postings:
            break

        for item in postings:
            title = clean_text(item.get("title") or "")
            location = clean_text(item.get("locationsText") or "")
            external_path = item.get("externalPath") or ""
            if not (title and external_path) or not is_software_job(title, location):
                continue
            url = f"https://{host}/{site}{external_path}"

            location_details = []
            # Workday throttles these detail calls harder than the listing
            # (seen live: every lookup 429'd while every page succeeded), so
            # stop asking once it's refusing rather than burn the time budget.
            if (WORKDAY_LOCATION_COUNT_RE.match(location) and location_lookups < max_location_lookups
                    and lookup_failures < WORKDAY_MAX_LOOKUP_FAILURES):
                location_lookups += 1
                time.sleep(WORKDAY_REQUEST_DELAY_SECONDS)
                location_details = fetch_workday_job_locations(host, tenant, site, external_path)
                lookup_failures = lookup_failures + 1 if location_details is None else 0
            display_location = format_location_display(location, location_details) if location_details else location

            jobs.append(
                {
                    "id": make_id("workday", host, site, title, url),
                    "kind": "job",
                    "company": company_name or prettify_company_name(tenant),
                    "title": title,
                    "location": display_location,
                    "level": detect_level(title),
                    "region": detect_region(display_location),
                    "role_type": detect_role_type(title),
                    "date": parse_workday_posted_on(item.get("postedOn") or ""),
                    "posted_at": "",
                    "url": url,
                    "source": f"workday:{tenant}",
                    "source_url": api_url,
                }
            )

        if len(postings) < page_size:
            break

    return jobs


def load_extra_job_boards():
    """Load Ashby/SmartRecruiters/hand-seeded-Greenhouse/hand-seeded-Lever
    company tokens from config/extra_job_boards.yml.

    Ashby and SmartRecruiters have no discovery mechanism at all, so they're
    always curated by hand. Greenhouse/Lever/Workday normally auto-discover a
    company's board the first time one of its postings surfaces through an
    existing curated fetcher (see discover_job_board_sources) — but a
    company that never happens to appear that way (e.g. a MENA-region
    company none of the ~17 curated sources, mostly US/EU-focused, ever
    mention; or a big Workday employer whose community-tracker rows link to
    its own careers page, never a *.myworkdayjobs.com URL) stays invisible
    indefinitely even when its board is sitting right there, publicly
    pollable. These sections are the manual escape hatch for exactly that
    case — verified live before adding, same discipline as Ashby tokens
    (curl the board URL and confirm real postings, not just a 200). The
    workday: section takes "Company Name | host | site" per line (Workday
    has no bare token — each tenant is a subdomain plus a site path).
    Parsed with simple line matching (no YAML dependency), same approach as
    the company allowlist loader in fetch.py.
    """
    path = ROOT / "config" / "extra_job_boards.yml"
    # ashby/smartrecruiters/greenhouse/lever entries are a bare board token;
    # workday needs three fields (Workday has no single "token" — each tenant
    # gets its own subdomain *and* a site path), so those lines are
    # "Company Name | host | site [| search text [| facet]]" and land in
    # `boards["workday"]` as (company, host, site, search_text, facet) tuples.
    boards = {
        "ashby": [], "smartrecruiters": [], "greenhouse": [], "lever": [],
        "workday": [], "pinpoint": [], "workable": [], "recruitee": [],
        "bamboohr": [], "freshteam": [], "teamtailor": [], "recruitera": [],
        "jibe": [], "zoho": [], "avature": [], "workable_countries": [],
    }
    if not path.exists():
        return boards
    section = None
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            # Strip a trailing "# comment" *before* anything else — a
            # comment explaining why a company was added (e.g. "- careem  #
            # verified live 2026-08-18, 231 real postings") would otherwise
            # get swallowed into the token itself, since none of this
            # file's real content ever contains a literal '#'. This also
            # correctly reduces a pure comment line to "", which the
            # empty-line check below already skips.
            stripped = line.split("#", 1)[0].strip()
            if not stripped:
                continue
            if stripped.endswith(":") and not stripped.startswith("-"):
                section = stripped[:-1].strip().lower()
                continue
            if stripped.startswith("-") and section in boards:
                token = stripped.lstrip("- ").strip()
                if not token:
                    continue
                if section == "workday":
                    # "Company | host | site" plus an optional "| search
                    # text" (see WORKDAY_SEARCH_MAX_PAGES) and "| parameter=id"
                    # facet (see _poll_workday_boards); "" when absent.
                    parts = [p.strip() for p in token.split("|")]
                    facet_ok = len(parts) < 5 or re.fullmatch(r"[\w-]+=\w+(?:,\w+)*", parts[4])
                    if len(parts) in (3, 4, 5) and all(parts) and facet_ok:
                        boards["workday"].append(tuple(parts + [""] * (5 - len(parts))))
                    else:
                        log_warn(f"extra_job_boards.yml: bad workday line {token!r} "
                                 "(need 'Company | host | site [| search [| facet=id]]')")
                elif section == "pinpoint":
                    # A bare token is a *.pinpointhq.com subdomain; a token
                    # with a dot is a full custom careers host.
                    boards["pinpoint"].append(token if "." in token else f"{token}.pinpointhq.com")
                elif section == "teamtailor":
                    # A bare token is a *.teamtailor.com subdomain; a token
                    # with a dot is a full custom careers host (e.g. Naseej's
                    # careers.naseej.com, which fronts Teamtailor).
                    boards["teamtailor"].append(token if "." in token else f"{token}.teamtailor.com")
                elif section == "zoho":
                    # Same rule again: NowPay fronts Zoho at careers.nowpay.cash.
                    boards["zoho"].append(token if "." in token else f"{token}.zohorecruit.com")
                elif section == "avature":
                    parts = [p.strip() for p in token.split("|")]
                    if len(parts) == 3 and all(parts) and parts[1].startswith("https://"):
                        boards["avature"].append((parts[0], parts[1].rstrip("/"), parts[2]))
                    else:
                        log_warn(f"extra_job_boards.yml: bad avature line {token!r} "
                                 "(need 'Company | https://portal | search text')")
                elif section == "workable_countries":
                    country, _, search_text = (p.strip() for p in token.partition("|"))
                    if country and search_text:
                        boards["workable_countries"].append((country, search_text))
                    else:
                        log_warn(f"extra_job_boards.yml: bad workable_countries line {token!r} (need 'Country | search text')")
                elif section == "jibe":
                    # Jibe sites live on the company's own domain — there is
                    # no shared subdomain to infer from a bare token.
                    if "." in token:
                        boards["jibe"].append(token)
                    else:
                        log_warn(f"extra_job_boards.yml: jibe entry {token!r} needs a full host (e.g. careers.se.com)")
                else:
                    boards[section].append(token)
    except Exception as exc:
        log_warn(f"Failed to load extra job boards config: {exc}")
    return boards


def fetch_devpost_hackathons(max_pages=6):
    """Fetch currently-open hackathons from Devpost's own JSON API.

    The hackathons *page* is client-rendered — the server HTML has no
    listings in it at all, only nav chrome — so scraping it was silently
    returning link text like "Participate in our public hackathons" as if
    it were a hackathon title. `devpost.com/api/hackathons` is the real
    endpoint Devpost's own frontend calls; it returns clean, structured,
    already-tech-relevant data (every Devpost hackathon is a build event
    by definition), no relevance filtering needed.
    """
    rows = []
    seen_urls = set()
    for page in range(1, max_pages + 1):
        api_url = f"https://devpost.com/api/hackathons?status[]=open&order_by=recently-added&page={page}"
        try:
            payload = fetch_json(api_url)
        except Exception as exc:
            if page == 1:
                log_warn(f"Devpost fetch failed: {exc}")
            break

        hackathons = payload.get("hackathons", [])
        if not hackathons:
            break

        for item in hackathons:
            title = clean_text(item.get("title") or "")
            url = item.get("url") or ""
            if not (title and url) or url in seen_urls:
                continue
            seen_urls.add(url)
            location = clean_text((item.get("displayed_location") or {}).get("location") or "") or "Various"
            rows.append(
                {
                    "id": make_id("devpost", title, url),
                    "kind": "hackathon",
                    "company": clean_text(item.get("organization_name") or "") or "Devpost",
                    "title": title,
                    "location": location,
                    "date": item.get("time_left_to_submission") or "",
                    "posted_at": TODAY,
                    "url": url,
                    "source": "devpost",
                    "source_url": "https://devpost.com/hackathons",
                }
            )

        total_count = (payload.get("meta") or {}).get("total_count", 0)
        if len(seen_urls) >= total_count:
            break

    return rows


def _format_deadline_from_end(end_dt, now):
    if end_dt is None:
        return ""
    days_left = (end_dt - now).days
    if days_left < 0:
        return "closed"
    if days_left == 0:
        return "last day"
    return f"{days_left} days left"


def fetch_unstop_hackathons(max_pages=10):
    """Fetch currently-recruiting hackathons from Unstop's own public API —
    verified live: a real, free, keyless, paginated JSON endpoint (10
    results/page) covering thousands of hackathons, complementing Devpost's
    catalog rather than duplicating it. `oppstatus=recruiting` narrows to
    ones still accepting registrations; capped at max_pages since the full
    catalog is 6000+ entries and most of it is well past relevant.
    """
    rows = []
    seen_urls = set()
    now = datetime.datetime.now(datetime.UTC)
    api_base = "https://unstop.com/api/public/opportunity/search-result"

    for page in range(1, max_pages + 1):
        api_url = f"{api_base}?opportunity=hackathons&oppstatus=recruiting&page={page}"
        try:
            payload = fetch_json(api_url)
        except Exception as exc:
            if page == 1:
                log_warn(f"Unstop fetch failed: {exc}")
            break

        result = payload.get("data") or {}
        items = result.get("data", [])
        if not items:
            break

        for item in items:
            title = clean_text(item.get("title") or "")
            url = item.get("seo_url") or item.get("public_url") or ""
            if url and not url.startswith("http"):
                url = f"https://unstop.com/{url.lstrip('/')}"
            if not (title and url) or url in seen_urls:
                continue
            seen_urls.add(url)

            organisation = (item.get("organisation") or {}).get("name") or "Unstop"
            region = clean_text(item.get("region") or "")
            location = "Online" if region.lower() == "online" else (region.title() if region else "Various")

            end_dt = None
            try:
                end_dt = datetime.datetime.fromisoformat(item.get("end_date") or "")
            except Exception:
                pass

            rows.append(
                {
                    "id": make_id("unstop", title, url),
                    "kind": "hackathon",
                    "company": clean_text(organisation),
                    "title": title,
                    "location": location,
                    "date": _format_deadline_from_end(end_dt, now),
                    "posted_at": TODAY,
                    "url": url,
                    "source": "unstop",
                    "source_url": "https://unstop.com/hackathons",
                }
            )

        total = result.get("total", 0)
        if page * 10 >= total:
            break

    return rows


def fetch_devfolio_hackathons(max_pages=2):
    """Fetch hackathons from Devfolio's own public API — verified live, real
    JSON, no key. The whole catalog is only `pages` batches (2 today, ~1000
    each), so this pulls all of them and filters to ones that haven't ended
    yet — Devfolio's API doesn't expose a separate "still open" flag the way
    Unstop's regn_open does, so `ends_at` in the future is the signal used.
    """
    rows = []
    seen_urls = set()
    now = datetime.datetime.now(datetime.UTC)

    for page in range(1, max_pages + 1):
        api_url = f"https://api.devfolio.co/api/hackathons?page={page}"
        try:
            payload = fetch_json(api_url)
        except Exception as exc:
            if page == 1:
                log_warn(f"Devfolio fetch failed: {exc}")
            break

        items = payload.get("result", [])
        if not items:
            break

        for item in items:
            end_dt = None
            try:
                end_dt = datetime.datetime.fromisoformat(item.get("ends_at") or "")
            except Exception:
                pass
            if end_dt is None or end_dt < now:
                continue  # already concluded — not worth publishing

            title = clean_text(item.get("name") or "")
            slug = item.get("slug") or ""
            url = f"https://{slug}.devfolio.co" if slug else ""
            if not (title and url) or url in seen_urls:
                continue
            seen_urls.add(url)

            if item.get("is_online"):
                location = "Online"
            else:
                city = clean_text(item.get("city") or "")
                country = clean_text(item.get("country") or "")
                location = ", ".join(part for part in (city, country) if part) or "Various"

            rows.append(
                {
                    "id": make_id("devfolio", title, url),
                    "kind": "hackathon",
                    "company": "Devfolio",
                    "title": title,
                    "location": location,
                    "date": _format_deadline_from_end(end_dt, now),
                    "posted_at": TODAY,
                    "url": url,
                    "source": "devfolio",
                    "source_url": "https://devfolio.co/hackathons",
                }
            )

        total_pages = payload.get("pages", page)
        if page >= total_pages:
            break

    return rows


def fetch_hackerearth_hackathons():
    """Fetch featured hackathons / hiring challenges from HackerEarth's own
    public JSON endpoint (`/chrome-extension/events/`, keyless, the one its
    browser extension calls — same category as the Devpost/Unstop/Devfolio
    internal APIs above). Small, high-signal set (a handful of currently
    featured events), and it's notably stronger on MENA/India events the
    other three under-cover. `url` points at the real event page on
    hackerearth.com, not a middleman. Not disallowed by robots.txt.

    Per item: `title`, `url`, `description`, `end_utc_tz` (ISO, `+00:00`),
    `status`, `challenge_type`. No org/location fields — like Devfolio's
    `company` this is stamped "HackerEarth"; the platform is online-only, so
    location is "Online". Rows whose window has already closed are dropped
    (same `ends_at`-in-the-future rule as Devfolio).
    """
    api_url = "https://www.hackerearth.com/chrome-extension/events/"
    try:
        payload = fetch_json(api_url)
    except Exception as exc:
        log_warn(f"HackerEarth fetch failed: {exc}")
        return []

    rows = []
    seen_urls = set()
    now = datetime.datetime.now(datetime.UTC)
    for item in payload.get("response", []) or []:
        title = clean_text(item.get("title") or "")
        url = item.get("url") or ""
        if not (title and url) or url in seen_urls:
            continue

        end_dt = None
        for key in ("end_utc_tz", "end_tz"):
            try:
                parsed = datetime.datetime.fromisoformat(item.get(key) or "")
            except Exception:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=datetime.UTC)
            end_dt = parsed
            break
        if end_dt is not None and end_dt < now:
            continue  # submission window already closed — can't enter

        seen_urls.add(url)
        rows.append(
            {
                "id": make_id("hackerearth", title, url),
                "kind": "hackathon",
                "company": "HackerEarth",
                "title": title,
                "location": "Online",
                "date": _format_deadline_from_end(end_dt, now),
                "posted_at": TODAY,
                "url": url,
                "source": "hackerearth",
                "source_url": "https://www.hackerearth.com/challenges/",
            }
        )
    return rows


# Luma's "discover" page is a general community directory, not tech-specific
# — it mixes real dev/AI/startup communities with completely unrelated ones
# (book clubs, walking tours, general design meetups). Keep only entries
# whose visible text signals software/tech/startup relevance.
LUMA_RELEVANT_RE = re.compile(
    r"\b("
    r"tech|software|develop\w*|coding|code|engineer\w*|startup|founder\w*|"
    r"artificial intelligence|\bai\b|machine learning|\bml\b|hackathon\w*|programming|"
    r"open.?source|github|web3|blockchain|data science|cloud|devops|no.?code|"
    r"product manager|builder\w*|computer science"
    r")\b",
    re.I,
)


def parse_luma_discover(html_text):
    rows = []
    seen = set()
    for href, inner in re.findall(r'<a[^>]+href="([^"]+\?k=[^"]+)"[^>]*>(.*?)</a>', html_text, flags=re.I | re.S):
        if "?k=c" not in href:
            continue
        text = clean_text(inner)
        if not text:
            continue
        if not LUMA_RELEVANT_RE.search(text):
            continue
        title = re.sub(r"^Avatar for\s+", "", text, flags=re.I)
        title = re.sub(r"\s+Subscribe\s+", " ", title, flags=re.I)
        title = re.sub(r"\s+\d+[KkMm]?\s+Events.*$", "", title)
        title = title.strip()
        if len(title) < 3:
            continue
        key = href.lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "id": make_id("luma", title, href),
                "kind": "event",
                "company": "Luma",
                "title": title,
                "location": "Global",
                "date": "",
                "posted_at": TODAY,
                "url": href,
                "source": "luma",
                "source_url": "https://luma.com/discover",
            }
        )
    return rows


def fetch_luma_discover():
    try:
        html_text = fetch_url("https://luma.com/discover")
    except Exception as exc:
        log_warn(f"Luma fetch failed: {exc}")
        return []
    return parse_luma_discover(html_text)


def _event_countdown(days_until: int) -> str:
    """Human 'date' string for a curated event, in the same shape the
    hackathon feeds use so _deadline_days() sorts them together."""
    if days_until <= 0:
        return "happening now"
    if days_until == 1:
        return "1 day left"
    return f"{days_until} days left"


def parse_curated_events(text: str, today: datetime.date):
    """Parse config/events.yml lines ('Name | Organizer | City, Country |
    YYYY-MM-DD | URL [| hackathon]') into rows, dropping anything already
    past. A hackathon row's date is its registration deadline."""
    rows = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "|" not in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) not in (5, 6) or parts[5:] not in ([], ["hackathon"]):
            log_warn(f"events.yml: skipping malformed line: {raw!r}")
            continue
        name, organizer, location, date_str, url = parts[:5]
        kind = "hackathon" if parts[5:] else "event"
        try:
            start = datetime.date.fromisoformat(date_str)
        except ValueError:
            log_warn(f"events.yml: bad date {date_str!r} for {name!r}")
            continue
        days_until = (start - today).days
        if days_until < -1:  # event is over — hide it until the row is bumped
            continue
        rows.append(
            {
                "id": make_id("curated_events", name, url),
                "kind": kind,
                "company": organizer or name,
                "title": name,
                "location": location or "Global",
                "date": _event_countdown(days_until),
                "posted_at": TODAY,
                "url": url,
                "source": "curated_events",
                "source_url": "https://github.com/AhmedNassar7/tracker/blob/main/config/events.yml",
            }
        )
    return rows


def fetch_curated_events():
    path = ROOT / "config" / "events.yml"
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except Exception as exc:
        log_warn(f"events.yml read failed: {exc}")
        return []
    today = datetime.datetime.now(datetime.UTC).date()
    return parse_curated_events(text, today)


def parse_volunteering(text: str):
    """Parse config/volunteering.yml lines ('Organization | What you would do |
    Location | URL') into rows. They have no closing date, and say so."""
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 4 or not all(parts) or not parts[3].startswith(("http://", "https://")):
            log_warn(f"volunteering.yml: skipping malformed line: {raw!r}")
            continue
        organization, title, location, url = parts
        rows.append(
            {
                "id": make_id("curated_volunteering", organization, url),
                "kind": "volunteering",
                "company": organization,
                "title": title,
                "location": location,
                "date": "no deadline",
                "posted_at": "",
                "url": url,
                "source": "curated_volunteering",
                "source_url": "https://github.com/AhmedNassar7/tracker/blob/main/config/volunteering.yml",
            }
        )
    return rows


def fetch_volunteering():
    try:
        return parse_volunteering((ROOT / "config" / "volunteering.yml").read_text(encoding="utf-8"))
    except OSError as exc:
        log_warn(f"volunteering.yml read failed: {exc}")
        return []


# confs.tech (confs.tech / github.com/tech-conferences/conference-data) is a
# crowd-sourced, actively-maintained database of dev-community conferences —
# one JSON array per topic per year, e.g.
# conferences/2026/opensource.json = [{"name", "url", "startDate", "endDate",
# "city", "country", "online", "cfpUrl", ...}, ...]. Served straight off
# raw.githubusercontent.com (same CDN the curated-layer community trackers
# already rely on), keyless, no scraping — exactly the "check for a JSON API
# first" case this repo prefers. Topics below are the ones actually relevant
# to a software-engineering audience; confs.tech also tracks non-engineering
# topics (leadership, product, ux, accessibility, iot, css, …) that are a
# worse fit for this site and are deliberately left out. A topic file that
# doesn't exist yet for the given year (confs.tech hasn't backfilled every
# topic that far out — 2027 currently only has ~14 of these) 404s; that's
# expected and handled quietly rather than logged as a failure.
CONFS_TECH_TOPICS = [
    "android", "api", "clojure", "cpp", "data", "devops", "dotnet",
    "general", "graphql", "groovy", "ios", "java", "javascript", "kotlin",
    "networking", "opensource", "performance", "php", "python", "rust",
    "security", "sre", "testing", "typescript",
]
CONFS_TECH_REPO_URL = "https://github.com/tech-conferences/conference-data"


def _confs_tech_location(item):
    city = (item.get("city") or "").strip()
    country = (item.get("country") or "").strip()
    if city and country:
        return f"{city}, {country}"
    if city:
        return city
    if item.get("online"):
        return "Virtual"
    return "Global"


def _fetch_confs_tech_topic(year, topic):
    """One (year, topic) JSON file -> event rows, dropping past ones."""
    url = f"https://raw.githubusercontent.com/tech-conferences/conference-data/main/conferences/{year}/{topic}.json"
    try:
        payload = fetch_json(url)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []  # topic not yet backfilled for this year — not an error
        raise

    today = datetime.datetime.now(datetime.UTC).date()
    rows = []
    for item in payload or []:
        name = (item.get("name") or "").strip()
        conf_url = (item.get("url") or "").strip()
        date_str = item.get("startDate") or ""
        if not (name and conf_url and date_str):
            continue
        try:
            start = datetime.date.fromisoformat(date_str)
        except ValueError:
            continue
        days_until = (start - today).days
        if days_until < -1:  # event is over
            continue
        rows.append(
            {
                "id": make_id("confs_tech", name, conf_url, date_str),
                "kind": "event",
                "company": name,
                "title": name,
                "location": _confs_tech_location(item),
                "date": _event_countdown(days_until),
                "posted_at": TODAY,
                "url": conf_url,
                "source": "confs_tech",
                "source_url": CONFS_TECH_REPO_URL,
            }
        )
    return rows


def _normalize_event_name(name):
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def fetch_confs_tech_events(existing_event_names=()):
    """Fetch this year + next year of CONFS_TECH_TOPICS from confs.tech's
    data repo. `existing_event_names` are the titles already covered by
    config/events.yml (hand-curated) — a confs.tech row whose normalized
    name matches one is dropped so the same conference doesn't appear twice
    (e.g. KubeCon, already hand-seeded for its MENA/EMEA relevance).
    """
    this_year = datetime.datetime.now(datetime.UTC).year
    arg_tuples = [
        (year, topic)
        for year in (this_year, this_year + 1)
        for topic in CONFS_TECH_TOPICS
    ]
    rows = run_and_collect(
        _fetch_confs_tech_topic, arg_tuples, log_error, max_workers=10,
        label=lambda args: f"{args[0]}/{args[1]}.json",
    )
    curated_keys = {_normalize_event_name(n) for n in existing_event_names}
    if not curated_keys:
        return rows
    return [
        row for row in rows
        if _normalize_event_name(row["title"]) not in curated_keys
    ]


def _run_concurrently(fn, arg_tuples, max_workers=10):
    """Call fn(*args) for each entry in arg_tuples concurrently and
    concatenate the returned lists, in the same order arg_tuples was given
    (not completion order) so output stays deterministic. Each board/company
    is an independent HTTP call, and the number of auto-discovered boards
    only grows over time, so running them one-by-one doesn't scale.
    """
    return run_and_collect(fn, arg_tuples, log_error, max_workers=max_workers)


_DEADLINE_UNIT_TO_DAYS = {"hour": 1 / 24, "day": 1, "month": 30, "year": 365}


def _deadline_days(row):
    """Days until a hackathon/event closes, from its human `date` string.

    Handles both this pipeline's own phrasing ("closed" / "last day" /
    "N days left") AND a source's own free-text duration passed through
    verbatim — Devpost's `time_left_to_submission` uses whatever unit reads
    naturally ("about 3 hours left", "about 1 month left", "4 months left"),
    not always days. Every unit it uses (hour/day/month/year, singular or
    plural, with an optional leading "about") is converted to a day-
    equivalent float so urgency still ranks correctly across units — without
    this, a mismatched string like "about 3 hours left" fell all the way
    through to the "undated" sentinel below and sorted as if it had no
    deadline at all, instead of the most urgent one on the page.

    Returns a large sentinel for anything unparseable so those sort last,
    and -1 for an already-closed one (callers drop those before sorting).
    """
    hint = (row.get("date") or "").strip().lower()
    if hint in {"closed", "ended", "concluded"}:
        return -1
    if hint in {"last day", "today", "happening now"}:
        return 0
    match = re.match(r"^(\d+)\s*(d|days?)(\s+left)?$", hint)
    if match:
        return int(match.group(1))
    match = re.match(r"^(?:about\s+)?(\d+)\s*(hour|day|month|year)s?(\s+left)?$", hint)
    if match:
        return int(match.group(1)) * _DEADLINE_UNIT_TO_DAYS[match.group(2)]
    match = re.search(r"(\d+)\s*days?\s+left", hint)
    if match:
        return int(match.group(1))
    return 10**9


def is_closed_opportunity(row):
    """True for a hackathon/event whose submission window has already passed
    — these should never be published (a user opening one can't enter)."""
    return row.get("kind") in {"hackathon", "event"} and _deadline_days(row) == -1


def sort_key(row):
    kind_rank = {"job": 0, "hackathon": 1, "event": 2, "volunteering": 3}
    kind = row.get("kind") or ""
    if kind == "job":
        date_hint = (row.get("date") or "").strip().lower()
        days_match = re.match(r"^(\d+)d$", date_hint)
        date_rank = int(days_match.group(1)) if days_match else 10**9
    else:
        # Hackathons/events: soonest deadline first so the ones a user can
        # still act on lead the list, undated ones trail.
        date_rank = _deadline_days(row)
        if date_rank < 0:
            date_rank = 10**9
    return (kind_rank.get(kind, 9), date_rank, (row.get("company") or "").lower(), (row.get("title") or "").lower())


def dedupe(rows):
    seen = set()
    out = []
    for row in rows:
        if is_closed_opportunity(row):
            continue
        key = (row.get("kind"), row.get("company"), row.get("title"), row.get("url"))
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def _advance_age(row, days):
    """Age a carried row: recompute from posted_at, or for a source that only
    gives a relative age (Workday) add the days since that age was written."""
    if row.get("posted_at"):
        return format_age_from_date(row["posted_at"])
    match = re.match(r"^(\d+)d$", row.get("date") or "")
    return f"{int(match.group(1)) + days}d" if match else row.get("date") or ""


def carry_forward_failed_boards(rows):
    """Last run's jobs for every board that couldn't be fetched this run. Jobs
    only: a hackathon's stored "N days left" would go stale."""
    try:
        previous = json.loads((DATA_OUT / "public-opportunities.json").read_text(encoding="utf-8"))
        days = (datetime.date.fromisoformat(NOW_ISO[:10])
                - datetime.date.fromisoformat(previous["generated_at"][:10])).days
        jobs = previous["jobs"]
    except Exception as exc:
        log_warn(f"No previous public jobs to fall back on: {exc}")
        jobs, days = [], 0
    kept = HEALTH.carry_forward(
        # Re-apply today's rules, so a filter or schema change isn't undone
        # (or the run aborted) by a row written under the old ones.
        [row for row in jobs if is_software_job(row.get("title"), *split_display_location(row.get("location")))
         and not validate_records([row], PUBLIC_ENTRY_SCHEMA, label="carried")],
        rows,
        key_field="source_url", path=SOURCE_HEALTH_PATH, now_iso=NOW_ISO, log_warn=log_warn,
    )
    return [{**row, "date": _advance_age(row, max(days, 0))} for row in kept]


def write_outputs(rows):
    write_public_outputs(
        rows,
        data_out=DATA_OUT,
        now_iso=NOW_ISO,
        sort_key=sort_key,
        log_info=log_info,
        log_error=log_error,
        check_url_alive=check_url_alive,
        # Shared with fetch.py's run — a URL it just confirmed alive doesn't
        # need re-checking here a minute later.
        link_cache_path=DATA_OUT / "link-cache.json",
    )

def main():
    log_info("=" * 70)
    log_info("PUBLIC OPPORTUNITY SOURCE LAYER")
    log_info("=" * 70)

    rows = []
    seed_jobs = load_seed_jobs()
    greenhouse, lever, workday = discover_job_board_sources(seed_jobs)

    # Hand-curated Greenhouse/Lever tokens (config/extra_job_boards.yml) merge
    # in here, before the fetch calls below — these are boards that would
    # never get auto-discovered above because the company they belong to
    # never happens to appear in any of the other curated sources (see
    # load_extra_job_boards' docstring). setdefault so an auto-discovered
    # entry (a real company name from an actual fetched row) always wins
    # over the config fallback's title-cased guess at the same token.
    extra_boards = load_extra_job_boards()
    for token in extra_boards["greenhouse"]:
        greenhouse.setdefault(token, prettify_company_name(token.replace("-", " ")))
    for token in extra_boards["lever"]:
        lever.setdefault(token, prettify_company_name(token.replace("-", " ")))
    # Workday can't be auto-discovered for a company none of the curated
    # sources link to a *myworkdayjobs.com* URL for (they link to the
    # company's own careers page instead). Hand-seeded "Company | host | site"
    # rows fill that gap — big global employers on Workday: Salesforce,
    # NVIDIA, Adobe, Visa, Mastercard, Workday itself, …
    workday_search = {}
    workday_facet_walks = []
    for company, host, site, search_text, facet in extra_boards["workday"]:
        if facet:
            # An extra walk of a narrow slice, never the board's only one.
            workday_facet_walks.append((host, site, company, search_text, facet))
        workday.setdefault((host, site), company)
        if search_text:
            workday_search[(host, site)] = search_text

    log_info(
        f"Discovered {len(greenhouse)} Greenhouse boards, {len(lever)} Lever boards, "
        f"and {len(workday)} Workday hosts from existing jobs + hand-curated config"
    )

    rows.extend(fetch_devpost_hackathons())
    rows.extend(fetch_unstop_hackathons())
    rows.extend(fetch_devfolio_hackathons())
    rows.extend(fetch_hackerearth_hackathons())
    rows.extend(fetch_luma_discover())
    rows.extend(fetch_volunteering())
    curated_events = fetch_curated_events()
    rows.extend(curated_events)
    rows.extend(fetch_confs_tech_events(
        existing_event_names=[row["title"] for row in curated_events]
    ))

    # Greenhouse/Lever/Ashby/SmartRecruiters each serve *every* company from
    # one shared API host, so a wide-open worker count risks tripping that
    # host's rate limiting; keep those bursts modest (fetch_with_retry still
    # backs off and retries a 429 if one slips through). Workday is stricter
    # still and is polled one request at a time — see _poll_workday_boards.
    SHARED_HOST_WORKERS = 5

    rows.extend(_run_concurrently(
        fetch_greenhouse_board_jobs, sorted(greenhouse.items()), max_workers=SHARED_HOST_WORKERS,
    ))
    rows.extend(_run_concurrently(
        fetch_lever_jobs, sorted(lever.items()), max_workers=SHARED_HOST_WORKERS,
    ))

    log_info(
        f"Loaded {len(extra_boards['ashby'])} Ashby boards and "
        f"{len(extra_boards['smartrecruiters'])} SmartRecruiters boards from config"
    )
    rows.extend(_run_concurrently(
        fetch_ashby_board_jobs,
        [(token, prettify_company_name(token.replace("-", " "))) for token in extra_boards["ashby"]],
        max_workers=SHARED_HOST_WORKERS,
    ))
    rows.extend(_run_concurrently(
        fetch_smartrecruiters_jobs,
        [(token, prettify_company_name(token.replace("-", " "))) for token in extra_boards["smartrecruiters"]],
        max_workers=SHARED_HOST_WORKERS,
    ))

    # Workable (config only — no auto-discovery yet). apply.workable.com is one
    # shared host for every account, so cap the burst like Greenhouse/Lever/etc.
    if extra_boards["workable"]:
        log_info(f"Loaded {len(extra_boards['workable'])} Workable boards from config")
        # Workable stops answering after ~30 quick requests. Boards it cut off
        # last time go first, so every board is read at least every other run.
        failed_before = HEALTH.previous_failures(SOURCE_HEALTH_PATH)
        rows.extend(_run_concurrently(
            fetch_workable_jobs,
            [(token, None) for token in sorted(
                extra_boards["workable"], key=lambda token: _workable_api_url(token) not in failed_before)],
            max_workers=SHARED_HOST_WORKERS,
        ))

    # After the boards on purpose: if this one gets throttled, they're in already.
    rows.extend(_run_concurrently(fetch_workable_country_jobs, extra_boards["workable_countries"], max_workers=1))

    rows.extend(_poll_workday_boards(
        workday_facet_walks
        + [(host, site, company, workday_search.get((host, site), ""), "") for (host, site), company in workday.items()],
        HEALTH.previous_failures(SOURCE_HEALTH_PATH),
    ))
    if workday:
        log_info(f"Fetched Workday postings from {len(workday)} discovered host(s)")

    # PinpointHQ (config only — no auto-discovery). Each company is its own
    # host, so no shared-host worker cap needed.
    if extra_boards["pinpoint"]:
        log_info(f"Loaded {len(extra_boards['pinpoint'])} PinpointHQ boards from config")
        rows.extend(_run_concurrently(
            fetch_pinpoint_jobs,
            [(host, prettify_company_name(_pinpoint_company_from_host(host))) for host in extra_boards["pinpoint"]],
        ))

    # Recruitee (config only). Each account is its own <slug>.recruitee.com
    # subdomain, so no shared-host cap needed (same as PinpointHQ).
    if extra_boards["recruitee"]:
        log_info(f"Loaded {len(extra_boards['recruitee'])} Recruitee boards from config")
        rows.extend(_run_concurrently(
            fetch_recruitee_jobs,
            [(slug, prettify_company_name(slug.replace("-", " "))) for slug in extra_boards["recruitee"]],
        ))

    # BambooHR (config only). Each account is its own <token>.bamboohr.com
    # subdomain, so no shared-host cap needed — same as PinpointHQ/Recruitee.
    if extra_boards["bamboohr"]:
        log_info(f"Loaded {len(extra_boards['bamboohr'])} BambooHR boards from config")
        rows.extend(_run_concurrently(
            fetch_bamboohr_jobs,
            [(token, prettify_company_name(token.replace("-", " "))) for token in extra_boards["bamboohr"]],
        ))

    # Freshteam (config only). Each account is its own <slug>.freshteam.com
    # subdomain, so no shared-host cap needed — same as PinpointHQ/Recruitee.
    if extra_boards["freshteam"]:
        log_info(f"Loaded {len(extra_boards['freshteam'])} Freshteam boards from config")
        rows.extend(_run_concurrently(
            fetch_freshteam_jobs,
            [(slug, prettify_company_name(slug.replace("-", " "))) for slug in extra_boards["freshteam"]],
        ))

    # Teamtailor (config only). Each account is its own host (subdomain or
    # custom domain), so no shared-host cap needed — same as PinpointHQ.
    if extra_boards["teamtailor"]:
        log_info(f"Loaded {len(extra_boards['teamtailor'])} Teamtailor boards from config")
        rows.extend(_run_concurrently(
            fetch_teamtailor_jobs,
            [(host, prettify_company_name(_teamtailor_company_from_host(host))) for host in extra_boards["teamtailor"]],
        ))

    # Recruitera (config only). Every company is served from the one
    # app.recruitera.ai API host, so cap the burst like Greenhouse/Lever/Workable.
    if extra_boards["recruitera"]:
        log_info(f"Loaded {len(extra_boards['recruitera'])} Recruitera boards from config")
        rows.extend(_run_concurrently(
            fetch_recruitera_jobs,
            [(slug, prettify_company_name(slug.replace("-", " "))) for slug in extra_boards["recruitera"]],
            max_workers=SHARED_HOST_WORKERS,
        ))

    # Jibe (config only). Each board is its own company-owned host, so no
    # shared-host cap — but one board is ~36 sequential pages, so the
    # parallelism is across boards, not within one.
    if extra_boards["jibe"]:
        log_info(f"Loaded {len(extra_boards['jibe'])} Jibe boards from config")
        rows.extend(_run_concurrently(fetch_jibe_jobs, [(host,) for host in extra_boards["jibe"]]))

    # Zoho Recruit (config only). Mostly one shared host family and ~1.7MB a
    # page, so the same modest cap as the other shared hosts.
    if extra_boards["zoho"]:
        log_info(f"Loaded {len(extra_boards['zoho'])} Zoho Recruit boards from config")
        rows.extend(_run_concurrently(
            fetch_zoho_jobs,
            [(host, prettify_company_name(_zoho_company_from_host(host))) for host in extra_boards["zoho"]],
            max_workers=SHARED_HOST_WORKERS,
        ))

    if extra_boards["avature"]:
        log_info(f"Loaded {len(extra_boards['avature'])} Avature searches from config")
        rows.extend(_run_concurrently(fetch_avature_jobs, extra_boards["avature"]))

    rows.extend(carry_forward_failed_boards(rows))
    rows = drop_workable_search_repeats(rows)
    rows = dedupe(rows)
    write_outputs(rows)

    log_info("=" * 70)
    log_info(f"COMPLETE: {len(rows)} public opportunities")
    log_info("=" * 70)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        log_error(f"Unexpected error: {exc}")
        traceback.print_exc()
        raise SystemExit(1)