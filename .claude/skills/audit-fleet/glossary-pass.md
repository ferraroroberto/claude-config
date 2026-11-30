# Glossary pass — one repo

`/audit-fleet` step 3b hands one sub-agent one repo: its name, path, glossary path and fleet glossary path. The glossary ratchet already catches avoided words and format. This pass reads for what it cannot.

**You propose, the owner decides.** Never edit, commit or push anything in the repo — least of all a glossary or a file under `.ratchets/`. The one write is the repo's `glossary-drift` issue. `/audit-fleet` checks the glossaries and the glossary baseline afterwards and names a repo where one changed.

## Read

1. Both glossary files, whole.
2. Search each term and its spellings with `git grep -n -i` (every casing and separator; never `grep -r` or `find`), in this order: `README.md` and `docs/`, UI strings (templates, pages, view code), then identifiers. Skip the glossaries, `.ratchets/` and vendored copies (`[vendored]` dests in `.fleet.toml`). Sample about ten uses per term; this is a sample, not an inventory.

## Findings

| Kind | A finding when | Proposed edit |
| --- | --- | --- |
| `misused` | a term is used for something other than its definition | the `_Avoid_` word or definition change that settles it, or the corrected wording at that line |
| `stale-definition` | a definition no longer matches the code | the new definition, one or two sentences |
| `near-synonym` | a word that is neither a term nor already under _Avoid_ names a defined thing in at least three places | the word to add under that term's `_Avoid_` |

A repo with no own terms is still read for the fleet terms. A fleet term's definition and `_Avoid_` list change only in project-scaffolding's `docs/fleet-glossary.md`; say so in the proposed edit. Propose only what the owner would plainly want to fix: ordinary English that happens to share a word with a term is not a finding.

## File

1. Fetch the existing issue and merge into it:
   `E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py get --repo <OWNER/REPO> --kind glossary-drift`
2. Merge with the re-verification tags of `skills/codebase-audit/reference.md` ("Step 8 — re-verification tags"): keep ticked items, tag what this pass did not find again, never tick.
3. Body, no hard wraps. The first paragraph, verbatim: `Proposed glossary edits for the owner to accept in a pull request. Nothing here changes a glossary or a baseline by itself, and a change to either needs the owner's yes before it merges.` Then one checklist item per finding, quoting the line verbatim (no backticks inside the quote):

   ``- [ ] **path/to/file.ext:42** — near-synonym of **Term**: what is wrong. Quote: `the verbatim line`. Proposed edit: …``

4. No findings and no existing issue: file nothing. Otherwise write the body to a repo-named temp file and upsert, which refuses a quote that is not in its file:
   `E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py upsert --repo <OWNER/REPO> --kind glossary-drift --label glossary-drift --title "audit: glossary-drift findings" --body-file <tmpfile> --verify-quotes <repo path>`

## Report

End with exactly one line, `<N>` being the unticked items now in the issue:

`Glossary: <repo>=<N>@<issue url>`, or `Glossary: <repo>=0` when there are none.

A pass that could not finish reports `Glossary: <repo> failed (<reason>)`, never `=0`.
