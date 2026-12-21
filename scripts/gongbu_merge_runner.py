#!/usr/bin/env python3
"""Production runner wiring Bors merge queue + structural_gate + optional OS sandbox (Cutover 4)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "dispatch"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bors_merge_queue as bors  # noqa: E402
import os_sandbox  # noqa: E402
import structural_gate  # noqa: E402


def make_worktree_verifier(
    *,
    scan_rel_paths: list[str] | None = None,
    test_cmd: list[str] | None = None,
    use_sandbox: bool = False,
    allow_unsandboxed_dev: bool = False,
    timeout_s: float = 120.0,
):
    """Build a verify_fn(worktree_path) -> (ok, reason) for bors_merge_queue."""
    def _verify(wt: Path) -> tuple[bool, str]:
        wt_resolved = wt.resolve()
        targets = []
        for r in scan_rel_paths or ["."]:
            t = (wt / r).resolve()
            if t != wt_resolved and wt_resolved not in t.parents:
                return False, f"scan_path_escapes_worktree:{r}"
            targets.append(t)
        try:
            gate = structural_gate.scan_paths(targets)
        except Exception as exc:
            return False, f"structural_gate_error:{type(exc).__name__}"
        if not gate.get("ok"):
            findings = gate.get("findings") or []
            if findings:
                first = findings[0]
                return False, f"structural_gate:{first.get('rule','?')}:{first.get('file','?')}:{first.get('line','?')}"
            return False, "structural_gate:failed_no_findings"
        if test_cmd:
            if use_sandbox:
                try:
                    res = os_sandbox.run_in_sandbox(
                        test_cmd,
                        worktree=wt,
                        timeout_s=timeout_s,
                        allow_unsandboxed_dev=allow_unsandboxed_dev,
                    )
                except Exception as exc:
                    return False, f"sandbox_error:{type(exc).__name__}"
                if res["returncode"] != 0:
                    return False, f"sandbox_test_failed:rc={res['returncode']}"
            elif not allow_unsandboxed_dev:
                return False, "test_cmd_requires_sandbox_or_allow_unsandboxed"
            else:
                import subprocess
                try:
                    proc = subprocess.run(test_cmd, cwd=str(wt), capture_output=True, text=True, timeout=timeout_s, check=False)
                except subprocess.TimeoutExpired:
                    return False, "test_timeout"
                except OSError as exc:
                    return False, f"test_os_error:{type(exc).__name__}"
                if proc.returncode != 0:
                    return False, f"test_failed:rc={proc.returncode}"
        return True, "ok"
    return _verify


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gongbu Bors single-writer merge queue runner")
    ap.add_argument("--db", default=str(REPO_ROOT / "backend" / "dispatch" / "merge-queue.sqlite3"))
    ap.add_argument("--repo", default=str(REPO_ROOT))
    ap.add_argument("--main", default="main")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_enq = sub.add_parser("enqueue", help="Enqueue a ready worktree branch")
    p_enq.add_argument("--branch", required=True)
    p_enq.add_argument("--seat", required=True)
    p_enq.add_argument("--task-id", default="")
    p_enq.add_argument("--priority", type=int, default=0)

    p_drn = sub.add_parser("drain", help="Process next batch with structural gate & optional sandbox")
    p_drn.add_argument("--batch-size", type=int, default=4)
    p_drn.add_argument("--scan", nargs="*", default=None, help="Relative paths in worktree to scan")
    p_drn.add_argument("--sandbox", action="store_true", help="Run test command inside native OS sandbox")
    p_drn.add_argument("--allow-unsandboxed", action="store_true", help="Explicitly allow unsandboxed test command (dev only)")
    p_drn.add_argument("--test-cmd", nargs="*", default=None, help="Optional test command to run in staging worktree")

    args = ap.parse_args(argv)
    conn = bors.open_queue_db(args.db)
    try:
        if args.cmd == "enqueue":
            eid = bors.enqueue_branch(conn, branch=args.branch, seat=args.seat, task_id=args.task_id, priority=args.priority)
            print(json.dumps({"enqueued": True, "entry_id": eid, "branch": args.branch}, ensure_ascii=False))
            return 0
        vfn = make_worktree_verifier(
            scan_rel_paths=args.scan,
            test_cmd=args.test_cmd or None,
            use_sandbox=args.sandbox,
            allow_unsandboxed_dev=args.allow_unsandboxed,
        )
        res = bors.process_next_batch(conn, repo_dir=args.repo, main_branch=args.main, verify_fn=vfn, batch_size=args.batch_size)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
