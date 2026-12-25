"""Bounded, lock-safe append + rotation for runtime JSONL/text logs.

- append_bounded(path, line): takes an exclusive flock on "<path>.lock", rotates first when the file is over
  its cap, then appends one complete line. All writers of a log must use this helper so concurrent processes
  never interleave, lose or duplicate lines across rotation.
- Rotation renames the live file to "<name>.1" (shifting ".1"->".2" ... up to keep generations) and the next
  append creates a fresh live file. Writers always open by path under the lock, so no writer holds a stale fd.
- Total disk use is bounded by (keep + 1) * (cap + largest single line).
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path

DEFAULT_CAP = 512 * 1024
DEFAULT_KEEP = 3
CAPS = {"context-log.jsonl": 512 * 1024, "watchdog-log.jsonl": 1024 * 1024,
        "context-worker.log": 512 * 1024, "watchdog-daemon.log": 512 * 1024,
        "snapshot-loop.log": 512 * 1024, "collector-watch.log": 512 * 1024}


def cap_for(path) -> int:
    return CAPS.get(Path(path).name, DEFAULT_CAP)


def _shift(path: Path, keep: int) -> None:
    oldest = Path(f"{path}.{keep}")
    if oldest.exists():
        oldest.unlink()
    for gen in range(keep - 1, 0, -1):
        src = Path(f"{path}.{gen}")
        if src.exists():
            os.replace(src, Path(f"{path}.{gen + 1}"))
    os.replace(path, Path(f"{path}.1"))


def rotate_if_needed(path, cap: int | None = None, keep: int = DEFAULT_KEEP, incoming: int = 0) -> bool:
    """Rotate when current size + incoming would exceed cap. Caller must hold the lock."""
    path = Path(path)
    cap = cap_for(path) if cap is None else cap
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return False
    if size == 0 or size + incoming <= cap:
        return False
    _shift(path, max(1, keep))
    return True


class _Lock:
    def __init__(self, path: Path):
        self.lock_path = Path(str(path) + ".lock")
        self.fd = None

    def __enter__(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)
        return False


def append_bounded(path, line: str, cap: int | None = None, keep: int = DEFAULT_KEEP) -> dict:
    """Append one line (newline added if missing) with rotation under a cross-process lock."""
    path = Path(path)
    if not line.endswith("\n"):
        line += "\n"
    data = line.encode("utf-8")
    with _Lock(path):
        rotated = rotate_if_needed(path, cap, keep, len(data))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o644)
        try:
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                view = view[n:]
        finally:
            os.close(fd)
    if path.name in ("context-log.jsonl", "watchdog-log.jsonl", "rollover-log.jsonl"):
        # Standalone writers (context_guard.py --once/--read-only, watchdog --once) also bound the
        # inherited-fd stdout logs that live beside them, so --once runs cannot grow them unbounded.
        try:
            bound_runtime_logs(path.parent, Path(__file__).resolve().parent)
        except OSError:
            pass
    return {"rotated": rotated}


def _shift_copy(path: Path, keep: int) -> None:
    import shutil
    oldest = Path(f"{path}.{keep}")
    if oldest.exists():
        oldest.unlink()
    for gen in range(keep - 1, 0, -1):
        src = Path(f"{path}.{gen}")
        if src.exists():
            os.replace(src, Path(f"{path}.{gen + 1}"))
    shutil.copyfile(path, Path(f"{path}.1"))


def bound_inherited_log(path, cap: int | None = None, keep: int = DEFAULT_KEEP) -> bool:
    """copytruncate bound for daemon stdout/stderr logs whose writer holds an inherited append fd.

    The inode is kept, so the daemon's open fd keeps appending to the live file after truncation.
    Call only from the owning process between its own writes (cycle boundary), so no line is split.
    """
    path = Path(path)
    cap = cap_for(path) if cap is None else cap
    if not path.exists():
        return False
    with _Lock(path):
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return False
        if size <= cap:
            return False
        _shift_copy(path, max(1, keep))
        with open(path, "r+") as f:
            f.truncate(0)
    return True


def bound_runtime_logs(data_dir, orca_dir=None) -> list:
    """Bound the inherited-fd runtime logs of the data dir (and orca dir daemon logs)."""
    data_dir = Path(data_dir)
    targets = [data_dir / "snapshot-loop.log", data_dir / "context-worker.log"]
    if orca_dir is not None:
        targets += [Path(orca_dir) / "watchdog-daemon.log", Path(orca_dir) / "collector-watch.log"]
    return [str(t) for t in targets if bound_inherited_log(t)]


def total_bytes(path) -> int:
    path = Path(path)
    total = path.stat().st_size if path.exists() else 0
    for p in path.parent.glob(path.name + ".*"):
        if p.suffix[1:].isdigit():
            total += p.stat().st_size
    return total


def enforce_existing(path, cap: int | None = None, keep: int = DEFAULT_KEEP) -> bool:
    """Rotate an already-oversized log even when this run appends nothing (startup enforcement)."""
    path = Path(path)
    if not path.exists():
        return False
    with _Lock(path):
        return rotate_if_needed(path, cap, keep, 0) if path.stat().st_size > (cap_for(path) if cap is None else cap) else False


def startup_enforce(data_dir=None) -> None:
    """Called on import by runtime writers: bound existing logs in the resolved data dir."""
    data = Path(data_dir or os.environ.get("CONSOLE_DATA_DIR") or Path(__file__).resolve().parents[1] / "data")
    for name in ("context-log.jsonl", "watchdog-log.jsonl", "rollover-log.jsonl"):
        try:
            enforce_existing(data / name)
        except OSError:
            pass
    try:
        bound_runtime_logs(data, Path(__file__).resolve().parent)
    except OSError:
        pass


if os.environ.get("LOG_BOUND_STARTUP", "1") != "0":
    startup_enforce()
