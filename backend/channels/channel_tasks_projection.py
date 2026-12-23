"""Narrow reads of the authoritative file. No authorization or write methods."""
import hashlib
import os
from pathlib import Path

from channel_tasks_base import StoreCorruptError, TASK_STATES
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
            # Use precisely the full reader's validation even on unrelated
            # event streams, but keep no event history in a task-state view.
            skeleton["mobile_events"] = {key: value}
            cls._validate_data(path, skeleton)
            skeleton["mobile_events"] = {}
        return goal and table in ("channels", "attention")

    digest = hashlib.sha256()
    data = read_json(stream, digest, select=select, index=index)
    return cls._validate_data(path, data), digest.digest()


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
                # A sibling may publish a valid replacement while we hash.
                # Read that version once. Persistent churn still fails closed.
                return poll()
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


class _GoalView:
    """Expose just the queries used by load_goal and snapshot_status."""
    _queries = frozenset({
        "get_task", "get_channel", "children_of", "text_input", "snapshot_ancestry",
        "_task_ref", "_channel_ref", "_open_attention_for", "_decision_pending",
        "_require_unblocked_ancestry",
    })

    def __init__(self, cls, data):
        self._reader = cls()
        self._reader._data = data
        self._data = {"attention": data["attention"]}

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
