"""Which settings the proof instance runs with blank, and what the proof judge is told about them.

Worktree setup empties machine-bound paths and removes secrets in the configs it copies, so a screen
that reads one of them shows "unknown" or "empty" in a capture and nowhere else. `blanked_settings`
names those keys (never their values) when a leg is captured; `judge_note` puts them, with how to
treat them, on the proof page, inside the state's section, where the judge reads each screenshot's
label.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional, Set

from worktree import worktree_config

_EMPTY = (None, "", [], {})


def _unset_keys(primary: object, here: object, secret: Set[str], prefix: str = "") -> List[str]:
    """Dotted keys the primary sets that `here` holds empty, shortened, or (a declared secret) not at all."""
    if isinstance(primary, dict) and isinstance(here, dict):
        found: List[str] = []
        for key, value in primary.items():
            path = f"{prefix}.{key}" if prefix else key
            if key in here:
                found += _unset_keys(value, here[key], secret, path)
            elif path in secret:
                found.append(path)
        return found
    if isinstance(primary, list) and isinstance(here, list):
        if len(here) < len(primary):
            return [prefix]
        return [p for a, b in zip(primary, here) for p in _unset_keys(a, b, secret, prefix)]
    return [prefix] if primary not in _EMPTY and here in _EMPTY else []


def blanked_settings(checkout: Optional[Path], primary: Optional[Path]) -> Optional[List[str]]:
    """Dotted config keys blank in this checkout but set in the primary.

    `[]` in the primary itself or when nothing differs; `None` when it could not be established.
    """
    if checkout is None or primary is None:
        return None
    if checkout.resolve() == primary.resolve():
        return []
    secret = set(worktree_config.worktree_secret_config_keys(primary))
    names: Set[str] = set()
    for config in worktree_config.provisioned_configs(checkout):
        source = primary / config.relative_to(checkout)
        if not source.is_file():
            continue
        try:
            theirs, ours = (json.loads(p.read_text(encoding="utf-8")) for p in (source, config))
        except (OSError, ValueError):
            return None
        names.update(_unset_keys(theirs, ours, secret))
    return sorted(names)


def judge_note(rows: List[dict]) -> str:
    """The brief for one state's after legs, or `""` when none was captured with a blank setting."""
    names = sorted({n for r in rows for n in r.get("blanked") or []})
    note = []
    if names:
        note.append("Captured on an isolated instance with these settings left blank on purpose: "
                    f"{', '.join(names)}. A value shown as unknown, empty, missing or not configured only "
                    "because it depends on one of them is expected here and is not a defect: raise no "
                    "doubt for it. Judge everything else as usual.")
    if any(r.get("blanked", []) is None for r in rows):
        note.append("Which settings were blank on the captured instance could not be established.")
    return " ".join(note)
