#!/usr/bin/env python3
"""Bors / Gas-Town-style single-writer Git merge queue with bisect isolation (Wave 2 / Step 4).

Guarantees:
- Single-writer SQLite queue (WAL + BEGIN IMMEDIATE). The caller MUST run only
  one ``process_next_batch`` processor at a time; recovery (below) relies on it.
- Staging happens exclusively in an ephemeral detached Git worktree (never touches live checkout).
- Atomic CAS fast-forward via `git update-ref refs/heads/<main> <new> <old>`.
- Automatic binary-search bisect when a multi-branch batch fails verification or conflicts:
  healthy branches still merge; only the offending branch is marked `rejected`.
- Branch names are validated on enqueue AND again at processing time (queue rows
  may be written by other flows), normalised from ``refs/heads/<name>`` to
  ``<name>``, and only ever passed to Git as a fully-qualified
  ``refs/heads/<name>`` ref -- never as a bare user-supplied argument, so a
  value such as ``--abort`` cannot be interpreted as a Git option.
- Crash/DB-failure recovery: if ``update-ref`` succeeds but the SQLite status
  update fails, entries stay ``testing`` and a
  :class:`RefUpdatedStatusPendingError` is raised (the merge is NOT retried or
  bisected). The next ``process_next_batch`` call first reconciles ``testing``
  entries against the real main ref: a branch whose tip is already an ancestor
  of main is marked ``merged``; any other stale ``testing`` entry is requeued
  for reprocessing (safe under the single-writer rule); invalid/missing
  branches are ``rejected``. See :func:`reconcile_testing_entries`.
"""
from __future__ import annotations

import re
import sqlite3
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

VerifyFn = Callable[[Path], tuple[bool, str]]

QUEUE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS merge_queue (
    entry_id TEXT PRIMARY KEY,
    branch TEXT NOT NULL,
    seat TEXT NOT NULL,
    task_id TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',
    reason TEXT NOT NULL DEFAULT '',
    merged_sha TEXT NOT NULL DEFAULT '',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mq_status_prio ON merge_queue (status, priority DESC, created_at_utc ASC);
"""

# git check-ref-format rules, reimplemented so enqueue can validate without a repo.
_FORBIDDEN_CHARS = set(" ~^:?*[\\")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class InvalidBranchError(ValueError):
    """Raised when a branch name is not a safe, valid local branch name."""


class RefUpdatedStatusPendingError(RuntimeError):
    """Main ref was advanced but the queue status update could not be persisted.

    The merge itself succeeded; do not re-merge. Entries remain ``testing``
    and will be reconciled to ``merged`` by the next ``process_next_batch``
    (or an explicit :func:`reconcile_testing_entries`) call.
    """

    def __init__(self, entry_ids: list[str], branches: list[str], merged_sha: str) -> None:
        super().__init__(
            f"ref updated to {merged_sha} for {branches!r} but queue status "
            f"update failed; entries {entry_ids!r} left 'testing' for reconciliation"
        )
        self.entry_ids = list(entry_ids)
        self.branches = list(branches)
        self.merged_sha = merged_sha


def validate_branch_name(branch: str) -> str:
    """Return the normalised short branch name, or raise InvalidBranchError.

    Accepts ``feat-x`` and ``refs/heads/feat-x`` (normalised to ``feat-x``).
    Rejects anything Git could read as an option or a non-branch ref:
    leading ``-``, other ``refs/...`` namespaces, ``..``, ``@{``, whitespace /
    control characters, and every other ``git check-ref-format`` violation.
    The raw input is never stripped: ``" feat-x "`` is rejected, not silently
    renamed to ``feat-x`` (a branch the caller did not name).
    """
    if not isinstance(branch, str):
        raise InvalidBranchError(f"branch must be str, got {type(branch).__name__}")
    if any(c.isspace() for c in branch):
        raise InvalidBranchError(f"branch name contains whitespace: {branch!r}")
    name = branch
    if name.startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    elif name.startswith("refs/") or name == "HEAD":
        raise InvalidBranchError(f"not a local branch ref: {branch!r}")
    if not name:
        raise InvalidBranchError("branch name is empty")
    if name.startswith("-"):
        raise InvalidBranchError(f"branch name must not start with '-': {branch!r}")
    if _CONTROL_RE.search(name) or any(c in _FORBIDDEN_CHARS for c in name):
        raise InvalidBranchError(f"branch name contains forbidden characters: {branch!r}")
    if ".." in name or "@{" in name or name == "@":
        raise InvalidBranchError(f"invalid branch name: {branch!r}")
    if name.startswith("/") or name.endswith("/") or "//" in name:
        raise InvalidBranchError(f"invalid branch name: {branch!r}")
    if name.endswith(".lock") or name.endswith("."):
        raise InvalidBranchError(f"invalid branch name: {branch!r}")
    for component in name.split("/"):
        if not component or component.startswith(".") or component.endswith(".lock"):
            raise InvalidBranchError(f"invalid branch name component: {branch!r}")
    return name


def _branch_ref(branch: str) -> str:
    return f"refs/heads/{validate_branch_name(branch)}"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def open_queue_db(db_path: str | Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.executescript(QUEUE_SCHEMA_SQL)
    return conn


def enqueue_branch(
    conn: sqlite3.Connection,
    *,
    branch: str,
    seat: str,
    task_id: str = "",
    priority: int = 0,
) -> str:
    branch = validate_branch_name(branch)  # raises InvalidBranchError on unsafe names
    if not seat.strip():
        raise ValueError("seat must be non-empty")
    now = _utc_now()
    eid = uuid.uuid4().hex[:16]
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT entry_id FROM merge_queue WHERE branch = ? AND status IN ('queued', 'testing')",
            (branch,),
        ).fetchone()
        if existing is not None:
            conn.execute("COMMIT")
            return str(existing["entry_id"])
        conn.execute(
            """
            INSERT INTO merge_queue (entry_id, branch, seat, task_id, priority, status, created_at_utc, updated_at_utc)
            VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)
            """,
            (eid, branch, seat.strip(), task_id, int(priority), now, now),
        )
        conn.execute("COMMIT")
        return eid
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def _try_stage_and_verify(
    repo_dir: Path,
    main_branch: str,
    branches: list[str],
    verify_fn: VerifyFn,
) -> tuple[bool, str, str, str]:
    # Re-validate at processing time: queue rows may not have come via enqueue.
    try:
        main_ref = _branch_ref(main_branch)
        branch_refs = [_branch_ref(br) for br in branches]
    except InvalidBranchError as exc:
        return False, f"invalid_branch:{exc}", "", ""
    base_res = _git(repo_dir, "rev-parse", "--verify", f"{main_ref}^{{commit}}")
    if base_res.returncode != 0:
        return False, f"main_branch_missing:{main_branch}", "", ""
    base_sha = base_res.stdout.strip()
    for br, ref in zip(branches, branch_refs):
        if _git(repo_dir, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode != 0:
            return False, f"branch_missing:{br}", base_sha, ""

    with tempfile.TemporaryDirectory(prefix="bors-stage-") as td:
        wt = Path(td) / "wt"
        add_res = _git(repo_dir, "worktree", "add", "--detach", str(wt), base_sha)
        if add_res.returncode != 0:
            return False, f"worktree_add_failed:{add_res.stderr.strip()}", base_sha, ""
        try:
            for br, ref in zip(branches, branch_refs):
                m_res = _git(
                    wt,
                    "-c", "user.name=BorsQueue",
                    "-c", "user.email=bors@local",
                    "merge", "--no-ff", "--no-edit", "--", ref,
                )
                if m_res.returncode != 0:
                    _git(wt, "merge", "--abort")
                    return False, f"merge_conflict:{br}", base_sha, ""
            ok, reason = verify_fn(wt)
            if not ok:
                return False, f"verify_failed:{reason}", base_sha, ""
            head_res = _git(wt, "rev-parse", "HEAD")
            return True, "ok", base_sha, head_res.stdout.strip()
        finally:
            _git(repo_dir, "worktree", "remove", "--force", str(wt))


def _update_status(
    conn: sqlite3.Connection,
    entry_ids: list[str],
    *,
    status: str,
    reason: str = "",
    merged_sha: str = "",
) -> None:
    now = _utc_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for eid in entry_ids:
            conn.execute(
                "UPDATE merge_queue SET status = ?, reason = ?, merged_sha = ?, updated_at_utc = ? WHERE entry_id = ?",
                (status, reason, merged_sha, now, eid),
            )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _mark_merged_or_raise_pending(
    conn: sqlite3.Connection,
    entry_ids: list[str],
    branches: list[str],
    merged_sha: str,
) -> None:
    """Persist 'merged' after the ref already moved; retry, else raise pending.

    Never let a status-write failure fall through to bisect/re-merge: the
    branches are already on main, so the only correct move is reconciliation.
    """
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            _update_status(conn, entry_ids, status="merged", reason="ok", merged_sha=merged_sha)
            return
        except Exception as exc:  # DB locked / transient failure
            last_exc = exc
            if attempt < 2:
                time.sleep(0.05 * (attempt + 1))
    raise RefUpdatedStatusPendingError(entry_ids, branches, merged_sha) from last_exc


def reconcile_testing_entries(
    conn: sqlite3.Connection,
    *,
    repo_dir: str | Path,
    main_branch: str = "main",
) -> dict[str, list[str]]:
    """Reconcile stale ``testing`` entries against the real main ref.

    Under the single-writer rule, any ``testing`` entry seen at the start of a
    batch belongs to a previous run that died or failed to persist its result:

    - branch tip already an ancestor of main -> ``merged`` (the
      ref-updated-but-DB-failed case; also covers an external merge);
    - invalid branch name / missing branch ref -> ``rejected``;
    - otherwise -> back to ``queued`` so it is reprocessed in this batch.

    Returns {"merged": [...], "rejected": [...], "requeued": [...]} branch names.
    """
    repo = Path(repo_dir).resolve()
    main_ref = _branch_ref(main_branch)
    result: dict[str, list[str]] = {"merged": [], "rejected": [], "requeued": []}
    rows = conn.execute(
        "SELECT entry_id, branch FROM merge_queue WHERE status = 'testing' ORDER BY created_at_utc ASC"
    ).fetchall()
    if not rows:
        return result
    main_res = _git(repo, "rev-parse", "--verify", "--quiet", f"{main_ref}^{{commit}}")
    main_sha = main_res.stdout.strip() if main_res.returncode == 0 else ""
    for row in rows:
        eid, raw_branch = str(row["entry_id"]), str(row["branch"])
        try:
            branch = validate_branch_name(raw_branch)
        except InvalidBranchError:
            _update_status(conn, [eid], status="rejected", reason=f"invalid_branch:{raw_branch}")
            result["rejected"].append(raw_branch)
            continue
        ref = f"refs/heads/{branch}"
        tip = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if tip.returncode != 0:
            _update_status(conn, [eid], status="rejected", reason=f"branch_missing:{branch}")
            result["rejected"].append(branch)
            continue
        if main_sha and _git(repo, "merge-base", "--is-ancestor", tip.stdout.strip(), main_sha).returncode == 0:
            _update_status(
                conn, [eid], status="merged",
                reason="recovered_ref_already_on_main", merged_sha=main_sha,
            )
            result["merged"].append(branch)
        else:
            _update_status(conn, [eid], status="queued", reason="recovered_requeued")
            result["requeued"].append(branch)
    return result


def _process_subset(
    conn: sqlite3.Connection,
    repo_dir: Path,
    main_branch: str,
    items: list[dict[str, str]],
    verify_fn: VerifyFn,
    summary: dict[str, list[str]],
) -> None:
    if not items:
        return
    # Processing-time validation: isolate unsafe rows without touching Git,
    # and still merge the healthy remainder of the batch.
    valid: list[dict[str, str]] = []
    for it in items:
        try:
            it = {**it, "branch": validate_branch_name(it["branch"])}
            valid.append(it)
        except InvalidBranchError:
            _update_status(
                conn, [it["entry_id"]], status="rejected",
                reason=f"invalid_branch:{it['branch']}",
            )
            summary["rejected"].append(it["branch"])
    items = valid
    if not items:
        return
    branches = [it["branch"] for it in items]
    eids = [it["entry_id"] for it in items]
    main_ref = _branch_ref(main_branch)
    ok, reason, base_sha, head_sha = _try_stage_and_verify(repo_dir, main_branch, branches, verify_fn)
    if ok:
        cas = _git(repo_dir, "update-ref", main_ref, head_sha, base_sha)
        if cas.returncode == 0:
            _mark_merged_or_raise_pending(conn, eids, branches, head_sha)
            summary["merged"].extend(branches)
            return
        ok2, reason2, base2, head2 = _try_stage_and_verify(repo_dir, main_branch, branches, verify_fn)
        if ok2 and _git(repo_dir, "update-ref", main_ref, head2, base2).returncode == 0:
            _mark_merged_or_raise_pending(conn, eids, branches, head2)
            summary["merged"].extend(branches)
            return
        reason = reason2 if not ok2 else "cas_update_ref_failed"

    if len(items) == 1:
        _update_status(conn, eids, status="rejected", reason=reason)
        summary["rejected"].append(branches[0])
        return

    mid = len(items) // 2
    _process_subset(conn, repo_dir, main_branch, items[:mid], verify_fn, summary)
    _process_subset(conn, repo_dir, main_branch, items[mid:], verify_fn, summary)


def process_next_batch(
    conn: sqlite3.Connection,
    *,
    repo_dir: str | Path,
    main_branch: str = "main",
    verify_fn: VerifyFn,
    batch_size: int = 4,
) -> dict[str, list[str]]:
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    validate_branch_name(main_branch)
    repo = Path(repo_dir).resolve()
    summary: dict[str, list[str]] = {"merged": [], "rejected": []}
    # Recover first: a previous run may have advanced main but failed to
    # persist statuses, or died mid-batch. Requeued entries join this batch.
    recovered = reconcile_testing_entries(conn, repo_dir=repo, main_branch=main_branch)
    summary["merged"].extend(recovered["merged"])
    summary["rejected"].extend(recovered["rejected"])

    now = _utc_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            """
            SELECT entry_id, branch FROM merge_queue
            WHERE status = 'queued'
            ORDER BY priority DESC, created_at_utc ASC
            LIMIT ?
            """,
            (batch_size,),
        ).fetchall()
        items = [{"entry_id": str(r["entry_id"]), "branch": str(r["branch"])} for r in rows]
        for it in items:
            conn.execute(
                "UPDATE merge_queue SET status = 'testing', updated_at_utc = ? WHERE entry_id = ?",
                (now, it["entry_id"]),
            )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise

    if items:
        _process_subset(conn, repo, main_branch, items, verify_fn, summary)
    return summary
