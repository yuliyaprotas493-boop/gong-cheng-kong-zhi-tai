"""Credit only private resident memory already charged to this Linux host.

The admission file is still the reservation. This process-local table is an
optional discount for known, live ACP children. No PID from a lease or provider
is trusted. A different supervisor cannot claim our discount.
"""
import os
from pathlib import Path
import subprocess
import threading

_children = {}
_mutex = threading.Lock()


def _reset():
    global _mutex, _children
    _mutex, _children = threading.Lock(), {}


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset)


def open_ticket(ticket):
    with _mutex:
        if ticket in _children:
            raise ValueError("duplicate active worker ticket")
        _children[ticket] = None


def close_ticket(ticket):
    with _mutex:
        _children.pop(ticket, None)


def attach(admission, client):
    process = getattr(client, "p", None)
    if not isinstance(process, subprocess.Popen):
        return
    with _mutex:
        if admission.ticket in _children:
            _children[admission.ticket] = process


def _identity(path, supervisor):
    # The comm field is parenthesized and may contain spaces and ')' itself.
    fields = (path / "stat").read_text().rsplit(") ", 1)[1].split()
    if fields[0] in ("X", "Z") or int(fields[1]) != supervisor:
        raise ValueError("not a live child")
    return int(fields[19]), (path / "cgroup").read_bytes()


def _private_mib(process, group, proc):
    if process.poll() is not None:
        return 0
    path = proc / str(process.pid)
    before = _identity(path, os.getpid())
    if not group or before[1] != group:
        return 0
    values = {}
    for row in (path / "smaps_rollup").read_text().splitlines():
        key, _, amount = row.partition(":")
        if key in ("Rss", "Anonymous", "Private_Dirty", "LazyFree"):
            size, unit = amount.split()
            if unit != "kB" or int(size) < 0 or key in values:
                return 0
            values[key] = int(size)
    if process.poll() is not None or _identity(path, os.getpid()) != before:
        return 0
    # Conservative lower bound of the intersection. Exclude shared mappings,
    # reclaimable pages, file-backed pages, swap, siblings and grandchildren.
    anon, private, rss = values["Anonymous"], values["Private_Dirty"], values["Rss"]
    if max(anon, private, values["LazyFree"]) > rss:
        return 0
    return max(0, anon + private - rss - values["LazyFree"]) // 1024


def resident_mib(live, proc=Path("/proc")):
    try:
        own_group = (proc / "self/cgroup").read_bytes()
    except OSError:
        return 0
    with _mutex:
        peers = [(row["workerMiB"], _children.get(row.get("_ticket"))) for row in live]
    seen, total = set(), 0
    for limit, process in peers:
        if process is None or process.pid in seen:
            continue
        seen.add(process.pid)
        try:
            credit = min(limit, _private_mib(process, own_group, proc))
        except (OSError, ValueError, KeyError, IndexError):
            credit = 0  # Missing or inconsistent observation keeps the full hold.
        total += credit
    return total
