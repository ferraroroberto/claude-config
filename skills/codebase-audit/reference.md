# codebase-audit — step reference

Loaded on demand from the `/codebase-audit` skill (`SKILL.md`, steps 2, 3a, 5a, 7, 8, 10 and 11). "Hard rules" and step numbers refer to that file.

## Step 2 — the ledger issue

The ledger lives in **one issue per repo** — title `codebase-audit ledger`,
label `audit-meta`, `--assignee @me`, never closed, with a hidden identity
marker and a machine-readable `<!-- audit-ledger -->` block (`last-audited-sha`,
`last-audited-at`, `rubric-sha` — sha256 of the project CLAUDE.md **alone**;
the global `~/.claude/CLAUDE.md` is deliberately excluded so an edit to that
shared file never busts every repo's cache at once). `evaluate_repo` computes
and compares all of this internally.

## Step 3a — gate-enforced buckets and checks

`skills/_lib/gate_coverage/enforced.py <repo>` reads the repo's enabled ratchets
from `origin/<default>` and prints a `GATE=<repo>|state=…` header, then:

- one `gate-enforced-bucket: <bucket> (<ratchet>) skip it whole` line per bucket
  a ratchet owns: duplication (`static_ratchet`), stale (`dead_code_ratchet`),
  maintainability (`structure_ratchet`) and glossary (`glossary_ratchet`).
  Re-reading these turned up new findings every run without converging.
- one `gate-enforced: <bucket>: <check> (<ratchet>, <N> baselined)` line per
  check a ratchet already fails at ship time (a duplicate block, an unused
  import, a dead doc reference, a convention rule, …). The rest of that bucket
  is still read.

Baselined debt is burned down by issues, not by this audit. `state=unknown` (an
unreadable `.fleet.toml`, baseline or vendored ratchet) or `not_adopted` claims
nothing, so every bucket and check is scanned. A kind of finding in a bucket whose
ratchet the repo has not enabled is a natural proposal: enable it. The lines go
verbatim into step 11's report.

## Step 5a — dead-code leads (fleet-config#1527)

`skills/_lib/dead_code/dead_code_leads.py leads <repo> --ruff` prints one JSON verdict:
`state` (`ok` | `not-applicable` | `skipped` | `not-confirmed`), `reason`, `gate`, `hits[]` (`file`,
`line`, `kind`, `name`, `test_only`) and a `ruff` block. It runs vulture at floor
60, because vulture scores an unused function, class, method or property at
exactly 60 (imports 90, arguments 100) and a floor of 80 finds none of them. It
keeps only those four kinds, so the ratchet and ruff never double-report. It
drops dunders, `do_*`/`handle_*`/`visit_*`/`on_*` overrides, `log_message`,
anything in a test file, framework-decorated handlers (`@app.*`, `@router.*`,
`@pytest.fixture`, …) and whatever the repo's own `[tool.vulture]` table or
tracked `vulture_whitelist.py` lists. `test_only` marks a symbol only a test
calls. `--ruff` adds F401/F841 leads and is skipped under an enabled
`[static_ratchet]`; the vulture pass is `skipped` under an enabled
`[dead_code_ratchet]`. Both read the gate from `origin/<default>` through
`gate_coverage/enforced.py`; `gate.state` `unknown` runs both passes.

**Confirm each lead** before it is evidence:

1. `dead_code_leads.py refs <repo> NAME...` counts whole-word occurrences over
   every tracked text file (code, `.bat`/`.ps1`, `jobs.json`, `settings.json`,
   `projects.toml`, docs), skipping the `def`/`class` line. `refs` > 0 means
   read the locations before calling it dead; 0 means dead unless a class below
   applies.
2. Rule out what a name search cannot see: route handlers and CLI commands
   registered by decorator, pytest fixtures and hooks, `__all__` re-exports,
   hook or plugin modules loaded by name, entry points in launchers or config
   under a different spelling, `getattr` or string dispatch built from parts.
3. Only then note it, citing the proof on the finding line:
   ``- [ ] **path.py:12** — dead function `name`. Quote: `def name(x):`. Refs: 0 across 214 files.``
   `Quote:` is checked by `audit_quote.py` as for any finding. A symbol with
   `test_only: true` is its own finding: `Refs: only tests/test_x.py:9`,
   because green tests around an uncalled function are false confidence.

A lead alone is never evidence. Count the leads (`hit_count` plus ruff hits) and
the confirmed ones for step 11's `dead-code leads:` line. A `not-confirmed` state
(vulture missing or crashed, unparseable output, an unreadable file list or
tracked file) is printed as such. `not-applicable` means the repo tracks no
Python; `skipped` is printed as `gate-enforced (dead_code_ratchet)`.

## Step 7 — quote-check statuses

Every finding line prints `VERIFIED`, `MISMATCH`, `NO_QUOTE` or `UNREADABLE`.
**Only `VERIFIED` findings are evidence**; list every other one in step 11's
report as `unverified: <file>:<line> (<status>)`. A `file:line` can be
hallucinated and still look valid; a quote that exists in the file can't — that
matters most in the unattended `/audit-fleet` run, where nobody reads the
evidence before a proposal is filed.

## Step 8 — the proposal file

```json
{"proposals": [
  {"name": "history-prose-in-comments", "kind": "claude-md-drift", "verdict": "check",
   "enforcer": "comment ratchet", "matches": "comments saying 'used to' or 'formerly'",
   "false_positives": "'a key used to sign'", "owner_repo": "project-scaffolding",
   "evidence": [{"repo": "app-launcher", "at": "src/a.py:12"}]},
  {"name": "overlong-helper-doc", "kind": "slop", "verdict": "taste",
   "reason": "whether a docstring earns its length needs judgment",
   "evidence": [{"repo": "app-launcher", "at": "src/b.py:3"}]}
]}
```

`name` is kebab-case and stable: it is the proposal's identity across runs.
`owner_repo` is where a one-repo check would live (default: the evidence repo).
The helper rejects an entry with a missing field or no evidence and says why.

## Step 10 — the ledger write

One command does the whole write: it composes the `<!-- audit-ledger -->` block
(sha, today's date, and the `rubric-sha`), creates, edits or collapses strays and
ensures the `audit-meta` label.

Two things not to do by hand, both of which have already cost real audits:

- **Don't write the marker.** Hand-authoring drifts to an *open* comment block
  (`<!-- audit-ledger` … `-->`) the step-2 gate cannot read, buying a full Opus
  whole-repo audit every run (fleet-config#566). The parser reads both forms and
  the helper normalizes back to the closed one, but the tool owns the delimiter.
- **Don't record `HEAD`.** The helper records the repo's **default-branch**
  commit, re-confirmed reachable from that branch. An audit off a feature branch
  (or in a worktree) recording the checkout tip writes a commit the fleet's
  squash-merge + delete-branch pipeline is *guaranteed* to destroy;
  `rev-list <sha>..HEAD` then fails and the repo drops out of every later sweep
  (fleet-config#567).

A non-zero exit means it could not verify a commit or read what it was asked to
write — leave the ledger unchanged. A stale-but-valid baseline costs one wider
audit next run; a poisoned one costs every audit.

## Step 11 — final report shape

```
/codebase-audit summary — <repo>  (scope: <whole repo | path>)  [dry run]

  gate: <adopted | not_adopted | unknown (<reason>) — every check scanned>
    gate-enforced-bucket: <bucket> (<ratchet>)           (step 3a, verbatim)
    gate-enforced: <bucket>: <check> (<ratchet>, <N> baselined)

  <the step-9 "Rule proposals:" section, verbatim>
  <its RULE_PROPOSALS= line>          (with --proposals: "proposals written to <file>: <N>")

  verified findings: <count>
  security (self-healed):  1  — PR merged, private alert sent; or "escalated" / "none" / "<N> held, dry run"

  dead-code leads: <H> hits, <C> confirmed   (or "not confirmed (<reason>)" / "not applicable" / "gate-enforced (dead_code_ratchet)")

  skipped as duplicates:
    - <file>:<line> — dupe of #<N>

  unverified (the quote check did not return VERIFIED):
    - <file>:<line> (MISMATCH | NO_QUOTE | UNREADABLE)

  files inspected: <count>   (prioritization: <none | recent + entry points | …>)

  promotion candidates spotted:    (omit the block entirely if none)
    - asset:      <repo-relative path / module> — <one-line capability>
    - convention: <convention> — generalizable because <…>
```

The security line is a count + disposition only — no finding detail ever appears
in this report, an issue or a commit. `/audit-fleet` copies the `dead-code leads:`
line into its per-repo digest entry and reads the `promotion candidates spotted:`
block for the practices ledger.

## Bucket recurrence on issues still open (fleet-config#1513)

Bucket issues filed before the audits stopped filing may carry
`<!-- audit-recurrence: state=recurring … -->`. A cleanup PR for one declares, in
a commit body, `Structural-check: <repo-relative path of the test/lint/ratchet>`
or `Structural-check: not encodable: <why, at least 8 words>`.
`audit_issue.py structural-gate --repo-path <tree> --base origin/<default>
--issue-body-file <f>` checks it: `STRUCTURAL=pass|fail|n/a|unknown`.
