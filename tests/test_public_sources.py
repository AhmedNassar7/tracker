import contextlib
import html
import importlib.util
import io
import json
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import patch


GREEN = "\033[32m"
RED = "\033[31m"
RESET = "\033[0m"


def color(text, code):
    return f"{code}{text}{RESET}"


def load_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "public_sources.py"
    spec = importlib.util.spec_from_file_location("public_sources_module", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        spec.loader.exec_module(module)
    return module


def check(name, condition, details=""):
    if not condition:
        raise AssertionError(f"{name} failed{': ' + details if details else ''}")


def main():
    mod = load_module()
    mod.log_info = lambda *_args, **_kwargs: None
    mod.log_warn = lambda *_args, **_kwargs: None
    mod.log_error = lambda *_args, **_kwargs: None
    mod.WORKDAY_REQUEST_DELAY_SECONDS = 0

    total = 0

    def run(name, fn):
        nonlocal total
        total += 1
        fn()
        print(color(f"✅ {name}", GREEN))

    seed_jobs = [
        {"company": "Twilio", "url": "https://job-boards.greenhouse.io/twilio/jobs/7850821"},
        {"company": "Example Co", "url": "https://jobs.lever.co/exampleco/123"},
        {"company": "Acme", "url": "https://acme.wd5.myworkdayjobs.com/AcmeCareers/job/US-Remote/Software-Engineer_JR123"},
        {"company": "Other", "url": "https://example.com"},
    ]
    discovered = mod.discover_job_board_sources(seed_jobs)

    run("discover greenhouse and lever sources", lambda: check(
        "discover greenhouse and lever sources",
        discovered[0].get("twilio") == "Twilio"
        and discovered[1].get("exampleco") == "Example Co",
    ))

    run("discover workday host and site", lambda: check(
        "discover workday host and site",
        discovered[2].get(("acme.wd5.myworkdayjobs.com", "AcmeCareers")) == "Acme",
    ))

    run("workday site extraction skips a locale prefix", lambda: check(
        "workday site extraction skips a locale prefix",
        mod.extract_workday_site("https://intel.wd1.myworkdayjobs.com/en-us/external/job/US-AZ/x_JR1")
        == ("intel.wd1.myworkdayjobs.com", "external")
        and mod.extract_workday_site("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/x")
        == ("nvidia.wd5.myworkdayjobs.com", "NVIDIAExternalCareerSite"),
    ))

    run("software role detection", lambda: check(
        "software role detection",
        mod.is_software_job("Senior Software Engineer")
        and mod.is_software_job("Full Stack Developer")
        and not mod.is_software_job("Bilingual Inside Sales Consultant")
        and mod.detect_level("Software Engineer Intern") == "internship"
        and mod.detect_role_type("Software Engineer Intern") == "software_engineer",
    ))

    # Plain "<stack> Developer" / QA / Cloud titles used to fall through to
    # other_swe and were dropped; the narrow extra-software rules accept them
    # while hardware/manufacturing "Engineer"/"Programmer" titles stay out.
    run("software role detection: plain developer/QA/cloud titles accepted", lambda: check(
        "plain developer titles accepted",
        all(mod.is_software_job(t) for t in [
            "Golang Developer", "Senior Java Engineer", "JavaScript Developer", "REACT JS DEVELOPER",
            "Senior .NET Developer", "Salesforce Developer", "Web Developer", "QA Engineer",
            "Senior QA Engineer (Manual & Automation)", "SDET", "Cloud Engineer", "DevSecOps Engineer",
            "Compiler Engineer", "Senior Graphics Programmer", "Engineer II, Software",
            "New Graduate Engineer, Software", "Software Test Engineer", "Sr. SW Engineer", "Developer",
            "Senior C++ Engineer, Real-time Engine",
        ]),
        details=str([t for t in ["Golang Developer", "QA Engineer", "Cloud Engineer", "Engineer II, Software"]
                     if not mod.is_software_job(t)]),
    ))
    run("software role detection: hardware/manufacturing/non-dev titles stay out", lambda: check(
        "non-software titles rejected",
        not any(mod.is_software_job(t) for t in [
            "CNC Programmer (Starlink)", "CMM Programmer (Starship)", "Build Engineer (Starship)",
            "Hardware Test Automation Engineer", "Manufacturing Quality Assurance Engineer",
            "Developer Advocate", "Developer Relations Manager", "Business Developer",
            "QA Manager", "Mechanical Design Engineer", "Test Engineer, Avionics",
            "Production Electrical Tester Technician", "Sales Engineer", "Account Executive",
        ]),
        details=str([t for t in ["CNC Programmer (Starlink)", "Build Engineer (Starship)", "Developer Advocate",
                                  "Hardware Test Automation Engineer"] if mod.is_software_job(t)]),
    ))
    # Real titles from Egyptian boards (PwC ETIC, Hitachi, Nawy, Bosta, …).
    wider = ["ETIC, AI Engineer - Senior Associate", "Senior Data Engineer", "Cyber Security Engineering Lead",
             "ETIC, Software Testing Graduate Program", "ETIC, BI Engineer, Manager", "ETIC, OT Security Senior Associate",
             "ETIC, Outsystems Developer - Senior Associate", "ETIC, Technical Architect - Manager",
             "ETIC, Summer Internship - Custom Development", "Senior Automation Testing Engineer"]
    never = ["Developers' Relationship Specialist", "Venture Lead - Developer Solutions", "Site Engineer",
             "IT & Cybersecurity Internal Auditor (2-month Project)", "Field Data Collector", "Electrical Engineer",
             "Cost Control Engineer", "ETIC, Business Analyst - Manager", "Property Consultant", "QA Manager"]
    run("Egypt postings also count for data/AI/security/testing titles, other countries don't", lambda: check(
        "egypt wider titles",
        all(mod.is_software_job(t, "Cairo - ETIC") for t in wider)
        and not any(mod.is_software_job(t, "Cairo, Egypt") for t in never)
        and not any(mod.is_software_job(t) or mod.is_software_job(t, "Berlin, Germany") for t in wider)
        and mod.is_software_job("Data Engineer", "Dubai, UAE", "Cairo, Egypt")
        and not mod.is_software_job("Data Engineer", "Alexandria, VA, United States", None),
        details=str([t for t in wider if not mod.is_software_job(t, "Cairo")]
                    + [t for t in never if mod.is_software_job(t, "Cairo")]),
    ))

    # `ios`/`sre`/`infra` were un-anchored substrings: "Studios" → mobile,
    # "Rechtsreferendar" → infrastructure. Whole-word now.
    run("role patterns are whole-word (Studios ≠ iOS, Rechtsreferendar ≠ SRE)", lambda: check(
        "whole-word role patterns",
        mod.detect_role_type("Senior RTR Accountant, Studios") == "other_swe"
        and mod.detect_role_type("Rechtsreferendare im Bereich Corporate und M&A") == "other_swe"
        and mod.detect_role_type("iOS Engineer") == "mobile"
        and mod.detect_role_type("Site Reliability Engineer") == "infrastructure"
        and mod.detect_role_type("SRE") == "infrastructure"
        and not mod.is_software_job("Senior RTR Accountant, Studios"),
    ))

    devpost_payload = {
        "hackathons": [
            {
                "title": "Build with Me Hackathon",
                "url": "https://example.devpost.com/",
                "displayed_location": {"location": "Online"},
                "time_left_to_submission": "22 days left",
                "organization_name": "Example Org",
            }
        ],
        "meta": {"total_count": 1},
    }
    with patch.object(mod, "fetch_json", return_value=devpost_payload):
        devpost_rows = mod.fetch_devpost_hackathons()
    run("devpost hackathons fetch uses the JSON API", lambda: check(
        "devpost hackathons fetch uses the JSON API",
        len(devpost_rows) == 1
        and devpost_rows[0]["company"] == "Example Org"
        and devpost_rows[0]["kind"] == "hackathon"
        and devpost_rows[0]["title"] == "Build with Me Hackathon"
        and devpost_rows[0]["url"] == "https://example.devpost.com/",
    ))

    unstop_payload = {
        "data": {
            "data": [
                {
                    "title": "StartupX Hackathon 2026",
                    "seo_url": "https://unstop.com/hackathons/startupx-hackathon-2026-gamnexis-1733546",
                    "organisation": {"name": "Gamnexis"},
                    "region": "online",
                    "end_date": "2099-09-05T23:59:00+05:30",
                }
            ],
            "total": 1,
        }
    }
    with patch.object(mod, "fetch_json", return_value=unstop_payload):
        unstop_rows = mod.fetch_unstop_hackathons()
    run("unstop hackathons fetch uses the JSON API", lambda: check(
        "unstop hackathons fetch uses the JSON API",
        len(unstop_rows) == 1
        and unstop_rows[0]["kind"] == "hackathon"
        and unstop_rows[0]["company"] == "Gamnexis"
        and unstop_rows[0]["location"] == "Online"
        and unstop_rows[0]["date"].endswith("days left")
        and unstop_rows[0]["source"] == "unstop",
    ))

    devfolio_payload = {
        "result": [
            {
                "name": "Future Hackathon",
                "slug": "future-hackathon",
                "is_online": False,
                "city": "Cairo",
                "country": "Egypt",
                "ends_at": "2099-12-05T14:30:00.000Z",
            },
            {
                "name": "Long-Over Hackathon",
                "slug": "long-over-hackathon",
                "is_online": True,
                "city": "",
                "country": "",
                "ends_at": "2020-01-01T00:00:00.000Z",
            },
        ],
        "count": 2,
        "pages": 1,
    }
    with patch.object(mod, "fetch_json", return_value=devfolio_payload):
        devfolio_rows = mod.fetch_devfolio_hackathons()
    run("devfolio hackathons fetch drops already-concluded events", lambda: check(
        "devfolio hackathons fetch drops already-concluded events",
        len(devfolio_rows) == 1
        and devfolio_rows[0]["title"] == "Future Hackathon"
        and devfolio_rows[0]["url"] == "https://future-hackathon.devfolio.co"
        and devfolio_rows[0]["location"] == "Cairo, Egypt"
        and devfolio_rows[0]["source"] == "devfolio",
    ))

    hackerearth_payload = {
        "response": [
            {
                "title": "MENA Ignite Hackathon",
                "url": "https://www.hackerearth.com/challenges/hackathon/mena-ignite-hackathon/",
                "description": "About the Hackathon…",
                "status": "ONGOING",
                "end_utc_tz": "2099-09-13 18:29:00+00:00",
            },
            {
                "title": "Long-Over Challenge",
                "url": "https://www.hackerearth.com/challenges/competitive/long-over/",
                "status": "ENDED",
                "end_utc_tz": "2020-01-01 00:00:00+00:00",
            },
        ]
    }
    with patch.object(mod, "fetch_json", return_value=hackerearth_payload):
        he_rows = mod.fetch_hackerearth_hackathons()
    run("hackerearth hackathons fetch uses the JSON API and drops closed events", lambda: check(
        "hackerearth hackathons fetch",
        len(he_rows) == 1
        and he_rows[0]["kind"] == "hackathon"
        and he_rows[0]["company"] == "HackerEarth"
        and he_rows[0]["title"] == "MENA Ignite Hackathon"
        and he_rows[0]["url"] == "https://www.hackerearth.com/challenges/hackathon/mena-ignite-hackathon/"
        and he_rows[0]["location"] == "Online"
        and he_rows[0]["date"].endswith("days left")
        and he_rows[0]["source"] == "hackerearth",
        details=str(he_rows),
    ))

    _opp = lambda kind, date: {"kind": kind, "company": "X", "title": "T", "url": "u", "date": date}
    run("dedupe drops a closed hackathon/event and keeps dated ones", lambda: check(
        "dedupe drops closed opportunities",
        [r["date"] for r in mod.dedupe([
            _opp("hackathon", "closed"),
            _opp("event", "ended"),
            _opp("hackathon", "3 days left"),
            _opp("job", ""),
        ])] == ["3 days left", ""],
    ))
    run("sort_key orders hackathons by soonest deadline", lambda: check(
        "sort_key deadline ordering",
        [r["date"] for r in sorted(
            [_opp("hackathon", "10 days left"), _opp("hackathon", "last day"), _opp("hackathon", "2 days left")],
            key=mod.sort_key,
        )] == ["last day", "2 days left", "10 days left"],
    ))

    luma_html = (
        '<a href="https://luma.com/cursorcommunity?k=c">Avatar for Cursor Community Subscribe Cursor Community'
        ' Discover community meetups, hackathons, workshops taking place around the world.</a>'
        '<a href="https://luma.com/readingclub?k=c">Avatar for Reading Rhythms Subscribe Reading Rhythms'
        ' Not a book club. A reading party. Read with friends to live music.</a>'
    )
    luma_rows = mod.parse_luma_discover(luma_html)
    run("parse luma discover card filters out non-tech communities", lambda: check(
        "parse luma discover card filters out non-tech communities",
        len(luma_rows) == 1
        and luma_rows[0]["company"] == "Luma"
        and luma_rows[0]["kind"] == "event"
        and "Cursor" in luma_rows[0]["title"]
    ))

    import datetime as _dt
    events_yml = "\n".join([
        "# a comment",
        "Techne Summit Cairo | Techne | Cairo, Egypt | 2026-09-26 | https://technesummit.com/2026",
        "Old Fair | Career 180 | Cairo, Egypt | 2026-01-01 | https://example.com/old",
        "Bad Date Row | X | Y | not-a-date | https://example.com/x",
        "malformed line without enough fields",
        "Cairo Hack | NRIAG | Egypt | 2026-09-16 | https://example.com/h | hackathon",
        "Bad Kind | X | Egypt | 2026-09-16 | https://example.com/k | webinar",
    ])
    ev_rows = mod.parse_curated_events(events_yml, _dt.date(2026, 9, 6))
    run("parse_curated_events keeps upcoming events, drops past ones, tolerates junk", lambda: check(
        "parse_curated_events",
        len(ev_rows) == 2
        and (ev_rows[1]["kind"], ev_rows[1]["title"], ev_rows[1]["date"]) == ("hackathon", "Cairo Hack", "10 days left")
        and ev_rows[0]["kind"] == "event"
        and ev_rows[0]["title"] == "Techne Summit Cairo"
        and ev_rows[0]["company"] == "Techne"
        and ev_rows[0]["location"] == "Cairo, Egypt"
        and ev_rows[0]["date"] == "20 days left"
        and ev_rows[0]["source"] == "curated_events"
        and mod._deadline_days(ev_rows[0]) == 20,
        details=str(ev_rows),
    ))

    vol_rows = mod.parse_volunteering("\n".join([
        "# a comment", "Resala | Help at a branch | Egypt | https://example.com/v",
        "No Url | Help | Egypt | example.com", "too | few | fields",
    ]))
    run("volunteering rows are valid, undated, never 'closed', and sort last", lambda: check(
        "volunteering",
        len(vol_rows) == 1 and vol_rows[0]["kind"] == "volunteering" and vol_rows[0]["date"] == "no deadline"
        and mod.validate_records(vol_rows, mod.PUBLIC_ENTRY_SCHEMA, label="v") == []
        and mod.dedupe(vol_rows) == vol_rows
        and sorted(vol_rows + ev_rows, key=mod.sort_key)[-1] is vol_rows[0],
        details=str(vol_rows),
    ))
    vol_text = (mod.ROOT / "config" / "volunteering.yml").read_text(encoding="utf-8")
    vol_lines = [ln for ln in vol_text.splitlines() if ln.strip() and not ln.startswith("#")]
    run("every line in config/volunteering.yml parses", lambda: check(
        "volunteering config", vol_lines and len(mod.parse_volunteering(vol_text)) == len(vol_lines),
    ))

    import urllib.error as _urllib_error

    this_year = _dt.datetime.now(_dt.UTC).year

    def confs_tech_side_effect(url):
        if url.endswith(f"/{this_year}/opensource.json"):
            return [
                {
                    "name": "Future OSS Con", "url": "https://example.com/oss-future",
                    "startDate": "2099-06-01", "city": "Berlin", "country": "Germany", "online": False,
                },
                {
                    "name": "Past OSS Con", "url": "https://example.com/oss-past",
                    "startDate": "2020-01-01", "city": "Paris", "country": "France",
                },
                {"name": "No URL Con", "url": "", "startDate": "2099-06-01"},
                {"name": "Bad Date Con", "url": "https://example.com/bad", "startDate": "not-a-date"},
                {
                    "name": "Techne Summit Cairo", "url": "https://example.com/dup",
                    "startDate": "2099-01-01", "city": "Cairo", "country": "Egypt",
                },
                {"name": "Online Only Con", "url": "https://example.com/online", "startDate": "2099-01-01", "online": True},
                {"name": "Locationless Con", "url": "https://example.com/nowhere", "startDate": "2099-01-01"},
            ]
        if url.endswith(f"/{this_year}/python.json"):
            raise _urllib_error.HTTPError(url, 404, "Not Found", None, None)
        return []

    with patch.object(mod, "fetch_json", side_effect=confs_tech_side_effect):
        confs_rows = mod.fetch_confs_tech_events(existing_event_names=["Techne Summit Cairo"])
    confs_titles = {row["title"] for row in confs_rows}
    future_row = next(r for r in confs_rows if r["title"] == "Future OSS Con")
    run("confs.tech events: filters past/malformed/dup rows, 404 topic handled quietly", lambda: check(
        "fetch_confs_tech_events",
        confs_titles == {"Future OSS Con", "Online Only Con", "Locationless Con"}
        and future_row["kind"] == "event"
        and future_row["location"] == "Berlin, Germany"
        and future_row["source"] == "confs_tech"
        and next(r for r in confs_rows if r["title"] == "Online Only Con")["location"] == "Virtual"
        and next(r for r in confs_rows if r["title"] == "Locationless Con")["location"] == "Global",
        details=str(confs_rows),
    ))

    greenhouse_payload = {
        "jobs": [
            {
                "title": "Software Engineer Intern",
                "updated_at": "2026-01-02T10:00:00-05:00",
                "location": {"name": "Remote - USA"},
                "absolute_url": "https://example.com/gh1",
            }
        ]
    }
    with patch.object(mod, "fetch_json", return_value=greenhouse_payload):
        gh_rows = mod.fetch_greenhouse_board_jobs("twilio", "Twilio")
    run("greenhouse job board fetch", lambda: check(
        "greenhouse job board fetch",
        len(gh_rows) == 1
        and gh_rows[0]["company"] == "Twilio"
        and gh_rows[0]["kind"] == "job"
        and gh_rows[0]["level"] == "internship"
        and gh_rows[0]["role_type"] == "software_engineer"
        and gh_rows[0]["region"] == "remote",
    ))

    greenhouse_non_swe = {
        "jobs": [
            {
                "title": "Bilingual Inside Sales Consultant",
                "updated_at": "2026-01-02T10:00:00-05:00",
                "location": {"name": "Remote"},
                "absolute_url": "https://example.com/sales",
            }
        ]
    }
    with patch.object(mod, "fetch_json", return_value=greenhouse_non_swe):
        no_rows = mod.fetch_greenhouse_board_jobs("twilio", "Twilio")
    run("greenhouse filters non software roles", lambda: check(
        "greenhouse filters non software roles",
        len(no_rows) == 0,
    ))

    # B3/B4/B5 — facets lifted from the Greenhouse `?content=true` HTML body
    # (entity-encoded), attached to the row; nothing invented when silent.
    greenhouse_with_desc = {
        "jobs": [
            {
                "title": "Software Engineer, New Grad",
                "updated_at": "2026-01-02T10:00:00-05:00",
                "location": {"name": "London, UK"},
                "absolute_url": "https://example.com/gh-desc",
                "content": (
                    "&lt;p&gt;You'll work in &lt;strong&gt;TypeScript&lt;/strong&gt; and Go. "
                    "Visa sponsorship is available. Bachelor's degree or equivalent practical "
                    "experience. Base salary &#36;120,000 - &#36;150,000 per year.&lt;/p&gt;"
                ),
            }
        ]
    }
    with patch.object(mod, "fetch_json", return_value=greenhouse_with_desc):
        desc_rows = mod.fetch_greenhouse_board_jobs("twilio", "Twilio")
    run("greenhouse attaches B3/B4/B5 facets from the description", lambda: check(
        "greenhouse facets",
        len(desc_rows) == 1
        and set(desc_rows[0].get("tech_tags", [])) >= {"TypeScript", "Go"}
        and desc_rows[0].get("visa_sponsorship") is True
        and desc_rows[0].get("degree_required") is False
        and desc_rows[0].get("salary") == {"min": 120000, "max": 150000, "currency": "USD", "period": "year"},
        details=str(desc_rows),
    ))

    with patch.object(mod, "fetch_json", return_value=greenhouse_payload):
        silent_rows = mod.fetch_greenhouse_board_jobs("twilio", "Twilio")
    run("greenhouse adds no facet keys when the posting has no description", lambda: check(
        "greenhouse no phantom facets",
        len(silent_rows) == 1
        and not any(k in silent_rows[0] for k in
                    ("tech_tags", "visa_sponsorship", "degree_required", "relocation", "salary")),
        details=str(silent_rows[0]),
    ))

    ashby_payload = {
        "jobs": [
            {
                "title": "Software Engineer, Backend",
                "location": "Remote - US",
                "publishedAt": "2026-01-02T10:00:00.000Z",
                "isListed": True,
                "jobUrl": "https://jobs.ashbyhq.com/example/1",
            },
            {
                "title": "Account Executive",
                "location": "Remote - US",
                "publishedAt": "2026-01-02T10:00:00.000Z",
                "isListed": True,
                "jobUrl": "https://jobs.ashbyhq.com/example/2",
            },
            {
                "title": "Software Engineer, Frontend",
                "location": "Remote - US",
                "publishedAt": "2026-01-02T10:00:00.000Z",
                "isListed": False,
                "jobUrl": "https://jobs.ashbyhq.com/example/3",
            },
        ]
    }
    with patch.object(mod, "fetch_json", return_value=ashby_payload):
        ashby_rows = mod.fetch_ashby_board_jobs("example", "Example Co")
    run("ashby job board fetch", lambda: check(
        "ashby job board fetch",
        len(ashby_rows) == 1
        and ashby_rows[0]["company"] == "Example Co"
        and ashby_rows[0]["source"] == "ashby:example"
        and ashby_rows[0]["url"] == "https://jobs.ashbyhq.com/example/1",
    ))

    # Every location counts, not only the main one (Overjet lists Cairo second).
    multi = {"jobs": [{"title": "Data Engineer", "location": "Pakistan", "jobUrl": "https://jobs.ashbyhq.com/x/1",
                       "secondaryLocations": [{"location": "Cairo, Egypt"}, {"location": "Pakistan"}]},
                      {"title": "IT Support Specialist", "location": "Pakistan", "jobUrl": "https://jobs.ashbyhq.com/x/2",
                       "secondaryLocations": []}]}
    with patch.object(mod, "fetch_json", return_value=multi):
        multi_ashby = mod.fetch_ashby_board_jobs("x", "X")
    lever_multi = [{"text": "Data Analyst", "hostedUrl": "https://jobs.lever.co/x/1", "createdAt": 1767225600000,
                    "categories": {"location": "Lagos, Nigeria", "allLocations": ["Lagos, Nigeria", "Cairo, Egypt"]}}]
    with patch.object(mod, "fetch_json", return_value=lever_multi):
        multi_lever = mod.fetch_lever_jobs("x", "X")
    run("ashby/lever: a second location in Egypt is kept and shown", lambda: check(
        "secondary locations",
        [r["title"] for r in multi_ashby] == ["Data Engineer"]
        and mod.split_display_location(multi_ashby[0]["location"])[1:] == ["Pakistan", "Cairo, Egypt"]
        and len(multi_lever) == 1 and "Cairo, Egypt" in multi_lever[0]["location"],
        details=f"{multi_ashby} {multi_lever}",
    ))

    # Zoho Recruit — job list in a hidden <input>; the job page fills in the gaps.
    def zoho_page(rows):
        return (f'<input type="hidden" value="{html.escape(json.dumps([{"api_name": "Job_Opening_Name"}]))}" id="moduleMeta">'
                f'<input type="hidden" value="{html.escape(json.dumps(rows))}" id="jobs">')
    zoho_rows = [
        {"id": "1", "Posting_Title": "Senior Backend Developer", "City": "Cairo", "Country": "Egypt", "Remote_Job": False, "Publish": True},
        {"id": "2", "Posting_Title": "Java Developer", "City": "Cairo", "Country": "Egypt", "Publish": True,
         "Date_Opened": "2026-12-01", "Job_Description": "<p>Java and Spring Boot</p>", "Remote_Job": True},
        {"id": "3", "Posting_Title": "Java Developer", "City": "Cairo", "Country": "Egypt", "Publish": False},
        {"id": "4", "Posting_Title": "Collection Specialist", "City": "Giza", "Country": "Egypt", "Publish": True},
    ]
    zoho_detail = (r"var jobs = JSON.parse('[{\x22Job_Opening_Name\x22:\x22Senior Backend Developer\x22,"
                   r"\x22Job_Description\x22:\x22<b class=\\\x22x\\\x22>NodeJS<\/b> and Docker\x22,\x22Date_Opened\x22:\x222026\-07\-05\x22}]');")
    zoho_calls = []
    def fake_zoho(url, timeout=25):
        zoho_calls.append(url)
        return zoho_page(zoho_rows) if url.endswith("/jobs/Careers") else zoho_detail
    with patch.object(mod, "fetch_url", fake_zoho):
        zoho_jobs = mod.fetch_zoho_jobs("careers.nowpay.cash", None)
    run("zoho fetch: published tech rows only, job page read only when needed", lambda: check(
        "zoho fetch",
        [(j["title"], j["posted_at"], j["location"]) for j in zoho_jobs] == [
            ("Senior Backend Developer", "2026-07-05", "Cairo, Egypt"),
            ("Java Developer", "2026-12-01", "Cairo, Egypt (Remote)")]
        and len(zoho_calls) == 2
        and "Docker" in zoho_jobs[0]["tech_tags"] and zoho_jobs[0]["company"] == "NowPay"
        and zoho_jobs[0]["url"] == "https://careers.nowpay.cash/jobs/Careers/1",
        details=f"{zoho_calls} {zoho_jobs}",
    ))
    mod.HEALTH.failed.clear()
    with patch.object(mod, "fetch_url", return_value=zoho_page([])):
        zoho_empty = mod.fetch_zoho_jobs("a.zohorecruit.com", None)
    zoho_empty_ok = zoho_empty == [] and not mod.HEALTH.failed
    with patch.object(mod, "fetch_url", return_value="<html>login</html>"):
        mod.fetch_zoho_jobs("a.zohorecruit.com", None)
    run("zoho: an empty board is fine, a page without the list is a failure", lambda: check(
        "zoho empty vs broken", zoho_empty_ok and list(mod.HEALTH.failed) == ["https://a.zohorecruit.com/jobs/Careers"],
        details=str(mod.HEALTH.failed),
    ))
    mod.HEALTH.failed.clear()

    # Avature (Siemens) — paged HTML; the real places are on the job page.
    def avature_row(job_id, title):
        return (f'<article class="article article--result 1"><a class="link" href="https://j.s.com/en/JobDetail/{job_id}" '
                f'data-au="a"> {title} </a></article>')
    def avature_detail(places):
        items = "".join(f'<li class="list__item"> {p} </li>' for p in places)
        field = '<div class="article__content__view__field__label" > {} </div> <div class="article__content__view__field__value"> {} </div>'
        return field.format("Posted since", "23-Oct-2026") + field.format("Location(s)", f"<ul>{items}</ul>") + "<p>Python and Docker</p>"
    avature_pages = {
        "0": avature_row(1, "C++ Senior Software Engineer") + avature_row(2, "Depot Maintenance Supervisor"),
        "2": avature_row(3, "Data Scientist"), "3": "<p>nothing more</p>",
    }
    avature_details = {"1": ["New Cairo - Al Qahirah - Egypt"], "3": ["Pune - Maharashtra - India"]}
    def fake_avature(url, timeout=25):
        if "folderOffset=" in url:
            return avature_pages[url.rsplit("=", 1)[1]]  # …&pipelineOffset=N
        return avature_detail(avature_details[url.rsplit("/", 1)[1]])
    with patch.object(mod, "fetch_url", fake_avature):
        avature_jobs = mod.fetch_avature_jobs("Siemens", "https://j.s.com/en", "Egypt")
    run("avature fetch: pages on, real location decides (an Egypt-only title in India is dropped)", lambda: check(
        "avature fetch",
        [(j["title"], j["location"], j["posted_at"], j["region"]) for j in avature_jobs]
        == [("C++ Senior Software Engineer", "New Cairo, Al Qahirah, Egypt", "2026-10-23", "mena")]
        and "Python" in avature_jobs[0]["tech_tags"] and not mod.HEALTH.failed,
        details=f"{avature_jobs} {mod.HEALTH.failed}",
    ))

    # Workable's country-wide search.
    def search_item(job_id, title, company="Integrant", **extra):
        return {"id": job_id, "title": title, "state": "published", "url": f"https://jobs.workable.com/view/{job_id}",
                "company": {"title": company}, "locations": ["Cairo, Cairo Governorate, Egypt"],
                "created": "2026-12-20T07:00:00Z", "description": "<p>Java</p>", "workplace": "on_site", **extra}
    search_pages = [
        {"jobs": [search_item("a", "Java Developer"), search_item("b", "Receptionist")], "nextPageToken": "t=1"},
        {"jobs": [search_item("c", "QA Engineer", "b_labs", workplace="remote", locations=["TELECOMMUTE", "Egypt"])]},
    ]
    blocked = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
    with (patch.object(mod, "fetch_json", side_effect=search_pages) as search_get,
          patch.object(mod.time, "sleep", lambda _s: None)):
        search_rows = mod.fetch_workable_country_jobs("Egypt", "software")
    run("workable search: pages on, tags remote, keeps the real company", lambda: check(
        "workable search",
        [(r["company"], r["title"], r["location"]) for r in search_rows]
        == [("Integrant", "Java Developer", "Cairo, Cairo Governorate, Egypt"), ("Blabs", "QA Engineer", "Egypt (Remote)")]
        and search_rows[1]["region"] == "mena"
        and search_get.call_args.args[0].endswith("location=Egypt&query=software&pageToken=t%3D1") and not mod.HEALTH.failed,
        details=str(search_rows),
    ))
    with (patch.object(mod, "fetch_json", side_effect=[search_pages[0], blocked]),
          patch.object(mod.time, "sleep", lambda _s: None)):
        cut_short = mod.fetch_workable_country_jobs("Egypt", "software")
    run("workable search: a walk cut short keeps its rows and records a failure", lambda: check(
        "workable search cut short", len(cut_short) == 1 and list(mod.HEALTH.failed) == [search_rows[0]["source_url"]],
    ))
    mod.HEALTH.failed.clear()
    board_copy = {**search_rows[1], "source": "workable:blabs", "url": "https://apply.workable.com/j/C"}
    run("workable search: a job also on a listed board is published once", lambda: check(
        "workable search repeats",
        mod.drop_workable_search_repeats([board_copy, *search_rows]) == [board_copy, search_rows[0]],
    ))

    # PinpointHQ (M3) — bare list of postings; location nested in job.* (a
    # custom group titled "Location"); HTML fields feed facet detection;
    # non-software titles filtered out.
    pinpoint_payload = [
        {
            "id": "223144",
            "title": "Senior Fullstack Engineer",
            "url": "https://tabby.pinpointhq.com/en/postings/abc",
            "workplace_type": "remote",
            "first_published_at": "2026-01-05T09:00:00.000Z",
            "description": "<p>Build with Go and React. Visa sponsorship available.</p>",
            "key_responsibilities": "<ul><li>PostgreSQL, Kubernetes</li></ul>",
            "skills_knowledge_expertise": "",
            "job": {"department": {"name": "Engineering"},
                    "structure_custom_group_two": {"name": "Dubai", "title": "Location"}},
        },
        {"id": "2", "title": "Data Protection Officer", "url": "https://x/y", "job": {}},
    ]
    with patch.object(mod, "fetch_json", return_value=pinpoint_payload):
        pin_rows = mod.fetch_pinpoint_jobs("tabby.pinpointhq.com", "Tabby")
    run("pinpoint fetch: software filter, nested location → region, facets from HTML", lambda: check(
        "pinpoint fetch",
        len(pin_rows) == 1
        and pin_rows[0]["company"] == "Tabby"
        and pin_rows[0]["source"] == "pinpoint:tabby.pinpointhq.com"
        and pin_rows[0]["role_type"] == "full_stack"
        and pin_rows[0]["region"] == "mena"          # "Dubai" from job.structure_custom_group_two
        and "Remote" in pin_rows[0]["location"]      # workplace_type == remote appended
        and pin_rows[0]["posted_at"] == "2026-01-05"
        and set(pin_rows[0].get("tech_tags", [])) >= {"Go", "React", "Kubernetes"}
        and pin_rows[0].get("visa_sponsorship") is True,
        details=str(pin_rows),
    ))
    run("pinpoint: custom careers domain → registrable company name", lambda: check(
        "pinpoint host->company",
        mod._pinpoint_company_from_host("careers.moneyfellows.com") == "moneyfellows"
        and mod._pinpoint_company_from_host("tabby.pinpointhq.com") == "tabby",
    ))

    # Workable (M3) — widget endpoint returns {name, jobs:[...]} with the full
    # HTML JD inline; multi-location postings carry a `locations` array;
    # `telecommuting` is the remote flag; non-software titles filtered out.
    workable_payload = {
        "name": "Foodics",
        "jobs": [
            {
                "title": "Senior Backend Engineer",
                "shortcode": "ABC123",
                "url": "https://apply.workable.com/j/ABC123",
                "published_on": "2026-01-04",
                "created_at": "2026-01-01",
                "country": "Saudi Arabia",
                "city": "Riyadh",
                "telecommuting": True,
                "locations": [
                    {"city": "Riyadh", "country": "Saudi Arabia", "countryCode": "SA"},
                    {"city": "Cairo", "country": "Egypt", "countryCode": "EG"},
                ],
                "description": "<p>Work with Python and Kubernetes. Visa sponsorship provided.</p>",
            },
            {
                "title": "CEO Office Manager",
                "shortcode": "DEF456",
                "url": "https://apply.workable.com/j/DEF456",
                "published_on": "2026-01-04",
                "country": "Saudi Arabia",
                "city": "Riyadh",
                "telecommuting": False,
                "locations": [],
                "description": "<p>Manage the CEO calendar.</p>",
            },
        ],
    }
    with patch.object(mod, "fetch_json", return_value=workable_payload):
        wk_rows = mod.fetch_workable_jobs("foodics", "Foodics")
    run("workable fetch: software filter, multi-location, remote tag, facets from HTML", lambda: check(
        "workable fetch",
        len(wk_rows) == 1
        and wk_rows[0]["company"] == "Foodics"
        and wk_rows[0]["source"] == "workable:foodics"
        and wk_rows[0]["role_type"] == "backend"
        and wk_rows[0]["region"] == "mena"
        and "2 locations" in wk_rows[0]["location"]
        and "Remote" in wk_rows[0]["location"]
        and wk_rows[0]["posted_at"] == "2026-01-04"
        and set(wk_rows[0].get("tech_tags", [])) >= {"Python", "Kubernetes"}
        and wk_rows[0].get("visa_sponsorship") is True,
        details=str(wk_rows),
    ))
    with patch.object(mod, "fetch_json", return_value={"name": "Empty", "jobs": []}):
        wk_empty = mod.fetch_workable_jobs("empty", "Empty Co")
    with patch.object(mod, "fetch_json", return_value={**workable_payload, "name": "b_labs"}):
        named_rows = mod.fetch_workable_jobs("some-slug-1", None)
    run("workable: the board's own name is used, not its slug", lambda: check(
        "workable board name", {r["company"] for r in named_rows} == {"Blabs"}, details=str(named_rows),
    ))
    run("workable: empty board → no rows, no raise", lambda: check(
        "workable empty", wk_empty == [],
    ))

    # Recruitee — /api/offers/ returns {offers:[...]}; only status:"published";
    # `remote` is the remote flag; region from the office before the "(Remote)"
    # tag; non-software and unpublished rows filtered out. Also exercises the
    # widened software_engineer pattern — "Software Development Engineer" now
    # classifies as software (was falling through to other_swe and dropped).
    recruitee_payload = {
        "offers": [
            {
                "title": "Senior Software Development Engineer",
                "status": "published",
                "careers_url": "https://sahl.recruitee.com/o/senior-sde",
                "published_at": "2026-02-03",
                "created_at": "2026-02-01",
                "remote": True,
                "locations": [{"city": "Smart Village", "country": "Egypt", "country_code": "EG"}],
                "description": "<p>Build services in Go and PostgreSQL.</p>",
                "requirements": "<p>3+ years of experience.</p>",
            },
            {
                "title": "Senior Content Creator",
                "status": "published",
                "careers_url": "https://sahl.recruitee.com/o/content",
                "published_at": "2026-02-03",
                "locations": [{"city": "Cairo", "country": "Egypt"}],
                "description": "<p>Write things.</p>",
            },
            {
                "title": "Backend Engineer",
                "status": "draft",
                "careers_url": "https://sahl.recruitee.com/o/backend-draft",
                "locations": [{"city": "Cairo", "country": "Egypt"}],
            },
        ],
    }
    with patch.object(mod, "fetch_json", return_value=recruitee_payload):
        rec_rows = mod.fetch_recruitee_jobs("sahl", "Sahl")
    run("recruitee fetch: published software rows only, region before remote tag, facets", lambda: check(
        "recruitee fetch",
        len(rec_rows) == 1
        and rec_rows[0]["source"] == "recruitee:sahl"
        and rec_rows[0]["company"] == "Sahl"
        and rec_rows[0]["region"] == "mena"
        and "Remote" in rec_rows[0]["location"]
        and rec_rows[0]["posted_at"] == "2026-02-03"
        and set(rec_rows[0].get("tech_tags", [])) >= {"Go", "PostgreSQL"}
        and rec_rows[0].get("min_years_experience") == 3,
        details=str(rec_rows),
    ))
    with patch.object(mod, "fetch_json", return_value={"offers": []}):
        rec_empty = mod.fetch_recruitee_jobs("empty", "Empty Co")
    run("recruitee: empty board → no rows, no raise", lambda: check("recruitee empty", rec_empty == []))

    # BambooHR — /careers/list gives a bare {id, jobOpeningName, location} per
    # posting, no description/date; a second per-job /careers/<id>/detail GET
    # fills those in. Only the software-filtered posting should ever trigger
    # that second call — the test's fake fetch_json raises on anything else.
    bamboohr_list_payload = {
        "result": [
            {"id": "10", "jobOpeningName": "Backend Engineer", "location": {"city": "Cairo", "state": None}},
            {"id": "11", "jobOpeningName": "Sales Manager", "location": {"city": "Cairo", "state": None}},
        ]
    }
    bamboohr_detail_payload = {
        "result": {
            "jobOpening": {
                "location": {"city": "Cairo", "addressCountry": "Egypt"},
                "isRemote": True,
                "datePosted": "2026-03-01",
                "description": "<p>Work with Python and Docker. Visa sponsorship provided.</p>",
            }
        }
    }

    def _fake_bamboohr_fetch_json(url):
        if url.endswith("/careers/list"):
            return bamboohr_list_payload
        if url.endswith("/careers/10/detail"):
            return bamboohr_detail_payload
        raise AssertionError(f"unexpected BambooHR detail call for a non-software posting: {url}")

    with patch.object(mod, "fetch_json", side_effect=_fake_bamboohr_fetch_json):
        bhr_rows = mod.fetch_bamboohr_jobs("acme", "Acme")
    run("bamboohr fetch: software filter (no detail call for the dropped row), region before remote tag, facets", lambda: check(
        "bamboohr fetch",
        len(bhr_rows) == 1
        and bhr_rows[0]["company"] == "Acme"
        and bhr_rows[0]["source"] == "bamboohr:acme"
        and bhr_rows[0]["region"] == "mena"
        and "Remote" in bhr_rows[0]["location"]
        and bhr_rows[0]["posted_at"] == "2026-03-01"
        and set(bhr_rows[0].get("tech_tags", [])) >= {"Python", "Docker"}
        and bhr_rows[0].get("visa_sponsorship") is True,
        details=str(bhr_rows),
    ))
    with patch.object(mod, "fetch_json", return_value={"result": []}):
        bhr_empty = mod.fetch_bamboohr_jobs("empty", "Empty Co")
    run("bamboohr: empty board → no rows, no raise", lambda: check("bamboohr empty", bhr_empty == []))

    # Freshteam — no JSON API (confirmed 2026-09-15), so this is an HTML
    # scrape of the server-rendered careers page. Each posting is one
    # <a class="heading"> anchor carrying data-portal-location and an
    # unquoted data-portal-remote-location=true|false attribute.
    freshteam_html = """
    <div class="job-list">
      <a href="/jobs/AAA111/backend-engineer" class="heading" data-portal-title="backendengineer"
         data-portal-location="Cairo, Egypt" data-portal-job-type="2" data-portal-remote-location=true>
        <div class="row">
          <div class="job-list-info">
            <div class="job-title">Backend Engineer</div>
            <div  class="job-desc text">Build APIs in Go and PostgreSQL. Visa sponsorship available.</div>
          </div>
        </div>
      </a>
      <a href="/jobs/BBB222/sales-manager" class="heading" data-portal-title="salesmanager"
         data-portal-location="Cairo, Egypt" data-portal-job-type="2" data-portal-remote-location=false>
        <div class="row">
          <div class="job-list-info">
            <div class="job-title">Sales Manager</div>
            <div  class="job-desc text">Manage the sales team.</div>
          </div>
        </div>
      </a>
    </div>
    """
    with patch.object(mod, "fetch_url", return_value=freshteam_html):
        ft_rows = mod.fetch_freshteam_jobs("acme", "Acme")
    run("freshteam fetch: HTML scrape, software filter, region before remote tag, facets", lambda: check(
        "freshteam fetch",
        len(ft_rows) == 1
        and ft_rows[0]["company"] == "Acme"
        and ft_rows[0]["source"] == "freshteam:acme"
        and ft_rows[0]["url"] == "https://acme.freshteam.com/jobs/AAA111/backend-engineer"
        and ft_rows[0]["region"] == "mena"
        and "Remote" in ft_rows[0]["location"]
        and set(ft_rows[0].get("tech_tags", [])) >= {"Go", "PostgreSQL"}
        and ft_rows[0].get("visa_sponsorship") is True,
        details=str(ft_rows),
    ))
    with patch.object(mod, "fetch_url", return_value="<div class=\"job-list\"></div>"):
        ft_empty = mod.fetch_freshteam_jobs("empty", "Empty Co")
    run("freshteam: empty board → no rows, no raise", lambda: check("freshteam empty", ft_empty == []))

    # Teamtailor — /jobs.json is a JSON Feed ({"title", "items":[...]}); each
    # item carries a schema.org JobPosting under `_jobposting`, whose
    # jobLocation is a list of {address: {addressLocality, addressCountry}}
    # Place objects — no explicit remote flag exists on this ATS.
    teamtailor_payload = {
        "title": "Acme",
        "items": [
            {
                "title": "Backend Software Engineer",
                "url": "https://acme.teamtailor.com/jobs/1-backend-software-engineer",
                "date_published": "2026-04-01T10:00:00+03:00",
                "content_html": "<p>Build services in Go and PostgreSQL. Visa sponsorship provided.</p>",
                "_jobposting": {
                    "description": "<p>Build services in Go and PostgreSQL. Visa sponsorship provided.</p>",
                    "datePosted": "2026-04-01T10:00:00+03:00",
                    "jobLocation": [
                        {"address": {"addressLocality": "Cairo", "addressCountry": "EG", "addressRegion": "Egypt"}}
                    ],
                },
            },
            {
                "title": "Sales Manager",
                "url": "https://acme.teamtailor.com/jobs/2-sales-manager",
                "date_published": "2026-04-01T10:00:00+03:00",
                "content_html": "<p>Manage the sales team.</p>",
                "_jobposting": {
                    "description": "<p>Manage the sales team.</p>",
                    "jobLocation": [{"address": {"addressLocality": "Cairo", "addressCountry": "EG", "addressRegion": "Egypt"}}],
                },
            },
        ],
    }
    with patch.object(mod, "fetch_json", return_value=teamtailor_payload):
        tt_rows = mod.fetch_teamtailor_jobs("acme.teamtailor.com", "Acme")
    run("teamtailor fetch: software filter, jobLocation → region, facets", lambda: check(
        "teamtailor fetch",
        len(tt_rows) == 1
        and tt_rows[0]["company"] == "Acme"
        and tt_rows[0]["source"] == "teamtailor:acme.teamtailor.com"
        and tt_rows[0]["location"] == "Cairo, Egypt"
        and tt_rows[0]["region"] == "mena"
        and tt_rows[0]["posted_at"] == "2026-04-01"
        and set(tt_rows[0].get("tech_tags", [])) >= {"Go", "PostgreSQL"}
        and tt_rows[0].get("visa_sponsorship") is True,
        details=str(tt_rows),
    ))
    with patch.object(mod, "fetch_json", return_value={"title": "Empty", "items": []}):
        tt_empty = mod.fetch_teamtailor_jobs("empty.teamtailor.com", "Empty Co")
    run("teamtailor: empty board → no rows, no raise", lambda: check("teamtailor empty", tt_empty == []))

    # Jibe — /api/jobs is page-numbered ({jobs:[{data:{…}}], totalCount}); an
    # empty page ends the walk. Translations are separate rows (own slug), the
    # work-mode tag is `tags7`, `posted_date` is display text ("October 6, 2026").
    def jibe_row(slug, title, **extra):
        data = {
            "slug": slug, "req_id": slug, "title": title, "language": "en-us",
            "full_location": "Pune, India", "country_code": "IN",
            "posted_date": "October 6, 2026", "create_date": "2026-10-06T14:21:20+0000",
            "tags7": ["Hybrid"], "hiring_organization": "Acme Corp",
            "description": "Build services in Go and PostgreSQL.",
        }
        data.update(extra)
        return {"data": data}

    jibe_pages = {
        1: {"jobs": [
            jibe_row("101", "Backend Software Engineer"),
            jibe_row("102", "Regional Sales Manager"),
            jibe_row("103", "Software Engineer (Remote)", tags7=["Remote"], full_location="Lyon, France"),
        ]},
        2: {"jobs": [
            jibe_row("101", "Backend Software Engineer"),  # same slug repeated across pages
            jibe_row("104", "Senior Backend Engineer", posted_date="", create_date="2026-09-01T00:00:00+0000"),
        ]},
        3: {"jobs": []},
    }

    def jibe_fake_fetch(failing_pages=()):
        def fake(req, timeout):
            page = int(req.full_url.rsplit("page=", 1)[1])
            if page in failing_pages:
                raise OSError(f"IncompleteRead on page {page}")
            ua = req.get_header("User-agent") or ""
            assert "Mozilla" in ua, f"Jibe must send a browser UA (Akamai 403s the bot one), got {ua!r}"
            return 200, json.dumps(jibe_pages.get(page, {"jobs": []})).encode("utf-8")
        return fake

    with patch.object(mod, "fetch_with_retry", jibe_fake_fetch()):
        jibe_rows = mod.fetch_jibe_jobs("careers.acme.com")
    jibe_by_url = {r["url"]: r for r in jibe_rows}
    run("jibe fetch: software filter, cross-page slug dedupe, url/company/source", lambda: check(
        "jibe fetch",
        sorted(jibe_by_url) == [
            "https://careers.acme.com/jobs/101",
            "https://careers.acme.com/jobs/103",
            "https://careers.acme.com/jobs/104",
        ]
        and all(r["company"] == "Acme Corp" and r["source"] == "jibe:careers.acme.com" for r in jibe_rows),
        details=str(sorted(jibe_by_url)),
    ))
    jibe_backend = jibe_by_url.get("https://careers.acme.com/jobs/101", {})
    run("jibe fetch: location → region, posted_date text parsed, facets from description", lambda: check(
        "jibe fields",
        jibe_backend.get("location") == "Pune, India"
        and jibe_backend.get("region") == "apac"
        and jibe_backend.get("posted_at") == "2026-10-06"
        and set(jibe_backend.get("tech_tags", [])) >= {"Go", "PostgreSQL"},
        details=str(jibe_backend),
    ))
    run("jibe fetch: tags7 'Remote' appends (Remote) without clobbering the office region", lambda: check(
        "jibe remote",
        jibe_by_url["https://careers.acme.com/jobs/103"]["location"] == "Lyon, France (Remote)"
        and jibe_by_url["https://careers.acme.com/jobs/103"]["region"] == "europe",
        details=str(jibe_by_url["https://careers.acme.com/jobs/103"]),
    ))
    run("jibe fetch: empty posted_date falls back to ISO create_date", lambda: check(
        "jibe date fallback", jibe_by_url["https://careers.acme.com/jobs/104"]["posted_at"] == "2026-09-01",
    ))
    # A page that fails (seen live: IncompleteRead mid-download) is skipped —
    # the later pages must still be walked, not abandoned.
    with patch.object(mod, "fetch_with_retry", jibe_fake_fetch(failing_pages={1})):
        jibe_partial = mod.fetch_jibe_jobs("careers.acme.com")
    run("jibe fetch: one failed page is skipped, later pages still contribute", lambda: check(
        "jibe partial",
        sorted(r["url"] for r in jibe_partial) == [
            "https://careers.acme.com/jobs/101", "https://careers.acme.com/jobs/104",
        ],
        details=str([r["url"] for r in jibe_partial]),
    ))
    jibe_calls = []
    def jibe_always_fail(req, timeout):
        jibe_calls.append(req.full_url)
        raise OSError("down")
    with patch.object(mod, "fetch_with_retry", jibe_always_fail):
        jibe_down = mod.fetch_jibe_jobs("careers.acme.com")
    run("jibe fetch: host down → gives up after 3 consecutive failures, no raise", lambda: check(
        "jibe down", jibe_down == [] and len(jibe_calls) == mod.JIBE_MAX_CONSECUTIVE_FAILURES,
        details=f"calls={len(jibe_calls)}",
    ))

    # Recruitera — /opportunities is cursor-paged ({data, meta.next_cursor});
    # software rows get a per-job /jobs/<slug> detail call for published_at,
    # ISO country code, description (Recruitera's own [b]/[li] markup), and
    # the `available` flag.
    recruitera_pages = {
        "https://app.recruitera.ai/api/public/v1/acme/opportunities": {
            "data": [
                {"title": "Backend Engineer", "slug": "backend-engineer-1", "location": "Acme Head Office", "work_model": "hybrid"},
                {"title": "Telesales Specialist", "slug": "telesales-2", "location": "Acme Head Office", "work_model": "hybrid"},
            ],
            "meta": {"found": 4, "per_page": 2, "next_cursor": "MTI"},
        },
        "https://app.recruitera.ai/api/public/v1/acme/opportunities?cursor=MTI": {
            "data": [
                {"title": "Frontend Engineer", "slug": "frontend-engineer-3", "location": "UAE", "work_model": "remote"},
                {"title": "Software Engineer", "slug": "closed-swe-4", "location": "KSA", "work_model": "on_site"},
            ],
            "meta": {"found": 4, "per_page": 2, "next_cursor": None},
        },
        "https://app.recruitera.ai/api/public/v1/acme/jobs/backend-engineer-1": {"data": {
            "available": True, "published_at": "2026-04-01T08:20:03+00:00", "work_model": "hybrid",
            "location_details": {"city": None, "country": "EG"},
            "description": "[b]About[b]\nWe build payments.",
            "requirements": "[ml][li indent=0 align=left]Python and PostgreSQL[li][/ml] Bachelor's degree in computer science required.",
        }},
        "https://app.recruitera.ai/api/public/v1/acme/jobs/frontend-engineer-3": {"data": {
            "available": True, "published_at": "2026-04-02T08:20:03+00:00", "work_model": "remote",
            "location_details": {"city": "Dubai", "country": "AE"}, "description": "React.",
        }},
        "https://app.recruitera.ai/api/public/v1/acme/jobs/closed-swe-4": {"data": {"available": False}},
    }
    with patch.object(mod, "fetch_json", side_effect=lambda url: recruitera_pages[url]):
        rc_rows = mod.fetch_recruitera_jobs("acme", "Acme")
    rc_by_title = {r["title"]: r for r in rc_rows}
    run("recruitera fetch: follows cursor, software filter, skips unavailable", lambda: check(
        "recruitera paging/filter",
        sorted(rc_by_title) == ["Backend Engineer", "Frontend Engineer"],
        details=str(rc_rows),
    ))
    run("recruitera fetch: ISO country → name, markup stripped for facets, detail date", lambda: check(
        "recruitera backend row",
        rc_by_title["Backend Engineer"]["location"] == "Egypt"
        and rc_by_title["Backend Engineer"]["region"] == "mena"
        and rc_by_title["Backend Engineer"]["posted_at"] == "2026-04-01"
        and rc_by_title["Backend Engineer"]["source"] == "recruitera:acme"
        and rc_by_title["Backend Engineer"]["url"] == "https://app.recruitera.ai/careers/acme/backend-engineer-1"
        and set(rc_by_title["Backend Engineer"].get("tech_tags", [])) >= {"Python", "PostgreSQL"},
        details=str(rc_by_title["Backend Engineer"]),
    ))
    run("recruitera fetch: remote work_model → '(Remote)' suffix, region from office", lambda: check(
        "recruitera remote row",
        rc_by_title["Frontend Engineer"]["location"] == "Dubai, United Arab Emirates (Remote)"
        and rc_by_title["Frontend Engineer"]["region"] == "mena",
        details=str(rc_by_title["Frontend Engineer"]),
    ))
    def _rc_404(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
    with patch.object(mod, "fetch_json", side_effect=_rc_404):
        rc_empty = mod.fetch_recruitera_jobs("nope", "Nope")
    run("recruitera: unknown slug (404) → no rows, no raise", lambda: check("recruitera 404", rc_empty == []))

    smartrecruiters_payload = {
        "content": [
            {
                "id": "12345",
                "name": "Software Engineer II",
                "location": {"city": "London", "country": "UK", "remote": True},
                "releasedDate": "2026-01-02T00:00:00Z",
            },
            {
                "id": "67890",
                "name": "Recruiter",
                "location": {"city": "London", "country": "UK", "remote": False},
                "releasedDate": "2026-01-02T00:00:00Z",
            },
        ]
    }
    with patch.object(mod, "fetch_json", return_value=smartrecruiters_payload):
        sr_rows = mod.fetch_smartrecruiters_jobs("Example", "Example Co")
    run("smartrecruiters job board fetch", lambda: check(
        "smartrecruiters job board fetch",
        len(sr_rows) == 1
        and sr_rows[0]["company"] == "Example Co"
        and sr_rows[0]["url"] == "https://jobs.smartrecruiters.com/Example/12345"
        and "Remote" in sr_rows[0]["location"],
    ))

    workday_page_1 = {
        "jobPostings": [
            {
                "title": "Software Engineer, Platform",
                "locationsText": "US, Remote",
                "postedOn": "Posted Today",
                "externalPath": "/job/US-Remote/Software-Engineer--Platform_JR1",
            },
            {
                "title": "Account Executive",
                "locationsText": "US, Remote",
                "postedOn": "Posted 3 Days Ago",
                "externalPath": "/job/US-Remote/Account-Executive_JR2",
            },
        ]
        + [
            {
                "title": f"Software Engineer {i}",
                "locationsText": "US, Remote",
                "postedOn": "Posted Today",
                "externalPath": f"/job/US-Remote/Software-Engineer-{i}_JR{i}",
            }
            for i in range(18)
        ]
    }
    workday_page_2 = {"jobPostings": []}
    with patch.object(mod, "fetch_json_post", side_effect=[workday_page_1, workday_page_2]) as wd_mock:
        wd_rows = mod.fetch_workday_jobs("acme.wd5.myworkdayjobs.com", "AcmeCareers", "Acme")
        wd_call_count = wd_mock.call_count
    run("workday job board fetch paginates and filters", lambda: check(
        "workday job board fetch paginates and filters",
        len(wd_rows) == 19
        and wd_rows[0]["company"] == "Acme"
        and wd_rows[0]["source"] == "workday:acme"
        and wd_rows[0]["url"] == "https://acme.wd5.myworkdayjobs.com/AcmeCareers/job/US-Remote/Software-Engineer--Platform_JR1"
        and wd_rows[0]["date"] == "0d"
        and wd_call_count == 2,
    ))

    # A config line's 4th field (search text) filters server-side and walks
    # past the default 5-page cap — Hitachi's tenant has 2,000+ open postings,
    # so the newest 100 unfiltered rows are under a day of postings.
    def wd_full_page(i):
        return {"jobPostings": [
            {"title": f"Software Engineer {i}-{j}", "locationsText": "Cairo, Egypt",
             "postedOn": "Posted 18 Days Ago", "externalPath": f"/job/Cairo/SE_{i}_{j}"}
            for j in range(20)
        ]}
    wd_search_pages = [wd_full_page(i) for i in range(7)] + [{"jobPostings": []}]
    with patch.object(mod, "fetch_json_post", side_effect=wd_search_pages) as wd_search_mock:
        wd_search_rows = mod.fetch_workday_jobs("acme.wd1.myworkdayjobs.com", "acme", "Acme", search_text="software")
        wd_search_payloads = [c.args[1] for c in wd_search_mock.call_args_list]
    run("workday search_text filters server-side and walks past the default 5 pages", lambda: check(
        "workday search walk",
        len(wd_search_rows) == 140
        and len(wd_search_payloads) == 8
        and all(pl["searchText"] == "software" for pl in wd_search_payloads)
        and wd_search_payloads[7]["offset"] == 140,
        details=f"rows={len(wd_search_rows)} calls={len(wd_search_payloads)}",
    ))

    with patch.object(mod, "fetch_json_post", side_effect=[wd_full_page(0), {"jobPostings": []}]) as facet_mock:
        mod.fetch_workday_jobs("acme.wd1.myworkdayjobs.com", "acme", "Acme", search_text="software", facet="locations=1a,2b")
    run("workday facet is sent as an applied filter", lambda: check(
        "workday facet", facet_mock.call_args_list[0].args[1]["appliedFacets"] == {"locations": ["1a", "2b"]},
    ))

    # A walk cut off part-way must be reported, or the rows it never reached
    # look like closed jobs.
    acme_api = mod._workday_api_url("acme.wd1.myworkdayjobs.com", "acme")
    throttled = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
    with patch.object(mod, "HEALTH", mod.SourceHealth("public")) as health, \
            patch.object(mod, "fetch_json_post", side_effect=[wd_full_page(0), throttled]):
        partial_rows = mod.fetch_workday_jobs("acme.wd1.myworkdayjobs.com", "acme", "Acme")
        partial_failed = dict(health.failed)
    run("workday walk stopped by a 429 keeps its rows and reports the board", lambda: check(
        "workday partial", len(partial_rows) == 20 and list(partial_failed) == [acme_api]
        and partial_rows[0]["source_url"] == acme_api, details=str(partial_failed),
    ))

    multi_page = wd_full_page(0)
    for posting in multi_page["jobPostings"]:
        posting["locationsText"] = "2 Locations"
    with patch.object(mod, "fetch_json_post", side_effect=[multi_page, {"jobPostings": []}]), \
            patch.object(mod, "fetch_json", side_effect=throttled) as detail_mock:
        throttled_rows = mod.fetch_workday_jobs("acme.wd1.myworkdayjobs.com", "acme", "Acme")
        detail_calls = detail_mock.call_count
    run("workday gives up on location lookups once they're refused, keeping the rows", lambda: check(
        "workday lookups", len(throttled_rows) == 20 and detail_calls == 2, details=str(detail_calls),
    ))

    polled = []
    boards = [("a.x", "s", "A", "", ""), ("b.x", "s", "B", "software", ""), ("c.x", "s", "C", "", ""), ("d.x", "s", "D", "", ""),
              ("e.x", "s", "E", "software", "locations=1")]
    with patch.object(mod, "fetch_workday_jobs", side_effect=lambda host, *_a, **_k: polled.append(host) or []):
        mod._poll_workday_boards(boards, {
            mod._workday_api_url("d.x", "s"): {"failing_since": "2026-12-24T00:00:00Z"},
            mod._workday_api_url("c.x", "s"): {"failing_since": "2026-12-25T00:00:00Z"},
        })
        with patch.object(mod, "HEALTH", mod.SourceHealth("public")) as health, \
                patch.object(mod, "WORKDAY_TIME_BUDGET_SECONDS", -1):
            mod._poll_workday_boards(boards, {})
            budget_failed = set(health.failed)
    run("workday polls facet walks, then longest-failing boards, first, and reports the ones the budget skipped", lambda: check(
        "workday order", polled == ["e.x", "d.x", "c.x", "a.x", "b.x"] and len(budget_failed) == 5,
        details=f"{polled} {budget_failed}",
    ))

    # One representative per plain board fetcher: the reported key must equal
    # the source_url its rows carry, or carry-forward silently matches nothing.
    failing_fetchers = [
        (mod.fetch_greenhouse_board_jobs, ("t", "T"), "https://boards-api.greenhouse.io/v1/boards/t/jobs?content=true"),
        (mod.fetch_recruitee_jobs, ("t", "T"), "https://t.recruitee.com/"),
        (mod.fetch_bamboohr_jobs, ("t", "T"), "https://t.bamboohr.com/careers/list"),
        (mod.fetch_recruitera_jobs, ("t", "T"), "https://app.recruitera.ai/careers/t/"),
        (mod.fetch_jibe_jobs, ("careers.t.com",), "https://careers.t.com/jobs"),
        (mod.fetch_zoho_jobs, ("t.zohorecruit.com", "T"), "https://t.zohorecruit.com/jobs/Careers"),
        (mod.fetch_avature_jobs, ("T", "https://j.t.com/en", "Egypt"), "https://j.t.com/en/SearchJobs/Egypt/"),
        (mod.fetch_workable_country_jobs, ("Egypt", "software"), "https://jobs.workable.com/api/v1/jobs?location=Egypt&query=software"),
    ]
    down = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    with patch.object(mod, "HEALTH", mod.SourceHealth("public")) as health, \
            patch.object(mod, "fetch_with_retry", side_effect=down):
        for fetcher, args, _key in failing_fetchers:
            fetcher(*args)
        failed_keys = set(health.failed)
    run("a blocked board is reported under its rows' source_url", lambda: check(
        "failure keys", failed_keys == {key for *_x, key in failing_fetchers}, details=str(failed_keys),
    ))

    def board_row(url_id, source_url, **extra):
        return {
            "id": mod.make_id(url_id), "kind": "job", "company": "Acme", "title": "Software Engineer", "location": "Cairo",
            "level": "other", "region": "mena", "role_type": "software_engineer", "date": "3d", "posted_at": "",
            "url": f"https://acme/{url_id}", "source": "workday:acme", "source_url": source_url, **extra,
        }

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        health_path = out / "source-health.json"
        down_url = "https://down/jobs"
        (out / "public-opportunities.json").write_text(json.dumps({
            "generated_at": "2026-12-24T20:00:00Z",
            "jobs": [board_row("old", down_url), board_row("seen", down_url), board_row("closed", "https://healthy/jobs"),
                     board_row("notsw", down_url, title="Sales Manager"), {**board_row("bad", down_url), "level": "bogus"}],
        }), encoding="utf-8")

        def carry(now_iso, failures):
            with patch.object(mod, "DATA_OUT", out), patch.object(mod, "SOURCE_HEALTH_PATH", health_path), \
                    patch.object(mod, "NOW_ISO", now_iso), \
                    patch.object(mod, "HEALTH", mod.SourceHealth("public")) as h, \
                    contextlib.redirect_stdout(io.StringIO()):
                for key, error in failures:
                    h.record_failure(key, error)
                kept = mod.carry_forward_failed_boards([{"id": mod.make_id("seen")}])
            return kept, json.loads(health_path.read_text(encoding="utf-8"))["public"]

        first, first_health = carry("2026-12-25T01:00:00Z", [(down_url, throttled)])
        later, later_health = carry("2026-12-27T00:00:00Z", [(down_url, throttled)])
        expired, expired_health = carry("2026-12-28T02:00:00Z", [(down_url, throttled)])
        gone, gone_health = carry("2026-12-28T03:00:00Z", [(down_url, urllib.error.HTTPError("u", 404, "x", {}, None))])
    run("a failed board keeps its last-known jobs, a healthy one doesn't", lambda: check(
        "carry", [r["id"] for r in first] == [mod.make_id("old")] and first[0]["date"] == "4d"
        and first_health[down_url]["carried_rows"] == 1, details=f"{first} {first_health}",
    ))
    run("carried jobs expire after the window, counted from the first failure", lambda: check(
        "carry expiry", len(later) == 1 and later_health[down_url]["failing_since"] == "2026-12-25T01:00:00Z"
        and expired == [] and expired_health[down_url]["failing_since"] == "2026-12-25T01:00:00Z",
        details=f"{later_health} {expired_health}",
    ))

    # A board that only ever gets read part-way: each posting's 72h runs from
    # when it was last seen, not from the board's first failure.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        health_path = out / "source-health.json"

        def partial_run(now_iso, previous, fresh):
            (out / "public-opportunities.json").write_text(
                json.dumps({"generated_at": now_iso, "jobs": previous}), encoding="utf-8")
            with patch.object(mod, "DATA_OUT", out), patch.object(mod, "SOURCE_HEALTH_PATH", health_path), \
                    patch.object(mod, "NOW_ISO", now_iso), \
                    patch.object(mod, "HEALTH", mod.SourceHealth("public")) as h, \
                    contextlib.redirect_stdout(io.StringIO()):
                h.record_failure(down_url, throttled)
                published = fresh + mod.carry_forward_failed_boards(fresh)
            return published, json.loads(health_path.read_text(encoding="utf-8"))["public"][down_url]

        early, late = board_row("early", down_url), board_row("late", down_url)
        day1, _h = partial_run("2026-12-25T00:00:00Z", [early], [])
        day3, day3_health = partial_run("2026-12-27T00:00:00Z", day1, [late])
        day5, _h = partial_run("2026-12-29T00:00:00Z", day3, [])
        day6, day6_health = partial_run("2026-12-30T01:00:00Z", day5, [])
    ids = lambda rows: {r["id"] for r in rows}  # noqa: E731
    run("a posting seen in a partial read is kept 72h from then, others from the first failure", lambda: check(
        "per-posting window",
        ids(day3) == {early["id"], late["id"]} and day3_health["last_seen"] == {late["id"]: "2026-12-27T00:00:00Z"}
        and ids(day5) == {late["id"]} and day6 == [] and "last_seen" not in day6_health,
        details=f"{day3_health} {len(day5)} {len(day6)}",
    ))
    run("a 404 board is gone, not failing", lambda: check("404", gone == [] and gone_health == {}))

    run("workday posted-on parsing", lambda: check(
        "workday posted-on parsing",
        mod.parse_workday_posted_on("Posted Today") == "0d"
        and mod.parse_workday_posted_on("Posted Yesterday") == "1d"
        and mod.parse_workday_posted_on("Posted 3 Days Ago") == "3d"
        and mod.parse_workday_posted_on("Posted 30+ Days Ago") == "30d"
        and mod.parse_workday_posted_on("") == "",
    ))

    # The listing endpoint only ever gives a bare "N Locations" count for a
    # multi-location posting — the real names only come from a per-job detail
    # call, which fetch_workday_jobs should make just for that one posting.
    workday_multi_loc_page = {
        "jobPostings": [
            {
                "title": "Software Engineer",
                "locationsText": "2 Locations",
                "postedOn": "Posted Today",
                "externalPath": "/job/US-AZ/Software-Engineer_JR1",
            }
        ]
    }
    workday_job_detail = {
        "jobPostingInfo": {
            "location": "US, Arizona, Phoenix",
            "additionalLocations": ["US, Oregon, Hillsboro"],
        }
    }
    with patch.object(mod, "fetch_json_post", side_effect=[workday_multi_loc_page, {"jobPostings": []}]), patch.object(mod, "fetch_json", return_value=workday_job_detail):
        wd_multi_rows = mod.fetch_workday_jobs("acme.wd5.myworkdayjobs.com", "AcmeCareers", "Acme")
    run("workday fetch resolves a bare location count into a real dropdown", lambda: check(
        "workday fetch resolves a bare location count into a real dropdown",
        len(wd_multi_rows) == 1
        and "<details>" in wd_multi_rows[0]["location"]
        and "Phoenix" in wd_multi_rows[0]["location"]
        and "Hillsboro" in wd_multi_rows[0]["location"],
    ))

    with tempfile.TemporaryDirectory() as tmp:
        config_dir = Path(tmp) / "config"
        config_dir.mkdir()
        (config_dir / "extra_job_boards.yml").write_text(
            "ashby:\n  - notion\n  - linear\n\nsmartrecruiters:\n  - Visa\n\n"
            # careem's line deliberately carries an inline "# ..." comment —
            # a real bug shipped once where the parser folded the whole
            # comment into the token itself (e.g. "careem  # verified
            # live..."), which then broke the actual API URL at fetch time.
            # This is the regression test for that.
            "greenhouse:\n  - careem  # Dubai, UAE — verified live 2026-08-18\n\nlever:\n  - somecompany\n\n"
            "workable:\n  - foodics  # Riyadh\n\n"
            "bamboohr:\n  - acme  # example\n\n"
            "freshteam:\n  - locus  # Bengaluru\n\n"
            "teamtailor:\n  - axisapp  # Cairo\n  - careers.naseej.com  # custom domain\n\n"
            "recruitera:\n  - paymob  # Cairo\n\n"
            "jibe:\n  - careers.se.com  # Schneider\n  - bareword  # no dot → rejected\n\n"
            "zoho:\n  - egabi\n  - careers.nowpay.cash  # NowPay\n\n"
            "avature:\n  - Siemens | https://jobs.siemens.com/en/x/ | Egypt  # EDA\n  - Siemens | Egypt\n\n"
            "workable_countries:\n  - Egypt | software  # 519\n  - Jordan\n\n"
            "workday:\n  - Salesforce | salesforce.wd12.myworkdayjobs.com | External_Career_Site  # 527 SWE results\n"
            "  - Hitachi | hitachi.wd1.myworkdayjobs.com | hitachi | software  # 4th field = search text\n"
            "  - Hitachi | hitachi.wd1.myworkdayjobs.com | hitachi | software | locationCountry=d865,e57e\n"
            "  - Bad | bad.wd1.myworkdayjobs.com | bad | software | no-facet-id\n"
            "  - bad workday line with no pipes\n"
            "  - Too | many | pipes | in | this\n",
            encoding="utf-8",
        )
        with patch.object(mod, "ROOT", Path(tmp)):
            boards = mod.load_extra_job_boards()
        run("load extra job boards config", lambda: check(
            "load extra job boards config",
            boards["ashby"] == ["notion", "linear"]
            and boards["smartrecruiters"] == ["Visa"],
        ))
        run("load extra job boards config includes hand-seeded greenhouse/lever", lambda: check(
            "greenhouse/lever sections parsed",
            boards["greenhouse"] == ["careem"] and boards["lever"] == ["somecompany"],
        ))
        run("load extra job boards config parses the workable section", lambda: check(
            "workable section parsed",
            boards["workable"] == ["foodics"],
            details=str(boards["workable"]),
        ))
        run("load extra job boards config parses the bamboohr and freshteam sections", lambda: check(
            "bamboohr/freshteam sections parsed",
            boards["bamboohr"] == ["acme"] and boards["freshteam"] == ["locus"],
            details=f"bamboohr={boards['bamboohr']!r} freshteam={boards['freshteam']!r}",
        ))
        run("load extra job boards config parses teamtailor: bare token gets .teamtailor.com, dotted token kept as-is", lambda: check(
            "teamtailor section parsed",
            boards["teamtailor"] == ["axisapp.teamtailor.com", "careers.naseej.com"],
            details=str(boards["teamtailor"]),
        ))
        run("load extra job boards config parses recruitera slugs", lambda: check(
            "recruitera section parsed", boards["recruitera"] == ["paymob"], details=str(boards["recruitera"]),
        ))
        run("load extra job boards config parses zoho, avature and workable_countries", lambda: check(
            "zoho/avature/workable_countries parsed",
            boards["zoho"] == ["egabi.zohorecruit.com", "careers.nowpay.cash"]
            and boards["avature"] == [("Siemens", "https://jobs.siemens.com/en/x", "Egypt")]
            and boards["workable_countries"] == [("Egypt", "software")],
            details=str(boards),
        ))
        run("load extra job boards config parses jibe hosts and rejects a bare token", lambda: check(
            "jibe section parsed", boards["jibe"] == ["careers.se.com"], details=str(boards["jibe"]),
        ))
        run("workday section parses 'Company | host | site [| search]' and skips malformed lines", lambda: check(
            "workday lines parsed",
            boards["workday"] == [
                ("Salesforce", "salesforce.wd12.myworkdayjobs.com", "External_Career_Site", "", ""),
                ("Hitachi", "hitachi.wd1.myworkdayjobs.com", "hitachi", "software", ""),
                ("Hitachi", "hitachi.wd1.myworkdayjobs.com", "hitachi", "software", "locationCountry=d865,e57e"),
            ],
            details=str(boards["workday"]),
        ))
        run("an inline '# comment' on a company line doesn't get folded into the token", lambda: check(
            "token is exactly 'careem', not 'careem  # Dubai, UAE — verified live 2026-08-18'",
            boards["greenhouse"] == ["careem"],
        ))

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp)
        rows = gh_rows + devpost_rows + luma_rows
        with (
            patch.object(mod, "DATA_OUT", out_dir),
            patch.object(mod, "NOW_ISO", "2026-01-02T00:00:00Z"),
            patch.object(mod, "TODAY", "2026-01-02"),
            patch.object(mod, "check_url_alive", return_value=True),
        ):
            mod.write_outputs(rows)
        payload = json.loads((out_dir / "public-opportunities.json").read_text(encoding="utf-8"))
        run("write public opportunities outputs", lambda: check(
            "write public opportunities outputs",
            payload["total"] == len(rows)
            and payload["jobs"]
            and payload["hackathons"]
            and payload["events"]
            and "feeds" not in payload,
        ))

    # This layer never ran a liveness check on its links at all before —
    # every published job/hackathon/event came straight from the source
    # with no verification. Confirm the wiring actually drops a
    # confirmed-dead row and keeps a confirmed-live one, the same policy
    # the curated layer already applies.
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp)
        dead_row = {**gh_rows[0], "id": "ffffffffffffffff", "url": "https://example.com/dead-job"}
        live_row = {**gh_rows[0], "id": "1111111111111111", "url": "https://example.com/live-job"}
        with (
            patch.object(mod, "DATA_OUT", out_dir),
            patch.object(mod, "NOW_ISO", "2026-01-02T00:00:00Z"),
            patch.object(mod, "TODAY", "2026-01-02"),
            patch.object(mod, "check_url_alive", side_effect=lambda url: url != "https://example.com/dead-job"),
        ):
            mod.write_outputs([dead_row, live_row])
        payload = json.loads((out_dir / "public-opportunities.json").read_text(encoding="utf-8"))
        published_urls = {job["url"] for job in payload["jobs"]}
        run("write_outputs drops a confirmed-dead public-layer link before publishing", lambda: check(
            "dead link dropped, live link kept",
            published_urls == {"https://example.com/live-job"},
        ))

    print(color(f"✅ ALL PASSED: {total} checks", GREEN))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(color(f"❌ TEST FAILED: {exc}", RED))
        raise SystemExit(1)
    except Exception as exc:
        print(color(f"❌ TEST ERROR: {exc}", RED))
        raise SystemExit(1)