"""The `/audit-fleet` glossary pass: which repos it reads, and what the digest records.

The glossary ratchet checks words. A term used in the wrong sense, a definition
the code left behind and a spreading synonym need a reader, so a sub-agent reads
each due repo (`.claude/skills/audit-fleet/glossary-pass.md`). The two ends of
that pass are decided here, without a model:

`plan` (inside the fleet sweep) reads each repo from `origin/<default>`. A repo is
`not_adopted` when its `[glossary_ratchet]` is not enabled or it has no
`GLOSSARY.md`, `unknown` when that cannot be established, and otherwise `due`
unless neither its default branch nor either glossary moved since its last pass
(`unchanged`), or the sweep could not sync it (`blocked`).

`report` (after the sub-agents) returns the digest lines and the state to store in
the digest-state issue under `glossary:<repo>:` keys. A due repo with no result is
`not run`, never `clean`, and keeps its earlier state so it stays due. Proposals
count only with the issue that holds them. A glossary or its baseline that changed in
a due checkout during the run is named, since the pass only proposes.

CLI: `audit_pass.py report --sweep <sweep.json> [--result <repo>=<N>[@<issue-url>]]...`
prints `{"lines", "state_lines", "edited"}`; exit 0, 1 when `edited` is non-empty,
2 when the sweep or a result cannot be read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402
from gate_coverage import reader as gate_reader  # noqa: E402
from structure_debt.baseline import Unknown, read_ref_file  # noqa: E402

from glossary_check.cli import gr  # noqa: E402

STATE_PREFIX = "glossary:"
LAST_RUN_KEY = "glossary-last-run-at"
STATE_LINE = re.compile(r"^glossary:(?P<name>[^:\s]+):\s*(?P<rest>.*?)\s*$")
READING = re.compile(r"head=(?P<head>\w+) terms=(?P<terms>\w+) findings=(?P<findings>\d+)")
RESULT = re.compile(r"(?P<repo>[^=\s]+)=(?P<count>\d+)(?:@(?P<url>https://\S+))?")


def read_repo(repo_path: str, gate_read: Optional[dict] = None) -> dict:
    """`{"state": "adopted"|"not_adopted"|"unknown", ...}` for one repo, from its default branch.

    `gate_read` is the sweep's `gate_reader.read_repo` of the same repo, whose `ref` and
    `.fleet.toml` text are reused; without it the repo is read here.
    """
    repo = Path(repo_path)
    base = gate_read if gate_read is not None else gate_reader.read_repo(repo_path)
    if base["state"] == "unknown":
        return {"state": "unknown", "reason": base["reason"]}
    ref, toml = base["ref"], base["toml"]
    try:
        config = gr.parse_config(toml.lstrip("\ufeff")) if toml else None
        if config is None:
            return {"state": "not_adopted"}
        own = read_ref_file(repo, ref, config.glossary)
        if own is None:
            return {"state": "not_adopted"}
        fleet = read_ref_file(repo, ref, config.fleet_glossary)
        if fleet is None:
            return {"state": "unknown", "reason": f"the fleet glossary {config.fleet_glossary} is missing"}
        revs = git_run.run_git(["-C", repo_path, "rev-parse", ref, "HEAD"])
        if revs.returncode != 0:
            return {"state": "unknown", "reason": f"git rev-parse {ref} HEAD failed"}
        head, local_head = revs.stdout.split()
        return {
            "state": "adopted", "head": head, "local_head": local_head,
            "terms": hashlib.sha256(f"{fleet}\0{own}".encode("utf-8")).hexdigest()[:12],
            "glossary": config.glossary, "fleet_glossary": config.fleet_glossary, "baseline": config.baseline,
        }
    except (Unknown, gr.ConfigError, tomllib.TOMLDecodeError) as exc:
        return {"state": "unknown", "reason": str(exc)}


def parse_state(body: str) -> dict[str, str]:
    """`{repo: stored text}` for every `glossary:<repo>:` line of the digest-state body."""
    found = (STATE_LINE.match(line.strip()) for line in body.splitlines())
    return {m["name"]: m["rest"] for m in found if m}


def plan(entries: list[dict], prior_body: Optional[str], blocked: dict[str, str], today: str) -> dict:
    """`{"date", "entries", "due"}` for `entries` (one `read_repo` result plus `repo` and `path` each).

    `prior_body` is the digest-state issue body (`""` when there is none, `None` when it could
    not be read, which leaves every adopted repo due). `blocked` names the repos the sweep
    could not sync, with its reason.
    """
    prior = parse_state(prior_body or "")
    planned: list[dict] = []
    for entry in sorted(entries, key=lambda e: e["repo"]):
        row = {**entry, "prior": prior.get(entry["repo"]), "status": entry["state"]}
        if entry["state"] == "adopted":
            last = READING.fullmatch(row["prior"] or "")
            if last and last["head"] == entry["head"] and last["terms"] == entry["terms"]:
                row.update(status="unchanged", findings=int(last["findings"]))
            elif entry["repo"] in blocked:
                row.update(status="blocked", reason=blocked[entry["repo"]])
            else:
                row["status"] = "due"
        planned.append(row)
    due = [{k: row[k] for k in ("repo", "path", "glossary", "fleet_glossary")}
           for row in planned if row["status"] == "due"]
    return {"date": today, "entries": planned, "due": due}


def changed_files(entry: dict) -> Optional[list[str]]:
    """The glossaries and glossary baseline that differ from the commit the sweep saw; None when git cannot say."""
    paths = [entry["glossary"], entry["fleet_glossary"], entry["baseline"]]
    diff = git_run.run_git(["-C", entry["path"], "diff", "--name-only", entry["local_head"], "--", *paths])
    if diff.returncode != 0:
        return None
    return [line for line in diff.stdout.splitlines() if line.strip()]


def report(section: dict, results: dict[str, tuple[int, str]]) -> dict:
    """The digest lines, state lines and edited repos once the due repos have been read.

    `results` maps a due repo to `(open proposals, issue url)`. Raises `ValueError` for a
    result naming a repo that was not due.
    """
    due = {row["repo"] for row in section["due"]}
    stray = sorted(set(results) - due)
    if stray:
        raise ValueError(f"result for a repo that was not due: {', '.join(stray)}")
    lines: list[str] = []
    state_lines = [f"{LAST_RUN_KEY}: {section['date']}"]
    edited: list[str] = []
    count = dict.fromkeys(("read", "proposals", "unchanged", "not adopted", "not run", "unknown"), 0)
    for entry in section["entries"]:
        name, status, kept = entry["repo"], entry["status"], entry["prior"] or "not run"
        if status == "not_adopted":
            tally, text, stored = "not adopted", "not adopted", "not adopted"
        elif status == "unknown":
            tally, text, stored = "unknown", f"unknown ({entry['reason']})", "unknown"
        elif status == "unchanged":
            tally, stored = "unchanged", kept
            text = f"unchanged since its last pass ({entry['findings']} proposals then)"
        elif status == "blocked":
            tally, text, stored = "not run", f"not run ({entry['reason']})", kept
        else:
            changed = changed_files(entry)
            if changed:
                edited.append(name)
                tally, stored = "unknown", kept
                text = f"CHECK: glossary or baseline changed during the run: {', '.join(changed)}"
            elif changed is None:
                tally, text, stored = "unknown", "unknown (glossary files could not be checked after the pass)", kept
            elif name not in results:
                tally, text, stored = "not run", "not run (the pass returned no result)", kept
            else:
                found, url = results[name]
                count["proposals"] += found
                tally, text = "read", f"{found} proposals ({url})" if found else "clean"
                stored = f"head={entry['head']} terms={entry['terms']} findings={found}"
        count[tally] += 1
        lines.append(f"- {name}  {text}")
        state_lines.append(f"{STATE_PREFIX}{name}: {stored}")
    lines.append(
        f"- fleet total: {count['read']} read ({count['proposals']} proposals), {count['unchanged']} unchanged, "
        f"{count['not adopted']} not adopted, {count['not run']} not run, {count['unknown']} unknown"
    )
    return {"lines": lines, "state_lines": state_lines, "edited": edited}


def parse_results(raw: list[str]) -> dict[str, tuple[int, str]]:
    """`<repo>=<N>[@<url>]` arguments. Raises `ValueError` when one is malformed or proposals have no issue."""
    results: dict[str, tuple[int, str]] = {}
    for item in raw:
        m = RESULT.fullmatch(item)
        if not m:
            raise ValueError(f"result is not <repo>=<N>[@<issue-url>]: {item}")
        if int(m["count"]) and not m["url"]:
            raise ValueError(f"{m['repo']} has proposals and no issue url: file them first")
        results[m["repo"]] = (int(m["count"]), m["url"] or "")
    return results


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="The audit-fleet glossary pass report.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("--sweep", type=Path, required=True, help="the fleet sweep's JSON result")
    rep.add_argument("--result", action="append", default=[], help="<repo>=<proposals>[@<issue-url>]")
    args = parser.parse_args(argv)
    try:
        section = json.loads(args.sweep.read_text(encoding="utf-8"))["glossary"]
        out = report(section, parse_results(args.result))
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
        print(f"GLOSSARY_PASS=unknown reason={type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 1 if out["edited"] else 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # real console streams are TextIOWrapper
    sys.exit(main())
