"""channel_tasks 拆分：ChannelTasks 持久化/频道/任务基础方法（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import threading
from copy import deepcopy
from pathlib import Path

from channel_tasks_base import (
    ATTENTION_TYPES, MOBILE_EVENT_FIELDS, MOBILE_EVENT_KINDS,
    MOBILE_EVENT_LIMIT_PER_GOAL, MOBILE_EVENT_PAGE_LIMIT, SCHEMA_VERSION,
    TASK_STATES, JsonSnapshot, NotFoundError, RevisionConflictError,
    SnapshotConflict, SnapshotCorrupt, StoreCorruptError, ValidationError,
    _MENTION_RE, _now,
)
from channel_tasks_route_cases import _check_member_name


class _StoreMixin:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._lock = threading.RLock()
        self._data = self._empty()
        self._committed_data = deepcopy(self._data)
        self._store = JsonSnapshot(self.path) if self.path is not None else None
        self._storage_revision = None
        if self._store is not None:
            self.reload()

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------
    @staticmethod
    def _empty() -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "counters": {"channel": 0, "task": 0, "attention": 0},
            "channels": {},
            "tasks": {},
            "attention": {},
            "mobile_events": {},
        }

    @staticmethod
    def _validate_data(path, data):
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            raise StoreCorruptError(f"unsupported store format in {path}")
        for key in ("counters", "channels", "tasks", "attention"):
            if not isinstance(data.get(key), dict):
                raise StoreCorruptError(f"store {path} missing {key!r} object")
        streams = data.setdefault("mobile_events", {})
        if not isinstance(streams, dict):
            raise StoreCorruptError(f"store {path} has invalid mobile event streams")
        for goal_id, stream in streams.items():
            if (not isinstance(goal_id, str) or not isinstance(stream, dict)
                    or set(stream) != {"seq", "discardedThrough", "lastEventAt", "events"}
                    or type(stream.get("seq")) is not int or stream["seq"] < 0
                    or type(stream.get("discardedThrough")) is not int
                    or not 0 <= stream["discardedThrough"] <= stream["seq"]
                    or not isinstance(stream.get("lastEventAt"), str)
                    or not isinstance(stream.get("events"), list)
                    or len(stream["events"]) > MOBILE_EVENT_LIMIT_PER_GOAL):
                raise StoreCorruptError(f"store {path} has an invalid mobile event stream")
            previous = stream["discardedThrough"]
            for event in stream["events"]:
                if (not isinstance(event, dict) or set(event) - MOBILE_EVENT_FIELDS
                        or not {"seq", "at", "kind", "taskId"}.issubset(event)
                        or type(event["seq"]) is not int or event["seq"] != previous + 1
                        or not isinstance(event["kind"], str)
                        or event["kind"] not in MOBILE_EVENT_KINDS
                        or not isinstance(event["at"], str) or not event["at"]
                        or not isinstance(event["taskId"], str) or not event["taskId"]
                        or ("revision" in event and (type(event["revision"]) is not int or event["revision"] < 1))
                        or any(event.get(key) is not None
                               and (not isinstance(event[key], str) or event[key] not in TASK_STATES)
                               for key in ("state", "stateFrom", "stateTo"))
                        or ("attentionId" in event and
                            (not isinstance(event["attentionId"], str) or not event["attentionId"]))
                        or ("attentionType" in event and
                            (not isinstance(event["attentionType"], str)
                             or event["attentionType"] not in ATTENTION_TYPES))
                        or ("attentionState" in event and
                            (not isinstance(event["attentionState"], str)
                             or event["attentionState"] not in
                             ("open", "resolved", "dismissed", "cancelled")))):
                    raise StoreCorruptError(f"store {path} has an invalid mobile event")
                previous = event["seq"]
            if previous != stream["seq"]:
                raise StoreCorruptError(f"store {path} mobile event cursor is inconsistent")
        return data

    def reload(self):
        """Discard local edits and read the current committed snapshot."""
        if self._store is None:
            return
        with self._lock:
            self._data = None
            try:
                data, revision = self._store.read()
            except (OSError, SnapshotCorrupt) as exc:
                raise StoreCorruptError(f"cannot load store {self.path}: {exc}") from exc
            data = self._empty() if revision is None else self._validate_data(self.path, data)
            self._data, self._storage_revision = data, revision
            self._committed_data = deepcopy(data)

    def save(self) -> None:
        """Publish only against the version read; never overwrite a newer claim."""
        with self._lock:
            if self._data is None:
                raise StoreCorruptError("store unavailable; reload first")
            self._record_committed_changes()
            if self._store is None:
                self._committed_data = deepcopy(self._data)
                return
            try:
                self._storage_revision = self._store.commit(self._storage_revision, self._data)
                self._committed_data = deepcopy(self._data)
            except SnapshotConflict as exc:
                self.reload()
                raise RevisionConflictError("channel snapshot changed; reload and re-evaluate") from exc
            except (OSError, SnapshotCorrupt, ValueError, TypeError) as exc:
                self.reload()
                raise StoreCorruptError("channel snapshot commit failed") from exc

    def _next_id(self, kind: str, prefix: str) -> str:
        self._data["counters"][kind] += 1
        return f"{prefix}-{self._data['counters'][kind]:04d}"

    # ------------------------------------------------------------------
    # channels
    # ------------------------------------------------------------------
    def create_channel(self, name, lead, instructions="", members=None,
                       channel_id=None) -> dict:
        with self._lock:
            if not isinstance(name, str) or not name.strip():
                raise ValidationError("channel name must be non-empty")
            lead = _check_member_name(lead)
            member_list = []
            for member in members or []:
                member = _check_member_name(member)
                if member not in member_list:
                    member_list.append(member)
            if lead not in member_list:
                member_list.insert(0, lead)
            cid = channel_id or self._next_id("channel", "ch")
            if cid in self._data["channels"]:
                raise ValidationError(f"channel already exists: {cid}")
            now = _now()
            channel = {
                "id": cid,
                "name": name.strip(),
                "lead": lead,
                "instructions": instructions or "",
                "members": member_list,
                "revision": 1,
                "created_at": now,
                "updated_at": now,
            }
            self._data["channels"][cid] = channel
            self.save()
            return deepcopy(channel)

    def get_channel(self, channel_id) -> dict:
        channel = self._data["channels"].get(channel_id)
        if channel is None:
            raise NotFoundError(f"no such channel: {channel_id}")
        return deepcopy(channel)

    def list_channels(self) -> list:
        return [deepcopy(c) for c in self._data["channels"].values()]

    def update_channel(self, channel_id, *, lead=None, instructions=None,
                       add_members=None) -> dict:
        with self._lock:
            channel = self._channel_ref(channel_id)
            additions = [_check_member_name(member) for member in (add_members or [])]
            if lead is not None:
                lead = _check_member_name(lead)
            for member in additions:
                if member not in channel["members"]:
                    channel["members"].append(member)
            if lead is not None:
                if lead not in channel["members"]:
                    channel["members"].append(lead)
                channel["lead"] = lead
            if instructions is not None:
                channel["instructions"] = instructions
            channel["revision"] += 1
            channel["updated_at"] = _now()
            self.save()
            return deepcopy(channel)

    def _channel_ref(self, channel_id) -> dict:
        channel = self._data["channels"].get(channel_id)
        if channel is None:
            raise NotFoundError(f"no such channel: {channel_id}")
        return channel

    # ------------------------------------------------------------------
    # routing: leading @member, otherwise the lead
    # ------------------------------------------------------------------
    @staticmethod
    def route_python(channel: dict, text: str):
        """Return (owner, instruction) for a message in `channel`.

        Only a mention at the very start of the message routes; a
        mention anywhere else is ordinary text for the lead.
        """
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("message text must be non-empty")
        stripped = text.lstrip()
        match = _MENTION_RE.match(stripped)
        if match:
            owner = match.group(1)
            if owner not in channel["members"]:
                raise ValidationError(
                    f"@{owner} is not a member of channel "
                    f"{channel['id']!r}; refusing to reroute silently")
            instruction = (match.group(2) or "").strip()
            if not instruction:
                raise ValidationError("message after @mention is empty")
            return owner, instruction
        return channel["lead"], text.strip()

    def post_message(self, channel_id, text) -> dict:
        """Route a channel message into a new root task (queued)."""
        with self._lock:
            channel = self._channel_ref(channel_id)
            owner, instruction = self.route(channel, text)
            task = self._new_task(channel_id, owner, instruction,
                                  parent=None, root=None)
            self.save()
            return deepcopy(task)

    # ------------------------------------------------------------------
    # tasks
    # ------------------------------------------------------------------
    def _new_task(self, channel_id, owner, instruction, parent, root) -> dict:
        task_id = self._next_id("task", "t")
        now = _now()
        task = {
            "id": task_id,
            "root": root or task_id,
            "parent": parent,
            "channel_id": channel_id,
            "owner": owner,
            "state": "queued",
            "instruction": instruction,
            "error": None,
            "result": None,
            "revision": 1,
            "created_at": now,
            "updated_at": now,
        }
        self._data["tasks"][task_id] = task
        return task

    def _task_ref(self, task_id) -> dict:
        task = self._data["tasks"].get(task_id)
        if task is None:
            raise NotFoundError(f"no such task: {task_id}")
        return task

    def get_task(self, task_id) -> dict:
        return deepcopy(self._task_ref(task_id))

    def list_tasks(self, channel_id=None, state=None, owner=None) -> list:
        tasks = list(self._data["tasks"].values())
        if channel_id is not None:
            tasks = [t for t in tasks if t["channel_id"] == channel_id]
        if state is not None:
            tasks = [t for t in tasks if t["state"] == state]
        if owner is not None:
            tasks = [t for t in tasks if t["owner"] == owner]
        return [deepcopy(t) for t in tasks]

    def children_of(self, task_id) -> list:
        self._task_ref(task_id)
        return [deepcopy(t) for t in self._data["tasks"].values()
                if t["parent"] == task_id]

    def mobile_events_since(self, goal_id, cursor=0,
                            limit=MOBILE_EVENT_PAGE_LIMIT) -> dict:
        """Read only sanitized events for one goal; stale cursors require snapshot reset."""
        if cursor is not None and (type(cursor) is not int or cursor < 0):
            raise ValidationError("event cursor must be a non-negative integer")
        if type(limit) is not int or not 1 <= limit <= MOBILE_EVENT_PAGE_LIMIT:
            raise ValidationError("event page size is invalid")
        with self._lock:
            root = self._task_ref(goal_id)
            if root["root"] != goal_id or not isinstance(root.get("goalContract"), dict):
                raise ValidationError("event history requires an authorized goal root")
            stream = self._data.get("mobile_events", {}).get(goal_id)
            latest = stream["seq"] if stream else 0
            events = stream["events"] if stream else []
            if cursor is None:
                return {"items": [], "cursor": latest, "latest": latest,
                        "resetRequired": False, "more": False}
            discarded = stream["discardedThrough"] if stream else 0
            gap = (cursor > latest or cursor < discarded
                   or (bool(events) and cursor < events[0]["seq"] - 1)
                   or (not events and cursor < latest))
            if gap:
                return {"items": [], "cursor": latest, "latest": latest,
                        "resetRequired": True, "more": False}
            batch = [event for event in events if event["seq"] > cursor][:limit]
            through = batch[-1]["seq"] if batch else cursor
            return {"items": deepcopy(batch), "cursor": through, "latest": latest,
                    "resetRequired": False, "more": through < latest}

    def branch_of(self, task_id) -> list:
        """The task plus every descendant, parents before children."""
        root = self._task_ref(task_id)
        branch, queue = [], [root]
        while queue:
            node = queue.pop(0)
            branch.append(node)
            queue.extend(t for t in self._data["tasks"].values()
                         if t["parent"] == node["id"])
        return branch  # internal refs; callers copy as needed
