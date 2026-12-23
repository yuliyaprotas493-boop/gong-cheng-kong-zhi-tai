"""Group short operations on one goal's active ledger. No provider calls here.

The oldest waiter drains queued peers in its own phase and generation.
It never waits for a quorum, a timer, or a model. All workers keep their own
task, capacity and pool locks. Model calls only begin after durable publication.
"""
from contextlib import nullcontext
from copy import copy, deepcopy
from dataclasses import dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import threading

import dispatch_fence as fence
import elastic_admission
import model_resources as mr
import resource_config as cfg
import task_text as tt
from channels import goal_contract as gc
from channel_tasks_projection import _stable, _version
from channel_tasks import BlockedError, ChannelTaskError, ChannelTasks, RevisionConflictError


@dataclass(eq=False)
class _Request:
    phase: str
    generation: str | None
    task_id: str
    callback: object
    done: bool = False
    result: object = None
    error: BaseException | None = None

    def take_error(self):
        # Do not create an error -> frame -> pending request -> error cycle.
        error, self.error = self.error, None
        return error


class _Draft(ChannelTasks):
    """Private copy-on-write workspace for isolated goal step operations.

    Supported operations mutate only the child and its goal root. Use the
    original ChannelTasks methods for all checks and transitions. Mobile
    events are derived once by the canonical save, including each changed task.
    """
    def __init__(self, source):
        super().__init__()
        self.path = source.path
        self._data = dict(source._data, tasks=source._data["tasks"].copy())
        self.changed = False
        self.saved = False

    def save(self):
        self.saved = True

    def update(self, request, valid):
        rows = self._data["tasks"]
        task = self._task_ref(request.task_id)
        if not task.get("goalStep") or task.get("parent") != task["root"]:
            raise BlockedError("not an active goal worker")
        originals = {key: rows[key] for key in (request.task_id, task["root"])}
        self.saved = False
        try:
            rows.update({key: deepcopy(row) for key, row in originals.items()})
            result = request.callback(self, valid)
        except BaseException:
            rows.update(originals)
            raise
        if self.saved:
            self.changed = True
        else:
            rows.update(originals)
        return result


class DispatchWave:
    """One bounded queue per elastic tick. No cross-wave mutable cache."""
    def __init__(self, db, root, store, guard, ids, *, recovery=False):
        self.db = Path(db).resolve()
        self.root = Path(root).resolve()
        self.guard = guard
        self.store = store
        self.window_goal = getattr(store._store, "goal", None)
        # The plan is immutable during preflight. Its generation and current
        # authority are checked under the resource lock before *every* claim,
        # transmission and adoption. No slot is acquired by this lookup.
        self.resources = None if recovery else fence.snapshot(self.root, mr, cfg, guard)
        self.cancellations = store.cancellation_group(ids)
        self.pending = []
        self.first_grant = None
        self.admissions = (elastic_admission.Group(self.root, mr) if len(ids) > 1 and not recovery
                           and os.environ.get("CONSOLE_GROUP_ADMISSION") != "0" else None)
        self.cv = threading.Condition()

    def _fresh(self):
        # Reuse the already validated data only for an identical whole file.
        # A concurrent publisher can invalidate the reader's generation even
        # when file length and mtime are unchanged. The final CAS still runs.
        if self.store is None:
            if self.window_goal:
                from channel_tasks_window import open_for_tick
                self.store = open_for_tick(ChannelTasks, self.db, self.window_goal)
            else:
                self.store = ChannelTasks(self.db)
        store = self.store
        if store._store.path != self.db:
            raise BlockedError("ledger changed")
        fd = os.open(store._store.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            with self.db.open("rb") as source:
                before = _version(os.fstat(source.fileno()))
                current = hashlib.file_digest(source, "sha256").hexdigest()
                _stable(source, self.db, before)
            if current != store._storage_revision:
                store.reload()
                self.cancellations.published(store)
        return store

    def call(self, phase, task_id, operation, generation=None):
        request = _Request(phase, generation, task_id, operation)
        with self.cv:
            self.pending.append(request)
            self.cv.wait_for(lambda: request.done or self.pending[0] is request)
            if not request.done:
                # Each worker can have only one outstanding operation.
                # Claims may take one more snapshot before publication.
                # The oldest skipped waiter becomes leader immediately after us.
                group = [item for item in self.pending
                         if (item.phase, item.generation) == (phase, generation)]
            else:
                group = []
        if group:
            try:
                self._perform(group, phase, generation)
            except BaseException as exc:
                # Never hand out an uncommitted result after an interrupted
                # write. An ambiguous receipt stays on disk for recovery.
                self.store = None
                for item in group:
                    # A traceback per waiter must not retain other workers'
                    # current ledger or mutate their traceback as they unwind.
                    try:
                        item.error = copy(exc)
                    except Exception:
                        item.error = BlockedError("wave interrupted")
            finally:
                with self.cv:
                    for item in group:
                        item.done = True
                    self.pending[:] = [item for item in self.pending if not item.done]
                    self.cv.notify_all()
        if phase == "authorize" and self.first_grant is not None:
            # A timing hint only. Each lane still obtains its own grant.
            self.first_grant.set()
        if request.error is not None:
            raise request.take_error()
        return request.result

    def _claims(self, group, generation):
        """After drafting, admit already queued siblings once. Never wait for one."""
        yield from group
        with self.cv:
            if len(self.pending) <= len(group) or self.pending[0] is not group[0]:
                return
            # _Request uses object identity. Never run a callback under cv.
            original = set(group)
            tasks = {item.task_id for item in group}
            extra = []
            for item in self.pending:
                if (item not in original and item.phase == "claim" and item.generation == generation
                        and item.task_id not in tasks):
                    tasks.add(item.task_id)
                    extra.append(item)
            # call() releases this exact group, including after a failed
            # publication. A CAS retry rechecks it without another scan.
            group.extend(extra)
        yield from extra

    def _perform(self, group, phase, generation):
        writing = phase in ("claim", "receipt", "finalize")
        with tt.ledger_write(self.db) if writing else nullcontext():
            for attempt in range(3):
                guard = (fence.commit(self.root, mr, cfg, generation, self.guard, refresh=self._fresh)
                         if generation else nullcontext(fence.granted(self.guard, self._fresh())))
                with guard as valid:
                    store = self.store
                    if not valid and phase != "receipt":
                        raise BlockedError("worker authority changed")
                    draft = _Draft(store) if writing else None
                    join = (phase == "claim" and generation and attempt == 0
                            and os.environ.get("CONSOLE_CLAIM_JOIN") == "1")
                    for item in self._claims(group, generation) if join else group:
                        item.result = item.error = None
                        try:
                            if writing:
                                item.result = draft.update(item, valid)
                            else:
                                item.result = item.callback(store)
                        except (ChannelTaskError, ValueError, KeyError, OSError) as exc:
                            # An unrelated stale sibling cannot publish its
                            # own mutations or discard a valid receipt.
                            item.error = exc.with_traceback(None)
                    if phase == "authorize":
                        # Enrollment and task checks may have raced an owner
                        # change. No write CAS follows a read-only grant, so
                        # explicitly close that gap before releasing results.
                        if not fence.valid_locked(self.root, mr, cfg, generation, self.guard, store):
                            raise BlockedError("resource grant changed during authorization")
                        checked = store._storage_revision
                        if checked != self._fresh()._storage_revision:
                            if attempt == 2:
                                raise BlockedError("task changed during authorization")
                            continue
                    if not writing or not draft.changed:
                        return
                    if valid and generation and not fence.valid_locked(self.root, mr, cfg, generation, self.guard, store):
                        del draft
                        if phase == "receipt" and attempt < 2:
                            continue
                        raise BlockedError("authority changed before publication")
                    store._data["tasks"] = draft._data["tasks"]
                    del draft  # a CAS retry may reload an entire new ledger
                    try:
                        store.save()
                        self.cancellations.published(store)
                        return
                    except RevisionConflictError:
                        # save() reloaded the winning writer. Re-evaluate each
                        # original request and revision; no provider I/O here.
                        if attempt == 2:
                            raise

    def finalize(self, operations):
        """The supervisor already holds each child lock. No worker I/O."""
        generation = self.resources[3]
        group = [_Request("finalize", generation, key, callback) for key, callback in operations]
        self._perform(group, "finalize", generation)
        return [item.result if item.error is None else None for item in group]

    def _record(self, task, receipt, valid, store):
        generation = task["textExecution"].get("dispatchGeneration")
        if receipt.get("state") == "completed" and (
                not valid or not generation or receipt.get("dispatchGeneration") != generation):
            receipt = {**receipt, "state": "authority_changed"}
        receipt = tt.spend_intent.replay(self.root, receipt, task=task, store=store, adopting=True)
        return store.apply_text_receipt(task["id"], receipt, expected_revision=task["revision"])

    def recover(self, evidence, contract_digest):
        """Supervisor holds child locks. Fence each original generation separately."""
        def operation(task, receipt):
            identity = gc.digest(task)

            def record(store, valid):
                # Check again after waiting or a CAS retry. apply_text_receipt
                # verifies ancestry, original input, contract digest and expiry.
                if (gc.digest(store._task_ref(task["id"])) != identity or
                        store._task_ref(task["root"])["goalContract"]["digest"] != contract_digest):
                    raise BlockedError("claim changed")
                return self._record(task, receipt, valid, store)

            return record

        groups = {}
        results = {}
        for task, receipt in evidence:
            generation = task["textExecution"].get("dispatchGeneration")
            # A missing generation must still go through the resource fence.
            if not isinstance(generation, str) or not generation:
                generation = "unverified"
            request = _Request("receipt", generation, task["id"], operation(task, receipt))
            groups.setdefault(generation, []).append(request)
        for generation, group in groups.items():
            try:
                self._perform(group, "receipt", generation)
            except (ChannelTaskError, ValueError, OSError, KeyError, TypeError):
                # Do not reuse an ambiguous publication or lose earlier results.
                self.store = None
                break
            for item in group:
                if isinstance(item.error, ChannelTaskError):
                    results[item.task_id] = {"state": "stale_receipt"}
                elif item.error is None:
                    results[item.task_id] = item.result
        return results

    def receive(self, task, receipt):
        run = task["textExecution"]
        generation = run["dispatchGeneration"]

        def record(store, valid):
            return self._record(task, receipt, valid, store)

        try:
            return self.call("receipt", task["id"], record, generation)
        except ChannelTaskError:
            return {"id": task["id"], "state": "stale_receipt",
                    "invocation": run["invocation"], "receiptState": receipt.get("state")}


def active_window(store):
    return getattr(getattr(store, "_store", None), "baseline", None) is not None


def for_batch(db, root, store, guard, ids, *, recovery=False):
    # Unexpected/custom guard callbacks may depend on their original thread.
    # Preserve their serial re-checks instead of grouping them.
    if (not ids or (len(ids) == 1 and not active_window(store)) or len(set(ids)) != len(ids)
            or store is None or not isinstance(store, ChannelTasks)
            or not fence.shares_store(guard)
            or os.environ.get("CONSOLE_WAVE_LEDGER") == "0"):
        return None
    return DispatchWave(db, root, store, guard, ids, recovery=recovery)


def _starters(worker_mib):
    # The reservation is a size hint only. Single-lane launches minimize
    # latency on small clients. For heavier clients overlap a few independent
    # handshakes so one slow first allocation does not stall all startup work.
    if worker_mib < 256:
        return 1
    try:
        return max(1, min(4, len(os.sched_getaffinity(0))))
    except (AttributeError, OSError):
        return 1


def construct(executor, execute, batch, wave, initial, worker_mib):
    """Give the first independent steps a bounded head start on a cold launch.

    Do not serialize model calls. A slow or stuck setup must not block other
    steps. Keep ordinary and long-ledger waves fully concurrent so that their
    durable publishes can still coalesce. Preserve the planner's result order.
    """
    if (not initial or wave is None or len(batch) < 8 or active_window(wave.store)
            or os.environ.get("CONSOLE_FIRST_DISPATCH") == "0"):
        return list(executor.map(execute, batch))
    signal = wave.first_grant = threading.Event()
    count = _starters(worker_mib)
    workers = [executor.submit(execute, item) for item in batch[:count]]
    for worker in workers:
        worker.add_done_callback(lambda _: signal.set())
    signal.wait(.080)
    workers.extend(executor.submit(execute, item) for item in batch[count:])
    return [job.result() for job in workers]
