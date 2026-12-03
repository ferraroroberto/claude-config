"""The gate reads and writes a copy of the user's global git config, never the file itself.

Git Credential Manager stores `credential.<url>.provider` in the global config the
first time an HTTP server it does not know answers 401, so a test with a loopback
server would write to the real file. And while any process rewrites that file, git
elsewhere on the box can fail with "permission denied" reading it. A run on the
copy can do neither, and `_git_global_config_check` fails when one of its checks
wrote to the global config at all.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
from pathlib import Path
from typing import Iterator, List, Mapping, Tuple

from acceptance.shared import _Checker

GLOBAL_ENV = "GIT_CONFIG_GLOBAL"
# The copy this run made, so the check can tell it from a variable someone else set.
ISOLATED_ENV = "FLEET_GATE_GIT_CONFIG"
SNAPSHOT_SUFFIX = ".at-start"
# Waits between reads while another process holds the file mid-rewrite.
READ_BACKOFF_S = (0.2, 0.5, 1.0, 2.0)


def source_files(env: Mapping[str, str], home: Path) -> List[Path]:
    """The files git reads as the global config, in the order it reads them."""
    if env.get(GLOBAL_ENV):
        return [Path(env[GLOBAL_ENV])]
    xdg = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
    return [xdg / "git" / "config", home / ".gitconfig"]


def _read(path: Path) -> bytes:
    """The file's bytes, empty when it is absent; a file that stays locked raises."""
    for wait in (*READ_BACKOFF_S, None):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return b""
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)
    return b""


@contextlib.contextmanager
def isolated_global_config() -> Iterator[Path]:
    """Point git, in this process and every child, at a throwaway copy of the global config."""
    # host-identity-exempt: the copy is taken from the config this machine's git really reads
    sources = source_files(os.environ, Path.home())
    before = {name: os.environ.get(name) for name in (GLOBAL_ENV, ISOLATED_ENV)}
    with tempfile.TemporaryDirectory(prefix="fleet-config-gate-git-") as tmp:
        copy = Path(tmp) / "gitconfig"
        content = b"\n".join(_read(path) for path in sources)
        copy.write_bytes(content)
        copy.with_name(copy.name + SNAPSHOT_SUFFIX).write_bytes(content)
        os.environ[GLOBAL_ENV] = os.environ[ISOLATED_ENV] = str(copy)
        try:
            yield copy
        finally:
            for name, value in before.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def added_sections(before: str, after: str) -> List[str]:
    """Section headers `after` has more of than `before`. Headers only: values may hold secrets."""
    old = [line.strip() for line in before.splitlines() if line.lstrip().startswith("[")]
    new = [line.strip() for line in after.splitlines() if line.lstrip().startswith("[")]
    for header in old:
        if header in new:
            new.remove(header)
    return new


def _git_global_config_check() -> Tuple[int, int]:
    """Runs after every other check, so a write by any of them is on the copy by now."""
    check = _Checker()
    copy = os.environ.get(ISOLATED_ENV)
    isolated = bool(copy) and os.environ.get(GLOBAL_ENV) == copy
    check("git_config: the run's git reads and writes a copy, not the user's global config", isolated)
    if isolated:
        path = Path(copy)
        now, start = path.read_bytes(), path.with_name(path.name + SNAPSHOT_SUFFIX).read_bytes()
        added = added_sections(start.decode("utf-8", "replace"), now.decode("utf-8", "replace"))
        check("git_config: no check wrote to the global git config", now == start,
              f"sections added: {added or 'none (an existing value changed)'}\n"
              "give that test's git its own GIT_CONFIG_GLOBAL file")

    base = '[user]\n\tname = x\n'
    check("git_config: a credential section written after the snapshot is named",
          added_sections(base, base + '[credential "http://127.0.0.1:1"]\n\tprovider = generic\n')
          == ['[credential "http://127.0.0.1:1"]'])
    home = Path("home")
    check("git_config: the copy is taken from XDG then ~/.gitconfig, or from the override alone",
          source_files({}, home) == [home / ".config" / "git" / "config", home / ".gitconfig"]
          and source_files({GLOBAL_ENV: "other"}, home) == [Path("other")])
    return check.failures, check.total
