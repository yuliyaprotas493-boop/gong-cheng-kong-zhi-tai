#!/usr/bin/env python3
"""任务树状态机 (2026-12-15 落地): 借 BullMQ 机制 (MIT), 不引 Redis。

借的是机制不是代码 (全部从零写, 纯标准库, 单 JSON 文件原子落盘):
  BullMQ  waiting/active/paused/completed/failed/cancelled 状态集,
          优先级队列 (数值大先跑, 同级 FIFO), 插队=抬优先级,
          父任务等子任务 (BullMQ flow 的 waiting-children, 这里并入
          waiting + waiting_reason="children" 明标, 不另造状态),
          失败重试 + 指数退避 delay, 暂停/取消整枝。
  DBOS    崩溃续跑去重思想: 幂等键 (idempotency_key) 重复提交只回
          已有任务不新建; 步骤检查点 record_step 落盘, 续跑时
          has_step 命中就跳过已做完的副作用; active 任务带租约
          (lease_token + heartbeat), 崩溃后 recover() 把租约过期
          的 active 放回 waiting 重跑, 旧 worker 拿旧租约令牌
          complete/fail 会被 fencing 拒绝, 不会双写终态。

与 channel_tasks.py 对接: ChannelTaskBridge 把频道任务树镜像进本
状态机 (queued->waiting/queue, running->active, waiting->waiting/
children, 其余同名), 优先级/租约/检查点只存本机侧车, 不改
channel_tasks 的存储与接口 (其 39 测试不受影响)。桥的写操作先调
channel_tasks (审批/子任务阻塞等规则以它为准), 成功后再镜像状态,
失败则两边都不动。

时钟可注入 (now_fn 返回 epoch 秒), 便于真测退避与租约过期。
用法: task_state_machine.py [--db task-state.json] list|next|recover
"""
from __future__ import annotations

import argparse
import fcntl
from contextlib import contextmanager
from functools import wraps
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

if __package__:
    from .task_snapshot import JsonSnapshot, SnapshotConflict, SnapshotCorrupt
else:
    from task_snapshot import JsonSnapshot, SnapshotConflict, SnapshotCorrupt

SCHEMA_VERSION = 1
STATES = ("waiting", "active", "paused", "completed", "failed", "cancelled")
TERMINAL = frozenset({"completed", "cancelled"})
# waiting 的三种等法: queue=排队等调度, children=父等子, external=等外部事件
WAITING_REASONS = ("queue", "children", "external")

TRANSITIONS = {
    "waiting": frozenset({"active", "paused", "cancelled", "failed"}),
    "active": frozenset({"waiting", "paused", "completed", "failed",
                         "cancelled"}),
    "paused": frozenset({"waiting", "cancelled", "failed"}),
    "failed": frozenset({"waiting", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}

# channel_tasks 状态 -> (本机状态, waiting_reason)
FROM_CHANNEL = {
    "queued": ("waiting", "queue"),
    "running": ("active", None),
    "waiting": ("waiting", "children"),
    "paused": ("paused", None),
    "failed": ("failed", None),
    "completed": ("completed", None),
    "cancelled": ("cancelled", None),
}
TO_CHANNEL = {
    "waiting": "queued", "active": "running", "paused": "paused",
    "completed": "completed", "failed": "failed", "cancelled": "cancelled",
}


class TaskStateError(Exception):
    pass


class NotFoundError(TaskStateError):
    pass


class InvalidTransitionError(TaskStateError):
    pass


class BlockedError(TaskStateError):
    pass


class ConflictError(TaskStateError):
    """幂等键/id 冲突, 或租约 fencing 拒绝。"""


class StoreCorruptError(TaskStateError):
    pass


class TaskStateMachine:
    """单文件 JSON 状态机。path=None 为纯内存 (测试用)。"""

    def __init__(self, path=None, now_fn=None, lease_sec=120):
        self.path = Path(path) if path else None
        self._now = now_fn or time.time
        self.lease_sec = lease_sec
        self._lock = threading.RLock()
        self._data = {"schema_version": SCHEMA_VERSION, "seq": 0, "tasks": {}}
        self._store = JsonSnapshot(self.path) if self.path is not None else None
        self._storage_revision = None
        if self._store is not None:
            self.reload()

    # -- persistence ---------------------------------------------------
    def reload(self):
        """Discard an in-memory snapshot and load the current committed version."""
        if self._store is None:
            return
        with self._lock:
            self._data = None  # failed reload must not leave dirty data usable
            try:
                data, version = self._store.read()
            except (OSError, SnapshotCorrupt) as exc:
                raise StoreCorruptError(f"cannot load {self.path}: {exc}") from exc
            if version is None:
                data = {"schema_version": SCHEMA_VERSION, "seq": 0, "tasks": {}}
            if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("tasks"), dict):
                raise StoreCorruptError(f"unsupported store format in {self.path}")
            self._data, self._storage_revision = data, version

    def save(self):
        if self._store is None:
            return
        with self._lock:
            if self._data is None:
                raise StoreCorruptError("task snapshot unavailable; reload first")
            try:
                self._storage_revision = self._store.commit(self._storage_revision, self._data)
            except SnapshotConflict as exc:
                self.reload()
                raise ConflictError("task snapshot changed; re-evaluate command against current state") from exc
            except (OSError, SnapshotCorrupt, ValueError, TypeError) as exc:
                self.reload()
                raise StoreCorruptError("task snapshot commit failed") from exc

    # -- helpers ---------------------------------------------------------
    def _ref(self, task_id):
        task = self._data["tasks"].get(task_id)
        if task is None:
            raise NotFoundError(f"no such task: {task_id}")
        return task

    def get(self, task_id):
        return json.loads(json.dumps(self._ref(task_id)))

    def list_tasks(self, state=None, owner=None, parent_id="__any__"):
        out = []
        for t in sorted(self._data["tasks"].values(), key=lambda x: x["seq"]):
            if state is not None and t["state"] != state:
                continue
            if owner is not None and t.get("owner") != owner:
                continue
            if parent_id != "__any__" and t.get("parent_id") != parent_id:
                continue
            out.append(json.loads(json.dumps(t)))
        return out

    def children_of(self, task_id):
        self._ref(task_id)
        return self.list_tasks(parent_id=task_id)

    def branch_of(self, task_id):
        """任务 + 全部后代 (父在前), 内部引用。"""
        from collections import deque
        root = self._ref(task_id)
        children = {}
        for task in sorted(self._data["tasks"].values(), key=lambda x: x["seq"]):
            children.setdefault(task.get("parent_id"), []).append(task)
        branch, queue, seen = [], deque([root]), set()
        while queue:
            node = queue.popleft()
            if node["id"] in seen:
                raise StoreCorruptError("cycle in task tree")
            seen.add(node["id"])
            branch.append(node)
            queue.extend(children.get(node["id"], ()))
        return branch

    def _event(self, task, kind, detail=""):
        task["history"].append({"at": self._now(), "kind": kind,
                                "detail": detail})
        task["updated_at"] = self._now()
        task["revision"] += 1

    def _transition(self, task, new_state, reason=None, detail=""):
        if new_state != task["state"] \
                and new_state not in TRANSITIONS[task["state"]]:
            raise InvalidTransitionError(
                f"task {task['id']}: {task['state']} -> {new_state} "
                f"is not allowed")
        task["state"] = new_state
        task["waiting_reason"] = reason if new_state == "waiting" else None
        if new_state != "active":
            task["lease_token"] = None
            task["worker"] = None
        self._event(task, f"state:{new_state}", detail)

    def _open_children(self, task_id):
        return [t for t in self._data["tasks"].values()
                if t.get("parent_id") == task_id and t["state"] not in TERMINAL]

    def _check_lease(self, task, lease_token):
        if lease_token is not None and task.get("lease_token") != lease_token:
            raise ConflictError(
                f"task {task['id']}: stale lease token (fencing); "
                f"the task was recovered/re-claimed by someone else")

    # -- create / delegate ----------------------------------------------
    def add_task(self, title, owner=None, parent_id=None, priority=0,
                 task_id=None, idempotency_key=None, payload=None,
                 max_attempts=1):
        """新建 waiting(queue) 任务。

        去重: idempotency_key 已存在 -> 原样返回已有任务 (deduplicated
        标在返回副本上), 不新建、不改优先级。同 task_id 不同幂等键
        -> ConflictError。有 parent_id 时父任务进 waiting(children)。
        """
        with self._lock:
            if not isinstance(title, str) or not title.strip():
                raise TaskStateError("title must be non-empty")
            if idempotency_key is not None:
                for t in self._data["tasks"].values():
                    if t.get("idempotency_key") == idempotency_key:
                        out = self.get(t["id"])
                        out["deduplicated"] = True
                        return out
            parent = self._ref(parent_id) if parent_id else None
            if parent is not None and parent["state"] in TERMINAL:
                raise InvalidTransitionError(
                    f"parent {parent_id} is {parent['state']}; cannot delegate")
            if task_id is not None and task_id in self._data["tasks"]:
                raise ConflictError(f"task already exists: {task_id}")
            self._data["seq"] += 1
            tid = task_id or f"ts-{self._data['seq']:04d}"
            now = self._now()
            task = {
                "id": tid, "title": title.strip(), "owner": owner,
                "parent_id": parent_id,
                "root_id": parent["root_id"] if parent else tid,
                "state": "waiting", "waiting_reason": "queue",
                "priority": int(priority), "seq": self._data["seq"],
                "attempts": 0, "max_attempts": max(1, int(max_attempts)),
                "delay_until": None, "worker": None, "lease_token": None,
                "heartbeat_at": None, "idempotency_key": idempotency_key,
                "payload": payload, "result": None, "error": None,
                "steps": {}, "revision": 1,
                "created_at": now, "updated_at": now,
                "history": [{"at": now, "kind": "created", "detail": ""}],
            }
            self._data["tasks"][tid] = task
            if parent is not None and parent["state"] in ("active", "waiting"):
                # 父等子: 不管父在跑还是排队, 有未完子任务就先等子
                if not (parent["state"] == "waiting"
                        and parent["waiting_reason"] == "children"):
                    self._transition(parent, "waiting", "children",
                                     f"delegated {tid}")
            self.save()
            return self.get(tid)

    def delegate(self, parent_id, title, **kw):
        return self.add_task(title, parent_id=parent_id, **kw)

    # -- priority / scheduling -------------------------------------------
    def set_priority(self, task_id, priority):
        with self._lock:
            task = self._ref(task_id)
            if task["state"] in TERMINAL:
                raise InvalidTransitionError(f"task {task_id} is {task['state']}")
            task["priority"] = int(priority)
            self._event(task, "priority", str(priority))
            self.save()
            return self.get(task_id)

    def expedite(self, task_id):
        """插队: 优先级抬到当前所有排队任务之上。"""
        with self._lock:
            task = self._ref(task_id)
            if task["state"] != "waiting" or task["waiting_reason"] != "queue":
                raise InvalidTransitionError(
                    f"task {task_id} is {task['state']}/"
                    f"{task['waiting_reason']}; only queued tasks can jump")
            top = max([t["priority"] for t in self._data["tasks"].values()
                       if t["state"] == "waiting"
                       and t["waiting_reason"] == "queue"] or [0])
            return self.set_priority(task_id, top + 1)

    def ready_queue(self, owner=None):
        """可调度队列: waiting(queue) 且退避到期, 优先级降序、同级 FIFO。"""
        now = self._now()
        ready = [t for t in self._data["tasks"].values()
                 if t["state"] == "waiting" and t["waiting_reason"] == "queue"
                 and (t["delay_until"] is None or t["delay_until"] <= now)
                 and (owner is None or t.get("owner") == owner)]
        ready.sort(key=lambda t: (-t["priority"], t["seq"]))
        return [json.loads(json.dumps(t)) for t in ready]

    @staticmethod
    def is_channel_mirror(task):
        return task.get("idempotency_key") == "channel:" + task["id"] and isinstance(task.get("payload"), dict) and "channel_id" in task["payload"]

    def claim_next(self, worker, owner=None, *, task_id=None, channel_claim_revision=None):
        """Claim a standalone task, or the exact task already claimed by the channel authority."""
        with self._lock:
            ready = self.ready_queue(owner=owner)
            if channel_claim_revision is None:
                ready = [t for t in ready if not self.is_channel_mirror(t)]
            else:
                if task_id is None or type(channel_claim_revision) is not int or channel_claim_revision < 1:
                    raise ConflictError("channel claim requires exact task and revision")
                ready = [t for t in ready if self.is_channel_mirror(t) and not t["payload"].get("managedTextStatus")
                         and t["payload"].get("channelRevision") == channel_claim_revision - 1]
            if task_id is not None:
                ready = [t for t in ready if t["id"] == task_id]
            if not ready:
                return None
            task = self._ref(ready[0]["id"])
            if channel_claim_revision is not None:
                task["payload"]["channelRevision"] = channel_claim_revision
                task["payload"]["channelClaimRevision"] = channel_claim_revision
            task["attempts"] += 1
            task["delay_until"] = None
            task["worker"] = worker
            task["lease_token"] = uuid.uuid4().hex
            task["heartbeat_at"] = self._now()
            self._transition(task, "active", detail=f"claimed by {worker}")
            self.save()
            return self.get(task["id"])

    def heartbeat(self, task_id, lease_token):
        with self._lock:
            task = self._ref(task_id)
            self._check_lease(task, lease_token)
            if task["state"] != "active":
                raise InvalidTransitionError(f"task {task_id} is {task['state']}")
            task["heartbeat_at"] = self._now()
            self.save()
            return self.get(task_id)

    # -- lifecycle ---------------------------------------------------------
    def pause(self, task_id, branch=False):
        with self._lock:
            nodes = self.branch_of(task_id) if branch else [self._ref(task_id)]
            paused = []
            for node in nodes:
                if node["state"] in ("waiting", "active"):
                    self._transition(node, "paused", detail="pause")
                    paused.append(node["id"])
            if not paused and not branch:
                raise InvalidTransitionError(
                    f"task {task_id} is {nodes[0]['state']}; cannot pause")
            self.save()
            return [self.get(i) for i in paused]

    def resume(self, task_id, branch=False):
        """paused/failed -> waiting; 有未完子任务的回 waiting(children)。"""
        with self._lock:
            nodes = self.branch_of(task_id) if branch else [self._ref(task_id)]
            resumed = []
            for node in reversed(nodes):  # 子先, 父后看子状态
                if node["state"] in ("paused", "failed"):
                    reason = "children" if self._open_children(node["id"]) \
                        else "queue"
                    node["error"] = None
                    node["delay_until"] = None
                    self._transition(node, "waiting", reason, "resume")
                    resumed.append(node["id"])
            if not resumed and not branch:
                raise InvalidTransitionError(
                    f"task {task_id} is {nodes[0]['state']}; cannot resume")
            self.save()
            return [self.get(i) for i in resumed]

    def cancel(self, task_id):
        """取消整枝 (终态节点不动); 取消子任务可能唤醒等子的父。"""
        with self._lock:
            root = self._ref(task_id)
            if root["state"] in TERMINAL:
                raise InvalidTransitionError(
                    f"task {task_id} is already {root['state']}")
            cancelled = []
            for node in self.branch_of(task_id):
                if node["state"] in TERMINAL:
                    continue
                self._transition(node, "cancelled", detail="cancel branch")
                cancelled.append(node["id"])
            self._after_child_terminal(root)
            self.save()
            return [self.get(i) for i in cancelled]

    def wait_external(self, task_id, lease_token=None):
        with self._lock:
            task = self._ref(task_id)
            self._check_lease(task, lease_token)
            self._transition(task, "waiting", "external", "wait external")
            self.save()
            return self.get(task_id)

    def complete(self, task_id, result=None, lease_token=None):
        with self._lock:
            task = self._ref(task_id)
            self._check_lease(task, lease_token)
            if self._open_children(task_id):
                raise BlockedError(
                    f"task {task_id} still has open subtasks; parent waits")
            if task["state"] != "active":
                raise InvalidTransitionError(
                    f"task {task_id} is {task['state']}; only active completes")
            task["result"] = result
            task["error"] = None
            self._transition(task, "completed", detail="complete")
            self._after_child_terminal(task)
            self.save()
            return self.get(task_id)

    def fail(self, task_id, error, lease_token=None, retryable=False,
             backoff_base_sec=5):
        """active -> failed; retryable 且 attempts<max_attempts 时按
        指数退避回 waiting(queue) (delay_until 到期前不可领)。"""
        with self._lock:
            task = self._ref(task_id)
            self._check_lease(task, lease_token)
            if not isinstance(error, str) or not error.strip():
                raise TaskStateError("fail() requires an error message")
            if self._open_children(task_id):
                raise BlockedError(
                    f"task {task_id} still has open subtasks; cancel branch")
            if task["state"] not in ("active", "waiting", "paused"):
                raise InvalidTransitionError(
                    f"task {task_id} is {task['state']}; cannot fail")
            task["error"] = error.strip()
            if retryable and task["attempts"] < task["max_attempts"]:
                delay = backoff_base_sec * (2 ** max(0, task["attempts"] - 1))
                task["delay_until"] = self._now() + delay
                self._transition(task, "waiting", "queue",
                                 f"retry in {delay}s: {error.strip()[:80]}")
            else:
                self._transition(task, "failed", detail=error.strip()[:120])
                self._after_child_terminal(task)
            self.save()
            return self.get(task_id)

    def _after_child_terminal(self, child):
        """子终态后: 父在等子且无未完子 -> 全成/取消则父回队列;
        有子 failed 则父继续等 (blocked, 与 channel_tasks 同口径),
        等人 resume 子或 cancel 整枝。"""
        parent_id = child.get("parent_id")
        if not parent_id:
            return
        parent = self._data["tasks"].get(parent_id)
        if parent is None or parent["state"] != "waiting" \
                or parent["waiting_reason"] != "children":
            return
        if self._open_children(parent_id):
            return
        siblings = [t for t in self._data["tasks"].values()
                    if t.get("parent_id") == parent_id]
        if any(t["state"] == "failed" for t in siblings):
            self._event(parent, "blocked", "a subtask failed")
            return
        self._transition(parent, "waiting", "queue",
                         "all subtasks done; parent ready")

    # -- DBOS 式检查点去重 -------------------------------------------------
    def record_step(self, task_id, step_key, result=None):
        """记一步已完成 (落盘)。重复记同一步返回已有结果不覆盖。"""
        with self._lock:
            task = self._ref(task_id)
            if step_key in task["steps"]:
                return {"step": step_key, "result": task["steps"][step_key]["result"],
                        "deduplicated": True}
            task["steps"][step_key] = {"result": result, "at": self._now()}
            self._event(task, f"step:{step_key}")
            self.save()
            return {"step": step_key, "result": result, "deduplicated": False}

    def has_step(self, task_id, step_key):
        return step_key in self._ref(task_id)["steps"]

    def get_step(self, task_id, step_key):
        step = self._ref(task_id)["steps"].get(step_key)
        return None if step is None else step["result"]

    # -- 崩溃续跑 ------------------------------------------------------------
    def recover(self, stale_after_sec=None):
        """租约过期 (heartbeat 超时) 的 active 放回 waiting(queue) 重跑;
        attempts/steps 保留, 续跑靠检查点去重。未过期 active 不动
        (可能真有人在跑)。返回被回收的任务 id 列表。"""
        with self._lock:
            stale = self.lease_sec if stale_after_sec is None else stale_after_sec
            now = self._now()
            recovered = []
            for task in self._data["tasks"].values():
                if task["state"] != "active":
                    continue
                hb = task.get("heartbeat_at") or task["updated_at"]
                if now - hb > stale:
                    task["delay_until"] = None
                    if self.is_channel_mirror(task):
                        task["payload"].pop("channelClaimRevision", None)
                        task["payload"]["channelBlockedReason"] = "claim_expired_requires_reconciliation"
                        self._transition(task, "waiting", "external", "channel lease expired; do not replay")
                    else:
                        self._transition(task, "waiting", "queue", "recovered: lease expired after crash")
                    recovered.append(task["id"])
            if recovered:
                self.save()
            return recovered

    def counts(self):
        out = {s: 0 for s in STATES}
        for t in self._data["tasks"].values():
            out[t["state"]] += 1
        out["waiting_children"] = sum(
            1 for t in self._data["tasks"].values()
            if t["state"] == "waiting" and t["waiting_reason"] == "children")
        out["ready"] = len(self.ready_queue())
        return out


def _serialized_bridge(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._bridge_guard():
            return method(self, *args, **kwargs)
    return guarded


class ChannelTaskBridge:
    """Channel is authoritative; the sidecar projects state and legacy claims.

    Managed text invocations belong to task_text, not the old queue. Cross-file
    writes are not atomic: an orphaned channel start is reconciled, never replayed.
    """

    def __init__(self, channel_store, machine):
        self.channel = channel_store
        self.machine = machine
        self._bridge_thread_lock = threading.RLock()
        self._bridge_depth = 0

    @contextmanager
    def _bridge_guard(self):
        # Serialize short bridge transactions, not external execution. Direct
        # channel commands still use their own snapshot CAS and can preempt us.
        with self._bridge_thread_lock:
            if self._bridge_depth or self.channel.path is None:
                self._bridge_depth += 1
                try:
                    yield
                finally:
                    self._bridge_depth -= 1
                return
            path = self.channel.path.resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path.with_name(path.name + ".bridge.lock"), os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, "a+") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                self._bridge_depth = 1
                try:
                    yield
                finally:
                    self._bridge_depth = 0

    def _fresh(self):
        self.channel.reload()
        self.machine.reload()

    def _projection(self, ct, existing):
        state, reason = FROM_CHANNEL[ct["state"]]
        payload = dict((existing or {}).get("payload") or {})
        payload.update(channel_id=ct["channel_id"], channelRevision=ct["revision"])
        payload.pop("channelBlockedReason", None)
        managed = ct.get("textExecution")
        if managed is not None:
            payload["managedTextStatus"] = managed.get("status", "unknown")
            if ct["state"] in ("queued", "running", "waiting"):
                state, reason = "waiting", "external"
                payload["channelBlockedReason"] = "managed_text"
        else:
            payload.pop("managedTextStatus", None)
            if ct["state"] == "queued":
                blocked = self.channel.dispatch_blocker(ct["id"])
                if blocked:
                    state, reason = "waiting", "external"
                    payload["channelBlockedReason"] = blocked
            elif ct["state"] == "running":
                hb = (existing or {}).get("heartbeat_at")
                valid = (existing and existing["state"] == "active" and existing.get("lease_token")
                         and existing.get("owner") == ct["owner"] and type(hb) in (int, float)
                         and 0 <= self.machine._now() - hb <= self.machine.lease_sec
                         and payload.get("channelClaimRevision") == ct["revision"])
                blocked = self.channel.dispatch_blocker(ct["id"], claimed=True)
                if not valid or blocked:
                    state, reason = "waiting", "external"
                    payload["channelBlockedReason"] = blocked or "channel_claim_unverified"
            elif ct["state"] == "waiting" and not self.channel._unsettled_children(ct["id"]):
                state, reason = "waiting", "external"
                payload["channelBlockedReason"] = "external_wait"
        if state != "active":
            payload.pop("channelClaimRevision", None)
        return state, reason, payload

    @_serialized_bridge
    def import_channel_tasks(self):
        """Refresh both snapshots; commit only changed mirrors, retaining priority/steps."""
        self._fresh()
        m = self.machine
        created, synced = [], []
        with self.channel._lock, m._lock:
            tasks = self.channel.list_tasks()
            tasks.sort(key=lambda t: (t["parent"] is not None, t["created_at"], t["id"]))
            seen = {ct["id"] for ct in tasks}
            for tid in seen:
                existing = m._data["tasks"].get(tid)
                if existing is not None and not m.is_channel_mirror(existing):
                    raise ConflictError(f"channel task {tid} collides with standalone task")
            for ct in tasks:
                tid = ct["id"]
                existing = m._data["tasks"].get(tid)
                state, reason, payload = self._projection(ct, existing)
                fields = {"title": ct["instruction"], "owner": ct["owner"],
                          "parent_id": ct["parent"], "root_id": ct["root"], "state": state,
                          "waiting_reason": reason, "payload": payload,
                          "result": ct.get("result"), "error": ct.get("error")}
                if state != "active":
                    fields.update(worker=None, lease_token=None, heartbeat_at=None)
                if existing is None:
                    m._data["seq"] += 1
                    now = m._now()
                    m._data["tasks"][tid] = {"id": tid, "priority": 0, "seq": m._data["seq"],
                        "attempts": 0, "max_attempts": 1, "delay_until": None,
                        "worker": None, "lease_token": None, "heartbeat_at": None,
                        "idempotency_key": f"channel:{tid}", "steps": {}, "revision": 1,
                        "created_at": now, "updated_at": now,
                        "history": [{"at": now, "kind": "imported", "detail": ct["state"]}], **fields}
                    created.append(tid)
                elif any(existing.get(k) != v for k, v in fields.items()):
                    existing.update(fields)
                    m._event(existing, "synced", ct["state"])
                    synced.append(tid)
            for tid, node in m._data["tasks"].items():
                if tid in seen or not m.is_channel_mirror(node) or node["state"] in TERMINAL:
                    continue
                payload = dict(node["payload"])
                payload.pop("channelClaimRevision", None)
                payload["channelBlockedReason"] = "channel_task_missing"
                fields = {"state": "waiting", "waiting_reason": "external", "payload": payload,
                          "worker": None, "lease_token": None, "heartbeat_at": None}
                if any(node.get(k) != v for k, v in fields.items()):
                    node.update(fields)
                    m._event(node, "synced", "channel task missing; not replayed")
                    synced.append(tid)
            if created or synced:
                m.save()
        return {"created": created, "synced": synced, "total": len(tasks)}

    def _mirror(self, task_id):
        self.import_channel_tasks()
        return self.machine.get(task_id)

    @_serialized_bridge
    def claim_next(self, worker, owner=None):
        """Channel start CAS first; publish an exact sidecar claim only afterwards."""
        self.import_channel_tasks()
        ready = [t for t in self.machine.ready_queue(owner=owner) if self.machine.is_channel_mirror(t)]
        for candidate in ready:
            tid = candidate["id"]
            revision = candidate["payload"]["channelRevision"]
            try:
                started = self.channel.start(tid, expected_revision=revision)
            except Exception:
                # Expected conflicts/blocks require a fresh scheduling decision, not replay.
                self.import_channel_tasks()
                raise
            try:
                claimed = self.machine.claim_next(worker, owner=owner, task_id=tid, channel_claim_revision=started["revision"])
                if claimed is None:
                    raise ConflictError("sidecar did not publish exact claim")
                self.channel.reload()
                current = self.channel.get_task(tid)
                if (current["state"] != "running" or current["revision"] != started["revision"]
                        or self.channel.dispatch_blocker(tid, claimed=True)):
                    raise ConflictError("channel changed during claim")
                return claimed
            except Exception as exc:
                # No worker receives permission from a partial commit. Never guess that
                # a running channel task is safe to return to the ready queue.
                self.import_channel_tasks()
                raise ConflictError(f"channel {tid} claim needs reconciliation") from exc
        return None

    def _check_current_claim(self, task_id, lease_token):
        self.import_channel_tasks()
        node = self.machine.get(task_id)
        ct = self.channel.get_task(task_id)
        if (not self.machine.is_channel_mirror(node) or not isinstance(lease_token, str) or not lease_token
                or node["state"] != "active" or node.get("lease_token") != lease_token
                or ct["state"] != "running" or ct.get("textExecution") is not None
                or node["payload"].get("channelClaimRevision") != ct["revision"]):
            raise ConflictError("no current channel claim for this lease")
        return ct

    @_serialized_bridge
    def heartbeat(self, task_id, lease_token):
        self._check_current_claim(task_id, lease_token)
        return self.machine.heartbeat(task_id, lease_token)

    @_serialized_bridge
    def complete(self, task_id, result=None, lease_token=None):
        ct = self._check_current_claim(task_id, lease_token)
        self.channel.complete(task_id, result=result, expected_revision=ct["revision"])
        return self._mirror(task_id)

    @_serialized_bridge
    def fail(self, task_id, error, lease_token=None):
        ct = self._check_current_claim(task_id, lease_token)
        self.channel.fail(task_id, error, expected_revision=ct["revision"])
        return self._mirror(task_id)

    @_serialized_bridge
    def pause(self, task_id):
        self.channel.reload()
        self.channel.pause(task_id)
        return self._mirror(task_id)

    @_serialized_bridge
    def resume(self, task_id):
        self.channel.reload()
        resumed = self.channel.resume(task_id)
        self.import_channel_tasks()
        return resumed

    @_serialized_bridge
    def cancel(self, task_id):
        self.channel.reload()
        cancelled = self.channel.cancel(task_id)
        self.import_channel_tasks()
        return cancelled

    @_serialized_bridge
    def expedite(self, task_id):
        self.import_channel_tasks()
        return self.machine.expedite(task_id)

    @_serialized_bridge
    def set_priority(self, task_id, priority):
        self.import_channel_tasks()
        return self.machine.set_priority(task_id, priority)


def main(argv=None):
    ap = argparse.ArgumentParser(description="任务树状态机 (BullMQ 机制, 无 Redis)")
    ap.add_argument("--db", default="task-state.json")
    ap.add_argument("command", choices=["list", "next", "recover", "counts"])
    a = ap.parse_args(argv)
    machine = TaskStateMachine(a.db)
    if a.command == "list":
        out = machine.list_tasks()
    elif a.command == "next":
        ready = machine.ready_queue()
        out = ready[0] if ready else None
    elif a.command == "recover":
        out = {"recovered": machine.recover()}
    else:
        out = machine.counts()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
