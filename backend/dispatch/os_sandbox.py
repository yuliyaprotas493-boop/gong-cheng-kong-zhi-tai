#!/usr/bin/env python3
"""Zero-Docker OS sandbox wrapper (Linux bwrap / macOS sandbox-exec) (Wave 2 / Step 4).

Real filesystem boundary (do not over-claim beyond this):
- Linux (bwrap): the host root is NOT exposed. Only the system runtime dirs
  (/usr, /lib, /lib64, /bin, /sbin, CA certs) are bound read-only, plus a
  fresh /dev, a PID-namespaced /proc, and an isolated tmpfs /tmp (writable,
  discarded after the run, NOT the host /tmp). The assigned worktree is the
  only host path bound read-write. Host $HOME (e.g. ~/.ssh, credential files)
  is not mounted and cannot be read. Extra host paths are readable only when
  the caller explicitly passes ``extra_read_paths``; ``/`` is refused. A
  worktree resolving to ``/`` is likewise refused at both the build
  (``build_sandbox_argv`` / ``build_seatbelt_profile``) and run
  (``run_in_sandbox``) entry points, so the host root can never become the
  read-write bind / Seatbelt subpath.
- macOS (sandbox-exec): deny-by-default Seatbelt profile. ``file-read*`` is
  allowed only under the worktree, the system runtime dirs, and explicit
  ``extra_read_paths`` -- not the whole filesystem. ``file-write*`` is allowed
  only under the worktree and explicit ``extra_write_paths``;
  :func:`run_in_sandbox` additionally grants a fresh per-run temp dir (passed
  as TMPDIR, deleted afterwards) instead of the shared host /tmp.
- Caveats: anything inside the worktree itself (including secrets a caller
  placed there) is readable/writable by the task; system dirs and /proc are
  readable; this is process/filesystem confinement, not a guarantee against
  kernel exploits. Callers must not put credentials in the worktree.
- Network: blocked by default (`--unshare-net` / `(deny network*)`).
- Env: scrubbed to an allowlist before spawning; HOME is redirected to the
  worktree so tools do not reach for the host home directory.
- Fail-closed when no OS sandbox engine is installed (never silently runs unsandboxed).
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable

SAFE_ENV_ALLOWLIST = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "USER",
})

# System runtime locations a worker may read (never the host home / root).
_SYSTEM_READ_PATHS = (
    "/usr", "/lib", "/lib64", "/bin", "/sbin",
    "/etc/ssl", "/etc/ca-certificates", "/etc/resolv.conf",
    "/System", "/Library/Apple", "/private/etc/ssl",
)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class SandboxUnavailableError(RuntimeError):
    """Raised fail-closed when no native OS sandbox engine is available."""


def detect_sandbox_engine(
    *,
    system_name: str | None = None,
    which_fn: Any = shutil.which,
) -> str | None:
    sys_name = (system_name or platform.system()).lower()
    if sys_name == "linux" and which_fn("bwrap"):
        return "bwrap"
    if sys_name == "darwin" and which_fn("sandbox-exec"):
        return "sandbox-exec"
    return None


def _validate_worktree(worktree: str | Path) -> Path:
    """Resolve the worktree, refusing the filesystem root.

    A worktree of ``/`` would bind the whole host filesystem read-write
    (bwrap ``--bind / /``) or authorise it in the Seatbelt profile,
    destroying the boundary. Resolution happens before the check so
    ``/tmp/..`` and symlinks to ``/`` are refused too. Called from both
    the build entry points and ``run_in_sandbox`` (defence in depth: the
    run path must not trust that argv was built by us).
    """
    wt = Path(worktree).resolve()
    if str(wt) == "/" or wt.parent == wt:
        raise ValueError(f"worktree must not be the filesystem root: {worktree!r}")
    if _CONTROL_RE.search(str(wt)):
        raise ValueError(f"worktree path contains control characters: {worktree!r}")
    return wt


def _validate_extra_paths(paths: Iterable[str | Path] | None, *, kind: str) -> list[str]:
    out: list[str] = []
    for raw in paths or ():
        p = Path(raw)
        if not p.is_absolute():
            raise ValueError(f"{kind} path must be absolute: {raw!r}")
        resolved = str(p.resolve())
        if resolved == "/":
            raise ValueError(f"{kind} path must not be the filesystem root: {raw!r}")
        if _CONTROL_RE.search(resolved):
            raise ValueError(f"{kind} path contains control characters: {raw!r}")
        out.append(resolved)
    return out


def _seatbelt_escape(path: str) -> str:
    """Escape a path for a Seatbelt string literal; reject control chars.

    Backslash must be escaped before the quote, otherwise a path containing
    ``\\"`` could terminate the literal and inject profile rules.
    """
    if _CONTROL_RE.search(path):
        raise ValueError(f"path contains control characters: {path!r}")
    return path.replace("\\", "\\\\").replace('"', '\\"')


def build_seatbelt_profile(
    worktree: str | Path,
    *,
    allow_network: bool = False,
    extra_read_paths: Iterable[str | Path] | None = None,
    extra_write_paths: Iterable[str | Path] | None = None,
) -> str:
    wt = _seatbelt_escape(_validate_worktree(worktree).as_posix())
    read_subpaths = [wt] + [_seatbelt_escape(p) for p in _SYSTEM_READ_PATHS]
    read_subpaths += [_seatbelt_escape(p) for p in _validate_extra_paths(extra_read_paths, kind="extra_read")]
    write_subpaths = [wt] + [
        _seatbelt_escape(p) for p in _validate_extra_paths(extra_write_paths, kind="extra_write")
    ]
    net_rule = "(allow network*)" if allow_network else "(deny network*)"
    reads = " ".join(f'(subpath "{p}")' for p in read_subpaths)
    writes = " ".join(f'(subpath "{p}")' for p in write_subpaths)
    return (
        "(version 1)\n"
        "(deny default)\n"
        "(allow process*)\n"
        "(allow sysctl-read)\n"
        "(allow file-read-metadata)\n"
        f"(allow file-read* {reads} (subpath \"/dev\"))\n"
        f"(allow file-write* {writes})\n"
        f"{net_rule}\n"
    )


def build_sandbox_argv(
    cmd: list[str],
    *,
    worktree: str | Path,
    engine: str,
    allow_network: bool = False,
    extra_read_paths: Iterable[str | Path] | None = None,
    extra_write_paths: Iterable[str | Path] | None = None,
) -> list[str]:
    if not cmd:
        raise ValueError("cmd must be non-empty")
    wt = str(_validate_worktree(worktree))
    extra_read = _validate_extra_paths(extra_read_paths, kind="extra_read")
    extra_write = _validate_extra_paths(extra_write_paths, kind="extra_write")
    if engine == "bwrap":
        argv = ["bwrap", "--die-with-parent", "--new-session"]
        # Read-only system runtime only -- never `--ro-bind / /`.
        for sys_path in _SYSTEM_READ_PATHS:
            argv += ["--ro-bind-try", sys_path, sys_path]
        for p in extra_read:
            argv += ["--ro-bind", p, p]
        argv += [
            "--dev", "/dev",
            "--proc", "/proc",
            "--tmpfs", "/tmp",  # isolated, writable, discarded; not host /tmp
        ]
        for p in extra_write:
            argv += ["--bind", p, p]
        # Worktree last so it wins even when it lives under /tmp or a system dir.
        argv += ["--bind", wt, wt, "--chdir", wt]
        argv += ["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try"]
        if not allow_network:
            argv.append("--unshare-net")
        argv.append("--")
        argv.extend(cmd)
        return argv
    if engine == "sandbox-exec":
        profile = build_seatbelt_profile(
            wt,
            allow_network=allow_network,
            extra_read_paths=extra_read,
            extra_write_paths=extra_write,
        )
        return ["sandbox-exec", "-p", profile, *cmd]
    raise SandboxUnavailableError(f"Unsupported sandbox engine: {engine!r}")


def scrub_env(
    base_env: dict[str, str] | None = None,
    *,
    extra_allow: dict[str, str] | None = None,
) -> dict[str, str]:
    src = base_env if base_env is not None else dict(os.environ)
    clean = {k: v for k, v in src.items() if k in SAFE_ENV_ALLOWLIST}
    if extra_allow:
        for k, v in extra_allow.items():
            clean[str(k)] = str(v)
    return clean


def run_in_sandbox(
    cmd: list[str],
    *,
    worktree: str | Path,
    timeout_s: float = 60.0,
    allow_network: bool = False,
    allow_unsandboxed_dev: bool = False,
    extra_env: dict[str, str] | None = None,
    extra_read_paths: Iterable[str | Path] | None = None,
    which_fn: Any = shutil.which,
) -> dict[str, Any]:
    # Reject a root worktree before anything else -- even the
    # allow_unsandboxed_dev path must not run with cwd/HOME at ``/``.
    wt = _validate_worktree(worktree)
    if not wt.is_dir():
        raise FileNotFoundError(f"worktree does not exist: {wt}")
    engine = detect_sandbox_engine(which_fn=which_fn)
    # HOME points at the worktree: host home is not mounted/readable anyway,
    # and tools that insist on $HOME should not fail or leak the real path.
    env = scrub_env(extra_allow=extra_env)
    env["HOME"] = str(wt)
    tmp_dir: str | None = None
    try:
        if engine is None:
            if not allow_unsandboxed_dev:
                raise SandboxUnavailableError(
                    "No native OS sandbox found (install `bwrap` on Linux or use macOS `sandbox-exec`)."
                )
            argv = list(cmd)
            mode = "unsandboxed_dev_only"
        elif engine == "sandbox-exec":
            # Per-run temp dir instead of granting the shared host /tmp.
            tmp_dir = tempfile.mkdtemp(prefix="bors-sandbox-")
            env["TMPDIR"] = tmp_dir
            argv = build_sandbox_argv(
                cmd, worktree=wt, engine=engine, allow_network=allow_network,
                extra_read_paths=extra_read_paths, extra_write_paths=[tmp_dir],
            )
            mode = engine
        else:  # bwrap: /tmp is an isolated tmpfs
            env["TMPDIR"] = "/tmp"
            argv = build_sandbox_argv(
                cmd, worktree=wt, engine=engine, allow_network=allow_network,
                extra_read_paths=extra_read_paths,
            )
            mode = engine

        proc = subprocess.run(
            argv,
            cwd=str(wt),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return {
            "sandbox_mode": mode,
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "argv": argv,
        }
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
