"""Fixed local flock namespaces shared with older console processes.

All scans run inside the namespace's existing allocation lock. Only a live
kernel lock consumes capacity. A missing slot cannot be acquired by another
cooperating allocator during the scan. A release may cause a conservative
miss. The name list never depends on the lifetime count of past workers.
"""
from contextlib import ExitStack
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


def _scan(directory, held, width, pool):
    names = _POOL if pool else _AGENT
    base = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        selected = None
        busy, limit = 0, width
        for index, name in enumerate(names):
            # Always include older occupants above a reduced width, but
            # only create a file when actually looking for a new slot.
            candidate = held is not None and selected is None and index < width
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
                        held.callback(os.close, fd)
                        selected, fd = fd, None
            finally:
                if fd is not None:
                    os.close(fd)
        allowed = selected is not None and busy < limit
        if pool and allowed:
            data = str(width).encode("ascii")
            if os.pwrite(selected, data, 0) != len(data):
                raise OSError("incomplete quota slot metadata")
            os.ftruncate(selected, len(data))
        return busy, allowed
    finally:
        os.close(base)


def occupied(directory):
    return _scan(directory, None, 0, False)[0]


def claim(directory, held, width, *, pool=False):
    """Transfer only a granted slot outside the allocation lock."""
    if type(width) is not int or not 1 <= width <= len(_AGENT):
        raise ValueError("invalid capacity")
    with ExitStack() as candidate:
        if not _scan(directory, candidate, width, pool)[1]:
            return False
        # Do not leave denied/partially written slots visible as occupants.
        held.enter_context(candidate.pop_all())
        return True
