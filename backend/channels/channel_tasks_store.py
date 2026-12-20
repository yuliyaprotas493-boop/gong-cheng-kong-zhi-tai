"""channel_tasks 拆分：ChannelTasks 类组装（mixin 合成）。
_load/route 两方法因引用 ChannelTasks 本名留在组装类内（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

from pathlib import Path

from channel_tasks_attention import _AttentionMixin
from channel_tasks_attention_export import _AttentionExportMixin
from channel_tasks_base import JsonSnapshot, SnapshotCorrupt, StoreCorruptError
from channel_tasks_branch import _BranchMixin
from channel_tasks_goal import _GoalMixin
from channel_tasks_judge import _judge_route_attention
from channel_tasks_lifecycle import _LifecycleMixin
from channel_tasks_ops import _OpsMixin
from channel_tasks_route_cases import _route_attention_disabled, _route_case
from channel_tasks_store_mixin import _StoreMixin
from channel_tasks_validators import _validate_route_value


class ChannelTasks(_StoreMixin, _OpsMixin, _GoalMixin, _LifecycleMixin,
                   _BranchMixin, _AttentionMixin, _AttentionExportMixin):
    """In-memory model + JSON persistence for channels/tasks/attention."""

    @staticmethod
    def _load(path: Path) -> dict:
        try:
            data, revision = JsonSnapshot(path).read()
        except (OSError, SnapshotCorrupt) as exc:
            raise StoreCorruptError(f"cannot load store {path}: {exc}") from exc
        if revision is None:
            raise StoreCorruptError(f"store {path} missing")
        return ChannelTasks._validate_data(path, data)

    @staticmethod
    def route(channel: dict, text: str):
        """Rust 单判定（route-attention-check route）；二进制故障
        fail-closed 抛 ChannelTaskError unavailable，不静默改道。"""
        if _route_attention_disabled():
            return ChannelTasks.route_python(channel, text)
        judged = _judge_route_attention(
            lambda: _route_case(channel, text), _validate_route_value)
        return judged["owner"], judged["instruction"]
