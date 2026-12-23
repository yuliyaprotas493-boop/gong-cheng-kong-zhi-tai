"""Combine queued lock acquisitions for one local wave, without a timer.

Each worker owns its ExitStack. A leader populates those stacks while the
submitting threads are blocked. A planner result grants no slots.
"""
from concurrent.futures import Future
from pathlib import Path
import threading


class Queue:
    def __init__(self):
        self._pending = []
        self._queue = threading.Lock()
        self._leader = threading.Lock()

    def submit(self, item, apply):
        ticket = Future()
        with self._queue:
            self._pending.append((ticket, item))
        with self._leader:
            if not ticket.done():
                with self._queue:
                    requests, self._pending = self._pending, []
                try:
                    # No worker may start its model or release its stack
                    # until the allocation lock is gone.
                    results = apply([entry for _, entry in requests])
                    if len(results) != len(requests):
                        raise ValueError("missing admission decisions")
                except BaseException:
                    # Abort the pass. Every caller unwinds its own leases.
                    for reply, _ in requests:
                        reply.set_exception(OSError("lease group interrupted"))
                    raise
                for (reply, _), reason in zip(requests, results):
                    reply.set_result(reason)
            return ticket.result()


class Group:
    def __init__(self, root, runtime):
        self.root = Path(root).resolve()
        self.runtime = runtime
        self._leases = Queue()
        self._slots = {}
        self._mutex = threading.Lock()

    def slots(self, directory, width, pool):
        key = (directory, width, pool)
        with self._mutex:
            if key not in self._slots:
                self._slots[key] = Queue()
            return self._slots[key]

    def admit(self, root, runtime, scan, operation):
        path = Path(root)
        if runtime is not self.runtime or (path != self.root and path.resolve() != self.root):
            raise ValueError("lease group does not match the resource directory")

        def apply(claims):
            results = []
            # A departure during this pass is conservatively counted.
            with scan() as (live, busy):
                for claim in claims:
                    reason = claim(live, busy)
                    results.append(reason)
                    if reason is None:
                        busy += 1
            return results

        return self._leases.submit(operation, apply)
