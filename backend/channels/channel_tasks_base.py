"""channel_tasks 拆分（编译型蜂群第三刀）：常量、异常与共享导入。
原 channel_tasks.py 逐字切片，行为不变；公开入口仍是 channel_tasks shim。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# Both historical entry points use the same snapshot writer and lock namespace.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orca.task_snapshot import JsonSnapshot, SnapshotConflict, SnapshotCorrupt
# Match the existing resource router import; collector.py is also a top-level module.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import organization as text_organization
from channels import goal_contract


SCHEMA_VERSION = 1
EXPORT_SCHEMA = "console-attention/v1"

TASK_STATES = (
    "queued", "running", "waiting", "paused",
    "failed", "completed", "cancelled",
)
TERMINAL_STATES = frozenset({"completed", "cancelled"})
ACTIVE_STATES = frozenset({"queued", "running", "waiting", "paused"})

# Legal single-task transitions.  Branch operations and the delegate /
# wake-up machinery only ever move tasks along these edges.
TRANSITIONS = {
    "queued":    frozenset({"running", "paused", "cancelled"}),
    "running":   frozenset({"waiting", "paused", "failed",
                            "completed", "cancelled", "queued"}),
    "waiting":   frozenset({"queued", "running", "paused",
                            "failed", "cancelled"}),
    "paused":    frozenset({"queued", "cancelled", "failed"}),
    "failed":    frozenset({"queued", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}

ATTENTION_TYPES = ("failed", "question", "approval", "takeover", "reply")
# Queue order: decisions that block work first, replies last.
ATTENTION_PRIORITY = {name: i for i, name in enumerate(
    ("approval", "question", "failed", "takeover", "reply"))}
# Types a human may not wave away.
UNDISMISSABLE_TYPES = frozenset({"approval", "question"})
MOBILE_EVENT_LIMIT_PER_GOAL = 200
MOBILE_EVENT_PAGE_LIMIT = 100
MOBILE_EVENT_KINDS = frozenset({"goal_created", "goal_enrolled", "task_created",
                                "task_updated", "task_state",
                                "attention_opened", "attention_closed"})
MOBILE_EVENT_FIELDS = frozenset({"seq", "at", "kind", "taskId", "revision",
                                 "state", "stateFrom", "stateTo", "attentionId",
                                 "attentionType", "attentionState"})

_MEMBER_RE = re.compile(r"^[^\s@]+$")
_MENTION_RE = re.compile(r"^@([^\s@]+)(?:\s+(.*))?$", re.DOTALL)


class ChannelTaskError(Exception):
    """Base class for all domain errors."""


class NotFoundError(ChannelTaskError):
    pass


class ValidationError(ChannelTaskError):
    pass


class InvalidTransitionError(ChannelTaskError):
    pass


class BlockedError(ChannelTaskError):
    """The operation is refused until something else is settled."""


class PartialApprovalError(ChannelTaskError):
    """Approving a subset of an approval's parts is not allowed."""


class RevisionConflictError(ChannelTaskError):
    pass


class StoreCorruptError(ChannelTaskError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_member_name_python(name) -> str:
    # 原判定：回滚与矩阵 oracle（生产走 Rust 单判定 _check_member_name）
    if not isinstance(name, str) or not _MEMBER_RE.match(name.strip()):
        raise ValidationError(f"invalid member name: {name!r}")
    return name.strip()
