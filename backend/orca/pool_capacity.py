"""Bounded shared quota pools. Old clients still take the same exclusive lock."""
from contextlib import contextmanager, ExitStack
import fcntl
import json
import math
import os

from durable_files import atomic_json, lock


def cooling_until(path):
    try:
        value = json.loads(path.read_text()).get("until", 0)
    except FileNotFoundError:
        return 0
    except (ValueError, AttributeError, RecursionError):
        return math.inf
    return value if type(value) in (float, int) and 0 <= value < math.inf else math.inf


def extend_cooldown(path, deadline):
    # A faster later reply may not shorten a sibling's rate limit.
    with lock(path.with_suffix(".cooldown.lock")):
        if deadline > cooling_until(path):
            atomic_json(path, {"until": deadline, "reason": "provider_quota"})


@contextmanager
def _shared(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield


@contextmanager
def acquire(path, width=1):
    """Hold one real pool slot. The tightest live width wins across hosts.

    This is a single-machine filesystem lock. Normal seats, probes and legacy
    entry points remain exclusive even when another host opts into sharing.
    """
    if type(width) is not int or not 1 <= width <= 50:
        raise ValueError("invalid quota pool width")
    original = path.with_suffix(".lock")
    if width == 1:
        with lock(original, nonblocking=True):
            yield
        return
    slots = path.with_suffix(".slots")
    with _shared(original), ExitStack() as held:
        with lock(slots / ".allocate.lock"):
            busy, limit, selected = 0, width, None
            # Never infer an extra slot from a changed policy. Count older
            # occupants above a lowered limit as well, up to the host cap.
            for i in range(50):
                entry = slots / str(i)
                if selected is not None and not entry.exists():
                    continue
                with ExitStack() as probe:
                    try:
                        probe.enter_context(lock(entry, nonblocking=True))
                    except BlockingIOError:
                        active = int(entry.read_text())
                        if not 1 <= active <= 50:
                            raise ValueError("invalid active pool lease")
                        limit = min(limit, active)
                        busy += 1
                    else:
                        if selected is None and i < width:
                            selected = entry
                            held.enter_context(probe.pop_all())
            if selected is None or busy >= limit:
                raise BlockingIOError("quota pool full")
            selected.write_text(str(width))
        yield


class _Held:
    """One thread may borrow this slot for a bound call before its context exits."""
    def __init__(self, path, admission):
        import threading
        self.owner = os.getpid(), threading.get_ident()
        self.path = path
        self.width, self.pool, self.ticket = admission.width, admission.pool, admission.ticket
        self.revision = admission.revision
        self.busy = False


@contextmanager
def preclaim(path, admission):
    with acquire(path, admission.width):
        token = _Held(path, admission)
        try:
            yield token
        finally:
            token.owner = None


@contextmanager
def slot(path, admission):
    if not isinstance(admission, _Held):
        with acquire(path, admission.width if admission is not None else 1):
            yield
        return
    import threading
    if (admission.path != path or admission.busy or
            admission.owner != (os.getpid(), threading.get_ident())):
        raise ValueError("invalid pool reservation")
    admission.busy = True
    try:
        yield
    finally:
        admission.busy = False


def available(path, width):
    """Hint only. A later preclaim must obtain the actual slot before a ledger claim."""
    if not path.with_suffix(".lock").exists():
        return True
    try:
        with acquire(path, width):
            return True
    except BlockingIOError:
        return False
