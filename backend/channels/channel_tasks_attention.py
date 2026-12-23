"""channel_tasks 拆分：ChannelTasks attention 队列/裁决方法（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

from copy import deepcopy

from channel_tasks_base import (
    ATTENTION_PRIORITY, ATTENTION_TYPES, TERMINAL_STATES,
    UNDISMISSABLE_TYPES, BlockedError, InvalidTransitionError,
    NotFoundError, PartialApprovalError, ValidationError, _now,
)
from channel_tasks_judge import _judge_batch, _judge_route_attention
from channel_tasks_route_cases import (
    _add_attention_case, _attention_values, _decide_case, _item_fact,
    _items_case, _route_attention_disabled,
)
from channel_tasks_rust import _value_field
from channel_tasks_validators import (
    _validate_add_value, _validate_answer_value, _validate_counts,
    _validate_indices, _validate_ok_value,
)


class _AttentionMixin:
    def add_attention_python(self, type_, title, task_id=None, body="",
                             items=None) -> dict:
        """Raise a question / approval / takeover / reply item.

        `items` (approval only) names the parts covered; approval must
        cover all of them or none.  Raising a question/approval on a
        running task parks it in `waiting` until settled.
        """
        with self._lock:
            if type_ not in ATTENTION_TYPES:
                raise ValidationError(f"unknown attention type: {type_!r}")
            if type_ == "failed":
                raise ValidationError(
                    "failed items are raised by fail(), not manually")
            if not isinstance(title, str) or not title.strip():
                raise ValidationError("attention title must be non-empty")
            if items and type_ != "approval":
                raise ValidationError("only approval items carry parts")
            if items is not None:
                items = [str(i) for i in items]
                if len(set(items)) != len(items):
                    raise ValidationError("approval parts must be unique")
            task = self._task_ref(task_id) if task_id else None
            if task is not None and task["state"] in TERMINAL_STATES \
                    and type_ in UNDISMISSABLE_TYPES:
                raise ValidationError(
                    f"cannot raise {type_} on a {task['state']} task")
            item = self._new_attention(type_, task_id, title.strip(),
                                       body, items)
            if task is not None and type_ in UNDISMISSABLE_TYPES:
                if task["state"] == "running":
                    self._transition_python(task, "waiting")
                else:
                    self._touch(task)
            self.save()
            return deepcopy(item)

    def add_attention(self, type_, title, task_id=None, body="",
                      items=None) -> dict:
        """守卫判定 Rust 单判定（add_attention kind）；落盘/停车
        变更留 Python，守卫不过/二进制故障不落任何变更。"""
        if _route_attention_disabled():
            return self.add_attention_python(type_, title, task_id, body,
                                             items)
        with self._lock:
            judged = _judge_route_attention(
                lambda: _add_attention_case(self, type_, title, task_id,
                                            items),
                _validate_add_value)
            task = self._task_ref(task_id) if task_id else None
            item = self._new_attention(type_, task_id, judged["title"],
                                       body, judged["items"])
            if task is not None and type_ in UNDISMISSABLE_TYPES:
                if task["state"] == "running":
                    self._transition(task, "waiting")
                else:
                    self._touch(task)
            self.save()
            return deepcopy(item)

    def get_attention(self, attention_id) -> dict:
        item = self._data["attention"].get(attention_id)
        if item is None:
            raise NotFoundError(f"no such attention item: {attention_id}")
        return deepcopy(item)

    def _attention_ref(self, attention_id) -> dict:
        item = self._data["attention"].get(attention_id)
        if item is None:
            raise NotFoundError(f"no such attention item: {attention_id}")
        return item

    def attention_queue_python(self) -> list:
        # 原判定：回滚与矩阵 oracle
        """Open items, blocking decisions first, then oldest first."""
        open_items = [a for a in self._data["attention"].values()
                      if a["state"] == "open"]
        open_items.sort(key=lambda a: (ATTENTION_PRIORITY[a["type"]],
                                       a["created_at"], a["id"]))
        return [deepcopy(a) for a in open_items]

    def attention_queue(self) -> list:
        """Rust 单判定排序（attention_queue kind，返回下标序）；
        二进制故障 fail-closed 抛错，不造绿队列。"""
        if _route_attention_disabled():
            return self.attention_queue_python()
        values, container_error = _attention_values(self)
        indices = _judge_route_attention(
            lambda: _items_case("attention_queue", values, container_error),
            lambda v: _validate_indices(v, len(values)))
        return [deepcopy(values[i]) for i in indices]

    def attention_counts_python(self) -> dict:
        counts = {t: 0 for t in ATTENTION_TYPES}
        for item in self._data["attention"].values():
            if item["state"] == "open":
                counts[item["type"]] += 1
        # Replies are informational: they never count as "needs me".
        needs = sum(n for t, n in counts.items() if t != "reply")
        return {
            "needs_count": needs,
            "reply_count": counts["reply"],
            "total_open": needs + counts["reply"],
            "by_type": counts,
        }

    def attention_counts(self) -> dict:
        """Rust 单判定计数（attention_counts kind）；形状护栏核
        by_type 全集/求和一致/不超条目数，畸形 fail-closed。"""
        if _route_attention_disabled():
            return self.attention_counts_python()
        values, container_error = _attention_values(self)
        return _judge_route_attention(
            lambda: _items_case("attention_counts", values, container_error),
            lambda v: _validate_counts(v, len(values)))

    def attention_counts_and_queue(self):
        """counts+queue 一次批量判定 spawn（加速Rust11 batch-check，
        原两判定两次 spawn）；共用同一条目事实快照，处理序 counts
        先于 queue 与原两调用一致，首错抛出不造绿。回滚
        ROUTE_ATTENTION_RUST_CHECK=0 走原 Python 两判定，
        BATCH_RUST_CHECK=0 逐条单 spawn（_judge_batch 内降级）。"""
        if _route_attention_disabled():
            return (self.attention_counts_python(),
                    self.attention_queue_python())
        values, container_error = _attention_values(self)
        counts, indices = _judge_batch([
            ("route-attention",
             lambda: _items_case("attention_counts", values,
                                 container_error),
             lambda v: _validate_counts(v, len(values))),
            ("route-attention",
             lambda: _items_case("attention_queue", values,
                                 container_error),
             lambda v: _validate_indices(v, len(values))),
        ])
        return counts, [deepcopy(values[i]) for i in indices]

    def _close_attention(self, item, state, resolution) -> None:
        item["state"] = state
        item["resolution"] = resolution
        item["resolved_at"] = _now()
        item["revision"] += 1

    def _require_open(self, item) -> None:
        if item["state"] != "open":
            raise InvalidTransitionError(
                f"attention {item['id']} is already {item['state']}")

    def dismiss_attention_python(self, attention_id) -> dict:
        """Wave an item away.  Approval/question may not be ignored."""
        with self._lock:
            item = self._attention_ref(attention_id)
            self._require_open(item)
            if item["type"] in UNDISMISSABLE_TYPES:
                raise BlockedError(
                    f"{item['type']} {attention_id} cannot be ignored; "
                    f"it must be "
                    f"{'decided' if item['type'] == 'approval' else 'answered'}")
            self._close_attention(item, "dismissed", "dismissed")
            self.save()
            return deepcopy(item)

    def dismiss_attention(self, attention_id) -> dict:
        """守卫 Rust 单判定（dismiss kind）；关闭/落盘留 Python。"""
        if _route_attention_disabled():
            return self.dismiss_attention_python(attention_id)
        with self._lock:
            item = self._attention_ref(attention_id)
            _judge_route_attention(
                lambda: {"kind": "dismiss", "item": _item_fact(item),
                         "attentionId": _value_field(attention_id)},
                _validate_ok_value)
            self._close_attention(item, "dismissed", "dismissed")
            self.save()
            return deepcopy(item)

    def answer_question_python(self, attention_id, answer) -> dict:
        with self._lock:
            item = self._attention_ref(attention_id)
            self._require_open(item)
            if item["type"] != "question":
                raise ValidationError(
                    f"attention {attention_id} is {item['type']}, "
                    f"not a question")
            if not isinstance(answer, str) or not answer.strip():
                raise ValidationError("answer must be non-empty")
            self._close_attention(item, "resolved", answer.strip())
            self._wake_task_after_attention_python(item)
            self.save()
            return deepcopy(item)

    def answer_question(self, attention_id, answer) -> dict:
        """守卫 Rust 单判定（answer kind，返回 strip 后答案）；
        关闭/唤醒/落盘留 Python。"""
        if _route_attention_disabled():
            return self.answer_question_python(attention_id, answer)
        with self._lock:
            item = self._attention_ref(attention_id)
            stripped = _judge_route_attention(
                lambda: {"kind": "answer", "item": _item_fact(item),
                         "attentionId": _value_field(attention_id),
                         "answer": _value_field(answer)},
                _validate_answer_value)
            self._close_attention(item, "resolved", stripped)
            self._wake_task_after_attention(item)
            self.save()
            return deepcopy(item)

    def decide_approval_python(self, attention_id, approved,
                               item_ids=None) -> dict:
        """Approve all parts or reject all; partial approval is refused.

        `item_ids` may be omitted (the decision covers every part) or
        must name exactly the full set of parts.  Naming a subset --
        or unknown parts -- raises PartialApprovalError and leaves
        the item open.  Approval wakes the task to `queued`;
        rejection parks it in `paused` with the reason recorded.
        """
        with self._lock:
            item = self._attention_ref(attention_id)
            self._require_open(item)
            if item["type"] != "approval":
                raise ValidationError(
                    f"attention {attention_id} is {item['type']}, "
                    f"not an approval")
            if type(approved) is not bool:
                raise ValidationError("approval must be an explicit boolean")
            parts = item["items"]
            if item_ids is not None:
                named = [str(i) for i in item_ids]
                if set(named) != set(parts) or len(named) != len(parts):
                    raise PartialApprovalError(
                        f"approval {attention_id} covers {parts!r}; "
                        f"partial approval of {named!r} is not allowed "
                        f"-- approve all or reject all")
            if approved:
                self._close_attention(item, "resolved", "approved")
                self._wake_task_after_attention_python(item)
            else:
                self._close_attention(item, "resolved", "rejected")
                task = self._data["tasks"].get(item["task_id"] or "")
                if task is not None and task["state"] in (
                        "waiting", "running", "queued", "paused"):
                    task["state"] = "paused"
                    task["error"] = "approval rejected"
                    self._touch(task)
            self.save()
            return deepcopy(item)

    def decide_approval(self, attention_id, approved, item_ids=None) -> dict:
        """守卫 Rust 单判定（decide kind，含部分批准禁止）；关闭/
        唤醒/驳回停车/落盘留 Python，守卫不过条目保持 open。"""
        if _route_attention_disabled():
            return self.decide_approval_python(attention_id, approved,
                                               item_ids)
        with self._lock:
            item = self._attention_ref(attention_id)
            _judge_route_attention(
                lambda: _decide_case(item, attention_id, approved,
                                     item_ids),
                _validate_ok_value)
            if approved:
                self._close_attention(item, "resolved", "approved")
                self._wake_task_after_attention(item)
            else:
                self._close_attention(item, "resolved", "rejected")
                task = self._data["tasks"].get(item["task_id"] or "")
                if task is not None and task["state"] in (
                        "waiting", "running", "queued", "paused"):
                    task["state"] = "paused"
                    task["error"] = "approval rejected"
                    self._touch(task)
            self.save()
            return deepcopy(item)
