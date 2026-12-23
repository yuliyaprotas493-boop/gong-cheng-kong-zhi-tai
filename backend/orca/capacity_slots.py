"""Fixed local flock namespaces shared with older console processes.

All scans run inside the namespace's existing allocation lock. Only a live
kernel lock consumes capacity. A missing slot cannot be acquired by another
cooperating allocator during the scan. A release may cause a conservative
miss. The name list never depends on the lifetime count of past workers.
"""
from contextlib import ExitStack
from durable_files import lock
import fcntl
import os
import stat

_AGENT = tuple(f"slot-{i}.lock" for i in range(50))
_POOL = tuple(str(i) for i in range(50))
_WIDTHS = {str(n).encode("ascii"): n for n in range(1, 51)}
_FLAGS = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK


def _open(directory, name, create):
    try:
        fd = os.open(name, _FLAGS | (os.O_CREAT if create else 0), 0o600, dir_fd=directory)
    except FileNotFoundError:
        if create:
            raise
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("invalid slot file")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _scan(directory, count, width, pool, provisional):
    names = _POOL if pool else _AGENT
    base = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        selected = []
        busy, limit = 0, width
        for index, name in enumerate(names):
            # Always include older occupants above a reduced width, but
            # only create a file when actually looking for a new slot.
            candidate = len(selected) < count and index < width
            fd = _open(base, name, candidate)
            if fd is None:
                continue
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    busy += 1
                    if pool:
                        active = _WIDTHS.get(os.pread(fd, 3, 0))
                        if active is None:
                            raise ValueError("invalid active pool lease")
                        limit = min(limit, active)
                else:
                    if candidate:
                        lease = provisional.enter_context(ExitStack())
                        lease.callback(os.close, fd)
                        selected.append((fd, lease))
                        fd = None
            finally:
                if fd is not None:
                    os.close(fd)
        grants = selected[:max(0, limit - busy)]
        if pool:
            data = str(width).encode("ascii")
            for fd, _ in grants:
                if os.pwrite(fd, data, 0) != len(data):
                    raise OSError("incomplete quota slot metadata")
                os.ftruncate(fd, len(data))
        return busy, grants
    finally:
        os.close(base)


def occupied(directory):
    return _scan(directory, 0, 0, False, None)[0]


def _claim_many(directory, holders, width, pool):
    """Transfer dedicated fds only after validating every live slot and write."""
    if type(width) is not int or not 1 <= width <= len(_AGENT):
        raise ValueError("invalid capacity")
    with ExitStack() as provisional:
        _, grants = _scan(directory, len(holders), width, pool, provisional)
        for held, (_, lease) in zip(holders, grants):
            held.enter_context(lease.pop_all())
        return [i < len(grants) for i in range(len(holders))]


def claim(directory, held, width, *, pool=False):
    """For callers already holding the namespace's allocation lock."""
    return _claim_many(directory, [held], width, pool)[0]


def acquire(directory, held, width, *, pool=False, group=None):
    """Share a scan only across identical namespaces and capacity limits."""
    def allocate(holders):
        with lock(directory / ".allocate.lock"):
            return _claim_many(directory, holders, width, pool)

    if group is None:
        return allocate([held])[0]
    if type(width) is not int or type(pool) is not bool:
        raise ValueError("invalid capacity")
    return group.slots(directory, width, pool).submit(held, allocate)
