"""channel_tasks 拆分：ChannelTasks 分支操作/attention 新建方法（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

from copy import deepcopy

from channel_tasks_base import (
    TERMINAL_STATES, UNDISMISSABLE_TYPES, BlockedError,
    InvalidTransitionError, _now,
)
from channel_tasks_branch_cases import _branch_case
from channel_tasks_judge import _judge_route_attention
from channel_tasks_route_cases import (
    _attention_values, _items_case, _raise_failed_case,
    _route_attention_disabled,
)
from channel_tasks_rust import _value_field
from channel_tasks_validators import (
    _validate_branch_plan, _validate_indices, _validate_raise_failed_value,
)


class _BranchMixin:
    def cancel_python(self, task_id, expected_revision=None) -> list:
        # 原判定：回滚与矩阵 oracle
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision_python(task, expected_revision)
            if task["state"] in TERMINAL_STATES:
                raise InvalidTransitionError(
                    f"task {task_id} is already {task['state']}")
            cancelled = []
            for node in self.branch_of(task_id):
                if node["state"] in TERMINAL_STATES:
                    continue
                self._transition_python(node, "cancelled")
                cancelled.append(deepcopy(node))
                for item in self._open_attention_for_python(node["id"]):
                    self._close_attention(item, "cancelled",
                                          "task branch cancelled")
            self._after_child_terminal_python(task)
            self.save()
            return cancelled

    def cancel(self, task_id, expected_revision=None) -> list:
        """Cancel the whole branch; terminal nodes are untouched.

        判定 Rust 单判定 branch_cancel plan；判定故障 fail-closed
        零变更不落盘，apply 按原顺序 transition/close/父唤醒/save。
        """
        if _route_attention_disabled():
            return self.cancel_python(task_id, expected_revision)
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            holder = {}

            def make_case():
                case, holder["category"], holder["tasks"], \
                    holder["items"], holder["root_index"] = \
                    _branch_case(self, "branch_cancel", task_id, task)
                return case

            plan = _judge_route_attention(
                make_case,
                lambda v: _validate_branch_plan(
                    v, "branch_cancel", holder["category"],
                    len(holder["tasks"]), len(holder["items"]),
                    holder["root_index"]))
            cancelled = []
            for step in plan["steps"]:
                node = holder["tasks"][step["task"]]
                if step["op"] == "wake_parent":
                    self._transition(node, "queued")
                    continue
                self._transition(node, "cancelled")
                cancelled.append(deepcopy(node))
                for i in step["close"]:
                    self._close_attention(holder["items"][i], "cancelled",
                                          "task branch cancelled")
            self.save()
            return cancelled

    def resume_python(self, task_id, expected_revision=None) -> list:
        # 原判定：回滚与矩阵 oracle
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision_python(task, expected_revision)
            if task["state"] in TERMINAL_STATES:
                raise InvalidTransitionError(
                    f"task {task_id} is already {task['state']}")
            branch = self.branch_of(task_id)
            for node in branch:
                for item in self._open_attention_for_python(node["id"]):
                    if item["type"] in UNDISMISSABLE_TYPES:
                        raise BlockedError(
                            f"{item['type']} {item['id']} on task "
                            f"{node['id']} must be settled before resume")
            resumed = []
            for node in reversed(branch):
                if node["state"] in ("paused", "failed"):
                    self._transition_python(node, "queued")
                    node["error"] = None
                    resumed.append(deepcopy(node))
                    for item in self._open_attention_for_python(node["id"]):
                        if item["type"] == "failed":
                            self._close_attention(item, "resolved",
                                                  "task resumed")
                elif node["state"] == "waiting" \
                        and not self._unsettled_children(node["id"]):
                    self._transition_python(node, "queued")
                    resumed.append(deepcopy(node))
            self.save()
            return resumed

    def resume(self, task_id, expected_revision=None) -> list:
        """Resume the whole branch back to queued where it can run.

        Refused while an approval/question item is open in the branch:
        those decisions may not be bypassed by resuming around them.
        判定 Rust 单判定 branch_resume plan；判定故障 fail-closed
        零变更不落盘，apply 按原逆序 transition/close/save。
        """
        if _route_attention_disabled():
            return self.resume_python(task_id, expected_revision)
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            holder = {}

            def make_case():
                case, holder["category"], holder["tasks"], \
                    holder["items"], holder["root_index"] = \
                    _branch_case(self, "branch_resume", task_id, task)
                return case

            plan = _judge_route_attention(
                make_case,
                lambda v: _validate_branch_plan(
                    v, "branch_resume", holder["category"],
                    len(holder["tasks"]), len(holder["items"]),
                    holder["root_index"]))
            resumed = []
            for step in plan["steps"]:
                node = holder["tasks"][step["task"]]
                self._transition(node, "queued")
                if step["clearError"]:
                    node["error"] = None
                resumed.append(deepcopy(node))
                for i in step["close"]:
                    self._close_attention(holder["items"][i], "resolved",
                                          "task resumed")
            self.save()
            return resumed

    def reassign_python(self, task_id, new_owner,
                        expected_revision=None) -> list:
        # 原判定：回滚与矩阵 oracle
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision_python(task, expected_revision)
            if task["state"] in TERMINAL_STATES:
                raise InvalidTransitionError(
                    f"task {task_id} is already {task['state']}")
            if any(n.get("goalContract") is not None or n.get("goalStep") is not None for n in self.branch_of(task_id)):
                raise BlockedError("immutable goal plan cannot be reassigned in place")
            new_owner = self._require_member_python(
                task["channel_id"], new_owner)
            changed = []
            for node in self.branch_of(task_id):
                if node["state"] in TERMINAL_STATES:
                    continue
                node["owner"] = new_owner
                if node["state"] == "running":
                    node["state"] = "queued"
                self._touch(node)
                changed.append(deepcopy(node))
            for item in self._open_attention_for_python(task_id):
                if item["type"] == "takeover":
                    self._close_attention(item, "resolved",
                                          f"reassigned to {new_owner}")
            self.save()
            return changed

    def reassign(self, task_id, new_owner, expected_revision=None) -> list:
        """Hand the whole branch to a new owner.

        Non-terminal nodes change owner; running nodes return to
        `queued`, waiting nodes with active children stay waiting.
        Open approval/question items stay open for the new owner;
        an open takeover item on the branch root is settled by this.
        判定 Rust 单判定 branch_reassign plan（含 goal 守卫与成员
        判定）；判定故障 fail-closed 零变更不落盘，apply 按原顺序
        owner/touch/close takeover/save。
        """
        if _route_attention_disabled():
            return self.reassign_python(task_id, new_owner,
                                        expected_revision)
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            holder = {}

            def make_case():
                case, holder["category"], holder["tasks"], \
                    holder["items"], holder["root_index"] = \
                    _branch_case(self, "branch_reassign", task_id, task,
                                 new_owner=new_owner)
                return case

            expected_owner = (new_owner.strip()
                              if isinstance(new_owner, str) else None)
            plan = _judge_route_attention(
                make_case,
                lambda v: _validate_branch_plan(
                    v, "branch_reassign", holder["category"],
                    len(holder["tasks"]), len(holder["items"]),
                    holder["root_index"],
                    expected_owner=expected_owner))
            owner = plan["newOwner"]
            changed = []
            for step in plan["steps"]:
                node = holder["tasks"][step["task"]]
                node["owner"] = owner
                if step["toQueued"]:
                    node["state"] = "queued"
                self._touch(node)
                changed.append(deepcopy(node))
            for i in plan["closeTakeover"]:
                self._close_attention(holder["items"][i], "resolved",
                                      f"reassigned to {owner}")
            self.save()
            return changed

    # ------------------------------------------------------------------
    # attention queue ("needs me")
    # ------------------------------------------------------------------
    def _open_attention_for_python(self, task_id) -> list:
        # 原判定：回滚与矩阵 oracle
        return [a for a in self._data["attention"].values()
                if a["task_id"] == task_id and a["state"] == "open"]

    def _open_attention_for(self, task_id) -> list:
        """Rust 单判定过滤（route-attention-check open_attention）；
        每次调用 spawn 一次 console-core（同前批先例）。"""
        if _route_attention_disabled():
            return self._open_attention_for_python(task_id)
        values, container_error = _attention_values(self)
        indices = _judge_route_attention(
            lambda: _items_case("open_attention", values, container_error,
                                taskId=_value_field(task_id)),
            lambda v: _validate_indices(v, len(values)))
        return [values[i] for i in indices]

    def _new_attention(self, type_, task_id, title, body="", items=None):
        item_id = self._next_id("attention", "a")
        channel_id = None
        if task_id is not None:
            channel_id = self._task_ref(task_id)["channel_id"]
        item = {
            "id": item_id,
            "type": type_,
            "task_id": task_id,
            "channel_id": channel_id,
            "title": title,
            "body": body or "",
            "items": list(items) if items else [],
            "state": "open",
            "resolution": None,
            "revision": 1,
            "created_at": _now(),
            "resolved_at": None,
        }
        self._data["attention"][item_id] = item
        return item

    def _raise_failed_attention_python(self, task) -> None:
        # 原判定：回滚与矩阵 oracle（open 过滤走 *_python 不自比）
        for item in self._open_attention_for_python(task["id"]):
            if item["type"] == "failed":
                return  # one open failed item per task
        self._new_attention(
            "failed", task["id"],
            title=f"Task failed: {task['instruction'][:80]}",
            body=task["error"] or "")

    def _raise_failed_attention(self, task) -> None:
        """去重判定 Rust 单判定（raise_failed kind：skip/raise）；
        新建条目留 Python，判定故障 fail-closed 不新建不造绿。"""
        if _route_attention_disabled():
            return self._raise_failed_attention_python(task)
        holder = {}

        def make_case():
            case, holder["category"] = _raise_failed_case(self, task)
            return case

        value = _judge_route_attention(
            make_case,
            lambda v: _validate_raise_failed_value(v, holder["category"]))
        if value == "skip":
            return  # one open failed item per task
        self._new_attention(
            "failed", task["id"],
            title=f"Task failed: {task['instruction'][:80]}",
            body=task["error"] or "")
