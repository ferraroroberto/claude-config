"""A repo whose `.fleet.toml` declares a `port` has the same `webapp_port` in the registry example.

Without that key the post-merge landing check cannot see the live server and
answers `PRIMARY=unknown` on every merge (fleet-config#2368). Only the tracked
`hooks/projects.toml.example` is read: the machine-local list never reaches a
fresh clone. Each repo's declaration comes from its committed default branch in
the checkout beside this one; a declaration that cannot be read is its own
state, never a pass.

The sweep starts one git process however many repos the registry declares
(fleet-config#2371): the spawn budget holds a unit to the count it had on the
day it was recorded, so a cost that grew with each new repo would fail the
gate the moment the fleet grew. Default branches are resolved from the ref
files, and one `cat-file` process reads every blob, borrowing each sibling's
object store through `GIT_ALTERNATE_OBJECT_DIRECTORIES`.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from unittest import mock

from acceptance.shared import REPO, _Checker
from acceptance.system_map_coverage import _repo_tables

sys.path.insert(0, str(REPO / "skills" / "_lib"))

import git_run  # noqa: E402

OWN_REPO = "fleet-config"
DECLARATION = ".fleet.toml"
# `origin/HEAD` first, then the names `git_run.resolve_default_branch_ref` falls back through.
DEFAULT_REF_FALLBACKS = (
    "refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master",
)
OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# Hang guard for the one cat-file process, not a speed assertion.
CAT_FILE_TIMEOUT_S = 120


class Unreadable(Exception):
    """Whether a repo declares a port could not be established."""


def _ref_commit(git_dir: Path, ref: str) -> Optional[str]:
    """The commit a ref names, from its loose file or `packed-refs`; None when neither holds it."""
    try:
        loose = (git_dir / ref).read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        loose = ""
    if OBJECT_ID.fullmatch(loose):
        return loose
    try:
        packed = (git_dir / "packed-refs").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    for line in packed.splitlines():
        object_id, _, name = line.partition(" ")
        if name == ref and OBJECT_ID.fullmatch(object_id):
            return object_id
    return None


def _default_commit(repo_dir: Path) -> str:
    """The commit at the tip of a checkout's default branch, read from its ref files."""
    git_dir = repo_dir / ".git"
    if not git_dir.exists():
        raise Unreadable("no checkout beside this one")
    if not git_dir.is_dir():
        raise Unreadable("a linked worktree has no object store of its own")
    try:
        symref = (git_dir / "refs" / "remotes" / "origin" / "HEAD").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        symref = ""
    if symref.startswith("ref: "):
        commit = _ref_commit(git_dir, symref[len("ref: "):].strip())
    else:
        commit = next((c for c in (_ref_commit(git_dir, ref) for ref in DEFAULT_REF_FALLBACKS) if c), None)
    if commit is None:
        raise Unreadable("no default branch to read")
    return commit


def _cat_file_answers(requests: List[Tuple[str, Path]]) -> bytes:
    """One `cat-file --batch-command` run answering, per `(commit, checkout)`, an `info` then a `contents`."""
    commands = "".join(f"info {commit}^{{commit}}\ncontents {commit}:{DECLARATION}\n" for commit, _ in requests)
    stores = os.pathsep.join(str(repo / ".git" / "objects") for _, repo in requests)
    done = git_run.run_git_bytes(
        ["-C", str(REPO), "cat-file", "--batch-command"], timeout=CAT_FILE_TIMEOUT_S,
        input=commands.encode("ascii"), extra_env={"GIT_ALTERNATE_OBJECT_DIRECTORIES": stores},
    )
    if done.returncode != 0:
        raise Unreadable(f"git cat-file exited {done.returncode}")
    return done.stdout


def _take_line(answers: bytes, at: int) -> Tuple[bytes, int]:
    end = answers.index(b"\n", at)
    return answers[at:end], end + 1


def committed_declarations(checkouts: Dict[str, Path]) -> Tuple[Dict[str, Optional[str]], Dict[str, str]]:
    """`(texts, unknown)` for sibling checkouts: each one's default-branch `.fleet.toml` text.

    A repo with no such file maps to None in `texts`; one whose declaration could
    not be read is in `unknown` with the reason. Every repo costs the same one
    shared git process, so adding a repo adds no spawn.
    """
    texts: Dict[str, Optional[str]] = {}
    unknown: Dict[str, str] = {}
    asked: List[Tuple[str, str, Path]] = []
    for name, repo in checkouts.items():
        try:
            asked.append((name, _default_commit(repo), repo))
        except Unreadable as exc:
            unknown[name] = str(exc)
    if not asked:
        return texts, unknown
    try:
        answers = _cat_file_answers([(commit, repo) for _, commit, repo in asked])
    except (Unreadable, subprocess.SubprocessError, OSError) as exc:
        unknown.update({name: str(exc) or type(exc).__name__ for name, _, _ in asked})
        return texts, unknown
    at = 0
    for name, _, _ in asked:
        try:
            info, at = _take_line(answers, at)
            head, at = _take_line(answers, at)
            if info.endswith(b" missing"):
                unknown[name] = "the default branch commit is not in its object store"
            elif head.endswith(b" missing"):
                texts[name] = None
            else:
                _, kind, size = head.split()
                body, at = answers[at:at + int(size)], at + int(size) + 1
                if kind != b"blob":
                    raise ValueError(f"{DECLARATION} is a {kind.decode('ascii')}")
                texts[name] = body.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            unknown[name] = f"git cat-file answered something unreadable: {exc}"
            break
    for name, _, _ in asked:
        if name not in texts and name not in unknown:
            unknown[name] = "git cat-file gave no answer"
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
    """A throwaway checkout whose one commit (on `main`) holds `declaration` as `.fleet.toml`."""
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


def _spawns_during(call: Callable[[], object]) -> int:
    """How many processes `call()` starts."""
    started: List[int] = []
    real = subprocess.Popen

    class Counting(real):  # type: ignore[valid-type, misc]
        def __init__(self, *args: object, **kwargs: object) -> None:
            started.append(1)
            super().__init__(*args, **kwargs)

    with mock.patch.object(subprocess, "Popen", Counting):
        call()
    return len(started)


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
            spawned = _spawns_during(lambda: found.append(port_findings(table, root)))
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
