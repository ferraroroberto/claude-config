"""The chief's stop mark: after a confirmed `chief_ops.py stop`, that session's end is not news.

`apply` writes `.stopped-<sid>.stamp` into the mailbox, so the session's hook (and the launcher's
reaper) publish no turn-end or session-end for it, then removes the ones already there unclaimed so
the doorbell does not ring for them. Contract: docs/chief-mailbox.md, "Session-end and stop marks".
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Optional, Tuple

from fleet_core import runtime_files

from . import mailbox

LOGGER = logging.getLogger(__name__)

STOPPED_STAMP = ".stopped-{sid}.stamp"
SESSION_END_STAMP = ".session-end-{sid}.stamp"
# The kinds a stop makes noise of. `needs-input` and the non-worker kinds are never removed.
ENDED_KINDS = ("turn-end", "session-end")
V1_KINDS = {"Stop": "turn-end", "SessionEnd": "session-end"}
# A sid is never reused, so a stamp matters only while its session can still end: a week is far past that.
STAMP_TTL_SECONDS = 7 * 24 * 3600


def sweep(inbox: Path, sid: str) -> Tuple[int, int]:
    """`(removed, unread)`: delete `sid`'s unclaimed turn-end and session-end files.

    `.claimed/` is not touched: a claimed event is already in front of the chief and leaves by `ack`.
    A file that cannot be read or deleted is left to wake the chief and counted as `unread`.
    """
    removed = unread = 0
    for path in mailbox._event_files(inbox):
        try:
            event = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(event, dict) or event.get("launcher_sid") != sid:
                continue
            if (event.get("kind") or V1_KINDS.get(str(event.get("event")))) not in ENDED_KINDS:
                continue
            path.unlink()
        except FileNotFoundError:
            continue  # claimed by a reader meanwhile; it delivers the event
        except (OSError, ValueError) as exc:
            LOGGER.info("ℹ️ stop mark: %s left in the inbox (%s)", path.name, type(exc).__name__)
            unread += 1
            continue
        removed += 1
    return removed, unread


def prune(inbox: Path, now: Optional[float] = None) -> None:
    """Drop stop marks and session-end stamps older than `STAMP_TTL_SECONDS`."""
    moment = time.time() if now is None else now
    for pattern in (STOPPED_STAMP, SESSION_END_STAMP):
        for path in inbox.glob(pattern.format(sid="*")):
            try:
                if moment - path.stat().st_mtime > STAMP_TTL_SECONDS:
                    path.unlink()
            except OSError as exc:
                LOGGER.info("ℹ️ stop mark: %s not pruned (%s)", path.name, type(exc).__name__)


def apply(inbox: Path, sid: str) -> str:
    """Mark `sid` as stopped by the chief and sweep its events; the `STOP_MARK=` line.

    The mark is written before the sweep: a hook publishing meanwhile either sees the mark or leaves
    a file the sweep sees, and it re-reads the mark after publishing. The session is already
    stopped, so a mark that cannot be written is reported as `unknown` and nothing is swept.
    """
    if sid != os.path.basename(sid):
        return "STOP_MARK=unknown reason=the session id is not usable in a file name"
    try:
        runtime_files.make_dirs(inbox, parents=True, exist_ok=True)
        runtime_files.save_text(inbox / STOPPED_STAMP.format(sid=sid), "", encoding="utf-8")
        removed, unread = sweep(inbox, sid)
    except (OSError, ValueError) as exc:
        return f"STOP_MARK=unknown reason={type(exc).__name__}: {exc}"
    prune(inbox)
    return f"STOP_MARK=written swept={removed} unread={unread}"
