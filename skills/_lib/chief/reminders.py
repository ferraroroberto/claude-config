"""`chief_ops.py plan fire-reminders`: turn each due plan reminder into one mailbox event.

The launcher owns the clock tick and the Job-run records; this module owns the
"is it due" rule and the event (`docs/chief-mailbox.md`, Reminder events).
Publishing and the `fired_at` mark happen inside one hold of the plan's lock, so
two evaluations cannot both publish. The event's id is the reminder's id: a crash
between the two re-publishes under the same id, or finds the unacked event and
only marks. Nothing due writes nothing, because a write re-stamps `updated_at`,
which is how the Board tells a live plan from an abandoned one.

stdlib only.
"""

from __future__ import annotations

import enum
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import chief_plan
from fleet_core.state_rows import iso_z, utc_now

from chief import mailbox

LOGGER = logging.getLogger(__name__)

EVENT_KIND = "reminder"


class Due(enum.StrEnum):
    """One reminder's answer; `unknown` is neither due nor not due."""

    DUE = "due"
    PENDING = "pending"
    UNKNOWN = "unknown"


@dataclass
class FireResult:
    fired: List[Dict[str, Any]] = field(default_factory=list)
    pending: int = 0
    unknown: List[Tuple[Dict[str, Any], str]] = field(default_factory=list)


def _after_job(row: Dict[str, Any], runs: Optional[Dict[str, Any]]) -> Tuple[Due, str, Dict[str, Any]]:
    job_id = row["when"][len(chief_plan.AFTER_JOB):]
    records = None if runs is None else runs.get(job_id)
    if not isinstance(records, list):
        return Due.UNKNOWN, f"no readable run records for job {job_id}", {}
    set_at = chief_plan.parse_stamp(row["set_at"])
    unreadable = 0
    later: List[Tuple[datetime, Dict[str, Any]]] = []
    for record in records:
        try:
            run_id, outcome = record["run_id"], record["outcome"]
            finished = chief_plan.parse_stamp(record["finished_at"])
        except (KeyError, TypeError, ValueError):
            unreadable += 1
            continue
        if not (isinstance(run_id, str) and run_id and isinstance(outcome, str) and outcome):
            unreadable += 1
        elif finished > set_at:
            later.append((finished, {"job_id": job_id, "run_id": run_id, "outcome": outcome}))
    if later:
        return Due.DUE, "", min(later, key=lambda pair: pair[0])[1]
    if unreadable:
        return Due.UNKNOWN, f"{unreadable} unreadable run record(s) for job {job_id}", {}
    return Due.PENDING, "", {}


def evaluate(row: Dict[str, Any], now: datetime, runs: Optional[Dict[str, Any]]) -> Tuple[Due, str, Dict[str, Any]]:
    """`(answer, reason when unknown, the run that made it due)` for one unfired reminder."""
    if row["when"].startswith(chief_plan.AFTER_JOB):
        return _after_job(row, runs)
    return (Due.DUE if chief_plan.parse_stamp(row["when"]) <= now else Due.PENDING), "", {}


def build_event(row: Dict[str, Any], run: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    return {
        "v": 2, "id": row["id"], "kind": EVENT_KIND, "event": "Reminder",
        "reminder_id": row["id"], "ref": row["ref"], "note": row["note"], "when": row["when"],
        "launcher_sid": None, "repo": None, "number": None, "agent": None, "dispatch_id": None,
        "ts": iso_z(now), **run,
    }


def _publish(row: Dict[str, Any], run: Dict[str, Any], inbox: Path, stamp: datetime) -> str:
    """Write one due reminder's event and mark its row; the reason when that failed, else empty."""
    try:
        if not mailbox.is_published(inbox, row["id"]):
            mailbox.write_event(inbox, build_event(row, run, stamp))
    except OSError as exc:
        # Left unmarked, so the next evaluation tries again under the same event id.
        LOGGER.warning("⚠️ reminder %s not published: %s", row["id"], exc)
        return f"event not published ({type(exc).__name__})"
    row["fired_at"] = iso_z(stamp)
    LOGGER.info("✅ reminder %s (%s) published", row["id"], row["ref"])
    return ""


def _evaluate_doc(doc: Dict[str, Any], now: datetime, runs: Optional[Dict[str, Any]],
                  publish_to: Optional[Path], stamp: datetime) -> FireResult:
    """Every unfired reminder's answer; with `publish_to`, each due one is also published and marked."""
    result = FireResult()
    for row in doc.get(chief_plan.REMINDERS, []):
        if "fired_at" in row:
            continue
        answer, reason, run = evaluate(row, now, runs)
        if answer is Due.DUE and publish_to is not None:
            reason = _publish(row, run, publish_to, stamp)
        if reason:
            result.unknown.append((row, reason))
        elif answer is Due.DUE:
            result.fired.append(row)
        else:
            result.pending += 1
    return result


def fire(path: Path, now: datetime, runs: Optional[Dict[str, Any]],
         published_at: Optional[datetime] = None) -> FireResult:
    """Publish and mark every due reminder in the plan at `path`.

    `now` decides what is due; `published_at` (default: the real clock) stamps the
    event, because readers age events against the real clock's 24 h TTL. The inbox is
    the one beside the plan, so a throwaway plan never rings the live chief.
    """
    stamp = published_at or utc_now()
    look = _evaluate_doc(chief_plan.load(path), now, runs, None, stamp)
    if not look.fired:
        return look
    inbox = path.parent / mailbox.CHIEF_INBOX_DIRNAME
    results: List[FireResult] = []
    chief_plan.update(path, lambda doc: results.append(_evaluate_doc(doc, now, runs, inbox, stamp)))
    return results[0]


def read_runs(source: Optional[str]) -> Optional[Dict[str, Any]]:
    """The `--runs` mapping, or None when there is none or it cannot be read (every after-job is then unknown)."""
    if source is None:
        return None
    try:
        data = json.loads(sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        LOGGER.warning("⚠️ finished-run facts unreadable: %s", exc)
        return None
    if not isinstance(data, dict):
        LOGGER.warning("⚠️ finished-run facts are not a mapping")
        return None
    return data


def render(doc: Dict[str, Any]) -> str:
    """`plan remind --list`: one line per reminder, then the counts."""
    rows = doc.get(chief_plan.REMINDERS, [])
    lines = []
    for row in rows:
        state = f"fired fired_at={row['fired_at']}" if "fired_at" in row else "pending"
        lines.append(f"REMINDER={row['id']} {row['ref']} when={row['when']} set_at={row['set_at']} "
                     f"state={state} note={row['note']}")
    pending = sum("fired_at" not in row for row in rows)
    return "\n".join([*lines, f"REMINDERS={len(rows)} pending={pending}"])


def cmd_fire(path: Path, now: Optional[str], runs: Optional[str]) -> int:
    moment = utc_now() if now is None else chief_plan.parse_stamp(now)
    try:
        result = fire(path, moment, read_runs(runs))
    except (ValueError, OSError) as exc:  # an unreadable plan, a busy lock or a failed write
        print(f"REMINDERS=unknown reason={exc}")
        return 1
    for row in result.fired:
        print(f"REMINDER_FIRED={row['id']} {row['ref']} when={row['when']}")
    for row, reason in result.unknown:
        print(f"REMINDER_UNKNOWN={row['id']} {row['ref']} when={row['when']} reason={reason}")
    print(f"REMINDERS=evaluated fired={len(result.fired)} pending={result.pending} unknown={len(result.unknown)}")
    return 1 if result.unknown else 0
