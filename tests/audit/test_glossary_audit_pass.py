"""Tests for skills/_lib/glossary_check/audit_pass.py and the sweep's glossary plan.

Throwaway git repos under a temp fleet root, each with an `origin/main` ref and
made-up glossary words, driven through `fleet_audit_scan.glossary_report` and the
report CLI. No network and no `gh`: the digest state is passed in.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/audit/test_glossary_audit_pass.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import audit_issue  # noqa: E402
import fleet_audit_scan as fas  # noqa: E402
import git_run  # noqa: E402
from fleet_core import fleet_repo_scan  # noqa: E402
from glossary_check import audit_pass  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402

_h = CheckHarness()
check = _h.check

ENABLED = "[glossary_ratchet]\nenabled = true\n"
FLEET = "**Sprocket**: A shared part.\n"
OWN = "**Widget pane**: The panel that shows one widget.\n"
URL = "https://github.com/ferraroroberto/app/issues/7"


def git(repo: Path, *args: str) -> None:
    git_run.run_git(["-C", str(repo), *args], check=True)


def commit(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def make(root: Path, name: str, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    repo = Path(shutil.move(init_repo(empty_commit=False), root / name))
    git(repo, "remote", "add", "origin", f"https://github.com/ferraroroberto/{name}.git")
    commit(repo, files)
    return repo


def sweep_plan(root: Path, state: str | None, gates: dict | None = None) -> dict:
    # The dormant list is machine-local (hooks/projects.toml); the temp fleet has none dormant.
    with mock.patch.object(fleet_repo_scan, "ignored_repos", return_value=frozenset()):
        return fas.glossary_report(str(root), None, gates or {}, lambda: state)


def statuses(section: dict) -> dict[str, str]:
    return {e["repo"]: e["status"] for e in section["entries"]}


def run_report(section: dict, tmp: Path, *args: str) -> tuple[int, dict]:
    sweep = tmp / "sweep.json"
    sweep.write_text(json.dumps({"glossary": section}), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = audit_pass.main(["report", "--sweep", str(sweep), *args])
    return code, json.loads(out.getvalue()) if out.getvalue() else {"error": err.getvalue()}


tmp = Path(tempfile.mkdtemp(prefix="glossary-pass-"))
try:
    root = tmp / "fleet"
    adopted = {".fleet.toml": ENABLED, "GLOSSARY.md": OWN, "docs/fleet-glossary.md": FLEET}
    app = make(root, "app", adopted)
    others = tmp / "others"
    make(others, "bare", {".fleet.toml": 'layer = "x"\n', "GLOSSARY.md": OWN})
    make(others, "wordless", {".fleet.toml": ENABLED, "docs/fleet-glossary.md": FLEET})
    make(others, "broken", {".fleet.toml": "[glossary_ratchet\n"})

    rest = sweep_plan(others, "")
    first = sweep_plan(root, "")
    check(statuses(rest) == {"bare": "not_adopted", "broken": "unknown", "wordless": "not_adopted"} and not rest["due"],
          f"only an enabled ratchet with a GLOSSARY.md is adopted, got {statuses(rest)}")
    check([d["repo"] for d in first["due"]] == ["app"], f"the adopted repo is due, got {first['due']}")

    code, out = run_report(first, tmp)
    lines = "\n".join(out["lines"])
    check(code == 0 and "- app  not run (the pass returned no result)" in lines,
          f"a due repo with no result is not run, got {out}")
    skipped = "\n".join(run_report(rest, tmp)[1]["lines"])
    check("- bare  not adopted" in skipped and "- broken  unknown (" in skipped and "clean" not in skipped + lines,
          f"an unadopted or unreadable repo is never clean, got {skipped}")
    check("glossary:app: not run" in out["state_lines"], f"no result records no reading, got {out['state_lines']}")
    check(statuses(sweep_plan(root, "\n".join(out["state_lines"])))["app"] == "due", "so it stays due")

    code, out = run_report(first, tmp, "--result", f"app=2@{URL}")
    check(code == 0 and f"- app  2 proposals ({URL})" in out["lines"], f"proposals name their issue, got {out}")
    state = "\n".join(out["state_lines"])
    second = sweep_plan(root, state)
    check(statuses(second)["app"] == "unchanged" and second["due"] == [],
          f"nothing moved since the pass, got {statuses(second)}")
    check("- app  unchanged since its last pass (2 proposals then)" in run_report(second, tmp)[1]["lines"],
          "an unchanged repo reports what it held, not clean")
    check(statuses(sweep_plan(root, None))["app"] == "due", "an unreadable previous state leaves it due")

    check(run_report(first, tmp, "--result", "app=2")[0] == 2, "proposals without an issue are refused")
    check(run_report(rest, tmp, "--result", "bare=0")[0] == 2, "a result for a repo that was not due is refused")

    commit(app, {"GLOSSARY.md": OWN + "\n**Cog**: A part.\n"})
    third = sweep_plan(root, state, {"skipped": [{"repo": "app", "reason": "dirty"}]})
    check(statuses(third)["app"] == "blocked" and third["due"] == [],
          f"a changed repo the gate could not sync is not read, got {statuses(third)}")
    code, out = run_report(third, tmp)
    check("- app  not run (dirty)" in out["lines"] and any(s.startswith("glossary:app: head=") for s in out["state_lines"]),
          f"and keeps its earlier reading, got {out}")

    fourth = sweep_plan(root, state)
    check(statuses(fourth)["app"] == "due", "a changed glossary makes the repo due again")
    (app / "GLOSSARY.md").write_text("**Cog**: Rewritten by the run.\n", encoding="utf-8")
    code, out = run_report(fourth, tmp, "--result", "app=0")
    check(code == 1 and out["edited"] == ["app"], f"an edited glossary fails the report, got {code} {out}")
    check(any("CHECK: glossary or baseline changed during the run: GLOSSARY.md" in ln for ln in out["lines"])
          and f"glossary:app: head={second['entries'][0]['head']}" in "\n".join(out["state_lines"]),
          f"it is named and the pass is not recorded, got {out}")

    git(app, "checkout", "-q", "--", "GLOSSARY.md")
    code, out = run_report(fourth, tmp, "--result", "app=0")
    check(code == 0 and "- app  clean" in out["lines"], f"a read repo with no proposals is clean, got {out}")

    check("glossary-drift" in audit_issue.KINDS and "glossary-drift" not in audit_issue.BUCKET_KINDS,
          "the proposals issue is managed, one per repo, and outside the cleanup buckets")
    check(audit_issue.title_matches("audit: glossary-drift findings", "glossary-drift"),
          "its stable title is adopted")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

_h.report_and_exit("test_glossary_audit_pass")
