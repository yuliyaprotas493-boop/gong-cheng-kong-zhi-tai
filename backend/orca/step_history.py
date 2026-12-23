"""Bind each goal step attempt to its durable invocation before provider I/O.

The task JSON can be restored separately from both the model receipts and
the budget ledger. A fresh invocation is not a safe recovery for an older
copy of the same request. One slot per step, repair number and action lives
beside the original task ledger. It holds digests only.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat

from channel_tasks import BlockedError
from channel_tasks_goal import step_invocation
from channels.goal_contract import digest
from durable_files import atomic_json, lock


def _reject():
    raise BlockedError("task and dispatch history disagree; reconcile the original invocation")


@dataclass(frozen=True)
class Slot:
    path: Path
    invocation: str
    binding: str | None

    def check(self, root, *, issuing=False):
        if self.path.parent.is_symlink():
            _reject()
        if not os.path.lexists(self.path):
            # Retain a second lookup when the task file and its local index
            # were restored together, but the original receipt directory was not.
            if self.binding is None and root and os.path.lexists(
                    Path(root) / "resource-receipts" / (self.invocation + ".json")):
                _reject()
            if self.binding is not None and not issuing:
                _reject()
            return False
        info = self.path.lstat()
        if (not self.binding or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256
                or info.st_uid != os.getuid() or info.st_mode & 0o077
                or json.loads(self.path.read_bytes()) != {"claim": self.binding}):
            _reject()
        return True

    def publish(self):
        directory = self.path.parent
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink() or not self.binding:
            _reject()
        with lock(directory / ".write.lock"):
            if not self.check(None, issuing=True):
                atomic_json(self.path, {"claim": self.binding})


def slot(db, contract, task, *, review=False, marker=None):
    path = Path(db).resolve()
    invocation = step_invocation(path, contract, task, review=review)
    key = invocation.rsplit("-", 1)[1]
    run = task.get("textExecution") or {}
    item = marker or ((run.get("autoReview") or {}) if review else run)
    if item and item.get("invocation") != invocation:
        # Claims from earlier releases are verified by their original
        # invocation and receipt, never renamed and never issued again here.
        if str(item.get("invocation")).startswith(("task-v2-", "review-v2-")):
            _reject()
        item = {}
    proof = digest([invocation, task["id"], task["root"], run["invocation"], run["inputDigest"],
                    run["scope"], item.get("reviewer"), item.get("promptDigest")]) if item else None
    return Slot(path.with_name(path.name + ".step-history") / (key + ".json"), invocation, proof)


def check(db, root, contract, task):
    if not task.get("goalStep"):
        return
    try:
        slot(db, contract, task).check(root)
        slot(db, contract, task, review=True).check(root)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        _reject()


def verify_store(store, root, task):
    if not store or not task.get("goalStep"):
        return
    contract = store._task_ref(task["root"])["goalContract"]["contract"]
    check(store.path, root, contract, task)


def publish(db, contract, task):
    if task.get("goalStep"):
        claim = slot(db, contract, task)
        if claim.binding is not None:
            claim.publish()
