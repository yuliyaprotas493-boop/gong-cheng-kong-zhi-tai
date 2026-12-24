"""Narrow reads of the authoritative file. No authorization or write methods."""
import fcntl
import hashlib
import os
import stat
import time
import threading
from pathlib import Path

from channel_tasks_base import JsonSnapshot, StoreCorruptError, TASK_STATES, goal_contract
from channel_tasks_baseline import _clone, _same
from channel_tasks_goal import _GoalMixin
from channel_tasks_offsets import Ranges, lookup
from orca.snapshot_reader import read_json


class _Replaced(ValueError):
    pass


def _version(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _stable(stream, path, before):
    if _version(os.fstat(stream.fileno())) != before or _version(path.stat()) != before:
        raise _Replaced("ledger changed during read")


def _project(cls, path, stream, task_id, *, index=None, observe=None, scan=False, request=None):
    goal = index is not None or scan
    skeleton = cls._empty()

    def select(table, key, value):
        if observe is not None:
            observe(table, key, value)
            if table == "counters":
                return True
        if table is None:
            return key in skeleton or (request is not None and key in ("goalPlanning", "goalReplanning"))
        if table == "goalReplanning" and request is not None:
            return value["goalId"] == task_id or key == task_id + ":1"
        if table == "goalPlanning" and request is not None:
            if key != request and value.get("envelope", {}).get("requestId") == request:
                raise ValueError("misplaced planning record")
            return key == request
        if table in ("tasks", "attention") and not isinstance(value, dict):
            raise ValueError("malformed ledger row")
        if table == "tasks":
            if request is not None and key != task_id and (_request(value) == request or value.get("id") == task_id):
                raise ValueError("duplicate planning request")
            if goal and "parent" not in value:
                raise ValueError("invalid branch")
            if isinstance(task_id, frozenset):
                return key in task_id or (scan and value.get("parent") in task_id)
            return key == task_id or (goal and value.get("parent") == task_id)
        if table == "mobile_events":
            # Validate every stream while retaining only the requested goal's
            # own bounded events, so cursor and step states share a revision.
            skeleton["mobile_events"] = {key: value}
            cls._validate_data(path, skeleton)
            skeleton["mobile_events"] = {}
            return key in task_id if scan else goal and key == task_id
        return goal and table in ("channels", "attention")

    digest = hashlib.sha256()
    data = read_json(stream, digest, select=select, index=index)
    return cls._validate_data(path, data), digest.digest()


_RETRY_LOCK_SECONDS = 0.5


def _retry_under_writer_lock(path, poll):
    # Match JsonSnapshot.commit, including its canonical path. Open only an
    # existing lock. Never acquire task/dispatch locks or invoke ACP here.
    lock_path = JsonSnapshot(path).lock_path
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("invalid ledger lock")
        deadline = time.monotonic() + _RETRY_LOCK_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    # A rename may already be visible while the writer is
                    # syncing the directory. Repeat the normal lock-free
                    # read once. A fresh digest and stable inode are still
                    # required. A second race or corrupt data stops the lane.
                    return poll()
                time.sleep(0.005)
        return poll()
    finally:
        os.close(fd)


class _CancellationGroup:
    """One detached, content-validated cancellation view per active worker group.

    Readers never queue behind dispatch/configuration locks. A poll can serve
    only callers already waiting when that poll starts. A later caller might
    have arrived after an owner cancellation and must see a fresh file.
    """
    def __init__(self, cls, path, ids):
        self.cls, self.path = cls, path
        self.ids = frozenset(ids)
        self.cached = None
        self.cv = threading.Condition()
        self.pending = []

    def _states(self, rows):
        states = {}
        for key in self.ids:
            row = rows.get(key)
            if row and row.get("id") == key and row.get("state") in TASK_STATES:
                states[key] = row["state"] == "cancelled"
        return states

    def published(self, store):
        # The committed baseline contains detached rows, so later in-memory
        # edits cannot change the digest's meaning. Never keep the baseline.
        if store._storage_revision and store.path.absolute() == self.path:
            states = self._states(store._committed_data["tasks"])
            self.cached = bytes.fromhex(store._storage_revision), states

    def _poll(self):
        with self.path.open("rb") as stream:
            before = _version(os.fstat(stream.fileno()))
            previous = self.cached
            if previous is not None:
                revision = hashlib.file_digest(stream, "sha256").digest()
                if revision == previous[0]:
                    _stable(stream, self.path, before)
                    return previous[1]
                stream.seek(0)
            data, digest = _project(self.cls, self.path, stream, self.ids)
            _stable(stream, self.path, before)
            if previous is not None and digest != revision:
                raise ValueError("ledger changed during revalidation")
            states = self._states(data["tasks"])
            self.cached = digest, states
            return states

    def _read(self):
        try:
            return self._poll()
        except _Replaced:
            return _retry_under_writer_lock(self.path, self._poll)

    def _check(self, key):
        # Store neither exceptions (they could retain a whole ledger in a
        # traceback) nor tasks in the queue. A missing key is an unknown stop.
        ticket = []
        with self.cv:
            self.pending.append(ticket)
            self.cv.wait_for(lambda: bool(ticket) or self.pending[0] is ticket)
            group = [] if ticket else self.pending[:]
        if group:
            states = {}
            try:
                states = self._read()
            except (OSError, KeyError, TypeError, ValueError, RecursionError, StoreCorruptError):
                self.cached = None
            finally:
                with self.cv:
                    for waiter in group:
                        waiter.append(states)
                    del self.pending[:len(group)]
                    self.cv.notify_all()
        if key not in ticket[0]:
            raise ValueError("task cancellation check unavailable")
        return ticket[0][key]

    def probe(self, task_id):
        return lambda: self._check(task_id)


def _cancel_probe(cls, path, task_id):
    return _CancellationGroup(cls, path, [task_id]).probe(task_id)


def _check_tree(data, goal_id):
    tasks = data["tasks"]
    root = tasks[goal_id]
    if root["parent"] is not None:
        raise ValueError("non-root goal")
    for key, task in tasks.items():
        if task["id"] != key or task["root"] != goal_id:
            raise ValueError("nonlocal tree")
        dependencies = (task.get("goalStep") or {}).get("dependencyIds", [])
        if any(dep not in tasks for dep in dependencies):
            raise ValueError("nonlocal dependency")


def _goal_data(cls, path, goal_id):
    data = _try_projection(cls, path, goal_id)
    # Release any failed projection and its traceback before a full read.
    return cls._load(path) if data is None else data


def _request(task):
    return (task.get("goalContract") or {}).get("contract", {}).get("requestId")


def _try_projection(cls, path, goal_id, *, request=None):
    try:
        if path.stat().st_size >= 262144 and isinstance(goal_id, str) and len(goal_id) <= 128:
            cache_key = (path, goal_id) if request is None else (path, goal_id, "planning", request)
            empty = cls._empty if request is None else lambda: dict(cls._empty(), goalPlanning={}, goalReplanning={})
            with path.open("rb") as stream:
                before = _version(os.fstat(stream.fileno()))
                data = lookup(cache_key, stream, empty)
                if data is not None:
                    _check_tree(data, goal_id)
                    _stable(stream, path, before)
                    return data
                stream.seek(0)
                index = Ranges()
                data, revision = _project(cls, path, stream, goal_id, index=index, request=request)
                _check_tree(data, goal_id)
                _stable(stream, path, before)
                index.remember(cache_key, revision, data)
                return data
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, StoreCorruptError):
        # Ambiguous structure, unsupported relationships or a concurrent
        # replace: let the canonical reader validate the current document.
        return None
    return None


class _GoalView(goal_contract._ReadOnlyContracts):
    """Expose just the queries used by load_goal and snapshot_status."""
    _queries = frozenset({
        "get_channel", "snapshot_ancestry", "mobile_events_since", "attention_queue",
        "_task_ref", "_channel_ref", "_open_attention_for", "_decision_pending",
        "_require_unblocked_ancestry",
    })

    def __init__(self, cls, data, path=None):
        self.path = Path(path).absolute() if path is not None else None
        self._reader = cls()
        self._reader._data = data
        self._lock = self._reader._lock
        self._last_contract = None
        self._data = {"attention": data["attention"]}

    def get_task(self, task_id):
        return _clone(self._task_ref(task_id))

    def children_of(self, task_id):
        self._task_ref(task_id)
        return [_clone(row) for row in self._reader._data["tasks"].values()
                if row["parent"] == task_id]

    # Run the same prompt checks against this view, including its private
    # contract comparison. No mutable ChannelTasks instance keeps a digest.
    text_input = _GoalMixin.text_input

    def _snapshot_digest(self, contract):
        previous = self._last_contract
        # Recheck nested values even when revision and identity match.
        # Python equality alone would conflate e.g. True and 1.
        if previous is not None and _same(previous[0], contract):
            return previous[1]
        detached = _clone(contract)
        signature = goal_contract.digest(detached)
        self._last_contract = detached, signature
        return signature

    def __getattr__(self, name):
        if name in self._queries:
            return getattr(self._reader, name)
        raise AttributeError(name)


class _ProjectionMixin:
    @classmethod
    def goal_view(cls, path, goal_id):
        return _GoalView(cls, _goal_data(cls, Path(path).absolute(), goal_id), path)

    @classmethod
    def goal_proof(cls, path, goal_id, request):
        """Read only this tree and its unique planning record. Never reuse a mutable window."""
        if not isinstance(request, str) or not request:
            raise ValueError("missing planning request")
        path = Path(path).absolute()
        data = _try_projection(cls, path, goal_id, request=request)
        if data is None:
            data = cls._load(path)
        roots = [k for k, t in data["tasks"].items() if _request(t) == request]
        if len(roots) != 1 or goal_id is not None and roots != [goal_id]:
            raise ValueError("ambiguous planning request")
        goal_id, = roots
        if [k for k, t in data["tasks"].items() if t.get("id") == goal_id] != roots:
            raise ValueError("ambiguous goal identity")
        plans = data["goalPlanning"]
        if [k for k, v in plans.items() if v.get("envelope", {}).get("requestId") == request] != [request]:
            raise ValueError("ambiguous planning record")
        data["tasks"] = {k: t for k, t in data["tasks"].items() if k == goal_id or t.get("parent") == goal_id}
        _check_tree(data, goal_id)
        data["goalPlanning"] = {request: plans[request]}
        view = _GoalView(cls, data, path)
        view.goal_id = goal_id
        view._data["goalPlanning"] = data["goalPlanning"]
        view._data["goalReplanning"] = {k: v for k, v in data.get("goalReplanning", {}).items()
                                        if v["goalId"] == goal_id or k == goal_id + ":1"}
        return view

    @classmethod
    def scan_goals(cls, path, ids):
        """One read-only projection for the wakeup queue's candidate goals."""
        ids = frozenset(ids)
        if len(ids) == 1:
            return cls.goal_view(path, next(iter(ids)))
        path = Path(path).absolute()
        try:
            with path.open("rb") as stream:
                before = _version(os.fstat(stream.fileno()))
                data, _ = _project(cls, path, stream, ids, scan=True)
                _stable(stream, path, before)
            tasks = data["tasks"]
            for key, task in tasks.items():
                root = task["root"]
                if (task["id"] != key or root not in ids or (key in ids and key != root)
                        or task["parent"] != (None if key == root else root)):
                    raise ValueError("nonlocal tree")
                for dep in (task.get("goalStep") or {}).get("dependencyIds", []):
                    if tasks[dep]["root"] != root:
                        raise ValueError("nonlocal dependency")
            return _GoalView(cls, data, path)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, StoreCorruptError):
            return cls(path)

    def cancellation_group(self, task_ids):
        if self.path is None:
            raise ValueError("durable ledger required")
        group = _CancellationGroup(type(self), self.path.absolute(), task_ids)
        group.published(self)
        return group

    def cancellation_check(self, task_id):
        if self.path is None:
            raise ValueError("durable ledger required")
        return _cancel_probe(type(self), self.path.absolute(), task_id)
