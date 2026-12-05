---
name: codebase-audit
description: Audit a codebase's resting state against its CLAUDE.md and senior-dev standards and propose a deterministic gate rule for each kind of finding, or drop it as taste — never files cleanup issues; security gaps are self-healed via a redacted issue + auto-fix. E.g. "/codebase-audit", "/codebase-audit app/", "audit the codebase", "find duplication and stale code", "check the docs against its CLAUDE.md", "review the codebase for slop", "find security gaps".
---

# codebase-audit

**Goal:** Read the codebase (or a scoped subtree) as a senior perfectionist
developer would, and turn what is found into **rule proposals**: for each kind of
finding, either a concrete deterministic check, or "taste: drop".

**No cleanup issues.** A model-judged read finds something new every time it is
asked, so its findings never become a backlog: no per-repo bucket issue is created
or extended (`audit_issue.py upsert` refuses those kinds). Nothing is edited,
committed or restarted. The **sole** code-writing exception is a **security**
finding: self-healed in place (redacted issue + auto-fix), step 8b and its Hard
Rule, scoped to security only.

**The seven finding buckets.** Every non-security finding belongs to exactly one
of (security is not one of them — see step 8b):

1. **Duplication** — repeated logic, parallel implementations, copy-pasted
   blocks, two helpers doing the same thing under different names.
2. **Stale / dead code** — unused exports, orphaned files, references to
   things that were removed (dead-code leads: step 5a), outdated comments, half-finished implementations,
   `// removed` placeholders, dead feature flags.
3. **CLAUDE.md drift** — concrete violations of conventions stated in the
   global `~/.claude/CLAUDE.md` or the project's own `CLAUDE.md`. Cite the
   rule that was broken.
4. **Maintainability** — modularity, naming, structure, "slop": over-
   abstraction beyond what the task required, dead error handling for
   scenarios that can't happen, planning-doc clutter, comments that explain
   *what* instead of *why*, long files that should be split, identifiers that
   lie about what they hold. It also covers **unexplained magic constants**:
   a bare numeric literal that sets a timeout, retry count, cap, threshold,
   sleep or backoff, with neither a named constant nor an adjacent comment
   saying why that value. The next reader cannot tell a measured value from a
   guess, so nobody dares change it (the vendor's skill-authoring guide calls
   these "voodoo constants", fleet-config#1230). Example and counter-example:
   [not-a-finding.md](not-a-finding.md), Maintainability.
5. **Bugs** — actual correctness issues spotted while reading. Off-by-one,
   wrong default, race condition, missing await, wrong type, broken
   invariant. Only file what you'd bet money on — speculation goes nowhere.
6. **Documentation** — the content, structure, and coverage of `README.md`
   and `docs/`, judged as documentation. Three sub-checks: (a) **CLAUDE.md
   compliance** — the docs break a doc-discipline rule in the global or
   project `CLAUDE.md` (e.g. a dated `docs/YYYY-MM-DD-*.md` retrospective the
   doc-lifecycle rules forbid, hard-wrapped paragraphs in rendered markdown,
   `docs/` content that's a changelog rather than durable reference); (b)
   **stale / duplicated sections** — a section documents a removed feature,
   wrong command, or outdated config/port, or the same content is duplicated
   across `README` and `docs/` (or within one file) and has begun to diverge;
   (c) **missing crucial features** — a shipped, user-facing feature / command
   / config knob with no documentation a new reader could find. Cite the rule
   (sub-check a) or the feature + where it should be documented (sub-check c).

   **Boundary against buckets 1–3 (this is the part that goes wrong):**
   anything whose *subject* is `README.md` / `docs/` prose goes here, in bucket
   6 — including a doc that violates a CLAUDE.md doc rule, a duplicated doc
   section, or a stale doc section. `duplication`, `stale`, and
   `claude-md-drift` stay about **code/config/workflow**. Don't double-file a
   doc problem into both a code bucket and this one.
7. **Slop** — AI-generated *bloat*: code whose sheer volume doesn't earn its
   keep. Redundant scaffolding, a 40-line implementation of a 5-line idea,
   unused generality (a config knob / parameter / abstraction layer nothing
   exercises), belt-and-suspenders defensive handling for inputs that can't
   occur, verbose boilerplate a stdlib one-liner replaces. **The bucket-4
   boundary (the two blur):** bucket 4 asks *"is this code well structured?"*
   (naming, modularity, a god-module); bucket 7 asks *"did this much code need
   to exist at all?"* A finding that would shrink the line count with no loss
   of behavior is slop (7); one that would reorganize the same lines is
   maintainability (4). Both apply → file once, in whichever is the dominant
   fix. AI-assisted work on this fleet steadily accretes lines — be actively
   critical of volume, not just structure.

The buckets organize the reading and the evidence; they are not issues. A
**security** finding is *not* one of these seven — it never appears in a note,
a proposal or a report; it takes the self-heal path in step 8b.

## Arguments

- No argument → audit the whole repository from its root.
- A path (relative to repo root or absolute) → scope the audit to that subtree.
  The rubric (CLAUDE.md) is still read whole.
- `--dry-run` → write nothing to GitHub or the repo: no proposal issue, no ledger,
  no security heal. Temp and proposal files are still written.
- `--proposals <file>` → report only: write the proposals to `<file>` and file
  none (`/audit-fleet` merges them across repos and files once).
- Anything else → say what is accepted and stop.

## Steps

Run in order. Stop on any hard failure.

### 1. Pre-flight

In parallel:
- `git rev-parse --is-inside-work-tree` — must print `true`, else stop:
  "Not inside a git repository."
- `git rev-parse --show-toplevel` — capture the repo root.
- `gh repo view --json nameWithOwner -q .nameWithOwner` — confirm a GitHub
  remote is reachable, capture `OWNER/REPO`. If this fails, stop:
  "No GitHub remote — this skill files rule proposals, can't run without one."

If a scope path was passed, resolve it against the repo root and verify it
exists. If not, stop with a one-line error.

### 2. Ledger gate — skip if nothing changed

**Whole-repo, non-dry runs only.** With a scope path or `--dry-run`, skip this
step *and* step 10: the ledger tracks whole-repo audits, and the gate call itself
can write it.

Before reading a single source file, check whether the repo changed since the
last audit — **one deterministic Python call, not LLM judgment**
(`skills/_lib/audit_issue.py`'s `evaluate_repo`, the single implementation
this skill and `/audit-fleet` share):

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py gate --repo <OWNER/REPO> --repo-path <repo-root-from-step-1>
```

It prints `{"decision": "SKIP"|"AUDIT"|"SKIP_SELF_FIX"|"SKIP_BELOW_THRESHOLD", "reason": ..., ...}`.
The ledger is one `audit-meta` issue per repo, never closed. Its layout and what `evaluate_repo` compares are in [reference.md](reference.md), step 2 ledger issue.

Branch on the decision:

- **`SKIP`** — nothing changed. Stop immediately:
  `No changes since last audit (<short-sha> on <date>) — skipped.` Read no
  files, file nothing.
- **`SKIP_SELF_FIX`** — every commit since the last audit closes only this
  repo's own audit-managed findings (`evaluate_repo`/`audit_only_churn`). The
  gate call has **already advanced the ledger** and posted the
  `<!-- audit-self-fix -->` comment. Stop immediately:
  `Skipped — commits since last audit only close this repo's own audit
  findings (#N, #M); ledger advanced, no organic change.`
- **`SKIP_BELOW_THRESHOLD`** — organic commits exist, but their weighted-LOC
  significance (`audit_issue.py`'s `PR_TYPE_WEIGHTS`) hasn't crossed
  `DEFAULT_SIGNIFICANCE_THRESHOLD` (1000). The ledger is **not** advanced, so
  it keeps accumulating across runs. Stop immediately: `Skipped — organic change since last audit is
  below the significance threshold (<significance>/<threshold> weighted
  lines); accumulating, not yet audited.` Read no files, file nothing.
- **`AUDIT`** — continue to step 3.

### 3. Load the rubric

Read both CLAUDE.md files in full:
- Global: `~/.claude/CLAUDE.md` (or `$env:USERPROFILE/.claude/CLAUDE.md` on
  Windows). If absent, note it and continue without a global rubric.
- Project: `<repo-root>/CLAUDE.md`. If absent, note it and continue — the
  audit still runs, just without project-specific drift checks.

Extract the **specific, checkable rules** from each (e.g. "no AI-attribution
trailer", "tests must hit a real database", "use `.venv` not `venv`",
"forward slashes in `settings.json` commands"). These are the inputs to
bucket 3.

**3a. Gate-enforced buckets and checks.** Run `E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/gate_coverage/enforced.py <repo-root>`.
A `gate-enforced-bucket:` line means the ratchet owns that bucket: **skip the whole
bucket** and report it as gate-enforced. **Do not look for** any check printed as
`gate-enforced:` either — the repo's gate fails it at ship time; the rest of that
bucket is still read. `state=unknown` claims nothing: scan everything. Details:
[reference.md](reference.md), step 3a.

### 4. Inventory the files to read

`git ls-files` (or `git ls-files <scope-path>`) to get the tracked-file list.
This automatically respects `.gitignore`. Search tracked files only: `git grep` per repo, never `grep -r`/`find` from `E:/automation` or a repo root — worktrees, `node_modules` and `.venv` are walked before any filter, and a leftover search turns a delivered unattended run into exit 118.

Filter to source files worth reading — typically: `.py`, `.ts`, `.tsx`,
`.js`, `.jsx`, `.go`, `.rs`, `.ps1`, `.sh`, `.md` (only top-level docs like
`README.md`, `CLAUDE.md`, files in `docs/`), `.toml`, `.json` configs of
interest. Skip generated files, lockfiles, binary assets, `dist/`, `build/`,
test fixtures.

If the file list is large (>~150 files), prioritize:
- Entry points (`main.py`, `cli.py`, `app.py`, `index.ts`, `server.*`)
- Files modified most recently (`git log --pretty=format: --name-only --since="3 months ago" | sort -u`)
- Top-level modules of each package
- Anything `CLAUDE.md` calls out by name

State the prioritization in the final report so the user knows what was
inspected.

### 5. Read systematically and take notes by bucket

Read each file in the inventory, keeping a working list keyed by bucket. For
every finding capture:
- **Bucket** (one of the 7)
- **File:line** (or file range)
- **What's wrong** (one sentence, concrete)
- **Fix shape** (one sentence — what the patch would do, not the patch itself)
- For bucket 3 (CLAUDE.md drift): **which rule** was broken (quote it)
- For bucket 6 (documentation): **which sub-check** (CLAUDE.md compliance /
  stale-or-duplicated / missing feature) and the rule or feature it concerns

When you see the same pattern twice in two files, that's bucket 1
(duplication), not two separate bucket-4 findings.

**Security findings are captured on a *separate* private list — never in the
per-bucket notes and never in a proposal.** A security gap (an
injection sink, a hardcoded secret, a path-traversal, a missing-authz check, an
unsafe deserialization, credentials in a committed file, etc.) is held aside
for the self-heal path (step 8b). Record only what the fix agent needs —
file:line and the concrete gap; it never leaves this run as public text. Hold
it to the bug bar (would you bet money it's exploitable) — a false one wastes
an auto-fix cycle and, worse, an unnecessary public fix commit.

**Read `README.md` and `docs/` twice — once for context, once for bucket 6.**
Pass one mines them for code-side staleness leads (bucket 2). Pass two judges
them *as documentation* against bucket 6's three sub-checks: walk the shipped
user-facing surface seen in the code (commands, flags, ports, config keys,
entry points) and confirm the docs cover it, don't contradict it, and don't
repeat themselves. A feature with no mention in `README`/`docs` is the
canonical "missing crucial features" finding.

**Apply the materiality bar (see Hard rules) to every finding as you take
it.** When in doubt, leave it out — across all seven buckets. Bucket 5's bar is
"I'd bet money on this"; buckets 1–4 and 7: "a senior developer would agree this
is worth a future developer's time to fix." If you can imagine the user reading
the finding and going "...so?", drop it.

**Promotion candidates (a second lens on the same read — not a bucket).** Also
jot anything *worth preserving fleet-wide* — the inverse of a finding: (a) a
**fleet-worthy asset**, a hard-won reusable solution another repo would want to
copy, noting *where it lives*; (b) a **generalizable-convention candidate** that
ought to propagate up to `project-scaffolding` per the global CLAUDE.md rule.
Same materiality bar, even higher. These are **never issues and never a write to
another repo** — surfaced in the final report only (step 11), where
`/audit-fleet` collects them into the cross-fleet practices ledger. Most runs
have zero; that is fine.

### 5a. Dead-code leads (bucket 2 pre-pass)

Run in the foreground, whole repo (a scope path still scans every tracked file,
since a caller can sit anywhere):

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/dead_code/dead_code_leads.py leads <repo-root> --ruff
```

Its hits are **leads, not findings**: confirm each with `refs` per
[reference.md](reference.md), step 5a before it counts as `stale` evidence. Exit 3
or `state` `not-confirmed` is reported as `not confirmed (<reason>)` in step 11,
never as "no dead code". `state` `skipped` means the repo's `[dead_code_ratchet]`
owns these kinds (step 3a), reported as `gate-enforced (dead_code_ratchet)`.

### 6. Dedupe against existing open issues

```
gh issue list --state open --limit 200 --json number,title,body
```

A finding an open issue already tracks is not new evidence: drop it and record it
as "skipped: dupe of #N".

### 7. Verify every quote

Write the notes to a repo-scoped temp file, one line per finding in the shape
`- [ ] **<file>:<line>** — <what's wrong>. Quote: `<verbatim line(s)>`.` (one to
three lines copied from the file, joined with spaces, no backticks inside), then:

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_ledger/audit_quote.py check \
  --repo-path <repo root> --body-file <tmpfile>
```

Only `VERIFIED` findings are evidence. List every other one in step 11's report as
`unverified: <file>:<line> (<status>)`; statuses are in
[reference.md](reference.md), step 7 quote-check statuses.

### 8. Turn findings into rule proposals

Read the names already proposed, and reuse one whenever it covers the same kind of
finding — a new name for an old rule is how a proposal comes back every run:

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/rule_proposals/cli.py known --repo <repo-name>
```

Group the verified findings by **kind of defect**, not by bucket or file. Each
kind gets exactly one verdict:

- `check` — a deterministic check would catch it: name the ratchet or conventions
  rule it belongs in (`enforcer`), what it `matches` precisely enough to
  implement, and the `false_positives` to expect.
- `taste` — no check can decide it without judgment: give the `reason`. It is
  dropped, a one-off bug included.

Write `{"proposals": [...]}` to the `--proposals` file, or to a unique temp file
named `*.proposals.json`. `<repo-name>` and each evidence `repo` are the GitHub
repository name from step 1, never a checkout folder's name.
The entry shape is in [reference.md](reference.md), step 8. Names, matches and
false-positive text can end up in a public issue: describe the pattern, never
quote private content or name a person.

### 8b. Security findings — redacted issue + immediate self-heal

**Only runs when step 5 held aside one or more security findings.** No security
findings, or `--dry-run` → skip this entire step (a dry run reports the count
alone). This is the one place the skill writes code, scoped to security and gated
on the rules below.

When it runs, open [security-self-heal.md](security-self-heal.md) and follow its
six steps in order, **inline in your own agent context** — never a nested
background sub-agent, which gets no auto-resume wake-up and would silently stall
under `/audit-fleet`. It claims the repo with `worktree_claim.py acquire
<repo-root> --force-worktree` and works only in the printed `WORKTREE=`. No test
surface, or a red gate → escalate, never merge blind. Invariants: **Hard rules**.

### 9. File the proposals

Skip with `--proposals`, dry run or not. With `--dry-run` alone, add `--dry-run` (reads existing
proposals, prints what would be filed, writes nothing).

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/rule_proposals/cli.py file \
  --proposals <file>
```

It merges by name, routes each `check` to project-scaffolding (evidence in several
repos) or the owning repo, skips a name already proposed or ever closed, and opens
at most three new `rule-proposal` issues. Copy its section into the report. Exit 1
or 2 is reported with its output, never as filed.

### 10. Update the ledger

**Whole-repo, non-dry runs only.** It runs on every non-skipped path, a clean pass
included, so an unchanged repo is skipped next time.

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py ledger-write \
  --repo <OWNER/REPO> --repo-path <REPO_PATH>
```

**Never hand-author the ledger block, and never record the working checkout's
commit.** A non-zero exit → leave the ledger unchanged and say so in the report.
Why both broke real audits: [reference.md](reference.md), step 10.

### 11. Final report

Print one summary and stop — its exact shape is in [reference.md](reference.md),
step 11. The security line is a count + disposition only, never finding detail.

If nothing survived verification and dedupe, say so explicitly: `No actionable
findings. Codebase passes the audit.` — and stop.

## Hard rules

- **Never file a cleanup issue.** No bucket issue, no checklist, no hand-run
  `gh issue create`. The only issues a run may open are the helper's
  `rule-proposal` issues (step 9) and the step-8b redacted `security` one.
- **Materiality bar — applies to ALL SEVEN buckets.** Before noting a finding, ask:
  *"Would a senior, perfectionist developer agree this is worth a future
  developer's time?"* Hesitate more than a second → drop it. Bucket 5 (bugs):
  only what you'd bet money on. Bucket 6 (documentation): only *headline,
  user-facing* surfaces. Bucket 7 (slop): only bloat a senior dev would actually
  delete. A run with no proposals is a successful run.
- **A `check` must be implementable.** If the rule cannot be stated as something a
  script decides from the tree, it is `taste`.
- **Never edit files — except the security self-heal (step 8b)**, gated on its
  own rules (claim the repo, mandatory regression test, generic artifacts,
  auto-merge only on a green gate, escalate rather than merge blind).
- **Promotion candidates never become issues or foreign-repo writes.** They are
  the inverse of a finding (an asset to preserve, not rot to fix), surfaced in
  the final report only. Filing or cataloguing them is `/audit-fleet`'s job.
- **Security is self-healed, never publicly detailed (step 8b).** Invariants: a
  redacted issue (no class, file, line, or description); one branch fixing every
  gap in the repo; a mandatory regression test; generic commit/PR/test text;
  auto-merge only on a green gate including that test; a private
  `--kind security` review alert; escalation-not-blind-merge on any failure.
- **Citations or it didn't happen.** Every piece of evidence points at a real
  `file:line` whose quoted line `audit_quote.py` verified (step 7).
- **Don't audit `node_modules/`, `.venv/`, `dist/`, generated code, or
  vendored third-party trees.** `git ls-files` already excludes most of this.
- **Issues already open stay as they are.** `/cleanup-fleet` drains them; this
  skill never ticks, edits or closes one. A lane may close an audit issue
  (Roberto's standing authorization, 2026-09-12) only when **every** finding is
  proven already landed on `main` by directly reading the code at a named SHA,
  with that proof recorded per finding in the close comment.
- **No AI attribution** in an issue body or commit, and **no hard-wrapped**
  issue paragraphs (per global CLAUDE.md).

## What's NOT a finding

Concrete per-bucket anti-examples — a **no** and a **yes** for every bucket,
security included — live in [not-a-finding.md](not-a-finding.md); read it
before step 5's notes become findings. If a candidate finding looks like a
**no**, **drop it** — don't try to find a way to make it count. The pattern
across all seven: **scale and impact matter**. One-off cosmetic blemishes are
not findings. Systematic problems, structural rot, or concrete failure modes
are.

## Notes

- Read-only by design for the seven buckets. The project's CLAUDE.md is the
  bucket-3 rubric; no file, bucket 3 is empty.
- **Not a deep security audit, pentest or performance audit.** Security is
  limited to gaps that surface in a resting-state read (an obvious injection
  sink, a committed secret, a missing authz check), self-healed via step 8b,
  never filed publicly. `/security-review` is the diff-scoped reviewer.
- Step 2's four decisions are one Python function (`evaluate_repo`), never LLM
  judgment. The `audit-meta` ledger label keeps it out of `/issue-start`'s picker.
