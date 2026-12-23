"""Local, non-authorizing observations for the elastic planner."""
import json
import math
import os
from pathlib import Path
from typing import NamedTuple


class Admission(NamedTuple):
    pool: str
    ceiling: int
    stamp: tuple
    width: int = 1
    group: str = ""
    ticket: str = ""
    revision: int | None = None


def resource_stamp(root):
    """Detect concurrent route or quota edits. Actual authorization stays downstream."""
    stamps = []
    for name in ("organization.json", "model-sources.json", "quota-live.json"):
        try:
            stat = (Path(root) / name).stat()
            stamps.append((stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
        except FileNotFoundError:
            stamps.append(None)
    return tuple(stamps)


def _stalled(path):
    """PSI is optional. Pause launches if all tasks stalled >=1% over ten seconds."""
    try:
        rows = path.read_text().splitlines()
    except FileNotFoundError:
        return False
    for row in rows:
        if row.startswith("full "):
            values = dict(field.split("=") for field in row.split()[1:])
            value = float(values.get("avg10", "nan"))
            return not math.isfinite(value) or not 0 <= value < 1
    return False


def available_mib(proc=Path("/proc"), cgroup=Path("/sys/fs/cgroup")):
    """Minimum headroom from the host and all visible cgroup v2 ancestors."""
    try:
        if _stalled(proc / "pressure/memory"):
            return 0
        line = next(s for s in (proc / "meminfo").read_text().splitlines()
                    if s.startswith("MemAvailable:"))
        _, kb, unit = line.split()
        if unit != "kB":
            return 0
        available = int(kb) * 1024
        group = next(s[3:] for s in (proc / "self/cgroup").read_text().splitlines()
                     if s.startswith("0::"))
        cgroup = cgroup.resolve()
        current = (cgroup / group.lstrip("/")).resolve()
        if not group.startswith("/") or not current.is_relative_to(cgroup) or not current.is_dir():
            return 0
        while True:
            if _stalled(current / "memory.pressure"):
                return 0
            for name in ("memory.max", "memory.high"):
                path = current / name
                if current == cgroup and not path.exists():
                    continue
                ceiling = path.read_text().strip()
                if ceiling != "max":
                    usage = int((current / "memory.current").read_text())
                    if usage < 0:
                        return 0
                    available = min(available, int(ceiling) - usage)
            if current == cgroup:
                return max(0, available // 1048576)
            current = current.parent
    except (OSError, ValueError, IndexError, StopIteration):
        return 0


def active(directory, runtime):
    """Caller owns allocate.lock. Dead processes have released their OS locks."""
    live = []
    for name in os.listdir(directory):
        if not name.endswith(".lease"):
            continue
        path = directory / name
        try:
            with runtime.lock(path, nonblocking=True):
                path.unlink()
        except BlockingIOError:
            lease = json.loads(path.read_text())
            lease["_ticket"] = path.stem
            live.append(lease)
    return live


def occupied(root, runtime, live):
    """Count mixed-mode agent slots, including ones above a lowered limit.

    Elastic workers also own agent slots once past preflight. Do not charge
    those twice. The final agent_capacity lock is authoritative for races.
    """
    directory = Path(root) / "agent-capacity"
    busy = 0
    if directory.exists():
        with runtime.lock(directory / ".allocate.lock"):
            # Keep the scan bounded independently of historical agent-id locks.
            for index in range(50):  # same slot namespace as agent_capacity
                path = directory / f"slot-{index}.lock"
                if not path.exists():
                    continue
                try:
                    with runtime.lock(path, nonblocking=True):
                        pass
                except BlockingIOError:
                    busy += 1
    return max(busy, sum(r["pool"] is not None for r in live))
