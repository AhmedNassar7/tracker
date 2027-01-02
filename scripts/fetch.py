#!/usr/bin/env python3
"""
Fetch global tech roles from multiple sources, normalize, dedupe, and export.
Sources: Remotive, ArbeitNow, SimplifyJobs (internships & new grad), ambicuity/
New-Grad-Jobs, speedyapply (SWE + AI), zapplyjobs, hanzili (Canada),
negarprh/Canadian-Tech-Internships (Canada), DereC4/internships-and-newgrad, Amazon
(direct from amazon.jobs' own API), Netflix (direct from its Eightfold-hosted
careers API), Apple (direct from jobs.apple.com's own keyless search API),
Capgemini (direct from the keyless job index behind capgemini.com's job search),
Arbeitsagentur (direct from Germany's Bundesagentur für Arbeit Jobsuche API)
Scope: US, Canada, EMEA + Remote | Levels: Internship/New Grad/Junior/Entry/Mid
Companies: Top-tier allowlist only
"""

import json
import re
import hashlib
import datetime
import urllib.parse
import urllib.request
import urllib.error
import sys
import threading
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from patterns import (
    FETCH_COUNTRY_MARK_MAP,
    FETCH_HYBRID_RE,
    FETCH_LEVEL_MAP,
    FETCH_REMOTE_RE,
    FETCH_ROLE_RE,
    SENIOR_TITLE_RE,
    country_from_iso2,
    detect_country,
    detect_level,
    detect_region,
    detect_role_type,
    extract_job_facets,
    is_wider_tech_title,
)
from simplify_jobs_parser import (
    clean_html_text as _clean_html_text,
    format_location_display as _format_location_display,
    parse_simplify_entries,
)
from community_board_parser import parse_job_table
from company_names import prettify_company_name, smart_title_case
from fetch_outputs import write_fetch_outputs
from net import check_url_alive, fetch_with_retry, find_dead_links, run_and_collect
from source_health import SourceHealth

# Setup paths and directories
ROOT = Path(__file__).parent.parent
DATA_RAW = ROOT / "data" / "raw"
DATA_OUT = ROOT / "data"
CONFIG = ROOT / "config"

DATA_RAW.mkdir(parents=True, exist_ok=True)
DATA_OUT.mkdir(parents=True, exist_ok=True)

NOW_ISO = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
TODAY = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")

# Failed sources, keyed by the `source` id their rows carry, so write_outputs can
# keep a source's last-known rows instead of archiving them all as closed. Each
# fetcher runs on its own worker thread, and _call_fetcher_by_name notes which
# source that thread is on, so shared helpers like fetch_url can report for it.
HEALTH = SourceHealth("curated")
_CURRENT = threading.local()

def mark_source_failed(error):
    source = getattr(_CURRENT, "source", None)
    if source:
        HEALTH.record_failure(source, error)

# Logging helpers
ERRORS = []
DEBUG = False

def log_info(msg):
    print(f"[INFO] {msg}", file=sys.stdout, flush=True)

def log_warn(msg):
    print(f"[WARN] {msg}", file=sys.stderr, flush=True)

def log_error(msg):
    print(f"[ERROR] {msg}", file=sys.stderr, flush=True)
    ERRORS.append(msg)

def log_debug(msg):
    if DEBUG:
        print(f"[DEBUG] {msg}", file=sys.stdout, flush=True)

# Load company allowlist. ALLOWLIST stays a flat list of lowercase company
# names (matching the config file's own line-by-line shape); the YAML's
# top-level category headers (faang, big_tech, cloud_infra, ...) are tracked
# alongside it in ALLOWLIST_CATEGORY_BY_NAME rather than folded into
# ALLOWLIST's own shape, so is_allowed_company() can report which category a
# company matched without changing what ALLOWLIST itself looks like.
ALLOWLIST_PATH = CONFIG / "companies_allowlist.yml"
ALLOWLIST = []
ALLOWLIST_CATEGORY_BY_NAME = {}

if not ALLOWLIST_PATH.exists():
    log_error(f"Allowlist not found: {ALLOWLIST_PATH}")
else:
    try:
        current_category = None
        for line in ALLOWLIST_PATH.read_text(encoding="utf-8").splitlines():
            # Drop a trailing "# why this company is here" comment before
            # anything else — kept in, it became part of the name ("nokia    #
            # careers site is …") and that entry silently never matched.
            s = line.split("#", 1)[0].strip()
            if not s:
                continue
            if s.endswith(":"):
                current_category = s[:-1].strip()
                continue
            name = s.lstrip("- ").strip().lower()
            if name:
                ALLOWLIST.append(name)
                ALLOWLIST_CATEGORY_BY_NAME[name] = current_category or "other"
        log_info(f"Loaded {len(ALLOWLIST)} companies from allowlist")
    except Exception as e:
        log_error(f"Failed to load allowlist: {e}")
        ALLOWLIST = []
        ALLOWLIST_CATEGORY_BY_NAME = {}

LEVEL_MAP = FETCH_LEVEL_MAP
ROLE_RE = FETCH_ROLE_RE
REMOTE_RE = FETCH_REMOTE_RE
HYBRID_RE = FETCH_HYBRID_RE

WANTED_LEVELS = {
    "internship",
    "new_grad",
    "junior",
    "entry_level",
    "mid_level",
}
WANTED_REGIONS = {"north_america", "latam", "europe", "mena", "apac", "remote"}
RELAXED_MODE = False

# Sources where a role whose title doesn't self-describe a level
# (detect_level -> "unknown") is KEPT rather than dropped in strict mode, as
# long as it isn't clearly a senior/leadership posting. Scoped to the
# first-party FAANG feeds on purpose: Amazon's API serves thousands of
# "Software Development Engineer" roles and jobs.apple.com just as many plain
# "Software Engineer" / "iOS Full-Stack Software Engineer" titles, both with
# no level word (entry-to-mid in practice, "Senior"/"Staff"/"Principal"
# spelled out when higher — SENIOR_TITLE_RE still drops those). Dropping every
# unlabelled title is the main reason these companies' curated counts were a
# fraction of what's actually open. Community-tracker sources stay strict.
UNKNOWN_LEVEL_SOURCES = {"amazon", "apple"}
# SENIOR_TITLE_RE now lives in scripts/patterns.py (detect_level uses it too).

COUNTRY_MARK_MAP = FETCH_COUNTRY_MARK_MAP

# Display/sort priority for the allowlist's own section order — lower ranks
# first. Any category not listed (or an uncategorised public-layer row) sorts
# after all of these.
CATEGORY_RANK = {
    "faang": 0,
    "microsoft_group": 1,
    "big_tech": 2,
    "cloud_infra": 3,
    "product_saas": 4,
    "ai_research": 5,
    "fintech": 6,
    "ride_delivery": 7,
    "consulting_finance": 8,
    "apac_tech": 9,
    "latam_tech": 10,
    "mena_africa_tech": 11,
    "more_global_tech": 12,
}

# Utility functions
def make_id(company, title, url):
    raw = f"{company.lower()}|{title.lower()}|{url}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]

def detect_remote_type(location):
    if REMOTE_RE.search(location):
        return "remote"
    if HYBRID_RE.search(location):
        return "hybrid"
    return "onsite" if location.strip() else "unknown"

def clean_company(company):
    company = re.sub(r"^[\s🔥]+", "", company).strip()
    return re.sub(r"\s+", " ", company)

def format_company(company):
    return clean_company(company).replace("🔥", "")

def format_location_display(location):
    clean_location = re.sub(r"\s+", " ", location.strip())
    return clean_location

def format_job_age(row):
    """Human age string for a row, reconciled against ``posted_at``.

    ``posted_at`` is frozen at first-seen (merge logic carries it across
    runs), so days-since-``posted_at`` is a hard lower bound on how old a
    posting is. Several community-README parsers emit ``age="0d"`` as a
    fallback when they can't parse the source's date cell — which makes a
    weeks-old listing look brand new. So: trust a parseable source age, but
    never let it claim the posting is fresher than the day we first recorded
    it; fall back to days-since-``posted_at`` when the source age is missing
    or unparseable.
    """
    posted_at = (row.get("posted_at") or "").strip()
    try:
        days_seen = max((datetime.datetime.now(datetime.UTC).date()
                         - datetime.date.fromisoformat(posted_at[:10])).days, 0)
    except Exception:
        days_seen = None

    age = (row.get("age") or "").strip()
    age_days = _age_to_days(age)

    if age_days is not None:
        if days_seen is not None and days_seen > age_days:
            return f"{days_seen}d"
        return age
    if days_seen is not None:
        return f"{days_seen}d"
    return ""

def _age_to_days(age_value):
    age_value = (age_value or "").strip().lower()
    if not age_value:
        return None

    match = re.match(r"^(\d+)\s*(d|day|days|w|week|weeks|mo|month|months|y|year|years)$", age_value)
    if not match:
        return None

    amount = int(match.group(1))
    unit = match.group(2)
    if unit in {"d", "day", "days"}:
        return amount
    if unit in {"w", "week", "weeks"}:
        return amount * 7
    if unit in {"mo", "month", "months"}:
        return amount * 30
    if unit in {"y", "year", "years"}:
        return amount * 365
    return None

def _job_sort_key(row):
    age_days = _age_to_days(row.get("age"))
    if age_days is None:
        posted_at = (row.get("posted_at") or "").strip()
        try:
            posted_date = datetime.date.fromisoformat(posted_at[:10])
            age_days = max((datetime.datetime.now(datetime.UTC).date() - posted_date).days, 0)
        except Exception:
            age_days = 10**9

    posted_at = (row.get("posted_at") or "").strip()
    try:
        posted_date = datetime.date.fromisoformat(posted_at[:10])
        posted_sort = -posted_date.toordinal()
    except Exception:
        posted_sort = 0

    # Within the same freshness bucket, order by company tier (FAANG first,
    # then big-tech, cloud, ...) rather than plain alphabetical, so the
    # best-known names surface first. Tier comes from which section of
    # config/companies_allowlist.yml matched (see ALLOWLIST_CATEGORY_BY_NAME).
    tier = CATEGORY_RANK.get(row.get("category") or "", 50)

    return (age_days, posted_sort, tier, (row.get("company") or "").lower(), (row.get("title") or "").lower())

def is_allowed_company(company):
    """Return the matched allowlist category (e.g. 'faang', 'big_tech') if
    company is on the allowlist, or None if it isn't. Still works anywhere
    that only checked this for truthiness before.

    The match is on whole tokens, not a raw substring: an allowlist entry
    matches when it appears in the company name bounded by a non-alphanumeric
    on each side (start/end count). So "Amazon" matches "Amazon.com Services
    LLC" and "Amazon Web Services" but NOT "Metaphor" (which a plain
    `"meta" in c` wrongly accepted as Meta) — the false positive that put
    random startups in the FAANG tier.
    """
    c = company.lower()
    for a in ALLOWLIST:
        if c == a or re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", c):
            return ALLOWLIST_CATEGORY_BY_NAME.get(a, "other")
    return None

def include_job(row, company):
    category = is_allowed_company(company)
    row["category"] = category or ""

    # The curated feed is the strict, early-career one — a senior / staff /
    # principal / lead title is out of scope here regardless of how
    # detect_level bucketed it (it now maps such titles to "mid_level" for
    # display correctness; this keeps them out of the *curated* list). The
    # public layer still carries them in its "Mid-Level and Above" section.
    if SENIOR_TITLE_RE.search(row.get("title") or ""):
        return False

    if not RELAXED_MODE:
        level_ok = row["level"] in WANTED_LEVELS or (
            row["level"] == "unknown" and row.get("source") in UNKNOWN_LEVEL_SOURCES
        )
        return level_ok and category is not None

    level_ok = row["level"] in WANTED_LEVELS or row["level"] == "unknown"
    company_ok = category is not None or row["level"] in {"internship", "new_grad"}
    return level_ok and company_ok


def fetch_url(url, dest, timeout=25, headers=None):
    try:
        req_headers = {"User-Agent": "tracker-bot/1.0"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers)
        _status, data = fetch_with_retry(req, timeout)
        dest.write_bytes(data)
        log_debug(f"Fetched {len(data)} bytes from {url}")
        return True
    except urllib.error.HTTPError as e:
        log_warn(f"HTTP {e.code} from {url}: {e.reason}")
        mark_source_failed(e)
        return False
    except urllib.error.URLError as e:
        log_warn(f"URL error from {url}: {e.reason}")
        mark_source_failed(e)
        return False
    except Exception as e:
        log_error(f"Unexpected error fetching {url}: {type(e).__name__}: {e}")
        mark_source_failed(e)
        return False

def normalize(company, title, location, url, posted_at, source, source_url, age="", location_details=None, description=""):
    # smart_title_case only fires on an all-lowercase string (a low-quality
    # scraped value like LorenzoLaCorte's "berlin, germany"); a properly-cased
    # title/location from any other source passes through untouched. Detection
    # regexes below all run case-insensitively, so casing the display value
    # doesn't change level/region/country/remote_type, and make_id lowercases
    # its inputs so the row id is unchanged either.
    row = {
        "id": make_id(company, title, url),
        "company": clean_company(company),
        "title": smart_title_case(title.strip()),
        "level": detect_level(title),
        "region": detect_region(location),
        "role_type": detect_role_type(title),
        "country": detect_country(location),
        "location": smart_title_case(location.strip()),
        "remote_type": detect_remote_type(location),
        "url": url.strip(),
        "source": source,
        "source_url": source_url,
        "posted_at": (posted_at or TODAY)[:10],
        "age": age.strip(),
        "location_details": location_details or [],
        "collected_at": NOW_ISO,
        "tags": ["software", "programming", "global-tech-roles"],
    }
    # B3/B4/B5 facets (tech_tags / visa_sponsorship / degree_required /
    # relocation / salary). Only the sources that actually carry a job
    # description pass one in — the community-tracker README rows don't have
    # one, so their rows simply get no facet keys (never a guessed value).
    if description:
        row.update(extract_job_facets(title, location, description[:20000]))
    return row

# Source fetcher functions
def fetch_remotive():
    """Fetch from Remotive API - global remote job board"""
    out = []
    path = DATA_RAW / "remotive.json"
    log_info("Fetching Remotive...")
    
    if not fetch_url("https://remotive.com/api/remote-jobs?category=software-dev", path):
        log_warn("Remotive fetch failed, skipping")
        return out
    
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        jobs = data.get("jobs", [])
        log_debug(f"Remotive returned {len(jobs)} total jobs")
    except json.JSONDecodeError as e:
        log_error(f"Invalid JSON from Remotive: {e}")
        mark_source_failed(e)
        return out
    except Exception as e:
        log_error(f"Error parsing Remotive: {e}")
        mark_source_failed(e)
        return out
    
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}
    
    for j in jobs:
        company = (j.get("company_name") or "").strip()
        title = (j.get("title") or "").strip()
        location = (j.get("candidate_required_location") or "Worldwide").strip()
        url = (j.get("url") or "").strip()
        posted = (j.get("publication_date") or TODAY)[:10]
        
        if not (company and title and url):
            skipped["role"] += 1
            continue
        
        if not ROLE_RE.search(title):
            skipped["role"] += 1
            continue
        
        row = normalize(company, title, location, url, posted, "remotive", "https://remotive.com/",
                        description=_clean_html_text(j.get("description") or ""))

        if not include_job(row, company):
            if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                skipped["level"] += 1
            elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                skipped["region"] += 1
            else:
                skipped["company"] += 1
            continue
        
        out.append(row)
    
    log_info(f"Remotive: {len(out)} matched (skipped role:{skipped['role']} level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})")
    return out

def _parse_arbeitnow_posted_date(unix_ts):
    """ArbeitNow's job-board API returns created_at as a Unix timestamp (seconds)."""
    try:
        return datetime.datetime.fromtimestamp(int(unix_ts), tz=datetime.timezone.utc).date().isoformat()
    except Exception:
        return TODAY

def fetch_arbeitnow():
    """Fetch from ArbeitNow API - remote work marketplace"""
    out = []
    path = DATA_RAW / "arbeitnow.json"
    log_info("Fetching ArbeitNow...")
    
    if not fetch_url("https://arbeitnow.com/api/job-board-api", path):
        log_warn("ArbeitNow fetch failed, skipping")
        return out
    
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        jobs = data.get("data", [])
        log_debug(f"ArbeitNow returned {len(jobs)} total jobs")
    except json.JSONDecodeError as e:
        log_error(f"Invalid JSON from ArbeitNow: {e}")
        mark_source_failed(e)
        return out
    except Exception as e:
        log_error(f"Error parsing ArbeitNow: {e}")
        mark_source_failed(e)
        return out
    
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}
    
    for j in jobs:
        company = (j.get("company_name") or "").strip()
        title = (j.get("title") or "").strip()
        location = (j.get("location") or "Remote").strip()
        
        if j.get("remote"):
            if "remote" not in location.lower():
                location += " (Remote)"
        
        url = (j.get("url") or "").strip()
        posted = _parse_arbeitnow_posted_date(j.get("created_at"))
        
        if not (company and title and url):
            skipped["role"] += 1
            continue
        
        if not ROLE_RE.search(title):
            skipped["role"] += 1
            continue
        
        row = normalize(company, title, location, url, posted, "arbeitnow", "https://arbeitnow.com/",
                        description=_clean_html_text(j.get("description") or ""))

        if not include_job(row, company):
            if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                skipped["level"] += 1
            elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                skipped["region"] += 1
            else:
                skipped["company"] += 1
            continue
        
        out.append(row)
    
    log_info(f"ArbeitNow: {len(out)} matched (skipped role:{skipped['role']} level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})")
    return out

def fetch_simplify_internships():
    """Fetch SimplifyJobs internships from GitHub README markdown"""
    out = []
    path = DATA_RAW / "simplify_internships.md"
    log_info("Fetching SimplifyJobs Internships...")
    
    if not fetch_url(
        "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/README.md",
        path,
    ):
        log_warn("SimplifyJobs internships fetch failed, skipping")
        return out
    
    try:
        content = path.read_text(encoding="utf-8")
        entries = parse_simplify_entries(content)
        log_debug(f"Internships parser extracted {len(entries)} entries")
    except Exception as e:
        log_error(f"Error reading internships markdown: {e}")
        mark_source_failed(e)
        return out
    
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0, "parse": 0}
    
    for company, title, location, url, age, location_details in entries:
        try:
            
            if not (company and title and url):
                skipped["parse"] += 1
                continue
            
            if not ROLE_RE.search(title):
                skipped["role"] += 1
                continue
            
            row = normalize(
                company,
                title,
                location,
                url,
                TODAY,
                "simplify_internships",
                "https://github.com/SimplifyJobs/Summer2026-Internships",
                age=age,
                location_details=location_details,
            )

            if not include_job(row, company):
                if row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue
            
            out.append(row)
        except Exception as e:
            log_debug(f"Error parsing internship line: {e}")
            skipped["parse"] += 1
    
    log_info(f"SimplifyJobs Internships: {len(out)} matched (skipped role:{skipped['role']} region:{skipped['region']} company:{skipped['company']} parse:{skipped['parse']})")
    return out

def fetch_simplify_newgrad():
    """Fetch SimplifyJobs new grad positions from GitHub README markdown"""
    out = []
    path = DATA_RAW / "simplify_newgrad.md"
    log_info("Fetching SimplifyJobs New Grad...")
    
    if not fetch_url(
        "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/README.md",
        path,
    ):
        log_warn("SimplifyJobs new grad fetch failed, skipping")
        return out
    
    try:
        content = path.read_text(encoding="utf-8")
        entries = parse_simplify_entries(content)
        log_debug(f"New grad parser extracted {len(entries)} entries")
    except Exception as e:
        log_error(f"Error reading new grad markdown: {e}")
        mark_source_failed(e)
        return out
    
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0, "parse": 0}
    
    for company, title, location, url, age, location_details in entries:
        try:
            
            if not (company and title and url):
                skipped["parse"] += 1
                continue
            
            if not ROLE_RE.search(title):
                skipped["role"] += 1
                continue
            
            row = normalize(
                company,
                title,
                location,
                url,
                TODAY,
                "simplify_newgrad",
                "https://github.com/SimplifyJobs/New-Grad-Positions",
                age=age,
                location_details=location_details,
            )

            if not include_job(row, company):
                if row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue
            
            out.append(row)
        except Exception as e:
            log_debug(f"Error parsing new grad line: {e}")
            skipped["parse"] += 1
    
    log_info(f"SimplifyJobs New Grad: {len(out)} matched (skipped role:{skipped['role']} region:{skipped['region']} company:{skipped['company']} parse:{skipped['parse']})")
    return out

def _fetch_community_board(source_id, source_url, raw_readme_url, cache_name, *, company_idx, title_idx, location_idx):
    """Shared fetch+parse+filter loop for community job-tracker READMEs that
    share the generic pipe-table shape handled by community_board_parser
    (speedyapply, zapplyjobs, hanzili — each with its own column order).
    """
    out = []
    path = DATA_RAW / cache_name
    log_info(f"Fetching {source_id}...")

    if not fetch_url(raw_readme_url, path):
        log_warn(f"{source_id} fetch failed, skipping")
        return out

    try:
        content = path.read_text(encoding="utf-8")
        entries = parse_job_table(content, company_idx=company_idx, title_idx=title_idx, location_idx=location_idx)
        log_debug(f"{source_id} parser extracted {len(entries)} entries")
    except Exception as e:
        log_error(f"Error reading {source_id} markdown: {e}")
        mark_source_failed(e)
        return out

    skipped = {"role": 0, "region": 0, "company": 0, "parse": 0}

    for company, title, location, url, age in entries:
        try:
            if not (company and title and url):
                skipped["parse"] += 1
                continue

            if not ROLE_RE.search(title):
                skipped["role"] += 1
                continue

            row = normalize(company, title, location, url, TODAY, source_id, source_url, age=age)

            if not include_job(row, company):
                if row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue

            out.append(row)
        except Exception as e:
            log_debug(f"Error parsing {source_id} line: {e}")
            skipped["parse"] += 1

    log_info(f"{source_id}: {len(out)} matched (skipped role:{skipped['role']} region:{skipped['region']} company:{skipped['company']} parse:{skipped['parse']})")
    return out

def fetch_speedyapply_swe():
    """Fetch speedyapply/2027-SWE-College-Jobs' README job table."""
    return _fetch_community_board(
        "speedyapply_swe",
        "https://github.com/speedyapply/2027-SWE-College-Jobs",
        "https://raw.githubusercontent.com/speedyapply/2027-SWE-College-Jobs/main/README.md",
        "speedyapply_swe.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_speedyapply_ai():
    """Fetch speedyapply/2027-AI-College-Jobs' README job table."""
    return _fetch_community_board(
        "speedyapply_ai",
        "https://github.com/speedyapply/2027-AI-College-Jobs",
        "https://raw.githubusercontent.com/speedyapply/2027-AI-College-Jobs/main/README.md",
        "speedyapply_ai.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_zapplyjobs_newgrad():
    """Fetch zapplyjobs/New-Grad-Software-Engineering-Jobs-2027's README job table."""
    return _fetch_community_board(
        "zapplyjobs_newgrad",
        "https://github.com/zapplyjobs/New-Grad-Software-Engineering-Jobs-2027",
        "https://raw.githubusercontent.com/zapplyjobs/New-Grad-Software-Engineering-Jobs-2027/main/README.md",
        "zapplyjobs_newgrad.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_zapplyjobs_all_newgrad():
    """Fetch zapplyjobs/New-Grad-Jobs-2027's README job table (all disciplines,
    not just SWE — same bot-generated table shape as the SWE-only board, but
    covers ~100+ companies the SWE-only board doesn't, e.g. Anthropic, Airbnb, ASML."""
    return _fetch_community_board(
        "zapplyjobs_all_newgrad",
        "https://github.com/zapplyjobs/New-Grad-Jobs-2027",
        "https://raw.githubusercontent.com/zapplyjobs/New-Grad-Jobs-2027/main/README.md",
        "zapplyjobs_all_newgrad.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_zapplyjobs_internships():
    """Fetch zapplyjobs/Internships-2027's README job table."""
    return _fetch_community_board(
        "zapplyjobs_internships",
        "https://github.com/zapplyjobs/Internships-2027",
        "https://raw.githubusercontent.com/zapplyjobs/Internships-2027/main/README.md",
        "zapplyjobs_internships.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_zapplyjobs_datascience():
    """Fetch zapplyjobs/New-Grad-Data-Science-Jobs-2027's README job table."""
    return _fetch_community_board(
        "zapplyjobs_datascience",
        "https://github.com/zapplyjobs/New-Grad-Data-Science-Jobs-2027",
        "https://raw.githubusercontent.com/zapplyjobs/New-Grad-Data-Science-Jobs-2027/main/README.md",
        "zapplyjobs_datascience.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_zapplyjobs_canada():
    """Fetch zapplyjobs/Canada-Jobs-2027's README job table."""
    return _fetch_community_board(
        "zapplyjobs_canada",
        "https://github.com/zapplyjobs/Canada-Jobs-2027",
        "https://raw.githubusercontent.com/zapplyjobs/Canada-Jobs-2027/main/README.md",
        "zapplyjobs_canada.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_zapplyjobs_canada_internships():
    """Fetch zapplyjobs/Canada-Internships-2027's README job table."""
    return _fetch_community_board(
        "zapplyjobs_canada_internships",
        "https://github.com/zapplyjobs/Canada-Internships-2027",
        "https://raw.githubusercontent.com/zapplyjobs/Canada-Internships-2027/main/README.md",
        "zapplyjobs_canada_internships.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

# vanshb03/{Summer2027-Internships,New-Grad-2027} were removed as sources on
# 2026-09-06: in practice they were the largest single contributor of
# dead/"job not found" links. Its rows point disproportionately at soft-404-
# prone hosts (joinbytedance.com, jobs.apple.com, metacareers.com, iCIMS) and
# at *stale* pages the link check can't flag — its Amazon links carried job
# ids around 3,000,000 (current Amazon ids are ~10,500,000, i.e. years old)
# and every Microsoft row pointed at one generic `apply.careers.microsoft.com
# /careers?query=intern…` search URL, not an actual posting. Everything it
# covered we already get, fresher, from a live source: Amazon via fetch_amazon,
# Adobe/Roblox/Stripe/Duolingo/Pinterest via their Greenhouse/Ashby/Workday
# boards, and Google/Meta/Apple/Microsoft via config/aggregate_links.yml +
# SimplifyJobs. Don't re-add it without checking the link-rot rate first.

def fetch_lorenzolacorte_eu():
    """Fetch LorenzoLaCorte/european-tech-internships-2026's README job table.

    A dedicated Europe-focused tracker (internships, new-grad, and PhD
    sections) — added to widen coverage beyond the mostly US/Canada
    curated sources. Apply links point at the original LinkedIn posting
    rather than a direct ATS page, same as any other source here.
    """
    rows = _fetch_community_board(
        "lorenzolacorte_eu",
        "https://github.com/LorenzoLaCorte/european-tech-internships-2026",
        "https://raw.githubusercontent.com/LorenzoLaCorte/european-tech-internships-2026/main/README.md",
        "lorenzolacorte_eu.md",
        company_idx=0, title_idx=1, location_idx=2,
    )
    # Unlike every other source, this one lists every company name in
    # all-lowercase ("google", "coca-cola hbc ag") — normalize it to the
    # display form the rest of the site uses (prettify_company_name also
    # fixes "openai" -> "OpenAI", which a plain .title() would leave as
    # "Openai").
    for row in rows:
        row["company"] = prettify_company_name(row["company"])
    return rows

def fetch_derec4_newgrad():
    """Fetch DereC4/internships-and-newgrad's README job table — a personal,
    actively-updated (80+ stars) deduplicated aggregation of internship/new-
    grad postings. Same 4-column shape (Company | Role-link | Location | Age)
    as the generic community-board parser.

    Confirmed 2026-09-07: roughly half its rows are verbatim copies of
    SimplifyJobs' own links (SimplifyJobs' own `utm_source=Simplify` params
    already baked in) — those collapse into the exact same row as the
    existing SimplifyJobs fetch via make_id()'s company+title+url hash, so no
    duplicate pollution. The rest point directly at real ATS pages (Ashby,
    Lever, Workday, Greenhouse, Oracle Cloud, amazon.jobs — never this repo's
    own site) and cover companies none of the other curated sources do
    (Marvell, Kroger, Zipline, Hadrian, Hermeus, IXL Learning, Xsolla, ...).

    Known imperfection, accepted rather than fixed: the source itself
    sometimes lists the identical role twice under two different Workday
    career-site paths with different req-id suffixes (e.g. `MarvellCareers`
    vs `MarvellCareers2`) — different URLs, so dedupe() can't catch it. Same
    tier of noise as other community trackers already in the pipeline.
    """
    return _fetch_community_board(
        "derec4_newgrad",
        "https://github.com/DereC4/internships-and-newgrad",
        "https://raw.githubusercontent.com/DereC4/internships-and-newgrad/main/README.md",
        "derec4_newgrad.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_lamiiine_visa():
    """Fetch Lamiiine/Awesome-daily-list-of-visa-sponsored-jobs' jobs_table.md
    — an actively-updated (daily, 700+ stars) EU-focused list of roles at
    companies known to sponsor visas/relocation. Same 4-column shape as the
    generic community-board parser (Company | Job Title | Location | Link),
    though this one has no separate Age column — every other fetcher already
    tolerates a missing age (falls back to days-since-first-seen), so that's
    not special-cased here.

    Confirmed 2026-09-07: every link goes straight to a real ATS (Lever,
    Greenhouse, Personio, or the company's own careers site) — never this
    repo's own site — and no closed-posting markers needed handling.
    """
    return _fetch_community_board(
        "lamiiine_visa",
        "https://github.com/Lamiiine/Awesome-daily-list-of-visa-sponsored-jobs",
        "https://raw.githubusercontent.com/Lamiiine/Awesome-daily-list-of-visa-sponsored-jobs/main/jobs_table.md",
        "lamiiine_visa.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

def fetch_hanzili_canada():
    """Fetch hanzili/canada_sde_junior_new_grad_position's README job table."""
    return _fetch_community_board(
        "hanzili_canada",
        "https://github.com/hanzili/canada_sde_junior_new_grad_position",
        "https://raw.githubusercontent.com/hanzili/canada_sde_junior_new_grad_position/main/README.md",
        "hanzili_canada.md",
        company_idx=1, title_idx=0, location_idx=5,
    )

def fetch_negarprh_canada_internships():
    """Fetch negarprh/Canadian-Tech-Internships-2027's README job table."""
    return _fetch_community_board(
        "negarprh_canada_internships",
        "https://github.com/negarprh/Canadian-Tech-Internships-2027",
        "https://raw.githubusercontent.com/negarprh/Canadian-Tech-Internships-2027/main/README.md",
        "negarprh_canada_internships.md",
        company_idx=0, title_idx=1, location_idx=2,
    )

_AMAZON_POSTED_DATE_RE = re.compile(r"^([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})$")

def _parse_amazon_posted_date(text):
    """Amazon's search API returns dates like 'April  9, 2026' (a double
    space before single-digit days) — collapse whitespace before parsing.
    """
    collapsed = re.sub(r"\s+", " ", (text or "").strip())
    try:
        return datetime.datetime.strptime(collapsed, "%B %d, %Y").date().isoformat()
    except Exception:
        return TODAY

def fetch_amazon(max_pages=10, result_limit=100):
    """Fetch directly from amazon.jobs' own search API — verified live,
    keyless, real JSON — rather than only through third-party trackers that
    can carry stale/removed Amazon listings with no reliable way to verify
    them (Amazon's own careers site has no dead-link ambiguity the way a
    community README does: a closed posting simply won't appear in a fresh
    search result here).

    Query is Amazon's own job-family name ("software development engineer"),
    not narrowed to a level, since Amazon's title convention doesn't always
    self-describe level the way other sources do — level filtering is left
    entirely to detect_level() + include_job(), same as every other source.

    That search is capped at max_pages and ordered by relevance, and it never
    reached Amazon's few Egypt roles, so Egypt (~75 postings of every kind) is
    also read in full and filtered by title here.
    """
    out, seen_urls = [], set()
    log_info("Fetching Amazon (direct)...")
    base_url = "https://www.amazon.jobs/en/search.json"
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}

    searches = [("base_query=software+development+engineer", page) for page in range(max_pages)]
    searches += [("normalized_country_code%5B%5D=EGY", page) for page in range(2)]
    finished = set()
    for query, page in searches:
        if query in finished:
            continue
        offset = page * result_limit
        url = f"{base_url}?{query}&result_limit={result_limit}&offset={offset}"
        path = DATA_RAW / f"amazon_{query.split('=')[0].split('%')[0]}_page{page}.json"

        if not fetch_url(url, path):
            log_warn(f"Amazon fetch failed on page {page} of {query}, stopping pagination")
            finished.add(query)
            continue

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            jobs = data.get("jobs", [])
        except Exception as e:
            log_error(f"Error parsing Amazon page {page}: {e}")
            mark_source_failed(e)
            finished.add(query)
            continue

        for j in jobs:
            title = (j.get("title") or "").strip()
            job_path = (j.get("job_path") or "").strip()
            url_full = f"https://www.amazon.jobs{job_path}" if job_path else ""
            location = (j.get("normalized_location") or "").strip()
            posted = _parse_amazon_posted_date(j.get("posted_date") or "")

            if not (title and url_full):
                skipped["role"] += 1
                continue

            if url_full in seen_urls:
                continue
            seen_urls.add(url_full)

            in_egypt = detect_country(location) == "Egypt"
            if not (ROLE_RE.search(title) or (in_egypt and is_wider_tech_title(title))):
                skipped["role"] += 1
                continue

            row = normalize("Amazon", title, location, url_full, posted, "amazon", "https://www.amazon.jobs/")

            if not include_job(row, "Amazon"):
                if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                    skipped["level"] += 1
                elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue

            out.append(row)

        hits = data.get("hits", 0)
        if not jobs or offset + result_limit >= hits:
            finished.add(query)

    log_info(f"Amazon: {len(out)} matched (skipped role:{skipped['role']} level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})")
    return out

def _parse_netflix_posted_date(unix_ts):
    """Netflix's Eightfold API returns t_create as a Unix timestamp (seconds)."""
    try:
        return datetime.datetime.fromtimestamp(int(unix_ts), tz=datetime.timezone.utc).date().isoformat()
    except Exception:
        return TODAY

def fetch_netflix(max_pages=20, page_size=10):
    """Fetch directly from Netflix's own Eightfold-hosted careers API —
    verified live, keyless, real JSON — rather than not tracking Netflix at
    all, which was the status quo: Netflix runs its own Eightfold instance,
    not Greenhouse/Lever/Workday/Ashby/SmartRecruiters, so none of the
    public layer's auto-discovery/config mechanisms can ever reach it.

    Confirmed live 2026-08-18: `netflix.eightfold.ai/api/apply/v2/jobs` with
    `domain=netflix.com` returns real structured positions (id, name,
    location, canonicalPositionUrl, t_create/t_update as Unix timestamps),
    500 total open roles. The `query` param filters server-side — confirmed
    "software engineer" narrows that to ~164 — so this pages through the
    software-engineering subset directly instead of pulling all 500 and
    filtering client-side (each page returns at most 10 regardless of the
    `num` value requested — also confirmed live, not documented — hence the
    small `page_size` default and correspondingly higher `max_pages`).

    Eightfold's subdomain isn't a guessable-per-company pattern the way
    Greenhouse/Lever's are (spot-checked several other known Eightfold
    customers — none resolved at `<company>.eightfold.ai`), so this is a
    single verified direct integration, not a generalized auto-discovered
    platform — same treatment as Amazon's own direct API above.
    """
    out = []
    log_info("Fetching Netflix (direct)...")
    base_url = "https://netflix.eightfold.ai/api/apply/v2/jobs"
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}

    for page in range(max_pages):
        offset = page * page_size
        url = f"{base_url}?domain=netflix.com&query=software+engineer&start={offset}&num={page_size}"
        path = DATA_RAW / f"netflix_page{page}.json"

        if not fetch_url(url, path):
            log_warn(f"Netflix fetch failed on page {page}, stopping pagination")
            break

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            positions = data.get("positions", [])
        except Exception as e:
            log_error(f"Error parsing Netflix page {page}: {e}")
            mark_source_failed(e)
            break

        if not positions:
            break

        for p in positions:
            title = (p.get("name") or "").strip()
            url_full = (p.get("canonicalPositionUrl") or "").strip()
            location = (p.get("location") or "").strip()
            posted = _parse_netflix_posted_date(p.get("t_create"))

            if not (title and url_full):
                skipped["role"] += 1
                continue

            if not ROLE_RE.search(title):
                skipped["role"] += 1
                continue

            row = normalize(
                "Netflix", title, location, url_full, posted, "netflix",
                "https://explore.jobs.netflix.net/careers",
            )

            if not include_job(row, "Netflix"):
                if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                    skipped["level"] += 1
                elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue

            out.append(row)

        count = data.get("count", 0)
        if offset + page_size >= count:
            break

    log_info(f"Netflix: {len(out)} matched (skipped role:{skipped['role']} level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})")
    return out


# --- Apple (direct) --------------------------------------------------------

_APPLE_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) tracker-bot/1.0"
_APPLE_SEARCH_URL = "https://jobs.apple.com/api/v1/search"
_APPLE_CSRF_URL = "https://jobs.apple.com/api/v1/csrfToken"
# jobs.apple.com's own search API buckets every posting under a team; these
# are the bulk retail / support / sales families that never contain a
# software-engineering role. `filters.keywords` already narrows server-side,
# but a few of these still slip through on a title like "Technical Specialist".
_APPLE_NON_ENGINEERING_TEAMS = {
    "Apple Retail", "Support and Service", "Sales and Business Development",
    "Marketing", "Corporate Functions", "People",
}


def _apple_session():
    """GET the CSRF token + session cookies jobs.apple.com's search API wants.

    The token at ``/api/v1/csrfToken`` is handed to any client with no
    authentication — this is a keyless API, the handshake is just Apple's
    CSRF ergonomics (same "one verified direct integration" status as Amazon
    and Netflix above; Apple runs a bespoke careers stack, so none of the
    public layer's Greenhouse/Lever/Workday/Ashby auto-discovery can reach
    it). Returns ``(token, cookie_header)``.
    """
    req = urllib.request.Request(
        _APPLE_CSRF_URL, headers={"User-Agent": _APPLE_UA, "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        token = resp.headers.get("X-Apple-CSRF-Token") or ""
        cookies = "; ".join(
            c.split(";", 1)[0]
            for c in (resp.headers.get_all("Set-Cookie") or [])
            if "=" in c.split(";", 1)[0]
        )
    return token, cookies


# jobs.apple.com's keyword filter is server-side; a "software engineer" pass
# catches junior/entry roles as they post, an "internship" pass catches the
# big early-career umbrella reqs Apple files separately (only ~100 of those,
# vs ~2.4k for the first term). ROLE_RE + include_job still filter each pass.
_APPLE_KEYWORD_PASSES = (["software engineer"], ["internship"])


def _apple_search_page(token, cookies, keywords, page):
    body = json.dumps({
        "query": "",
        "filters": {"keywords": keywords},
        "page": page,
        "locale": "en-us",
        "sort": "newest",
        "format": {"longDate": "MMMM D, YYYY", "mediumDate": "MMM D, YYYY"},
    }).encode("utf-8")
    req = urllib.request.Request(_APPLE_SEARCH_URL, data=body, method="POST", headers={
        "User-Agent": _APPLE_UA,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Apple-CSRF-Token": token,
        "Cookie": cookies,
        "Referer": "https://jobs.apple.com/en-us/search",
        "Origin": "https://jobs.apple.com",
    })
    _status, data = fetch_with_retry(req, 25)
    return json.loads(data)


def _parse_apple_date(raw):
    """Apple returns ``postingDate`` as e.g. "Sep 09, 2026"."""
    try:
        return datetime.datetime.strptime((raw or "").strip(), "%b %d, %Y").date().isoformat()
    except (ValueError, TypeError):
        return TODAY


def _apple_locations(job):
    """`locations` is a list of address objects; render each as "City, Country"
    (or the bare region name when Apple gives no city), de-duplicated in order."""
    out = []
    for loc in job.get("locations") or []:
        country = (loc.get("countryName") or "").strip()
        disp = (loc.get("city") or loc.get("name") or "").strip()
        if country and country.lower() not in disp.lower():
            disp = f"{disp}, {country}" if disp else country
        if disp and disp not in out:
            out.append(disp)
    return out


def fetch_apple(max_pages=20, page_size=20):
    """Fetch directly from jobs.apple.com's own search API — keyless, real
    structured JSON — rather than only linking out to Apple's careers search
    via config/aggregate_links.yml.

    ``POST /api/v1/search`` with ``filters.keywords:["software engineer"]``
    narrows server-side to the ~2.4k software subset (vs ~30k postings
    including retail); ``include_job`` then applies the curated feed's
    early-career + allowlist + region filters. Verified live 2026-09-09:
    the CSRF handshake at ``/api/v1/csrfToken`` needs no auth, and the
    search endpoint returns ``res.searchResults[]`` with ``positionId``,
    ``postingTitle``, ``team``, ``postingDate`` and a ``locations[]`` array.

    NB: Apple's API clamps an out-of-range ``page`` to the last page rather
    than returning an empty list, so pagination stops on ``totalRecords`` or
    on a page that adds no new ``positionId`` — not on an empty response.
    """
    out = []
    log_info("Fetching Apple (direct)...")
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}

    try:
        token, cookies = _apple_session()
    except Exception as e:
        log_warn(f"Apple: could not get a session token ({type(e).__name__}: {e}), skipping")
        mark_source_failed(e)
        return out

    seen_ids = set()
    for keywords in _APPLE_KEYWORD_PASSES:
        for page in range(1, max_pages + 1):
            try:
                data = _apple_search_page(token, cookies, keywords, page)
            except urllib.error.HTTPError as e:
                log_warn(f"Apple: HTTP {e.code} on {keywords} page {page}, stopping this pass")
                mark_source_failed(e)
                break
            except Exception as e:
                log_error(f"Apple: error on {keywords} page {page}: {type(e).__name__}: {e}")
                mark_source_failed(e)
                break

            res = (data or {}).get("res") or {}
            results = res.get("searchResults") or []
            if not results:
                break

            new_this_page = 0
            for job in results:
                pid = str(job.get("positionId") or "").strip()
                title = (job.get("postingTitle") or job.get("transformedPostingTitle") or "").strip()
                if not (pid and title) or pid in seen_ids:
                    continue
                seen_ids.add(pid)
                new_this_page += 1

                team = ((job.get("team") or {}).get("teamName") or "").strip()
                if team in _APPLE_NON_ENGINEERING_TEAMS or not ROLE_RE.search(title):
                    skipped["role"] += 1
                    continue

                locations = _apple_locations(job)
                slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "role"
                url_full = f"https://jobs.apple.com/en-us/details/{pid}/{slug}"
                row = normalize(
                    "Apple", title, locations[0] if locations else "", url_full,
                    _parse_apple_date(job.get("postingDate")), "apple",
                    "https://jobs.apple.com/en-us/search",
                    location_details=locations if len(locations) > 1 else None,
                )

                if not include_job(row, "Apple"):
                    if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                        skipped["level"] += 1
                    elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                        skipped["region"] += 1
                    else:
                        skipped["company"] += 1
                    continue

                out.append(row)

            total = res.get("totalRecords") or 0
            if new_this_page == 0 or (total and page * page_size >= total):
                break

    log_info(
        f"Apple: {len(out)} matched (skipped role:{skipped['role']} "
        f"level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})"
    )
    return out


# --- Capgemini (direct) ----------------------------------------------------

# The search page on capgemini.com is a WordPress plugin whose React bundle
# reads from this keyless JSON API (the URL is in the bundle as
# `cg_jobs_jobstream_url`). One flat index of every Capgemini brand's open
# postings (Capgemini, Capgemini Engineering, Capgemini Invent, Sogeti, frog),
# full HTML description inline.
_CAPGEMINI_API_URL = "https://cg-jobstream-api.azurewebsites.net/api/job-search"
_CAPGEMINI_PAGE_SIZE = 200
_CAPGEMINI_MAX_PAGES = 30
_CAPGEMINI_MAX_CONSECUTIVE_FAILURES = 3
# Filtered server-side (a comma list is OR'd) to the professions that hold
# software roles: of ~6.5k postings, these four carry ~86% of the titles
# ROLE_RE accepts in ~36% of the rows (and of the bytes — each row is ~14KB of
# description). The rest is consulting, finance, HR, manufacturing, …
_CAPGEMINI_COMMUNITIES = (
    "Software Engineering",
    "Data & AI",
    "Cloud Infrastructure Management",
    "Quality Engineering & Testing",
)
# `country_code` is the careers-site locale, not a clean ISO code: mostly
# "<lang>-<country>" (en-in, fr-fr, ar-sa), but Sweden is "se-en", Germany and
# Denmark also appear bare ("DE", "DK"), and "en-gu" is Guatemala (every row
# says "Guatemala City"; ISO GU is Guam).
_CAPGEMINI_ISO2_OVERRIDES = {"gu": "GT"}

# `experience_level` is the posting's own level field, localized per country
# site. A title that names its level wins (detect_level); this is only the
# fallback for the ~2/3 of Capgemini titles that don't ("Java Full Stack
# Engineer"). Matched on lower-cased substrings so every translation lands.
_CAPGEMINI_STUDENT_MARKERS = ("student", "graduate", "diplôm", "absolvent", "estudiante", "studenti", "laureat")
_CAPGEMINI_EXPERIENCED_MARKERS = ("experienced", "professional", "expériment", "berufserfahren",
                                  "con experiencia", "com experiência", "esperti", "経験者")
_CAPGEMINI_INTERN_CONTRACT_RE = re.compile(r"intern|stage|praktik|prácticas|tirocinio", re.IGNORECASE)


def _capgemini_country(code):
    code = (code or "").strip().lower()
    if not code:
        return ""
    parts = code.split("-")
    if len(parts) == 1:
        iso = parts[0]
    else:
        iso = parts[0] if parts[1] == "en" else parts[1]
    return country_from_iso2(_CAPGEMINI_ISO2_OVERRIDES.get(iso, iso).upper())


def _capgemini_level(title, experience_level, contract_type):
    """Level from the title first; else from Capgemini's own experience_level
    field. "Executives"/"Vice President"/anything unrecognised stays
    "unknown", which include_job drops for this source (a senior/lead title
    is dropped there regardless of level)."""
    level = detect_level(title)
    if level != "unknown":
        return level
    exp = (experience_level or "").lower()
    if any(m in exp for m in _CAPGEMINI_STUDENT_MARKERS):
        return "internship" if _CAPGEMINI_INTERN_CONTRACT_RE.search(contract_type or "") else "new_grad"
    if any(m in exp for m in _CAPGEMINI_EXPERIENCED_MARKERS):
        return "mid_level"
    if _CAPGEMINI_INTERN_CONTRACT_RE.search(contract_type or ""):
        return "internship"
    return "unknown"


def _capgemini_page(page, page_size=_CAPGEMINI_PAGE_SIZE):
    query = urllib.parse.urlencode({
        "professional_communities": ",".join(_CAPGEMINI_COMMUNITIES),
        "size": page_size,
        "page": page,
    })
    req = urllib.request.Request(
        f"{_CAPGEMINI_API_URL}?{query}",
        headers={"User-Agent": "tracker-bot/1.0", "Accept": "application/json"},
    )
    _status, data = fetch_with_retry(req, 40)
    return json.loads(data.decode("utf-8", errors="replace"))


def fetch_capgemini(max_pages=_CAPGEMINI_MAX_PAGES, page_size=_CAPGEMINI_PAGE_SIZE):
    """Fetch directly from Capgemini's own keyless job index — the API behind
    capgemini.com/careers/join-capgemini/job-search/ — rather than only the
    Cairo link-out in config/aggregate_links.yml. Capgemini runs a bespoke
    WordPress careers site over SAP SuccessFactors (apply links go to
    careers.capgemini.com), so no public-layer ATS fetcher can reach it.

    ``GET /api/job-search?professional_communities=…&size=N&page=N`` returns
    ``{count, data:[…]}``; each row has id, title, location (city list, no
    country), country_code (locale — see _capgemini_country),
    experience_level, contract_type, indexed_at/updated_at, and the full
    description. Verified live 2026-12-11: 6,526 postings, 2,356 in the four
    software professions, `page` is 1-based, sizes up to 1000 accepted.

    Dates: the feed has no posting date. ``indexed_at`` is when the posting
    first entered this index (it predates ``updated_at`` on every row, so it
    isn't reset by edits) — the closest honest stand-in. The public page is
    https://www.capgemini.com/jobs/<id>/, which 404s (GET and HEAD) once a
    posting is gone, so the normal dead-link check works on it.
    """
    out = []
    log_info("Fetching Capgemini (direct)...")
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}
    seen_ids = set()
    failed_pages, consecutive_failures = [], 0

    for page in range(1, max_pages + 1):
        try:
            data = _capgemini_page(page, page_size)
        except Exception as e:
            # A page is ~3MB; one dropping mid-download shouldn't lose the rest.
            log_warn(f"Capgemini: page {page} failed ({type(e).__name__}: {e})")
            mark_source_failed(e)
            failed_pages.append(page)
            consecutive_failures += 1
            if consecutive_failures >= _CAPGEMINI_MAX_CONSECUTIVE_FAILURES:
                break
            continue
        consecutive_failures = 0

        jobs = (data or {}).get("data") or []
        if not jobs:
            break

        for j in jobs:
            job_id = str(j.get("id") or "").strip()
            title = re.sub(r"\s+", " ", j.get("title") or "").strip()
            if not (job_id and title) or job_id in seen_ids:
                continue
            seen_ids.add(job_id)
            if str(j.get("status", "1")) != "1" or j.get("deleted_at"):
                continue
            if not ROLE_RE.search(title):
                skipped["role"] += 1
                continue

            city = re.sub(r"\s+", " ", j.get("location") or "").strip()
            if city.isupper():
                city = city.title()  # "RIYADH"
            country = _capgemini_country(j.get("country_code"))
            location = ", ".join(p for p in (city, country) if p)
            url_full = f"https://www.capgemini.com/jobs/{urllib.parse.quote(job_id)}/"
            posted = (j.get("indexed_at") or "")[:10] or TODAY

            row = normalize(
                "Capgemini", title, location, url_full, posted, "capgemini",
                "https://www.capgemini.com/careers/join-capgemini/job-search/",
                description=j.get("description_stripped") or "",
            )
            level = _capgemini_level(title, j.get("experience_level"), j.get("contract_type"))
            row["level"] = level

            if not include_job(row, "Capgemini"):
                if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                    skipped["level"] += 1
                elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue

            out.append(row)

        total = (data or {}).get("count") or 0
        if len(jobs) < page_size or (total and page * page_size >= total):
            break

    if failed_pages:
        log_warn(f"Capgemini: skipped {len(failed_pages)} failed page(s) {failed_pages} — those rows are missing this run")
    log_info(
        f"Capgemini: {len(out)} matched (skipped role:{skipped['role']} "
        f"level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})"
    )
    return out


_ARBEITSAGENTUR_API_KEY = "jobboerse-jobsuche"
_ARBEITSAGENTUR_COUNTRY_MAP = {"DEUTSCHLAND": "Germany", "OESTERREICH": "Austria", "SCHWEIZ": "Switzerland"}

def _format_arbeitsagentur_location(locations):
    """`stellenlokationen` is a list of address objects; use the first one
    (the API never orders/labels them as primary, and every observed listing
    so far carries exactly one) and translate the German country name to
    English so detect_region/detect_country (which key off English/German
    alternation, not this API's ALL-CAPS German spelling) match reliably.
    """
    if not locations:
        return "Germany"
    addr = (locations[0] or {}).get("adresse") or {}
    city = (addr.get("ort") or "").strip()
    country = _ARBEITSAGENTUR_COUNTRY_MAP.get((addr.get("land") or "").strip().upper(), "Germany")
    return f"{city}, {country}" if city else country

def fetch_arbeitsagentur(max_pages=10, page_size=100):
    """Fetch directly from the German Federal Employment Agency's (Bundesagentur
    für Arbeit) own Jobsuche API.

    Not an officially published third-party API: access uses a shared client
    key ("jobboerse-jobsuche") the agency's own consumer app/site uses
    internally, reverse-engineered and documented by the open-source
    bundesAPI/jobsuche-api project — not a personally registered credential.
    Confirmed live 2026-09-07 against the real endpoint (the bundesAPI docs'
    own schema is stale — this uses the actual field names observed:
    `ergebnisliste`, `firma`, `stellenangebotsTitel`, `referenznummer`,
    `stellenlokationen`, not the `stellenangebote`/`arbeitgeber`/`refnr` the
    docs describe). Treat a fetch failure here as routine (skip, don't fail
    the run) since Bundesagentur could change or drop this without notice.

    Each row's `referenznummer` builds a canonical
    arbeitsagentur.de/jobsuche/jobdetail/{referenznummer} URL (confirmed live)
    which, for the small/mid German employers that dominate this feed, *is*
    the actual, sole posting — first-party, same treatment as Amazon's/
    Netflix's own direct APIs above, not a third-party mirror of someone
    else's listing.
    """
    out = []
    log_info("Fetching Arbeitsagentur (Germany, direct)...")
    base_url = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
    skipped = {"role": 0, "level": 0, "region": 0, "company": 0}

    for page in range(1, max_pages + 1):
        url = f"{base_url}?was=software+engineer&page={page}&size={page_size}"
        path = DATA_RAW / f"arbeitsagentur_page{page}.json"

        if not fetch_url(url, path, headers={"X-API-Key": _ARBEITSAGENTUR_API_KEY}):
            log_warn(f"Arbeitsagentur fetch failed on page {page}, stopping pagination")
            break

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            jobs = data.get("ergebnisliste", [])
        except Exception as e:
            log_error(f"Error parsing Arbeitsagentur page {page}: {e}")
            mark_source_failed(e)
            break

        if not jobs:
            break

        for j in jobs:
            company = (j.get("firma") or "").strip()
            title = (j.get("stellenangebotsTitel") or "").strip()
            refnr = (j.get("referenznummer") or "").strip()
            location = _format_arbeitsagentur_location(j.get("stellenlokationen"))
            posted = (j.get("datumErsteVeroeffentlichung") or TODAY)[:10]

            if not (company and title and refnr):
                skipped["role"] += 1
                continue

            if not ROLE_RE.search(title):
                skipped["role"] += 1
                continue

            url_full = f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
            row = normalize(company, title, location, url_full, posted, "arbeitsagentur",
                            "https://www.arbeitsagentur.de/jobsuche/")

            if not include_job(row, company):
                if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                    skipped["level"] += 1
                elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                    skipped["region"] += 1
                else:
                    skipped["company"] += 1
                continue

            out.append(row)

        max_results = data.get("maxErgebnisse", 0)
        if page * page_size >= max_results:
            break

    log_info(f"Arbeitsagentur: {len(out)} matched (skipped role:{skipped['role']} level:{skipped['level']} region:{skipped['region']} company:{skipped['company']})")
    return out

def fetch_ambicuity_newgrad():
    """Fetch ambicuity/New-Grad-Jobs' live JSON feed (refreshed every 5 min upstream)."""
    out = []
    path = DATA_RAW / "ambicuity.json"
    log_info("Fetching ambicuity New-Grad-Jobs...")

    if not fetch_url("https://jobs.riteshrana.engineer/jobs.json", path):
        log_warn("ambicuity fetch failed, skipping")
        return out

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        jobs = data.get("jobs", [])
        log_debug(f"ambicuity returned {len(jobs)} total jobs")
    except Exception as e:
        log_error(f"Error parsing ambicuity feed: {e}")
        mark_source_failed(e)
        return out

    skipped = {"role": 0, "level": 0, "region": 0, "company": 0, "closed": 0}

    for j in jobs:
        if j.get("is_closed"):
            skipped["closed"] += 1
            continue

        company = (j.get("company") or "").strip()
        title = (j.get("title") or "").strip()
        location = (j.get("location") or "Remote").strip()
        url = (j.get("url") or "").strip()
        posted = (j.get("posted_at") or TODAY)[:10]

        if not (company and title and url):
            skipped["role"] += 1
            continue

        if not ROLE_RE.search(title):
            skipped["role"] += 1
            continue

        row = normalize(company, title, location, url, posted, "ambicuity", "https://github.com/ambicuity/New-Grad-Jobs")

        if not include_job(row, company):
            if row["level"] not in WANTED_LEVELS and not RELAXED_MODE:
                skipped["level"] += 1
            elif row["region"] not in WANTED_REGIONS and not RELAXED_MODE:
                skipped["region"] += 1
            else:
                skipped["company"] += 1
            continue

        out.append(row)

    log_info(f"ambicuity: {len(out)} matched (skipped role:{skipped['role']} level:{skipped['level']} region:{skipped['region']} company:{skipped['company']} closed:{skipped['closed']})")
    return out

def dedupe(rows):
    """Remove duplicate entries (by id, company, title)"""
    seen = set()
    out = []
    
    for r in rows:
        k = (r["id"], r["company"].lower(), r["title"].lower()[:60])
        if k in seen:
            log_debug(f"Duplicate removed: {r['company']} - {r['title'][:40]}")
            continue
        seen.add(k)
        out.append(r)
    
    log_info(f"Deduplication: {len(rows)} → {len(out)} jobs")
    return out

def public_job_record(row):
    return {
        "id": row["id"],
        "company": format_company(row["company"]),
        "title": row["title"],
        "level": row["level"],
        "category": row.get("category", ""),
        "region": row.get("region", "unknown"),
        "role_type": row.get("role_type", "other_swe"),
        "country": row["country"],
        "location": _format_location_display(row["location"], row.get("location_details")),
        "remote_type": row["remote_type"],
        "url": row["url"],
        "source": row["source"],
        "source_url": row["source_url"],
        "posted_at": row["posted_at"],
        "age": format_job_age(row),
        "collected_at": row["collected_at"],
        "tags": row["tags"],
    }

def write_outputs(rows):
    write_fetch_outputs(
        rows,
        data_out=DATA_OUT,
        now_iso=NOW_ISO,
        public_job_record=public_job_record,
        job_sort_key=_job_sort_key,
        log_info=log_info,
        log_error=log_error,
        check_url_alive=check_url_alive,
        link_cache_path=DATA_OUT / "link-cache.json",
        carry_forward=lambda previous_rows, fresh_rows: HEALTH.carry_forward(
            previous_rows, fresh_rows, key_field="source",
            path=DATA_OUT / "source-health.json", now_iso=NOW_ISO, log_warn=log_warn,
        ),
    )


SOURCE_FETCHER_NAMES = [
    "fetch_remotive",
    "fetch_arbeitnow",
    "fetch_simplify_internships",
    "fetch_simplify_newgrad",
    "fetch_speedyapply_swe",
    "fetch_speedyapply_ai",
    "fetch_zapplyjobs_newgrad",
    "fetch_zapplyjobs_all_newgrad",
    "fetch_zapplyjobs_internships",
    "fetch_zapplyjobs_datascience",
    "fetch_zapplyjobs_canada",
    "fetch_zapplyjobs_canada_internships",
    "fetch_lorenzolacorte_eu",
    "fetch_derec4_newgrad",
    "fetch_lamiiine_visa",
    "fetch_hanzili_canada",
    "fetch_negarprh_canada_internships",
    "fetch_ambicuity_newgrad",
    "fetch_amazon",
    "fetch_netflix",
    "fetch_apple",
    "fetch_capgemini",
    "fetch_arbeitsagentur",
]

# A fetcher is named after the `source` id of its rows, except:
_FETCHER_SOURCE_IDS = {"fetch_ambicuity_newgrad": "ambicuity"}

def _call_fetcher_by_name(name):
    # Looked up via globals() rather than a captured function reference so
    # tests can still patch e.g. fetch.fetch_remotive on the module.
    _CURRENT.source = _FETCHER_SOURCE_IDS.get(name, name.removeprefix("fetch_"))
    try:
        return globals()[name]()
    except Exception as e:
        mark_source_failed(e)
        raise
    finally:
        _CURRENT.source = None

# Most of these sources (SimplifyJobs, speedyapply, zapplyjobs,
# LorenzoLaCorte, hanzili) are all README files on raw.githubusercontent.com
# — one shared host, same "don't burst too hard against one API" reasoning
# as SHARED_HOST_WORKERS in public_sources.py. Kept a bit higher than that
# cap since this is a CDN serving static files rather than a single
# application server answering paginated queries, but still bounded.
_FETCHER_WORKERS = 6

def _run_fetchers(names):
    """Run each named source fetcher concurrently (they each hit a different
    URL and write to their own cache file, so they're fully independent) and
    concatenate results in the same order the names were given, so output
    stays deterministic regardless of which network call finishes first.
    """
    return run_and_collect(
        _call_fetcher_by_name,
        [(n,) for n in names],
        log_error,
        max_workers=_FETCHER_WORKERS,
        label=lambda args: args[0],
    )

def main():
    global RELAXED_MODE
    log_info("=" * 70)
    log_info("GLOBAL TECH ROLES FETCHER")
    log_info("=" * 70)
    log_info(f"Scope: US, Canada, EMEA, Remote")
    log_info(f"Levels: Internship, New Grad, Junior, Entry, Mid")
    log_info(f"Allowlisted companies: {len(ALLOWLIST)}")
    log_info(f"Timestamp: {NOW_ISO}")
    log_info("=" * 70)

    rows = _run_fetchers(SOURCE_FETCHER_NAMES)
    rows = dedupe(rows)

    if len(rows) == 0:
        log_warn("No jobs found in strict mode. Retrying with relaxed filters...")
        RELAXED_MODE = True
        retry_rows = _run_fetchers(SOURCE_FETCHER_NAMES)
        rows = dedupe(retry_rows)

    if len(rows) == 0:
        log_warn("No jobs found after filtering!")

    write_outputs(rows)

    log_info("=" * 70)
    log_info(f"COMPLETE: {len(rows)} final roles")
    log_info(f"Raw data saved to: {DATA_RAW}")
    log_info(f"Processed data saved to: {DATA_OUT}")
    
    if ERRORS:
        log_warn(f"Encountered {len(ERRORS)} warnings/errors during run")
        for err in ERRORS[:5]:
            log_warn(f"  - {err}")
        if len(ERRORS) > 5:
            log_warn(f"  ... and {len(ERRORS) - 5} more")
    
    log_info("=" * 70)

if __name__ == "__main__":
    main()
