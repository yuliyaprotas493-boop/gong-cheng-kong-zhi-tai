"""channel_tasks 拆分：ChannelTasks attention 唤醒/接管/控制台导出（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path

from channel_tasks_base import (
    EXPORT_SCHEMA, UNDISMISSABLE_TYPES, ValidationError, _now,
)
from channel_tasks_judge import _judge_route_attention
from channel_tasks_route_cases import (
    _item_fact, _route_attention_disabled, _wake_case,
)
from channel_tasks_rust import _value_field
from channel_tasks_validators import _validate_ok_value, _validate_wake_value


class _AttentionExportMixin:
    def _wake_task_after_attention_python(self, item) -> None:
        # oracle/回滚口径：open 过滤与迁移走 *_python，避免自比
        task = self._data["tasks"].get(item["task_id"] or "")
        if task is None:
            return
        if any(a["type"] in UNDISMISSABLE_TYPES
               for a in self._open_attention_for_python(task["id"])):
            self._touch(task)
            return
        if task["state"] == "waiting" \
                and not self._unsettled_children(task["id"]):
            self._transition_python(task, "queued")
        else:
            self._touch(task)

    def _wake_task_after_attention(self, item) -> None:
        """选路判定 Rust 单判定（wake_after_attention kind：noop/
        touch_blocked/queue/touch）；迁移/touch 留 Python，判定
        故障 fail-closed 不迁移不 touch 不造绿。"""
        if _route_attention_disabled():
            return self._wake_task_after_attention_python(item)
        holder = {}

        def make_case():
            case, holder["task"], holder["category"] = _wake_case(
                self, item)
            return case

        value = _judge_route_attention(
            make_case,
            lambda v: _validate_wake_value(v, holder["category"]))
        task = holder["task"]
        if value == "noop":
            return
        if value == "queue":
            self._transition(task, "queued")
        else:
            # touch_blocked: another decision still blocks this task;
            # touch: resolving a decision cannot undo a manual pause
            # or earlier rejection.
            self._touch(task)

    def resolve_takeover_python(self, attention_id, new_owner) -> dict:
        """Settle a takeover by handing the task branch to new_owner."""
        with self._lock:
            item = self._attention_ref(attention_id)
            self._require_open(item)
            if item["type"] != "takeover":
                raise ValidationError(
                    f"attention {attention_id} is {item['type']}, "
                    f"not a takeover")
            if not item["task_id"]:
                raise ValidationError("takeover item has no task to hand over")
            # reassign() closes the takeover item on the branch root.
            self.reassign(item["task_id"], new_owner)
            if item["state"] == "open":
                self._close_attention(item, "resolved",
                                      f"reassigned to {new_owner}")
                self.save()
            return deepcopy(item)

    def resolve_takeover(self, attention_id, new_owner) -> dict:
        """守卫 Rust 单判定（takeover kind）；reassign/关闭/落盘
        留 Python。"""
        if _route_attention_disabled():
            return self.resolve_takeover_python(attention_id, new_owner)
        with self._lock:
            item = self._attention_ref(attention_id)
            _judge_route_attention(
                lambda: {"kind": "takeover", "item": _item_fact(item),
                         "attentionId": _value_field(attention_id)},
                _validate_ok_value)
            self.reassign(item["task_id"], new_owner)
            if item["state"] == "open":
                self._close_attention(item, "resolved",
                                      f"reassigned to {new_owner}")
                self.save()
            return deepcopy(item)

    # ------------------------------------------------------------------
    # console export
    # ------------------------------------------------------------------
    def export_console(self) -> dict:
        with self._lock:
            # counts+queue 一次批量判定 spawn（加速Rust11）；queue
            # 判定提前到 tasks 行构建前，持锁纯读无变更，结果等价；
            # 双畸形（attention+tasks）时异常序与原两 spawn 路径
            # 可能不同，拒绝方向同为抛错不落盘（明标保留）。
            counts, queue = self.attention_counts_and_queue()
            children = {}
            for task in self._data["tasks"].values():
                children.setdefault(task["parent"], []).append(task["id"])
            tasks = []
            for task in self._data["tasks"].values():
                row = deepcopy(task)
                if isinstance(row.get("goalContract"), dict):
                    goal = row["goalContract"]
                    row["goalContract"] = {key: goal[key] for key in
                        ("version", "planRevision", "dispatchCount") if key in goal}
                # Rejected draft bodies and previous execution details remain private.
                if "textAttemptHistory" in row:
                    row["repairCount"] = len(row.pop("textAttemptHistory"))
                row["children"] = children.get(task["id"], [])
                tasks.append(row)
            return {
                "schema": EXPORT_SCHEMA,
                "generated_at": _now(),
                "needs_count": counts["needs_count"],
                "reply_count": counts["reply_count"],
                "total_open": counts["total_open"],
                "counts_by_type": counts["by_type"],
                "attention": queue,
                "channels": self.list_channels(),
                "tasks": tasks,
            }

    def write_console_export(self, out_path) -> dict:
        payload = self.export_console()
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(out.parent), prefix=out.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=1)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, out)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return payload
