"""Bind each goal step attempt to its durable invocation before provider I/O.

The task JSON can be restored separately from both the model receipts and
the budget ledger. A fresh invocation is not a safe recovery for an older
copy of the same request. One slot per step, repair number and action lives
under a request-specific directory beside the original task ledger. It
holds digests only. Listing the entire request also detects rollbacks to
an earlier step key, or to a previous revision of a repaired step.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat

from channel_tasks import BlockedError
from channel_tasks_goal import step_invocation
from channels.goal_contract import digest
from channels.goal_origin import receipt_group
import dispatch_receipts
from durable_files import atomic_json, lock, sync_directory


def _reject():
    raise BlockedError("task and dispatch history disagree; reconcile the original invocation")


def _directory(path, contract):
    key = receipt_group(path, contract)
    return path.with_name(path.name + ".step-history") / key


def _private(directory, *, create=False):
    for path in (directory.parent, directory):
        if create:
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                pass
            else:
                sync_directory(path.parent)
        try:
            info = path.lstat()
        except FileNotFoundError:
            return False
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077):
            _reject()
    return True


def _known(store, goal):
    # Replanning can only retire unattempted tasks. Repairs keep all runs.
    for tid in goal["stepIds"].values():
        task = store._task_ref(tid)
        runs = [h["execution"] for h in task.get("textAttemptHistory", ())]
        runs.append(task.get("textExecution") or {})
        for run in runs:
            if run:
                yield run["invocation"]
                if run.get("autoReview"):
                    yield run["autoReview"]["invocation"]


def _inspect_plan(store, goal, root, proof=None):
    """An older plan must not silently forget a newer invocation."""
    try:
        db = Path(store.path).resolve()
        directory = _directory(db, goal["contract"])
        known = set(_known(store, goal))
        legacy = dispatch_receipts.inspect_plan(store, goal, Path(root) if root else db.parent,
                                                directory.name[:24], known, proof)
        if _private(directory):
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    if (not entry.name.endswith(".json") or entry.name[:-5] not in known
                            or not entry.is_file(follow_symlinks=False)):
                        _reject()
        return legacy
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        _reject()


def _check_inputs(legacy, task):
    try:
        legacy(task)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        _reject()


def require_plan(store, goal, root=None, *, task=None, proof=None):
    _check_inputs(_inspect_plan(store, goal, root, proof), task)


def snapshot_check(store, goal, root):
    """Read-only projection of one goal. Never use for claims or evidence."""
    legacy = None
    failed = False

    def verify(task):
        nonlocal legacy, failed
        if failed:
            _reject()
        if legacy is None:
            failed = True
            legacy = _inspect_plan(store, goal, root)
            failed = False
        _check_inputs(legacy, task)
        check(store.path, root, goal["contract"], task)
    return verify


def require_replan(store, row, root):
    from channels import goal_origin
    goal = row["goalContract"]
    goal_origin.require(store.path, goal, channel=row["channel_id"])
    require_plan(store, goal, root)


@dataclass(frozen=True)
class Slot:
    path: Path
    invocation: str
    binding: str | None

    def check(self, root, *, issuing=False):
        directory = self.path.parent
        path = self.path
        if not _private(directory) or not os.path.lexists(path):
            # Early v2 claims lived directly under the step-history folder.
            path = directory.parent / (self.invocation.rsplit("-", 1)[1] + ".json")
        if not os.path.lexists(path):
            # Retain a second lookup when the task file and its local index
            # were restored together, but the original receipt directory was not.
            if self.binding is None and root and os.path.lexists(
                    Path(root) / "resource-receipts" / (self.invocation + ".json")):
                _reject()
            if self.binding is not None and not issuing:
                _reject()
            return False
        info = path.lstat()
        if (not self.binding or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256
                or info.st_uid != os.getuid() or info.st_mode & 0o077
                or json.loads(path.read_bytes()) != {"claim": self.binding}):
            _reject()
        return True

    def publish(self):
        directory = self.path.parent
        if not self.binding or not _private(directory, create=True):
            _reject()
        with lock(directory / ".write.lock"):
            if not self.check(None, issuing=True):
                atomic_json(self.path, {"claim": self.binding})


def slot(db, contract, task, *, review=False, marker=None):
    path = Path(db).resolve()
    invocation = step_invocation(path, contract, task, review=review)
    run = task.get("textExecution") or {}
    item = marker or ((run.get("autoReview") or {}) if review else run)
    if str(item.get("invocation")).startswith(("task-v2-", "review-v2-")):
        invocation = step_invocation(path, contract, task, review=review, legacy=True)
    if item and item.get("invocation") != invocation:
        # Claims from earlier releases are verified by their original
        # invocation and receipt, never renamed and never issued again here.
        if str(item.get("invocation")).startswith(("task-v2-", "review-v2-", "task-v3-", "review-v3-")):
            _reject()
        item = {}
    proof = digest([invocation, task["id"], task["root"], run["invocation"], run["inputDigest"],
                    run["scope"], item.get("reviewer"), item.get("promptDigest")]) if item else None
    return Slot(_directory(path, contract) / (invocation + ".json"), invocation, proof)


def check(db, root, contract, task):
    if not task.get("goalStep"):
        return
    try:
        slot(db, contract, task).check(root)
        slot(db, contract, task, review=True).check(root)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        _reject()


def verify_store(store, root, task, proof=None):
    if not store or not task.get("goalStep"):
        return
    goal = store._task_ref(task["root"])["goalContract"]
    require_plan(store, goal, root, task=task, proof=proof)
    check(store.path, root, goal["contract"], task)


def publish(db, contract, task):
    if task.get("goalStep"):
        claim = slot(db, contract, task)
        if claim.binding is not None:
            claim.publish()
