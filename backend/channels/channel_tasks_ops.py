"""channel_tasks 拆分：ChannelTasks 事件/迁移/派发判定方法（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

from copy import deepcopy

from channel_tasks_base import (
    ACTIVE_STATES, MOBILE_EVENT_LIMIT_PER_GOAL, TERMINAL_STATES,
    TRANSITIONS, UNDISMISSABLE_TYPES,
    BlockedError, InvalidTransitionError, RevisionConflictError,
    StoreCorruptError, ValidationError, _check_member_name_python, _now,
)
from channel_tasks_judge import _judge_or_unavailable, _judge_route_attention, _batch_disabled, _run_batch_rust
from channel_tasks_route_cases import _require_member_case, _route_attention_disabled
from channel_tasks_rust import (
    _RustUnavailable, _ancestry_case, _dispatch_case, _revision_case,
    _rust_disabled, _transition_case,
)
from channel_tasks_validators import _validate_member_value


class _OpsMixin:
    def _append_mobile_event(self, root_id, task_id, kind, at=None, **details) -> None:
        streams = self._data.setdefault("mobile_events", {})
        stream = streams.get(root_id)
        if stream is None:
            stream = {"seq": 0, "discardedThrough": 0,
                      "lastEventAt": "", "events": []}
            streams[root_id] = stream
        stream["seq"] += 1
        event = {"seq": stream["seq"], "at": at or _now(), "kind": kind,
                 "taskId": task_id}
        for key, value in details.items():
            if value is not None:
                event[key] = value
        stream["events"].append(event)
        stream["lastEventAt"] = event["at"]
        if len(stream["events"]) > MOBILE_EVENT_LIMIT_PER_GOAL:
            removed = stream["events"].pop(0)
            stream["discardedThrough"] = removed["seq"]

    def _record_committed_changes(self) -> None:
        previous = self._committed_data or self._empty()
        old_tasks = previous.get("tasks", {})
        tasks = self._data.get("tasks", {})
        changes = []
        for task_id in sorted(tasks):
            task = tasks[task_id]
            root_id = task.get("root") or task_id
            root = tasks.get(root_id)
            if root is None or not isinstance(root.get("goalContract"), dict):
                continue
            old_root = old_tasks.get(root_id)
            old_task = old_tasks.get(task_id)
            old_goal = old_root is not None and isinstance(old_root.get("goalContract"), dict)
            if not old_goal:
                kind = ("goal_created" if task_id == root_id and old_task is None else
                        "goal_enrolled" if task_id == root_id else "task_created")
                details = {"revision": task.get("revision"), "state": task.get("state")}
                at = task.get("created_at") or task.get("updated_at")
            elif old_task is None:
                kind = "task_created"
                details = {"revision": task.get("revision"), "state": task.get("state")}
                at = task.get("created_at") or task.get("updated_at")
            elif old_task != task:
                if old_task.get("state") != task.get("state"):
                    kind = "task_state"
                    details = {"revision": task.get("revision"),
                               "state": task.get("state"),
                               "stateFrom": old_task.get("state"),
                               "stateTo": task.get("state")}
                else:
                    kind = "task_updated"
                    details = {"revision": task.get("revision"),
                               "state": task.get("state")}
                at = task.get("updated_at") or _now()
            else:
                continue
            changes.append((at or "", task_id, kind, root_id, details))

        old_attention = previous.get("attention", {})
        for attention_id in sorted(self._data.get("attention", {})):
            item = self._data["attention"][attention_id]
            task = tasks.get(item.get("task_id") or "")
            if task is None:
                continue
            root_id = task.get("root") or task["id"]
            root = tasks.get(root_id)
            if root is None or not isinstance(root.get("goalContract"), dict):
                continue
            old_item = old_attention.get(attention_id)
            if old_item is None:
                kind, at = "attention_opened", item.get("created_at")
                state = "open"
            elif old_item.get("state") == "open" and item.get("state") != "open":
                kind, at = "attention_closed", item.get("resolved_at")
                state = item.get("state")
            else:
                continue
            details = {"attentionId": attention_id,
                       "attentionType": item.get("type"),
                       "attentionState": state}
            changes.append((at or "", item.get("task_id") or "", kind,
                            root_id, details))

        for at, task_id, kind, root_id, details in sorted(changes, key=lambda row: row[:4]):
            self._append_mobile_event(root_id, task_id, kind, at=at, **details)

    def _touch(self, task) -> None:
        task["revision"] += 1
        task["updated_at"] = _now()

    def _check_revision_python(self, task, expected_revision) -> None:
        # 原判定：回滚与矩阵 oracle（生产走 Rust 单判定 _check_revision）
        if (expected_revision is not None
                and expected_revision != task["revision"]):
            raise RevisionConflictError(
                f"task {task['id']} is at revision {task['revision']}, "
                f"not {expected_revision}")

    def _check_revision(self, task, expected_revision) -> None:
        """Rust 单判定；二进制故障 fail-closed 抛 ChannelTaskError。"""
        if _rust_disabled():
            return self._check_revision_python(task, expected_revision)
        _judge_or_unavailable(
            lambda: _revision_case(task, expected_revision), ("ok",))

    def _transition_python(self, task, new_state) -> None:
        # 原判定：回滚与矩阵 oracle（生产走 Rust 单判定 _transition）
        if new_state == task["state"]:
            return
        if new_state not in TRANSITIONS[task["state"]]:
            raise InvalidTransitionError(
                f"task {task['id']}: {task['state']} -> {new_state} "
                f"is not allowed")
        task["state"] = new_state
        self._touch(task)

    def _transition(self, task, new_state) -> None:
        """Rust 单判定合法性；apply 时落状态+touch，noop 不动。

        二进制故障 fail-closed 抛 ChannelTaskError unavailable，
        不落任何变更。每次迁移 spawn 一次 console-core（同前批先例）。
        """
        if _rust_disabled():
            return self._transition_python(task, new_state)
        value = _judge_or_unavailable(
            lambda: _transition_case(task, new_state), ("noop", "apply"))
        if value == "apply":
            task["state"] = new_state
            self._touch(task)

    def _active_children(self, task_id) -> list:
        return [t for t in self._data["tasks"].values()
                if t["parent"] == task_id
                and t["state"] in ACTIVE_STATES]

    def _require_member_python(self, channel_id, owner) -> str:
        # 原判定：回滚与矩阵 oracle
        owner = _check_member_name_python(owner)
        channel = self._channel_ref(channel_id)
        if owner not in channel["members"]:
            raise ValidationError(
                f"{owner!r} is not a member of channel {channel_id!r}")
        return owner

    def _require_member(self, channel_id, owner) -> str:
        """Rust 单判定（route-attention-check require_member）。"""
        if _route_attention_disabled():
            return self._require_member_python(channel_id, owner)
        return _judge_route_attention(
            lambda: _require_member_case(self, channel_id, owner),
            _validate_member_value)

    def _unsettled_children(self, task_id):
        return [t for t in self._data["tasks"].values()
                if t["parent"] == task_id and t["state"] not in TERMINAL_STATES]

    def _decision_pending(self, task_id):
        return any(a["type"] in UNDISMISSABLE_TYPES for a in self._open_attention_for(task_id))

    def _decision_pending_python(self, task_id):
        # oracle/回滚口径：不经 Rust _open_attention_for，避免自比
        return any(a["type"] in UNDISMISSABLE_TYPES
                   for a in self._open_attention_for_python(task_id))

    def _require_unblocked_ancestry_python(self, task):
        """原判定（回滚/oracle）。Local authorization guard."""
        seen = set()
        node = task
        while node is not None:
            tid = node["id"]
            if tid in seen:
                raise StoreCorruptError("task ancestry cycle")
            seen.add(tid)
            if self._decision_pending_python(tid):
                raise BlockedError(f"task {tid} has an unsettled approval/question")
            if node is not task and node["state"] in ("paused", "failed", "cancelled", "completed"):
                raise BlockedError(f"ancestor {tid} is {node['state']}")
            node = self._task_ref(node["parent"]) if node["parent"] else None

    def _require_unblocked_ancestry(self, task):
        """Rust 单判定；二进制故障 fail-closed 抛 BlockedError。

        Local authorization guard. Does not prove external agents
        have stopped.
        """
        if _rust_disabled():
            return self._require_unblocked_ancestry_python(task)
        try:
            _judge_or_unavailable(
                lambda: _ancestry_case(self, task), ("ok",))
        except _RustUnavailable as exc:
            # unavailable 收敛为 BlockedError（拒绝方向），语义异常
            # （Blocked/StoreCorrupt/KeyError 等）原样透传
            raise BlockedError(str(exc)) from exc

    def snapshot_ancestry(self, tasks):
        """Read-only snapshot hint. Never reuse this for a write or claim."""
        if len(tasks) < 2 or _rust_disabled() or _batch_disabled():
            return None
        try:
            entries = [("channel-task", _ancestry_case(self, t)) for t in tasks]
            outcomes = _run_batch_rust(entries)
        except (_RustUnavailable, RecursionError, ValueError):
            return {t["id"]: False for t in tasks}
        return {t["id"]: outcome["status"] == "ok" and outcome.get("value") == "ok"
                for t, outcome in zip(tasks, outcomes, strict=True)}

    def dispatch_blocker_python(self, task_id, *, claimed=False):
        """原判定（回滚/oracle）：legacy queue eligibility。"""
        with self._lock:
            task = self._task_ref(task_id)
            if task.get("goalContract") is not None or task.get("goalStep") is not None:
                return "managed_goal"
            if task.get("textExecution") is not None:
                return "managed_text"
            if task["state"] != ("running" if claimed else "queued"):
                return "not_dispatchable"
            try:
                self._require_unblocked_ancestry_python(task)
            except BlockedError:
                return "approval_or_ancestor"
            if self._unsettled_children(task_id):
                return "unsettled_children"
            return None

    def dispatch_blocker(self, task_id, *, claimed=False):
        """Rust 单判定；二进制故障 fail-closed 返回阻塞串。

        Read-only legacy queue eligibility from the authoritative
        task tree. 任务查找（_task_ref 的 NotFound/不可哈希）为事实
        提取，在本层先行，与原判定顺序一致。
        """
        if _rust_disabled():
            return self.dispatch_blocker_python(task_id, claimed=claimed)
        with self._lock:
            task = self._task_ref(task_id)
            try:
                return _judge_or_unavailable(
                    lambda: _dispatch_case(self, task, task_id, claimed),
                    (None, "managed_goal", "managed_text",
                     "not_dispatchable", "approval_or_ancestor",
                     "unsettled_children"))
            except _RustUnavailable:
                return "check_unavailable"

    # -- single-task lifecycle ------------------------------------------
    def start(self, task_id, expected_revision=None) -> dict:
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            if task.get("textExecution") is not None or task.get("goalContract") is not None or task.get("goalStep") is not None:
                raise BlockedError("managed task requires its authorized runner")
            if task["state"] not in ("queued", "waiting"):
                raise InvalidTransitionError(f"task {task_id} is {task['state']}; cannot start again")
            self._require_unblocked_ancestry(task)
            if self._unsettled_children(task_id):
                raise BlockedError(f"task {task_id} has unsettled children")
            self._transition(task, "running")
            self.save()
            return deepcopy(task)
