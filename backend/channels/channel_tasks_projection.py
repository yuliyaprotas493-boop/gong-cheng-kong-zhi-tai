"""Narrow reads of the authoritative file. No authorization or write methods."""
import fcntl
import hashlib
import os
import stat
import time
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


def _project(cls, path, stream, task_id, *, index=None):
    goal = index is not None
    skeleton = cls._empty()

    def select(table, key, value):
        if table is None:
            return key in skeleton
        if table in ("tasks", "attention") and not isinstance(value, dict):
            raise ValueError("malformed ledger row")
        if table == "tasks":
            if goal and "parent" not in value:
                raise ValueError("invalid branch")
            return key == task_id or (goal and value.get("parent") == task_id)
        if table == "mobile_events":
            # Validate every stream while retaining only the requested goal's
            # own bounded events, so cursor and step states share a revision.
            skeleton["mobile_events"] = {key: value}
            cls._validate_data(path, skeleton)
            skeleton["mobile_events"] = {}
            return goal and key == task_id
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
                    raise
                time.sleep(0.005)
        return poll()
    finally:
        os.close(fd)


def _cancel_probe(cls, path, task_id):
    # Keep only one validated digest and one boolean. Never retain the store
    # or trust a mutable task object, task revision, file size or timestamp.
    cached = None

    def poll():
        nonlocal cached
        with path.open("rb") as stream:
            before = _version(os.fstat(stream.fileno()))
            previous = cached
            if previous is not None:
                revision = hashlib.file_digest(stream, "sha256").digest()
                if revision == previous[0]:
                    _stable(stream, path, before)
                    return previous[1]
                stream.seek(0)
            data, digest = _project(cls, path, stream, task_id)
            _stable(stream, path, before)
            if previous is not None and digest != revision:
                raise ValueError("ledger changed during revalidation")
            task = data["tasks"][task_id]
            if task.get("id") != task_id or task.get("state") not in TASK_STATES:
                raise ValueError("invalid task identity or state")
            cancelled = task["state"] == "cancelled"
            cached = digest, cancelled
            return cancelled

    def check():
        nonlocal cached
        try:
            try:
                return poll()
            except _Replaced:
                # Serialize just this retry against cooperating publishers.
                # The same digest, schema and replacement checks still apply.
                return _retry_under_writer_lock(path, poll)
        except (OSError, KeyError, ValueError, RecursionError, StoreCorruptError) as exc:
            cached = None
            # ACP catches errors and marks the cancellation as a failed
            # state check. A True return would imply an explicit owner stop.
            raise ValueError("task cancellation check unavailable") from exc

    return check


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
    try:
        if path.stat().st_size >= 262144 and isinstance(goal_id, str) and len(goal_id) <= 128:
            cache_key = path, goal_id
            with path.open("rb") as stream:
                before = _version(os.fstat(stream.fileno()))
                data = lookup(cache_key, stream, cls._empty)
                if data is not None:
                    _check_tree(data, goal_id)
                    _stable(stream, path, before)
                    return data
                stream.seek(0)
                index = Ranges()
                data, revision = _project(cls, path, stream, goal_id, index=index)
                _check_tree(data, goal_id)
                _stable(stream, path, before)
                index.remember(cache_key, revision, data)
                return data
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, StoreCorruptError):
        # Ambiguous structure, unsupported relationships or a concurrent
        # replace: let the canonical reader validate the current document.
        pass
    return cls._load(path)


class _GoalView(goal_contract._ReadOnlyContracts):
    """Expose just the queries used by load_goal and snapshot_status."""
    _queries = frozenset({
        "get_channel", "snapshot_ancestry", "mobile_events_since", "attention_queue",
        "_task_ref", "_channel_ref", "_open_attention_for", "_decision_pending",
        "_require_unblocked_ancestry",
    })

    def __init__(self, cls, data):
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
        return _GoalView(cls, _goal_data(cls, Path(path).absolute(), goal_id))

    def cancellation_check(self, task_id):
        if self.path is None:
            raise ValueError("durable ledger required")
        return _cancel_probe(type(self), self.path.absolute(), task_id)
