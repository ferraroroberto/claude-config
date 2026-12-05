"""Violations grouped into rule proposals: the run proposes gate checks, it files no cleanup.

Part of the `prompt_audit` package; see `__init__.py`.
"""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from .common import MASTER_REPO
from .dedup import dedup, norm_line

# Only violations propose a rule; a `consider` is advisory and stays in the digest.
PROPOSAL_VERDICTS = ("violation",)
UNDECIDED = "undecided"


def proposal_skeleton(findings: List[dict], rules: Dict[str, dict], master_text: str, lite_text: str,
                      provisional: Set[str] = frozenset()) -> Tuple[List[dict], List[str]]:
    """`(entries, held)`: one undecided proposal per violated rule, and the rules held back.

    The name is the rule id, so it is the same on every run. Text shared with the scaffolding
    master counts once, on the master. A rule citing a guide that changed this run is held:
    the pending rule-set update may retire it.
    """
    master_key = f"{MASTER_REPO}/CLAUDE.md"
    seen: Set[Tuple[str, str, str]] = set()
    evidence: Dict[str, List[dict]] = {}
    held: Set[str] = set()
    for f in dedup(findings, master_text, lite_text):
        if f["verdict"] not in PROPOSAL_VERDICTS:
            continue
        rule = f["rule"]
        if rule in provisional:
            held.add(rule)
            continue
        key = (f["file_against"], rule, norm_line(f.get("text", "")))
        if key in seen:
            continue
        seen.add(key)
        repo, rel = f["file_against"].split("/", 1)
        # A master copy found in a sister carries the sister's line number, which means nothing there.
        line = f.get("line") if f["file_against"] != master_key or f["path"] == master_key else None
        evidence.setdefault(rule, []).append({"repo": repo, "at": f"{rel}:{line}" if line else rel})
    entries = [{"name": f"prompt-{rule.lower()}", "kind": f"{rule} {rules.get(rule, {}).get('title', '')}".strip(),
                "verdict": UNDECIDED, "enforcer": "", "matches": "", "false_positives": "", "reason": "",
                "owner_repo": "", "evidence": evidence[rule]} for rule in sorted(evidence)]
    return entries, sorted(held)
