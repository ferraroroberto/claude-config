"""The hold an `--owner-asked` lane at worker cap 0 takes before its start is posted.

The cap-0 rail counts the chief lanes the Board lists and the ones marked at dispatch. A start still
in flight, or one that went unconfirmed, is in neither, so a second owner-asked dispatch would count
no lane. The hold is one row, checked and taken under one lock. It runs out after `HOLD_SECONDS`
unless the launcher rejected the start, the Board lists the lane (the live-lane rails then answer)
or the chief stopped it.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

from fleet_core import state_rows

from . import mailbox, rails, stop_mark

LOGGER = logging.getLogger(__name__)

HOLD_FILENAME = "chief-owner-asked.json"
# The spawn-settle window: as long as the start POST may run, and as long as an unlisted mark counts.
HOLD_SECONDS = rails.SPAWN_SETTLE.total_seconds()

_UNCONFIRMED = "worker cap 0: live chief lanes not confirmed"


def _listed(columns: Dict[str, Any], sid: str) -> bool:
    return any(str(card.get("session_id") or "") == sid
               for column in ("claude_turn", "your_turn", "other")
               for card in columns.get(column) or [])


def _pending(path: Path, columns: Dict[str, Any]) -> Optional[str]:
    """Why an earlier owner-asked lane still holds the one slot, else None.
    A hold that cannot be read is a refusal, never "no hold"."""
    row, error = state_rows.read_rows_checked(path)
    if row is None:
        return f"{_UNCONFIRMED}: {error}"
    if not row:
        return None
    try:
        age = time.time() - float(row["at"])
        ref, sid = str(row["ref"]), row["sid"]
    except (KeyError, TypeError, ValueError):
        return f"{_UNCONFIRMED}: {path.name} has a malformed row"
    if age >= HOLD_SECONDS:
        return None
    if sid and (_listed(columns, sid) or (mailbox.chief_inbox_dir() / stop_mark.STOPPED_STAMP.format(sid=sid)).exists()):
        return None
    who = f"session {sid[:8]}" if sid else "session not confirmed"
    return (f"worker cap 0 allows one owner-asked lane at a time: {ref} ({who}) was started "
            f"{max(int(age), 0)}s ago and the Board does not list it yet; retry in {int(HOLD_SECONDS - age) + 1}s")


def take(columns: Dict[str, Any], ref: str) -> Optional[str]:
    """Take the hold for `ref`, or return the reason it cannot be taken."""
    path = state_rows.state_file(HOLD_FILENAME)
    try:
        with state_rows.state_lock(path):
            refusal = _pending(path, columns)
            if refusal is None:
                state_rows.write_rows(path, {"at": time.time(), "ref": ref, "sid": None})
    except OSError as exc:
        return f"{_UNCONFIRMED}: {path.name} not writable ({type(exc).__name__})"
    return refusal


def keep(ref: str, sid: Optional[str]) -> None:
    """Restart the hold once the start answered: `sid` names the lane, None an unconfirmed start.
    A failed write leaves the row `take` made, which names no session and so holds on."""
    _rewrite({"at": time.time(), "ref": ref, "sid": sid})


def release() -> None:
    """Drop the hold: the launcher rejected the start, so nothing was spawned."""
    _rewrite({})


def _rewrite(row: Dict[str, Any]) -> None:
    path = state_rows.state_file(HOLD_FILENAME)
    try:
        with state_rows.state_lock(path):
            state_rows.write_rows(path, row)
    except OSError as exc:
        # The row `take` made stays and runs out by age: a refusal too long, never a second lane.
        LOGGER.warning("⚠️ chief owner hold: %s not updated (%s)", path.name, type(exc).__name__)
