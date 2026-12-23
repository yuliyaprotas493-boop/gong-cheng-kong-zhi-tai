"""Reconcile submitted work against the independent resource volume."""
import hashlib
import json
import os
import re
import sqlite3

from channel_tasks import BlockedError, ChannelTasks
from channels import goal_contract as gc


def _reject():
    raise BlockedError("dispatch history missing from task ledger; reconcile original receipts")


def _charged(store, goal, root, known):
    import spend_account as account
    try:
        if not account._active(root):
            return
        scope = account.scope(store.path, goal["contract"])
        with account._connection(root) as conn:
            rows = conn.execute("SELECT invocation FROM charges WHERE scope=? AND "
                                "(invocation GLOB 'task-*' OR invocation GLOB 'review-*')", (scope,))
            if any(row[0] not in known for row in rows):
                _reject()
    except (account.BudgetError, sqlite3.Error):
        _reject()


_UNSCOPED = re.compile(r"(?:task|review)-(?:[a-f0-9]{32}|v2-[a-f0-9]{64})[.]json")
_FINGERPRINT = re.compile(rb'"fingerprint"\s*:\s*"([a-f0-9]{64})"')


def _inputs(store, goal, task, root):
    # Rebuild inputs only for an unclaimed action. A known invocation already
    # goes through its own receipt and evidence checks.
    import goal_review
    import review_execution
    import task_text
    run = task.get("textExecution")
    contract = goal["contract"]
    funding = gc.allows_subscription(contract)
    if not run:
        if task["state"] not in ("queued", "waiting", "cancelled") or any(
                not gc.accepted(store._task_ref(tid)) for tid in task["goalStep"]["dependencyIds"]):
            return
        step = task["goalStep"]
        images = task_text.authorized_images(root, contract)
        data = [task["owner"], step["action"], None, store.text_input(task["id"]),
                ["image", "text"] if images else ["text"], step["effort"], funding]
        if images:
            data.append({"images": [image.fingerprint() for image in images]})
        yield hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    elif (not run.get("autoReview") and run.get("status") in ("review_required", "review_recorded", "accepted")):
        name = run["invocation"]
        if not task_text.mr.identifier(name):
            _reject()
        receipt = json.loads((root / "resource-receipts" / (name + ".json")).read_bytes())
        output = receipt["output"]
        if hashlib.sha256(output.encode()).hexdigest() != run["outputDigest"]:
            _reject()
        prompt = store.text_input(task["id"])
        # Receipts from the first version of this branch have no request tag.
        # Rebuild both historical and current prompt scopes entirely locally.
        original = goal_review._render_review(json.loads(prompt), output, run["outputDigest"])
        for reviewer, action in goal_review.REVIEWERS:
            marker = dict(reviewer=reviewer, action=action)
            yield review_execution.fingerprint(marker, run["seat"], original, funding)
            try:
                scoped = goal_review.review_prompt(prompt, output, run["outputDigest"], reviewer,
                                                   contract_files=contract.get("contextFiles"))
            except BlockedError:
                continue
            yield review_execution.fingerprint(marker, run["seat"], scoped, funding)


def _unlinked(store, goal, root, task, paths):
    # Do not recall other projects' outputs. The resource writer puts the
    # invocation and input fingerprint first. Only compare the local digests.
    tasks = [task] if task else [store._task_ref(tid) for tid in goal["stepIds"].values()]
    relevant = {fp for row in tasks for fp in _inputs(store, goal, row, root)}
    if not relevant:
        return
    linked = None
    for path in paths:
        with path.open("rb") as stream:
            match = _FINGERPRINT.search(stream.read(384))
        if not match:
            _reject()
        if match[1].decode("ascii") not in relevant:
            continue
        if linked is None:
            # Two independent goals may legitimately use the same input.
            # Do not treat a referenced sibling receipt as an orphan.
            linked = set()
            for row in ChannelTasks._load(store.path)["tasks"].values():
                if row.get("root") == tasks[0]["root"]:
                    continue
                runs = [h["execution"] for h in row.get("textAttemptHistory", ())]
                for run in [*runs, row.get("textExecution") or {}]:
                    linked.update((run.get("invocation"), (run.get("autoReview") or {}).get("invocation")))
        if path.stem not in linked:
            _reject()


def require(store, goal, root, group, known, task):
    """The on-disk receipt survives rollback of both task and dispatch data."""
    directory = root / "resource-receipts"
    prefixes = ("task-v3-" + group + "-", "review-v3-" + group + "-")
    if directory.is_symlink():
        _reject()
    unscoped = []
    if directory.exists():
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.startswith(prefixes) and entry.name.endswith(".json"):
                    if entry.name[:-5] not in known or not entry.is_file(follow_symlinks=False):
                        _reject()
                elif _UNSCOPED.fullmatch(entry.name) and entry.name[:-5] not in known:
                    if not entry.is_file(follow_symlinks=False):
                        _reject()
                    unscoped.append(directory / entry.name)
    _charged(store, goal, root, known)
    if unscoped:
        _unlinked(store, goal, root, task, unscoped)
