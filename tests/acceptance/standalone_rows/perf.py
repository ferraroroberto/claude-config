"""Standalone test-file rows for /perf-review and /perf-sweep.

Split out of `acceptance.standalone_dispatch` so that table stays clear of the structure
ratchet's near-limit band; same row shape (label, test_file, why-standalone),
appended to `_STANDALONE_UNIT_CHECKS` there.
"""
from __future__ import annotations

from typing import Tuple

_PERF_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    ("perf_sweep", "web_review/test_perf_sweep.py",
     "/perf-sweep's population (web apps with a port, dormant ones named not "
     "walked, a named repo still runs), the per-app box lock (a busy box "
     "leaves the app unmeasured), a dead port or a raising measure leg "
     "reported unmeasured with no issue filed, filing from the run's own "
     "directory, and the digest and exit codes -- is testable on its own, "
     "with no live app or issue touched (fleet-config#1686)"),
    ("perf_idle", "web_review/test_perf_idle.py",
     "/perf-sweep's live idle sample -- CPU seconds and processes started a "
     "minute read from a fake process table for the app's own tree only "
     "(children and grandchildren from birth, a neighbour and a reused PID "
     "left out), an unfound listener, an unreadable table or a restart "
     "mid-window reported unknown and never zero, the rise flag, the "
     "measured-only ledger and the digest columns -- is testable on its own, "
     "with no live app or process signalled (fleet-config#2220)"),
    ("perf_stall", "web_review/test_perf_stall.py",
     "/perf-review's all-routes stall -- a delay injected on every route of a "
     "fixture app reads unmeasured (machine busy) with the signal named and "
     "nothing filed, while one slow route, two routes, or a healthy route "
     "beside the slow ones still reads over budget, and a stalled run is not "
     "read as slower by the next diff -- is testable on its own, with no live "
     "app, sweep or CPU burn (fleet-config#2053)"),
    ("perf_rows", "web_review/test_perf_rows.py",
     "/perf-review's boot-row summary -- a periodic poll counted apart from "
     "boot traffic, and warm data scored by when the declared ready selector "
     "showed it, a later read reported as a background refresh and never "
     "scored, a page whose reads land before ready scored as before -- is "
     "testable on its own, with no browser or live app (fleet-config#2374)"),
    ("perf_review", "web_review/test_perf_review.py",
     "/perf-review's probe self-test against a local fixture server (slow vs "
     "fast endpoint at short spacing, cold request kept apart, GET only; a "
     "plain vs gzip+ETag+304 entry document), the budget verdict "
     "(unmeasured never a pass, an untrusted warm cache never scored), the "
     "issue body (no scheme/host/IP, curated Fixes kept, one run-log line), "
     "the ledger diff, the endpoint schedule, the measure / file CLI legs, "
     "and the no-route() guard that keeps the warm leg's HTTP cache on -- "
     "is testable on its own, with no live app or issue touched "
     "(fleet-config#1121)"),
)
