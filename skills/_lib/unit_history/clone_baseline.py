"""Spawn-budget baselines measured in a fresh clone, and the gate's check against them.

    python skills/_lib/unit_history/clone_baseline.py refresh [--allow-additions]

A unit's spawn count can depend on the tree it runs in: a gitignored file, the checkout folder name or a
`.venv` only the primary checkout has. A baseline taken in the primary checkout then passes the lane that
set it and fails the weekly burst's fresh-clone gate days later. So the baseline is refreshed here, the
same way the burst's hermetic leg builds its tree:

  refresh  A detached fresh clone of HEAD runs the full gate through `gate_evidence run --units` (label
           `baseline-clone`). Each unit's entry becomes the larger of its primary count (the vendored
           `--update-baseline` capture over the last `gate` runs) and its fresh-clone count, and still only
           shrinks. A unit whose clone count stays above its entry fails the refresh by name, both counts
           shown, and the baseline is left as it was. The clone counts are recorded in the hooks state dir
           against the tree hash the working tree has afterwards, the tree the next gate run sees.

  gate     `gate_verdict` (the acceptance unit `_clone_spawn_parity_check`) reads the run's live spawns. A
           fresh-clone record for this tree exists: a unit whose clone count is above its baseline entry
           fails, naming the clone count and this tree's count, because the weekly fresh-clone gate would
           fail it. No record: the spawn baseline changing in this diff fails until a refresh measures it;
           an unchanged baseline passes and says nothing was compared.

A clone count below the primary count is not a failure: units that skip work a clone cannot do (sibling
repos, a `.venv`) legitimately spawn less there, and the primary gate already holds them to their entry.
The ratchet script and the burst engine are vendored and stay untouched; this file is this repo's own.

Exit codes for `refresh`: 0 written, 1 a unit's clone count is over its entry, 2 a dirty tree or bad
arguments, 3 a fact could not be established (no clone, no ledger row for the clone run).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

LIB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LIB))
import gate_evidence  # noqa: E402
from fleet_core import hooks_state, runtime_files  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from git_run import run_git  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

from unit_history import ledger, weekly_burst  # noqa: E402

REPO = LIB.parent.parent
CLONE_LABEL = "baseline-clone"
RECORDS_NAME = "test-value-clone-spawns.json"
# One record per refresh; a few weeks of refreshes across lanes is plenty to find the current tree's.
KEEP_RECORDS = 16
GIT_TIMEOUT_S = 60
GATE = ("tests/run_acceptance.py",)

Counts = Dict[str, int]


def records_path() -> Path:
    return hooks_state.state_dir() / RECORDS_NAME


def load_records(path: Optional[Path] = None) -> List[dict]:
    """The recorded fresh-clone counts, oldest first; an unreadable file is no record."""
    try:
        data = json.loads((path or records_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("records") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("spawns"), dict)] if isinstance(rows, list) else []


def clone_counts_for(tree: Optional[str], path: Optional[Path] = None) -> Optional[Counts]:
    """The newest fresh-clone counts recorded for `tree`, or None when no refresh measured it."""
    if not tree:
        return None
    for row in reversed(load_records(path)):
        if tree in (row.get("tree"), row.get("clone_tree")):
            return {str(u): int(n) for u, n in row["spawns"].items()}
    return None


def save_record(tree: str, clone_tree: Optional[str], spawns: Mapping[str, int], path: Optional[Path] = None) -> None:
    target = runtime_files.checked(path or records_path())
    rows = load_records(target)[-(KEEP_RECORDS - 1):]
    rows.append({"utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tree": tree,
                 "clone_tree": clone_tree, "spawns": dict(sorted(spawns.items()))})
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"records": rows}, indent=1) + "\n", encoding="utf-8")
    tmp.replace(target)


def over_entry(clone: Mapping[str, int], here: Mapping[str, int], entries: Mapping[str, int]) -> List[str]:
    """One line per unit whose fresh-clone count is above its baseline entry, naming both counts."""
    lines = []
    for unit in sorted(clone):
        entry = entries.get(unit)
        if entry is not None and clone[unit] > entry:
            seen = f"{here[unit]} in this tree" if unit in here else "not run in this tree"
            lines.append(f"{unit}: {clone[unit]} spawns in a fresh clone, {seen}, baseline {entry}: the weekly "
                         f"fresh-clone gate would fail it; make its count independent of the tree")
    return lines


def combine(primary: Mapping[str, int], clone: Mapping[str, int]) -> Counts:
    """Per unit the larger of the two captured entries, so the baseline holds in both trees."""
    return {u: max(n for n in (primary.get(u), clone.get(u)) if n is not None)
            for u in sorted(set(primary) | set(clone))}


def _ratchet() -> ModuleType:
    """The vendored test-value ratchet, loaded by path: its capture rules stay the single source."""
    path = REPO / "scripts" / "test_value_ratchet.py"
    spec = importlib.util.spec_from_file_location("test_value_ratchet", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing")
    module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _baseline_file(repo: Path) -> Path:
    table = tomllib.loads((repo / ".fleet.toml").read_text(encoding="utf-8")).get("test_value_ratchet", {})
    return repo / str(table.get("baseline", ".ratchets/test-value.json"))


def _units_of(text: Optional[str]) -> Optional[Counts]:
    try:
        units = json.loads(text or "").get("units")
    except (ValueError, AttributeError):
        return None
    return {str(u): int(n) for u, n in units.items()} if isinstance(units, dict) else None


def base_units(repo: Path) -> Tuple[Optional[Counts], str]:
    """`(units, "")` of the spawn baseline at the merge base with `base_ref`, or `(None, reason)`."""
    table = tomllib.loads((repo / ".fleet.toml").read_text(encoding="utf-8")).get("test_value_ratchet", {})
    base_ref = str(table.get("base_ref", "origin/main"))
    rel = str(table.get("baseline", ".ratchets/test-value.json"))
    base = run_git(["-C", str(repo), "merge-base", "HEAD", base_ref], timeout=GIT_TIMEOUT_S)
    if base.returncode != 0 or not base.stdout.strip():
        return None, f"no merge base with {base_ref}"
    shown = run_git(["-C", str(repo), "show", f"{base.stdout.strip()}:{rel}"], timeout=GIT_TIMEOUT_S)
    if shown.returncode != 0:
        return {}, ""  # the baseline is new in this diff
    units = _units_of(shown.stdout)
    return (units, "") if units is not None else (None, f"the merge base's {rel} does not parse")


def gate_verdict(repo: Path, tree: Optional[str], here: Mapping[str, int],
                 records: Optional[Path] = None) -> Tuple[Optional[bool], List[str]]:
    """`(ok, lines)` for this run: True passes, False fails, None could not be established."""
    path = _baseline_file(repo)
    entries = _units_of(path.read_text(encoding="utf-8")) if path.exists() else None
    if entries is None:
        return None, ["the spawn baseline is missing or does not parse"]
    clone = clone_counts_for(tree, records)
    if clone is not None:
        lines = over_entry(clone, here, entries)
        return (False, lines) if lines else (True, [f"{len(clone)} units' fresh-clone counts are within their "
                                                    f"baselines for this tree"])
    before, reason = base_units(repo)
    if before is None:
        return None, [reason]
    if before != entries:
        return False, ["the spawn baseline changed in this diff but no fresh clone measured this tree: run "
                       "`skills/_lib/unit_history/clone_baseline.py refresh` (add --allow-additions for a new "
                       "unit) from a committed tree, then commit what it writes"]
    return True, ["no fresh-clone count for this tree and the spawn baseline is unchanged: not compared"]


def _newest_run(rows: Sequence[dict], seen: set) -> Optional[str]:
    """The newest run id in `rows` that is not in `seen`."""
    fresh = [r["run_id"] for r in rows if r.get("kind") == "run" and r["run_id"] not in seen]
    return fresh[-1] if fresh else None


def _latest_counts(rows: Sequence[dict], label: str) -> Counts:
    """Per-unit spawns of the newest `label` run: the primary side of a refresh's failure line."""
    run_id = _newest_run([r for r in rows if r.get("label") == label], set())
    return {str(r["unit"]): int(r.get("spawns") or 0) for r in rows
            if r.get("run_id") == run_id and r.get("kind") == "unit"}


def _gate_in(clone: Path, gate: Sequence[str]) -> int:
    """The gate in `clone` through the evidence helper, so its units and spawns land in the ledger."""
    argv = [sys.executable, str(LIB / "gate_evidence.py"), "run", "--label", CLONE_LABEL, "--units",
            "--repo", str(clone), "--", *weekly_burst.command(clone, list(gate))]
    print(f"▶ refresh: the gate in a fresh clone of HEAD ({' '.join(gate)})", flush=True)
    # subprocess-timeout-exempt: a full gate run in the foreground; its length is the caller's to bound
    return subprocess.run(argv, cwd=str(clone), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                          check=False).returncode


def refresh(repo: Path, allow_additions: bool, gate: Sequence[str] = GATE,
            records: Optional[Path] = None) -> int:
    status = run_git(["-C", str(repo), "status", "--porcelain"], timeout=GIT_TIMEOUT_S)
    if status.returncode != 0 or status.stdout.strip():
        print("refresh: commit first -- the fresh clone sees HEAD only, so a dirty tree would be measured wrong")
        return 2
    tvr = _ratchet()
    cfg = tvr.load_config(repo)
    if cfg is None:
        print("refresh: the test-value ratchet is not enabled in .fleet.toml")
        return 2
    path = _baseline_file(repo)
    baseline = tvr.parse_baseline(path.read_text(encoding="utf-8")) if path.exists() else None
    seen = {r["run_id"] for r in ledger.load(label=CLONE_LABEL) if r.get("kind") == "run"}
    work = Path(tempfile.mkdtemp(prefix="clone_baseline_"))
    try:
        clone = weekly_burst.fresh_clone(repo, work)
        if clone is None:
            print("refresh: NOT CONFIRMED -- the fresh clone could not be made")
            return 3
        code = _gate_in(clone, gate)
    finally:
        shutil.rmtree(work, onexc=weekly_burst._make_writable_and_retry)
    rows = ledger.load(label=CLONE_LABEL)
    run_id = _newest_run(rows, seen)
    if run_id is None:
        print(f"refresh: NOT CONFIRMED -- the clone's gate (exit {code}) recorded no unit in the ledger")
        return 3
    unit_rows = [r for r in rows if r.get("run_id") == run_id and r.get("kind") == "unit"]
    clone_counts = {str(r["unit"]): int(r.get("spawns") or 0) for r in unit_rows}
    clone_tree = unit_rows[0].get("wtree") if unit_rows else None
    # The clone run alone, relabelled, is the capture window for the clone half of the entries.
    as_gate = [{**r, "label": cfg.label} for r in rows if r.get("run_id") == run_id]
    full = ledger.load()
    fixes = tvr.fix_marks(repo)
    try:
        primary, notes = tvr.update_baseline(baseline, full, cfg, allow_additions, fixes)
        cloned, _ = tvr.update_baseline(baseline, as_gate, cfg, allow_additions, fixes)
    except tvr.ConfigError as exc:
        print(f"refresh: {exc}")
        return 3
    units = combine(primary["units"], cloned["units"])
    over = over_entry(clone_counts, _latest_counts(full, cfg.label), units)
    if over:
        tree, _ = gate_evidence.tree_hash(repo)
        if tree:
            save_record(tree, clone_tree, clone_counts, records)
        print("refresh: FAIL -- the baseline is unchanged:\n  " + "\n  ".join(over))
        return 1
    path.write_text(json.dumps({**primary, "units": units}, indent=2) + "\n", encoding="utf-8")
    tree, reason = gate_evidence.tree_hash(repo)
    if not tree:
        print(f"refresh: NOT CONFIRMED -- the baseline was written but the tree could not be hashed ({reason})")
        return 3
    save_record(tree, clone_tree, clone_counts, records)
    print("\n".join(notes + [f"refresh: {len(units)} units from {len(clone_counts)} fresh-clone counts; "
                             f"commit {path.relative_to(repo).as_posix()}"]))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Spawn-budget baselines measured in a fresh clone.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ref = sub.add_parser("refresh", help="re-take the spawn baselines from a fresh clone of HEAD")
    ref.add_argument("--allow-additions", action="store_true", help="record units the baseline has no entry for")
    ref.add_argument("--repo", type=Path, default=REPO)
    args = parser.parse_args(argv)
    return refresh(args.repo.resolve(), args.allow_additions)


if __name__ == "__main__":
    sys.exit(main())
