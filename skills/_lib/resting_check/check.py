"""Print the deterministic half of the four-question resting-state check for one branch.

  check.py [repo-path] [--base REF]

Lines, each one fact (docs/skills/resting-check.md reads them):
  RESTING_BASE=<sha>                         the merge-base the diff was taken against
  RESTING_Q4=yes|no|unknown [reason=<text>]  a vendored file edited in place
  VENDORED_EDIT=<path> component=<key>       one per such file
  REVENDOR=<key>                             a vendored dest changed along with its sha: a re-vendor
  RESTING_Q2_HINTS=<n>|unknown [reason=...]  then MIRROR_HINT=<code path> doc=<markdown file> per hint
  RESTING_Q3_HINTS=<n>|unknown [reason=...]  then DUP_NAME=<name> new=<path> existing=<path:line> per hint

Questions 1 to 3 stay the model's to answer; the hints say where to look. Exit 0, or 3 when any
part could not be established -- unknown is never folded into `no` or `0`. stdlib only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402

from resting_check import branch_diff, checks  # noqa: E402


def report(repo: Path, base: Optional[str] = None) -> "tuple[List[str], bool]":
    """``(lines, complete)``; `complete` is False when any part is unknown."""
    diff = branch_diff.read(repo, base)
    if isinstance(diff, str):
        return [f"RESTING_Q4=unknown reason={diff}", f"RESTING_Q2_HINTS=unknown reason={diff}",
                f"RESTING_Q3_HINTS=unknown reason={diff}"], False
    lines = [f"RESTING_BASE={diff.base}"]
    complete = True
    vendored = checks.vendored_edits(repo, diff)
    if isinstance(vendored, str):
        lines.append(f"RESTING_Q4=unknown reason={vendored}")
        complete = False
    else:
        lines.append(f"RESTING_Q4={'yes' if vendored.edits else 'no'}")
        lines += [f"VENDORED_EDIT={path} component={key}" for path, key in vendored.edits]
        lines += [f"REVENDOR={key}" for key in vendored.revendored]
    mirrors = checks.mirror_hints(repo, diff)
    if isinstance(mirrors, str):
        lines.append(f"RESTING_Q2_HINTS=unknown reason={mirrors}")
        complete = False
    else:
        lines.append(f"RESTING_Q2_HINTS={len(mirrors)}")
        lines += [f"MIRROR_HINT={code} doc={doc}" for code, doc in mirrors]
    dups = checks.dup_names(repo, diff)
    if isinstance(dups, str):
        lines.append(f"RESTING_Q3_HINTS=unknown reason={dups}")
        complete = False
    else:
        lines.append(f"RESTING_Q3_HINTS={len(dups)}")
        lines += [f"DUP_NAME={name} new={new} existing={old}" for name, new, old in dups]
    return lines, complete


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("repo", nargs="?", default=".", type=Path)
    parser.add_argument("--base", default=None, help="ref to diff against (default: the default branch)")
    args = parser.parse_args(argv)
    lines, complete = report(args.repo.resolve(), args.base)
    print("\n".join(lines))
    return 0 if complete else 3


if __name__ == "__main__":
    raise SystemExit(main())
