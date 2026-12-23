"""channel_tasks 拆分：ChannelTasks text 后段/任务生命周期方法（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import hashlib
import json
import time
from copy import deepcopy

from channel_tasks_base import (
    BlockedError, InvalidTransitionError, RevisionConflictError,
    ValidationError, goal_contract, text_organization,
)
from channel_tasks_branch_cases import _after_child_case
from channel_tasks_judge import _judge_route_attention
from channel_tasks_route_cases import _route_attention_disabled
from channel_tasks_validators import _validate_after_child_plan


class _LifecycleMixin:
    def _current_step_goal(self, task):
        if task.get("goalStep") is None:
            return {}
        root = self._task_ref(task["root"])
        goal = root["goalContract"]
        from channels import goal_origin
        goal_origin.require(self.path, goal, channel=root["channel_id"])
        if "organizationPolicy" in goal:
            from organization_policy import require_step
            require_step(goal, task)
        if "intentMaterials" in goal:
            from intent_materials import require_current
            require_current(self.path, goal)
        if "delegationBinding" in goal:
            from delegated_goal import require_enrollment
            config, row = require_enrollment(self.path, root)
            if "afterGoal" in row:
                from autonomy import released
                if not released(config, row, readonly=True):
                    raise BlockedError("stage predecessor is not verified")
        return goal

    def text_authorized(self, task_id, seat, invocation, expected_revision, prompt):
        """Recheck immediately before transmission; not remote cancellation or atomic network send."""
        with self._lock:
            task = self._task_ref(task_id)
            self._check_text_revision(task, expected_revision)
            self._text_guard(task, seat)
            run = task.get("textExecution", {})
            if task.get("goalStep") is not None:
                try:
                    contract = self._current_step_goal(task)["contract"]
                except (ValueError, BlockedError, OSError):
                    return False
                if run.get("allowSubscription") != goal_contract.allows_subscription(contract):
                    return False
            return (not goal_contract.launch_blocker(self, task, claiming=False)
                    and task["state"] == "running" and run.get("status") == "claimed"
                    and run.get("invocation") == invocation and self.text_input(task_id) == prompt)

    def apply_text_receipt(self, task_id, receipt, *, expected_revision):
        """Record model evidence, not project acceptance. No output is duplicated here."""
        with self._lock:
            task = self._task_ref(task_id)
            self._check_text_revision(task, expected_revision)
            run = task.get("textExecution", {})
            self._text_guard(task, run.get("seat"))
            if task["state"] != "running" or run.get("status") != "claimed" or receipt.get("invocation") != run.get("invocation") or receipt.get("seat") != run.get("seat"):
                raise RevisionConflictError("receipt no longer matches the active task")
            if run["inputDigest"] != hashlib.sha256(self.text_input(task_id).encode()).hexdigest():
                raise RevisionConflictError("task input changed while model was running")
            state = receipt.get("state")
            if state == "completed" and task.get("goalStep") and run.get("dispatchGeneration"):
                if receipt.get("action") != run["action"] or receipt.get("dispatchGeneration") != run["dispatchGeneration"]:
                    state = "authority_changed"
            if state == "completed" and task.get("goalStep"):
                try:
                    self._current_step_goal(task)
                except (ValueError, BlockedError, OSError):
                    state = "authority_changed"
            if state == "completed" and goal_contract.launch_blocker(self, task, claiming=False):
                state = "authority_changed"
            if state == "completed" and isinstance(receipt.get("output"), str) and receipt["output"].strip():
                run["status"] = "review_required"
                run["receiptFingerprint"] = receipt.get("fingerprint")
                if task.get("goalStep"):
                    run["receiptDigest"] = goal_contract.digest(receipt)
                run["outputDigest"] = hashlib.sha256(receipt["output"].encode()).hexdigest()
            elif state == "resource_waiting":
                run["status"] = "resource_waiting"
                if task.get("goalStep") is not None:
                    run["retryAfter"] = time.time() + self._task_ref(task["root"])["goalContract"]["contract"]["retryDelaySec"]
            else:
                run["status"] = "reconciliation_required"
                if state == "needs_review" and task.get("goalStep"):
                    try:
                        run["reconciliationDigest"] = goal_contract.digest(receipt)
                    except (ValueError, TypeError, RecursionError):
                        pass  # An unsealable receipt must still enter reconciliation.
                run["reconciliationReason"] = {"missing_receipt": "receipt_missing",
                    "authority_changed": "authority_changed"}.get(state, "outcome_not_verified")
            self._transition(task, "waiting")
            self.save()
            return deepcopy(task)

    def record_text_review(self, task_id, *, reviewer, output_digest, approved, evidence, expected_revision, model_evidence=None, prior_digest=None):
        """Record a trusted operator's review attestation for the exact output."""
        with self._lock:
            task = self._task_ref(task_id)
            self._check_text_revision(task, expected_revision)
            run = task.get("textExecution", {})
            self._text_guard(task, run.get("seat"))
            if (task["state"] not in ("queued", "waiting") or run.get("status") != "review_required"
                    or not any(text_organization.permits(reviewer, a, author_seat=run.get("seat")) for a in ("review", "verify"))
                    or output_digest != run.get("outputDigest")
                    or type(approved) is not bool or not isinstance(evidence, str) or not evidence.strip()
                    or run["inputDigest"] != hashlib.sha256(self.text_input(task_id).encode()).hexdigest()):
                raise BlockedError("review must match the current output and independent reviewer")
            if "delegationBinding" in self._current_step_goal(task) and model_evidence is None:
                raise BlockedError("delegated steps require model review")
            if model_evidence is None and "autoReview" in run:
                marker = run["autoReview"]
                if (marker.get("status") not in ("invalid_review", "resource_waiting")
                        or not prior_digest or marker.get("fallbackDigest", prior_digest) != prior_digest):
                    raise BlockedError("previous review must be reconciled before manual review")
            if model_evidence is not None:
                marker = run.get("autoReview") or {}
                if (marker.get("reviewer") != reviewer or marker.get("status") != "claimed"
                        or marker.get("invocation") != model_evidence.get("invocation")
                        or model_evidence.get("decision") not in ("approve", "conditional", "reject")
                        or approved != (model_evidence["decision"] == "approve")):
                    raise BlockedError("model review does not match current review claim")
                marker["status"] = "recorded"
            run["review"] = {"reviewer": reviewer, "approved": approved, "evidence": evidence.strip(),
                              "outputDigest": output_digest,
                              "method": "model" if model_evidence is not None else "operator"}
            if model_evidence is not None:
                run["review"]["modelEvidence"] = deepcopy(model_evidence)
            elif "autoReview" in run:
                run["review"]["priorReviewDigest"] = prior_digest
            run["status"] = "review_recorded" if approved else "review_rejected"
            if not approved:
                self._transition(task, "paused")
                run["repairRevision"] = task["revision"]
            else:
                self._touch(task)
            self.save()
            return deepcopy(task)

    def prepare_text_repair(self, task_id, *, output, limit, expected_revision, authorization_guard=None):
        """Archive a confirmed rejection and authorize one new bounded attempt.

        Only the trusted host's verified model-review receipt path calls this.
        A manual pause or an uncertain invocation is never an automatic retry.
        """
        with self._lock:
            task = self._task_ref(task_id)
            self._check_text_revision(task, expected_revision)
            from contextlib import nullcontext
            fence = nullcontext()
            if "delegationBinding" in self._current_step_goal(task):
                from delegated_repair import authorize
                fence = authorize(self, task, limit, authorization_guard)
            blocker = goal_contract.repair_blocker(self, task, limit)
            if blocker:
                raise BlockedError(blocker)
            run = task["textExecution"]
            self._text_guard(task, run["seat"])
            if (not isinstance(output, str) or hashlib.sha256(output.encode()).hexdigest() != run.get("outputDigest")
                    or run["inputDigest"] != hashlib.sha256(self.text_input(task_id).encode()).hexdigest()):
                raise BlockedError("repair input or rejected output changed")
            with fence:
                task.setdefault("textAttemptHistory", []).append({"execution": deepcopy(run), "output": output})
                del task["textExecution"]
                task["result"] = None
                task["error"] = None
                self._transition(task, "queued")
                self.save()
                return deepcopy(task)

    def prepare_manual_text_repair(self, task_id, *, output, limit, expected_revision):
        """Queue one owner-requested repair after a current operator rejection."""
        with self._lock:
            task = self._task_ref(task_id)
            self._check_text_revision(task, expected_revision)
            if "delegationBinding" in self._current_step_goal(task):
                raise BlockedError("delegated plan has no repair authority")
            blocker = goal_contract.manual_repair_blocker(self, task, limit)
            if blocker:
                raise BlockedError(blocker)
            run = task["textExecution"]
            self._text_guard(task, run["seat"])
            if (not isinstance(output, str) or hashlib.sha256(output.encode()).hexdigest() != run.get("outputDigest")
                    or run["inputDigest"] != hashlib.sha256(self.text_input(task_id).encode()).hexdigest()):
                raise BlockedError("manual repair input or rejected output changed")
            task.setdefault("textAttemptHistory", []).append({"execution": deepcopy(run), "output": output})
            del task["textExecution"]
            task["result"] = None
            task["error"] = None
            task["manualRepairAwaitingDispatch"] = True
            self._transition(task, "queued")
            self.save()
            return deepcopy(task)

    def finalize_text(self, task_id, output, *, expected_revision):
        """Explicit local acceptance of a bounded text task, not the root engineering goal."""
        with self._lock:
            task = self._task_ref(task_id)
            self._check_text_revision(task, expected_revision)
            run = task.get("textExecution", {})
            self._text_guard(task, run.get("seat"))
            if (task["state"] not in ("queued", "waiting") or run.get("status") != "review_recorded"
                    or not isinstance(output, str) or hashlib.sha256(output.encode()).hexdigest() != run.get("outputDigest")
                    or run.get("review", {}).get("approved") is not True
                    or run.get("review", {}).get("outputDigest") != run.get("outputDigest")
                    or run["inputDigest"] != hashlib.sha256(self.text_input(task_id).encode()).hexdigest()):
                raise BlockedError("finalization requires current reviewed text receipt")
            self._current_step_goal(task)
            run["status"] = "accepted"
            task["result"] = output
            task["error"] = None
            # Both transitions are committed together; no intermediate claim is published.
            self._transition(task, "running")
            self._transition(task, "completed")
            self._after_child_terminal(task)
            self.save()
            return deepcopy(task)

    def pause(self, task_id, expected_revision=None) -> dict:
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            # A user reaffirming a review pause must fence auto-repair too.
            if task["state"] == "paused" and goal_contract.repair_due(task, 3):
                self._touch(task)
            self._transition(task, "paused")
            self.save()
            return deepcopy(task)

    def wait(self, task_id, expected_revision=None) -> dict:
        """Running task blocks on something external (not a subtask)."""
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            self._transition(task, "waiting")
            self.save()
            return deepcopy(task)

    def complete(self, task_id, result=None, expected_revision=None) -> dict:
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            if task.get("textExecution") is not None or task.get("goalContract") is not None or task.get("goalStep") is not None:
                raise BlockedError("managed task requires reviewed receipt finalization")
            if self._unsettled_children(task_id):
                raise BlockedError(
                    f"task {task_id} still has unsettled subtasks; "
                    f"wait for them or cancel the branch")
            self._require_unblocked_ancestry(task)
            if task["state"] != "running":
                raise InvalidTransitionError(f"task {task_id} is {task['state']}; cannot complete")
            self._transition(task, "completed")
            if result is not None:
                task["result"] = deepcopy(result)
            task["error"] = None
            self._after_child_terminal(task)
            self.save()
            return deepcopy(task)

    def fail(self, task_id, error, expected_revision=None) -> dict:
        with self._lock:
            task = self._task_ref(task_id)
            self._check_revision(task, expected_revision)
            if not isinstance(error, str) or not error.strip():
                raise ValidationError("fail() requires an error message")
            if self._active_children(task_id):
                raise BlockedError(
                    f"task {task_id} still has active subtasks; "
                    f"cancel the branch to stop the whole tree")
            self._transition(task, "failed")
            task["error"] = error.strip()
            self._raise_failed_attention(task)
            self._after_child_terminal(task)
            self.save()
            return deepcopy(task)

    # -- delegation ------------------------------------------------------
    def delegate(self, parent_id, owner, instruction) -> dict:
        """Create a subtask; the parent moves to `waiting`."""
        with self._lock:
            parent = self._task_ref(parent_id)
            if parent.get("textExecution") is not None or parent.get("goalContract") is not None or parent.get("goalStep") is not None:
                raise BlockedError("managed task cannot create unapproved subtask")
            if parent["state"] not in ("running", "waiting"):
                raise InvalidTransitionError(
                    f"task {parent_id} is {parent['state']}; only a "
                    f"running/waiting task can delegate")
            if not isinstance(instruction, str) or not instruction.strip():
                raise ValidationError("subtask instruction must be non-empty")
            self._require_unblocked_ancestry(parent)
            owner = self._require_member(parent["channel_id"], owner)
            child = self._new_task(parent["channel_id"], owner,
                                   instruction.strip(),
                                   parent=parent["id"], root=parent["root"])
            if parent["state"] == "running":
                self._transition(parent, "waiting")
            self.save()
            return deepcopy(child)

    def _after_child_terminal(self, child) -> None:
        """Wake a waiting parent once no active children remain.

        A failed child keeps the parent blocked in `waiting`; the
        human settles it via the failed attention item (resume the
        child, reassign, or cancel).  A paused parent is left alone.

        选路判定 Rust 单判定 after_child_terminal 全量 plan
        （加速Rust10）；判定故障 fail-closed 不唤醒，apply
        transition 仍经 _transition 二次守卫。回滚
        ROUTE_ATTENTION_RUST_CHECK=0 走 *_python 纯 Python 降级
        非等价明标（矩阵 oracle 同源）。
        """
        if _route_attention_disabled():
            return self._after_child_terminal_python(child)
        holder = {}

        def make_case():
            case, holder["category"], holder["tasks"], \
                holder["parent_index"] = _after_child_case(self, child)
            return case

        plan = _judge_route_attention(
            make_case,
            lambda v: _validate_after_child_plan(
                v, holder["category"], holder["parent_index"],
                len(holder["tasks"])))
        if plan["wakeParent"] is not None:
            self._transition(holder["tasks"][plan["wakeParent"]],
                             "queued")

    # -- branch operations ------------------------------------------------
    # 判定核（根终态/BFS/resume approval-question 拒/reassign goal
    # 守卫+成员/逐节点 transition 合法性与 open 选关/cancel 父唤醒
    # 选路）为 Rust 单判定 route-attention-check branch_cancel/
    # branch_resume/branch_reassign 全量 plan（加速Rust9）；薄壳只
    # 提取事实，校验 plan 形状/必抛类别后按原顺序 apply
    # transition/close/touch/owner/save。判定异常零变更不落盘
    # （原边变更边检查的部分变更语义明标改变）；apply 期执行异常
    # （touch/close revision 等）部分变更与原顺序一致。分支环/
    # 重复 id 使原 BFS 无限循环或爆炸时判定上限拒绝
    # StoreCorruptError。回滚 ROUTE_ATTENTION_RUST_CHECK=0 走
    # *_python 纯 Python 降级非等价明标（矩阵 oracle 同源）。
    def _after_child_terminal_python(self, child) -> None:
        # 原判定：回滚与矩阵 oracle（decision/迁移走 *_python 不自比）
        parent_id = child["parent"]
        if not parent_id:
            return
        parent = self._data["tasks"].get(parent_id)
        if parent is None or parent["state"] != "waiting":
            return
        if self._active_children(parent_id):
            return
        siblings = [t for t in self._data["tasks"].values()
                    if t["parent"] == parent_id]
        if any(t["state"] == "failed" for t in siblings) \
                or self._decision_pending_python(parent_id):
            return
        self._transition_python(parent, "queued")
