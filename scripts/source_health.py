"""Tells "this source failed" apart from "this source has no jobs".

A fetcher that can't reach its source returns an empty list, which on its own
is indistinguishable from every job there having closed: a single outage used
to unpublish a whole company (556 Capgemini roles were archived as closed in
one run on 2026-12-20, when its API started timing out) and a Workday 429 made
its boards flicker in and out between runs.

So fetchers report a failure to a SourceHealth, and the output step keeps that
source's rows from the previous run for up to CARRY_FORWARD_HOURS. The window
is bounded on purpose: past it nothing vouches for those postings any more, so
they go. Carried rows still pass the normal dead-link check every run.

data/source-health.json lists only the sources failing right now, per layer:
{"curated": {key: {failing_since, error, carried_rows}}, "public": {...}}.
"""

from __future__ import annotations

import datetime
import json
import os
import urllib.error
from pathlib import Path

CARRY_FORWARD_HOURS = 72
_ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _parse_iso(value):
    return datetime.datetime.strptime(value, _ISO_FMT).replace(tzinfo=datetime.timezone.utc)


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


class SourceHealth:
    """One collector layer's failures for the current run. Recording is a plain
    dict write, so fetchers may call it from worker threads."""

    def __init__(self, layer):
        self.layer = layer
        self.failed = {}

    def record_failure(self, key, error=""):
        # 404/410 is an answer, not an outage: the board is gone, so its rows
        # should go too.
        if isinstance(error, urllib.error.HTTPError) and error.code in (404, 410):
            return
        self.failed.setdefault(key, " ".join(str(error).split())[:200])

    def previous_failures(self, path):
        entries = _load(path).get(self.layer)
        return entries if isinstance(entries, dict) else {}

    def carry_forward(self, previous_rows, fresh_ids, *, key_field, path, now_iso, log_warn):
        """Return the previous run's rows to keep for sources that failed this
        run, and write this layer's section of the health file. `key_field` is
        the row field holding the key fetchers pass to record_failure. A source
        that failed part-way keeps its fresh rows; only missing ones are added.
        """
        before = self.previous_failures(path)
        now = _parse_iso(now_iso)
        entries, kept = {}, []
        for key, error in sorted(self.failed.items()):
            since = (before.get(key) or {}).get("failing_since") or now_iso
            try:
                hours = (now - _parse_iso(since)).total_seconds() / 3600
            except ValueError:
                since, hours = now_iso, 0
            carried = []
            if hours <= CARRY_FORWARD_HOURS:
                carried = [r for r in previous_rows if r.get(key_field) == key and r.get("id") not in fresh_ids]
            else:
                message = f"{key} has been failing since {since}; its old postings are no longer kept ({error})"
                log_warn(message)
                if os.environ.get("GITHUB_ACTIONS"):
                    # Shows on the run's summary page, which otherwise stays green.
                    print(f"::warning title=Job source down::{message}", flush=True)
            kept.extend(carried)
            entries[key] = {"failing_since": since, "error": error, "carried_rows": len(carried)}

        if entries:
            log_warn(f"{len(entries)} source(s) failed or were incomplete; kept {len(kept)} posting(s) from the last run")
        data = _load(path)
        data["generated_at"] = now_iso
        data[self.layer] = entries
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return kept
