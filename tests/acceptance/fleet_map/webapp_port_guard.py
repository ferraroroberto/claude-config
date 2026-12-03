"""A repo whose `.fleet.toml` declares a `port` has the same `webapp_port` in the registry example.

Without that key the post-merge landing check cannot see the live server and
answers `PRIMARY=unknown` on every merge (fleet-config#2368). Only the tracked
`hooks/projects.toml.example` is read: the machine-local list never reaches a
fresh clone. Each repo's declaration comes from its committed default branch in
the checkout beside this one; a declaration that cannot be read is its own
state, never a pass.

The sweep starts one git process however many repos the registry declares
(fleet-config#2371), through `fleet_core.committed_tree`: the spawn budget holds
a unit to the count it had on the day it was recorded, so a cost that grew with
each new repo would fail the gate the moment the fleet grew.
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from acceptance.shared import REPO, _Checker, make_checkout, spawns_during
from acceptance.system_map_coverage import _repo_tables

sys.path.insert(0, str(REPO / "skills" / "_lib"))

import git_run  # noqa: E402
from fleet_core import committed_tree  # noqa: E402

OWN_REPO = "fleet-config"
DECLARATION = ".fleet.toml"


class Unreadable(Exception):
    """Whether a repo declares a port could not be established."""


def _committed_declaration(reader: committed_tree.CommittedReader, repo: Path) -> Optional[str]:
    """The checkout's default-branch `.fleet.toml` text, or None when it has no such file."""
    if not (repo / ".git").exists():
        raise Unreadable("no checkout beside this one")
    commit = committed_tree.default_commit(repo)
    if commit is None:
        raise Unreadable("no default branch to read")
    if not reader.has_commit(commit):
        raise Unreadable("the default branch commit is not in its object store")
    if not reader.exists(commit, DECLARATION):
        return None
    body = reader.read(commit, DECLARATION)
    if body is None:
        raise Unreadable(f"{DECLARATION} is not a file")
    return body.decode("utf-8")


def committed_declarations(checkouts: Dict[str, Path]) -> Tuple[Dict[str, Optional[str]], Dict[str, str]]:
    """`(texts, unknown)` for sibling checkouts: each one's default-branch `.fleet.toml` text.

    A repo with no such file maps to None in `texts`; one whose declaration could
    not be read is in `unknown` with the reason. All of them share one reader, so
    adding a repo adds no spawn.
    """
    texts: Dict[str, Optional[str]] = {}
    unknown: Dict[str, str] = {}
    with committed_tree.CommittedReader(checkouts.values()) as reader:
        for name, repo in checkouts.items():
            try:
                texts[name] = _committed_declaration(reader, repo)
            except (Unreadable, committed_tree.ReadError, UnicodeDecodeError) as exc:
                unknown[name] = str(exc)
    return texts, unknown


def _own_declaration() -> Optional[str]:
    """This repo's own `.fleet.toml`, read from its working tree so the change under test is judged."""
    path = REPO / DECLARATION
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError) as exc:
        raise Unreadable(str(exc)) from exc


def declared_port(text: Optional[str]) -> Optional[int]:
    """The port a `.fleet.toml` declares (`":8444"` or `8444`), or None."""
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
    names = sorted(_repo_tables(registry))
    texts, unknown = committed_declarations({n: root / n for n in names if n != OWN_REPO})
    matched: List[str] = []
    for name in names:
        try:
            if name == OWN_REPO:
                port = declared_port(_own_declaration())
            elif name in unknown:
                continue
            else:
                port = declared_port(texts[name])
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


def _make_checkout(root: Path, name: str, declaration: Optional[str]) -> None:
    """A fixture checkout holding `declaration` as its committed `.fleet.toml`, or nothing."""
    make_checkout(root, name, {} if declaration is None else {DECLARATION: declaration})


def _fixture_cases(check: _Checker) -> None:
    """The verdicts against throwaway checkouts, one per state."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_checkout(root, "web", 'port = ":8123"\n')
        _make_checkout(root, "plain", None)
        _make_checkout(root, "broken", "port = \n")
        _make_checkout(root, "packed", 'port = ":8123"\n')
        git_run.run_git(["-C", str(root / "packed"), "pack-refs", "--all"])
        _make_checkout(root, "moved", 'port = ":8123"\n')
        moved = ["-C", str(root / "moved")]
        git_run.run_git([*moved, "update-ref", "refs/remotes/origin/main", "HEAD"])
        git_run.run_git([*moved, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"])
        git_run.run_git([*moved, "checkout", "-q", "-b", "feature"])
        (root / "moved" / ".fleet.toml").write_text('port = ":8999"\n', encoding="utf-8")
        _make_checkout(root, "lost", 'port = ":8123"\n')
        (root / "lost" / ".git" / "refs" / "heads" / "main").write_text("0" * 40 + "\n", encoding="ascii")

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
        check("webapp_port: a ref held in packed-refs is read",
              judge("packed", webapp_port=8123, browser_scheme="http") == ([], {}, ["packed"]))
        check("webapp_port: the committed default branch is judged, not the working tree or the branch checked out",
              judge("moved", webapp_port=8123, browser_scheme="http") == ([], {}, ["moved"]))
        for name, why in (("broken", "does not parse"), ("absent", "no checkout"),
                          ("lost", "not in its object store")):
            problems, unknown, matched = judge(name)
            check(f"webapp_port: an unreadable declaration is unknown, not a pass ({name})",
                  not problems and not matched and why in unknown.get(name, ""))


def _spawn_cases(check: _Checker) -> None:
    """The cost of the sweep does not grow with the fleet: a new repo adds no process."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for i in range(6):
            _make_checkout(root, f"app{i}", f'port = ":{8200 + i}"\n')
        registry = {f"app{i}": {"cwd_prefix": "x", "webapp_port": 8200 + i, "browser_scheme": "http"}
                    for i in range(6)}
        few = {name: registry[name] for name in list(registry)[:2]}
        sweeps: Dict[int, Tuple[int, tuple]] = {}
        for size, table in ((2, few), (6, registry)):
            found: List[tuple] = []
            spawned = spawns_during(lambda: found.append(port_findings(table, root)))
            sweeps[size] = (spawned, found[0])
        check("webapp_port: a sweep of six repos starts no more processes than a sweep of two "
              f"(two: {sweeps[2][0]}, six: {sweeps[6][0]})", sweeps[6][0] == sweeps[2][0])
        check("webapp_port: the six-repo sweep judged every repo",
              sweeps[6][1] == ([], {}, sorted(registry)))


def _webapp_port_check() -> Tuple[int, int, int]:
    """Hard on a mismatch (the fix is a commit here); an unread repo counts as skipped."""
    check = _Checker()
    _fixture_cases(check)
    _spawn_cases(check)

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
