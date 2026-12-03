"""Read many checkouts' committed default branches with one git process.

A fleet sweep that starts git once per repo costs more with every repo added.
Here a default branch is resolved from the ref files, and one `cat-file
--batch-command` process answers for every checkout, borrowing each one's object
store through `GIT_ALTERNATE_OBJECT_DIRECTORIES`.

Ref files mean loose refs and `packed-refs`, git's `files` backend. A checkout
using another backend reads as having no default branch, never as an empty one.

stdlib + the `git` CLI only (via `skills/_lib/git_run`).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402

# Any repository can host the reader: the objects it is asked for come from the alternates.
_HOST_REPO = Path(__file__).resolve().parents[3]
# `origin/HEAD` first, then the names `fleet_repo_scan.default_ref` falls back through.
_FALLBACK_REFS = (
    "refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master",
)
_OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# Hang guard for the life of one reader, not a speed assertion.
READER_TIMEOUT_S = 120
TREE_MODE = "40000"
_FILE_MODES = ("100644", "100755")


class ReadError(Exception):
    """The reader process could not answer, so nothing it was asked about is established."""


def _git_dirs(repo_dir: Path) -> Optional[Tuple[Path, Path]]:
    """`(git_dir, common_dir)` of a checkout, a linked worktree included; None when there is none."""
    dot = Path(repo_dir) / ".git"
    if dot.is_dir():
        return dot, dot
    try:
        pointer = dot.read_text(encoding="utf-8").strip()
        if not pointer.startswith("gitdir: "):
            return None
        git_dir = (Path(repo_dir) / pointer[len("gitdir: "):]).resolve()
        common = git_dir / "commondir"
        shared = (git_dir / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else git_dir
    except (OSError, ValueError):
        return None
    return git_dir, shared


def _ref_commit(common_dir: Path, ref: str) -> Optional[str]:
    """The commit a ref names, from its loose file or `packed-refs`; None when neither holds it."""
    try:
        loose = (common_dir / ref).read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        loose = ""
    if _OBJECT_ID.fullmatch(loose):
        return loose
    try:
        packed = (common_dir / "packed-refs").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    for line in packed.splitlines():
        object_id, _, name = line.partition(" ")
        if name == ref and _OBJECT_ID.fullmatch(object_id):
            return object_id
    return None


def default_commit(repo_dir: Path) -> Optional[str]:
    """The commit at the tip of a checkout's default branch, or None when no ref names one."""
    dirs = _git_dirs(repo_dir)
    if dirs is None:
        return None
    common = dirs[1]
    try:
        symref = (common / "refs" / "remotes" / "origin" / "HEAD").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        symref = ""
    if symref.startswith("ref: "):
        return _ref_commit(common, symref[len("ref: "):].strip())
    return next((c for c in (_ref_commit(common, ref) for ref in _FALLBACK_REFS) if c), None)


class CommittedReader:
    """One `cat-file` process over the object stores of `repo_dirs`.

    Use as a context manager. The process starts on the first question, so a
    sweep that finds nothing to read starts none. Every question names a commit
    (see `commit`), so the answers do not depend on which branch a checkout is on.
    """

    def __init__(self, repo_dirs: Iterable[Path]) -> None:
        self._stores = [dirs[1] / "objects" for dirs in map(_git_dirs, repo_dirs) if dirs is not None]
        self._process: Optional[subprocess.Popen] = None
        self._watchdog: Optional[threading.Timer] = None

    def __enter__(self) -> "CommittedReader":
        return self

    def __exit__(self, *_exc: object) -> None:
        self._close()

    def _close(self) -> None:
        if self._watchdog is not None:
            self._watchdog.cancel()
        if self._process is None:
            return
        try:
            self._process.communicate(timeout=READER_TIMEOUT_S)
        except (OSError, ValueError, subprocess.SubprocessError):
            self._process.kill()
            self._process.wait()
        self._process = None

    def _start(self) -> subprocess.Popen:
        if self._process is None:
            try:
                self._process = git_run.popen_git(
                    ["-C", str(_HOST_REPO), "cat-file", "--batch-command"],
                    extra_env={"GIT_ALTERNATE_OBJECT_DIRECTORIES": os.pathsep.join(map(str, self._stores))},
                )
            except OSError as exc:
                raise ReadError(f"git cat-file could not start: {exc}") from exc
            self._watchdog = threading.Timer(READER_TIMEOUT_S, self._process.kill)
            self._watchdog.daemon = True
            self._watchdog.start()
        return self._process

    def _ask(self, verb: str, spec: str) -> Optional[Tuple[str, str, bytes]]:
        """`(object_id, kind, body)` for `info`/`contents` of `spec`, or None when git has no such object.

        `info` answers carry an empty body. A failed read drops the process, so one
        checkout git cannot read does not take the questions after it with it.
        """
        if "\n" in spec:
            return None
        process = self._start()
        try:
            process.stdin.write(f"{verb} {spec}\n".encode("utf-8"))
            process.stdin.flush()
            head = process.stdout.readline()
            if not head.endswith(b"\n"):
                raise ReadError("git cat-file stopped answering")
            if head.rstrip(b"\n").endswith((b" missing", b" ambiguous")):
                return None
            object_id, kind, size = head.decode("ascii").split()
            body = b""
            if verb == "contents":
                body = process.stdout.read(int(size) + 1)
                if len(body) != int(size) + 1:
                    raise ReadError("git cat-file answered short")
                body = body[:-1]
        except (OSError, ValueError) as exc:
            self._close()
            raise ReadError(f"git cat-file answered something unreadable: {exc}") from exc
        except ReadError:
            self._close()
            raise
        return object_id, kind, body

    def has_commit(self, commit: str) -> bool:
        return self._ask("info", f"{commit}^{{commit}}") is not None

    def commit(self, repo_dir: Path) -> Optional[str]:
        """The default-branch commit of one checkout, or None when it cannot be read."""
        found = default_commit(repo_dir)
        return found if found is not None and self.has_commit(found) else None

    def exists(self, commit: str, path: str) -> bool:
        return self._ask("info", f"{commit}:{path}") is not None

    def read(self, commit: str, path: str) -> Optional[bytes]:
        """The bytes of the file `path` at `commit`, or None when no file is there."""
        found = self._ask("contents", f"{commit}:{path}")
        return found[2] if found is not None and found[1] == "blob" else None

    def blob(self, object_id: str) -> bytes:
        found = self._ask("contents", object_id)
        if found is None:
            raise ReadError(f"object {object_id} is missing")
        return found[2]

    def entries(self, commit: str, path: str = "") -> Optional[List[Tuple[str, str, str]]]:
        """`(mode, name, object_id)` per entry of the directory `path`, or None when no directory is there."""
        found = self._ask("contents", f"{commit}:{path}")
        if found is None or found[1] != "tree":
            return None
        return self._parse_tree(found[2], len(commit) // 2)

    def walk(self, commit: str, path: str) -> Iterator[Tuple[str, str]]:
        """`(path, object_id)` of every regular file under `path`, in git's own order."""
        for mode, name, object_id in self.entries(commit, path) or []:
            child = f"{path}/{name}"
            if mode == TREE_MODE:
                yield from self.walk(commit, child)
            elif mode in _FILE_MODES:
                yield child, object_id

    @staticmethod
    def _parse_tree(raw: bytes, id_bytes: int) -> List[Tuple[str, str, str]]:
        found: List[Tuple[str, str, str]] = []
        at = 0
        while at < len(raw):
            space = raw.index(b" ", at)
            end = raw.index(b"\0", space)
            after = end + 1 + id_bytes
            found.append((raw[at:space].decode("ascii"), raw[space + 1:end].decode("utf-8", "replace"),
                          raw[end + 1:after].hex()))
            at = after
        return found
