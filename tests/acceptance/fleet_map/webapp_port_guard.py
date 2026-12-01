"""A repo whose `.fleet.toml` declares a `port` has the same `webapp_port` in the registry example.

Without that key the post-merge landing check cannot see the live server and
answers `PRIMARY=unknown` on every merge (fleet-config#2368). Only the tracked
`hooks/projects.toml.example` is read: the machine-local list never reaches a
fresh clone. Each repo's declaration comes from its committed default branch in
the checkout beside this one; a declaration that cannot be read is its own
state, never a pass.
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from acceptance.shared import REPO, _Checker
from acceptance.system_map_coverage import _repo_tables

sys.path.insert(0, str(REPO / "skills" / "_lib" / "fleet_core"))

import fleet_repo_scan  # noqa: E402
import git_run  # noqa: E402

OWN_REPO = "fleet-config"


class Unreadable(Exception):
    """Whether a repo declares a port could not be established."""


def _declaration_text(repo_dir: Path, own: bool) -> Optional[str]:
    """The repo's `.fleet.toml` text, or None when it has none.

    This repo is read from its working tree, so the change under test is judged.
    A sibling is read from its default branch; `ls-tree` separates "no such
    file" (empty, exit 0) from a git failure.
    """
    if own:
        path = repo_dir / ".fleet.toml"
        try:
            return path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError) as exc:
            raise Unreadable(str(exc)) from exc
    if not (repo_dir / ".git").exists():
        raise Unreadable("no checkout beside this one")
    ref = fleet_repo_scan.default_ref(repo_dir)
    if ref is None:
        raise Unreadable("no default branch to read")
    listed = git_run.run_git(["-C", str(repo_dir), "ls-tree", ref, "--", ".fleet.toml"])
    if listed.returncode != 0:
        raise Unreadable(f"git ls-tree {ref} exited {listed.returncode}")
    if not listed.stdout.strip():
        return None
    shown = git_run.run_git_bytes(["-C", str(repo_dir), "show", f"{ref}:.fleet.toml"])
    if shown.returncode != 0:
        raise Unreadable(f"git show {ref}:.fleet.toml exited {shown.returncode}")
    try:
        return shown.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Unreadable(str(exc)) from exc


def declared_port(repo_dir: Path, own: bool = False) -> Optional[int]:
    """The port the repo's `.fleet.toml` declares (`":8444"` or `8444`), or None."""
    text = _declaration_text(repo_dir, own)
    if text is None:
        return None
    try:
        port = tomllib.loads(text).get("port")
    except tomllib.TOMLDecodeError as exc:
        raise Unreadable(f".fleet.toml does not parse: {exc}") from exc
    if port is None:
        return None
    digits = str(port).removeprefix(":")
    if not digits.isdecimal():
        raise Unreadable(f"`port` is not a port number: {port!r}")
    return int(digits)


def port_findings(registry: dict, root: Path) -> Tuple[List[str], Dict[str, str], List[str]]:
    """`(problems, unknown, matched)` for every repo the registry declares.

    `root` holds the checkouts; `unknown` maps a repo to why it was not judged.
    """
    problems: List[str] = []
    unknown: Dict[str, str] = {}
    matched: List[str] = []
    for name in sorted(_repo_tables(registry)):
        own = name == OWN_REPO
        try:
            port = declared_port(REPO if own else root / name, own)
        except Unreadable as exc:
            unknown[name] = str(exc)
            continue
        if port is None:
            continue
        table = registry[name]
        found = table.get("webapp_port")
        if found != port:
            problems.append(f"{name}: .fleet.toml port {port}, webapp_port {found if found else 'missing'}")
        elif table.get("browser_scheme") not in ("http", "https"):
            problems.append(f"{name}: webapp_port {port} has no browser_scheme")
        else:
            matched.append(name)
    return problems, unknown, matched


def _fixture_cases(check: _Checker) -> None:
    """The verdicts against throwaway checkouts, one per state."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def checkout(name: str, declaration: Optional[str]) -> None:
            repo = root / name
            repo.mkdir()
            git_run.run_git(["-C", str(repo), "init", "-q", "-b", "main"])
            if declaration is not None:
                (repo / ".fleet.toml").write_text(declaration, encoding="utf-8")
                git_run.run_git(["-C", str(repo), "add", ".fleet.toml"])
            # An empty hooks path: a machine-wide commit hook would refuse the fixture author.
            git_run.run_git(["-C", str(repo), "-c", f"core.hooksPath={root / 'no-hooks'}", "-c", "user.name=gate",
                             "-c", "user.email=gate@example.invalid", "-c", "commit.gpgsign=false",
                             "commit", "-q", "--allow-empty", "-m", "fixture"])

        checkout("web", 'port = ":8123"\n')
        checkout("plain", None)
        checkout("broken", "port = \n")

        def judge(name: str, **keys: object) -> Tuple[List[str], Dict[str, str], List[str]]:
            return port_findings({name: {"cwd_prefix": "x", **keys}}, root)

        check("webapp_port: a declared port with no webapp_port is a problem",
              judge("web")[0] == ["web: .fleet.toml port 8123, webapp_port missing"])
        check("webapp_port: a different number is a problem",
              judge("web", webapp_port=8124, browser_scheme="http")[0]
              == ["web: .fleet.toml port 8123, webapp_port 8124"])
        check("webapp_port: a matching number with no browser_scheme is a problem",
              judge("web", webapp_port=8123)[0] == ["web: webapp_port 8123 has no browser_scheme"])
        check("webapp_port: a matching number and a scheme pass",
              judge("web", webapp_port=8123, browser_scheme="http") == ([], {}, ["web"]))
        check("webapp_port: a repo with no .fleet.toml declares no port", judge("plain") == ([], {}, []))
        for name, why in (("broken", "does not parse"), ("absent", "no checkout")):
            problems, unknown, matched = judge(name)
            check(f"webapp_port: an unreadable declaration is unknown, not a pass ({name})",
                  not problems and not matched and why in unknown.get(name, ""))


def _webapp_port_check() -> Tuple[int, int, int]:
    """Hard on a mismatch (the fix is a commit here); an unread repo counts as skipped."""
    check = _Checker()
    _fixture_cases(check)

    registry = tomllib.loads((REPO / "hooks" / "projects.toml.example").read_text(encoding="utf-8"))
    problems, unknown, matched = port_findings(registry, REPO.parent)
    check(
        f"webapp_port: every .fleet.toml port has a matching webapp_port in projects.toml.example "
        f"(wrong: {len(problems)}, matched: {len(matched)})",
        not problems,
        "\n".join(problems)
        + "\nadd webapp_port + browser_scheme to the repo's table in hooks/projects.toml.example "
        "(and in the machine-local hooks/projects.toml).",
    )
    if unknown:
        check.advisory(
            f"webapp_port: every declared repo's .fleet.toml could be read -- UNKNOWN: {len(unknown)}",
            False,
            "\n".join(f"{name}: {why}" for name, why in unknown.items()),
        )
    return check.failures, check.total, check.skipped
