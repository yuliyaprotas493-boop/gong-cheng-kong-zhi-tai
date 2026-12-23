"""A temporary working set for existing goals. Never a separate task authority.

Only the elastic supervisor uses this store and only to update existing steps
and their own root/event stream. Ordinary ChannelTasks keeps its full API.
Unexpected relations or indexing limits select a full read before any edit.
"""
import os
from pathlib import Path

from channel_tasks_base import JsonSnapshot, StoreCorruptError, text_organization
from channel_tasks_baseline import _clone, _same
from channel_tasks_offsets import Ranges, _checksum, _MAX_LENGTH, lookup
from channel_tasks_projection import _GoalView, _check_tree, _project, _stable, _version
from orca.window_writer import splice


_MIN_SIZE = 262144
_EDITABLE = ("tasks", "mobile_events")
_UNSUITABLE = (ValueError, KeyError, OSError, TypeError, AttributeError, StoreCorruptError, RecursionError)


class _Index:
    """Validate uniqueness and hierarchy while the complete input is decoded."""
    def __init__(self, goal):
        self.goal = goal
        self.fixed = Ranges()
        self.active = Ranges()
        self.seen = {}
        self.descendant_parents = set()

    def observe(self, section, key, value):
        keys = self.seen.setdefault(section, set())
        if key in keys:
            raise ValueError("duplicate member in ledger")
        keys.add(key)
        if section == "tasks":
            if (not isinstance(value, dict) or value.get("id") != key or "parent" not in value
                    or (value["parent"] is not None and type(value["parent"]) is not str)):
                raise ValueError("unverified task relation")
            if value["parent"] is not None and value["parent"] != self.goal:
                self.descendant_parents.add(value["parent"])
            if key != self.goal and (value["parent"] == self.goal) != (value.get("root") == self.goal):
                raise ValueError("non-local goal hierarchy")

    def capture(self, section, key, base, text, start, end):
        # The read index is optional. Even with many channels/approvals, the
        # publication plan only needs offsets of this goal's mutable rows.
        self.fixed.capture(section, key, base, text, start, end)
        if section in _EDITABLE:
            self.active.capture(section, key, base, text, start, end)

    def finish(self, cls, data):
        if (self.seen.get(None) != set(cls._empty()) or type(data.get("schema_version")) is not int
                or not self.active.rows):
            raise ValueError("unsupported ledger shape")
        _check_tree(data, self.goal)
        if (not self.descendant_parents.isdisjoint(data["tasks"])
                or not isinstance(data["tasks"][self.goal].get("goalContract"), dict)
                or len(data["tasks"]) < 2 or set(data["mobile_events"]) != {self.goal}):
            raise ValueError("incomplete active goal")
        for table in _EDITABLE:
            if [r[1] for r in self.active.rows if r[0] == table] != list(data[table]):
                raise ValueError("incomplete ledger index")
        return tuple(self.fixed.rows or self.active.rows), bool(self.fixed.rows)


def _identity(task, root):
    # These are the only fields affected by construction, review and delivery.
    mutable = {"revision", "updated_at", "state"}
    if not root:
        mutable.update(("textExecution", "result", "error", "manualRepairAwaitingDispatch"))
    fields = {k: v for k, v in task.items() if k not in mutable}
    if root:
        fields["goalContract"] = {k: v for k, v in task["goalContract"].items() if k != "dispatchCount"}
    return fields


class _Window(JsonSnapshot):
    def __init__(self, path, goal, cls):
        super().__init__(path)
        self.key = Path(path).absolute(), goal
        self.goal, self.cls = goal, cls
        self.baseline = None

    def verified_data(self):
        """The same hierarchy and whole-file proof for scanning and execution."""
        index = _Index(self.goal)
        with self.path.open("rb") as stream:
            before = _version(os.fstat(stream.fileno()))
            cached = lookup(self.key, stream, self.cls._empty, complete=True)
            if cached is None:
                stream.seek(0)
                data, digest = _project(self.cls, self.path, stream, self.goal,
                                        index=index, observe=index.observe)
                rows, cacheable = index.finish(self.cls, data)
            else:
                data, digest, rows = cached
                self.cls._validate_data(self.path, data)
                _check_tree(data, self.goal)
                cacheable = True
            _stable(stream, self.path, before)
        return data, digest, rows, cacheable

    def read(self):
        self.full_read = False
        self.baseline = None
        self._segments = {}
        try:
            data, digest, rows, cacheable = self.verified_data()
            self.cacheable = cacheable
            self._segments = rows
            self._validated = digest.hex()
            self._published(self._validated, data)
            return data, self._validated
        except _UNSUITABLE:
            self.baseline = None
            full = super().read()
            self.full_read = True
            return full

    def _published(self, revision, data):
        self.baseline = _clone(data)
        self.signature = _checksum(self.key, revision, self._segments)
        # Share only verified byte ranges with status readers. They still
        # hash the entire current file and check each requested block.
        if self.cacheable and all(row[3] <= _MAX_LENGTH for row in self._segments):
            index = Ranges()
            index.rows = self._segments
            index.remember(self.key, bytes.fromhex(revision), data, complete=True)

    def _changes(self, data, tasks):
        if (tasks is None or _checksum(self.key, self._validated, self._segments) != self.signature
                or list(data) != list(self.baseline)):
            raise ValueError("invalid active ledger index or envelope")
        self.cls._validate_data(self.path, data)
        _check_tree(data, self.goal)
        changes = {}
        for table, previous in self.baseline.items():
            if table not in _EDITABLE:
                if not _same(data[table], previous):
                    raise ValueError("unrelated ledger section changed")
                continue
            current = tasks if table == "tasks" else data[table]
            if list(current) != list(previous) or list(data[table]) != list(previous):
                raise ValueError("new or missing ledger member")
            for key, row in current.items():
                if not _same(row, data[table][key]):
                    raise ValueError("inconsistent detached task")
                if _same(row, previous[key]):
                    continue
                if table == "tasks":
                    root = key == self.goal
                    if (not _same(_identity(row, root), _identity(previous[key], root))
                            or type(row.get("revision")) is not int
                            or row["revision"] <= previous[key]["revision"]):
                        raise ValueError("unexpected change to active task")
                changes[table, key] = row
        if (("mobile_events", self.goal) not in changes
                or not any(table == "tasks" for table, _ in changes)):
            raise ValueError("incomplete active ledger publication")
        return changes

    def _write(self, stream, data, tasks):
        if self.full_read:
            return super()._write(stream, data, tasks)
        if self.baseline is None:
            raise ValueError("active ledger baseline unavailable")
        changes = self._changes(data, tasks)
        return splice(text_organization, self.path, stream, self._segments, self.goal,
                      self._validated, changes, _stable, _version)

    def commit(self, expected, data, *, _detached_tasks=None):
        revision = super().commit(expected, data, _detached_tasks=_detached_tasks)
        if self.baseline is not None:
            self._published(revision, data)
        return revision


def _eligible(db, goal_id):
    try:
        return (isinstance(goal_id, str) and 0 < len(goal_id) <= 128
                and os.environ.get("CONSOLE_ACTIVE_LEDGER") != "0"
                and os.environ.get("CONSOLE_WAVE_LEDGER") != "0"
                and os.environ.get("BATCH_RUST_CHECK", "").strip() != "0"
                and Path(db).stat().st_size >= _MIN_SIZE)
    except OSError:
        return False


def inspect_for_tick(cls, db, goal_id):
    """Prime offsets for one eligible goal, never return a mutable store.

    A normal read projection is insufficient proof for a writer. Here the
    candidate scan performs the full structural validation. Later opens
    still hash all ledger bytes, verify the ranges and recheck the grant.
    """
    view = _verified_view(cls, db, goal_id) if _eligible(db, goal_id) else None
    return cls.goal_view(db, goal_id) if view is None else view


def _verified_view(cls, db, goal_id):
    """Release failed window state before entering the canonical read path."""
    try:
        window = _Window(db, goal_id, cls)
        data, digest, rows, cacheable = window.verified_data()
        if cacheable:
            index = Ranges()
            index.rows = rows
            index.remember(window.key, digest, data, complete=True)
        return _GoalView(cls, data, db)
    except _UNSUITABLE:
        return None


def open_for_tick(cls, db, goal_id):
    """Read the whole document, but retain only this goal's task bodies."""
    if not _eligible(db, goal_id):
        return cls(db)
    store = cls()
    store.path = Path(db)
    store._store = _Window(db, goal_id, cls)
    store.reload()
    return store
