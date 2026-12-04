"""The four-question resting-state check a branch answers before it is handed back or shipped.

`check.py` runs the deterministic parts over the branch's diff against the merge-base with the
default branch: a vendored file edited in place (question 4), docs naming a changed code file
that the diff left alone (question 2 hints) and added functions whose name is already defined
elsewhere (question 3 hints). `/issue-start`, `/issue-finish` and `/issue-yolo` call it, and
`pr_body/check.py` re-runs question 4 against the PR's `**Resting check:**` line. The questions
and how to answer them: docs/skills/resting-check.md. stdlib + the shared git wrapper only.
"""
