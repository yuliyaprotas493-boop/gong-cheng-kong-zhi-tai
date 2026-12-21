#!/usr/bin/env python3
"""End-to-end integration tests for Cutover 4 (shape_http + gongbu_merge_runner + libu_evolve_runner)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "orca"))
sys.path.insert(0, str(REPO_ROOT / "backend" / "dispatch"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bors_merge_queue as bors  # noqa: E402
import gongbu_merge_runner as gmr  # noqa: E402
import libu_evolve_runner as ler  # noqa: E402
import shape_http  # noqa: E402
import shape_log  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout.strip()


class TestCutover4Runners(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_shape_http_json_sse_last_event_id_and_validation(self) -> None:
        db = self.root / "shape.sqlite3"
        conn = shape_log.open_shape_db(db)
        try:
            shape_log.append_change(conn, shape_key="tasks", op="insert", entity_id="T-1", payload={"s": "new"})
            shape_log.append_change(conn, shape_key="tasks", op="update", entity_id="T-1", payload={"s": "done"})
        finally:
            conn.close()

        code, ctype, body = shape_http.handle_shape_request("shape=tasks&format=sse", {"Last-Event-ID": "1"}, db_path=db)
        self.assertEqual(code, 200)
        self.assertIn("text/event-stream", ctype)
        text = body.decode("utf-8")
        self.assertIn("id: 2\nevent: change\n", text)
        self.assertIn("event: up-to-date", text)

        bad_code, _, _ = shape_http.handle_shape_request("shape=tasks&offset=-5", db_path=db)
        self.assertEqual(bad_code, 400)

    def test_gongbu_merge_runner_rejects_fake_green_branch_and_merges_clean_one(self) -> None:
        repo = self.root / "repo"
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "T")
        _git(repo, "config", "user.email", "t@local")
        (repo / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-m", "init")

        # Good branch
        _git(repo, "checkout", "-b", "good-br", "main")
        (repo / "good.py").write_text("def g():\n    return 2\n", encoding="utf-8")
        _git(repo, "add", "good.py")
        _git(repo, "commit", "-m", "good")
        # Bad branch with AFG001 silent except: pass
        _git(repo, "checkout", "-b", "bad-br", "main")
        (repo / "bad.py").write_text("def b():\n    try:\n        return 1\n    except Exception:\n        pass\n", encoding="utf-8")
        _git(repo, "add", "bad.py")
        _git(repo, "commit", "-m", "bad")
        _git(repo, "checkout", "main")

        qdb = bors.open_queue_db(self.root / "q.sqlite3")
        try:
            bors.enqueue_branch(qdb, branch="good-br", seat="gongbu-1", task_id="T-1")
            bors.enqueue_branch(qdb, branch="bad-br", seat="gongbu-2", task_id="T-2")
            res = bors.process_next_batch(qdb, repo_dir=repo, main_branch="main", verify_fn=gmr.make_worktree_verifier())
        finally:
            qdb.close()

        self.assertEqual(res["merged"], ["good-br"])
        self.assertEqual(res["rejected"], ["bad-br"])

    def test_libu_evolve_runner_proposes_only_pareto_winner(self) -> None:
        eval_file = self.root / "eval.json"
        out_md = self.root / "pr.md"
        eval_file.write_text(json.dumps({
            "baseline": {
                "candidate_id": "v1", "seat": "xingbu", "version": "1.0",
                "outcomes": [
                    {"case_id": "C1", "passed": True, "cost_usd": 0.10, "latency_ms": 500},
                    {"case_id": "C2", "passed": False, "cost_usd": 0.10, "latency_ms": 500},
                ],
            },
            "candidates": [
                {
                    "candidate_id": "v2-bloat", "seat": "xingbu", "version": "2.0",
                    "outcomes": [
                        {"case_id": "C1", "passed": True, "cost_usd": 0.40, "latency_ms": 900},
                        {"case_id": "C2", "passed": True, "cost_usd": 0.40, "latency_ms": 900},
                    ],
                },
                {
                    "candidate_id": "v2-win", "seat": "xingbu", "version": "2.1", "mutation_note": "tighten gate",
                    "outcomes": [
                        {"case_id": "C1", "passed": True, "cost_usd": 0.09, "latency_ms": 450},
                        {"case_id": "C2", "passed": True, "cost_usd": 0.09, "latency_ms": 450},
                    ],
                },
            ],
        }), encoding="utf-8")

        res = ler.run_proposal_from_json(eval_file, out_md_path=out_md)
        self.assertTrue(res["approved"])
        self.assertEqual(res["winner_id"], "v2-win")
        self.assertTrue(out_md.is_file())
        self.assertIn("50.0% -> **100.0%**", out_md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

class TestCutover4Hardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_limit_zero_and_corrupt_db(self) -> None:
        db = self.root / "s.sqlite3"
        conn = shape_log.open_shape_db(db); conn.close()
        self.assertEqual(shape_http.handle_shape_request("shape=tasks&limit=0", db_path=db)[0], 400)
        bad = self.root / "bad.sqlite3"; bad.write_bytes(b"not a database at all........")
        code, _, body = shape_http.handle_shape_request("shape=tasks", db_path=bad)
        self.assertEqual(code, 500); self.assertIn(b"shape db unavailable", body)

    def test_gongbu_fail_closed_unsandboxed(self) -> None:
        (self.root / "ok.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
        vfn = gmr.make_worktree_verifier(scan_rel_paths=["ok.py"], test_cmd=["python3", "-c", "pass"], use_sandbox=False)
        ok, reason = vfn(self.root)
        self.assertFalse(ok); self.assertIn("requires_sandbox", reason)

    def test_libu_invalid_eval_rejected(self) -> None:
        f = self.root / "e.json"
        f.write_text(json.dumps({"baseline": {"candidate_id": "v1"}, "candidates": []}), encoding="utf-8")
        with self.assertRaises(ValueError):
            ler.run_proposal_from_json(f)
        f.write_text(json.dumps({
            "baseline": {"candidate_id": "v1", "seat": "s", "version": "1",
                         "outcomes": [{"case_id": "C1", "passed": True, "cost_usd": -1, "latency_ms": 1}]},
            "candidates": []}), encoding="utf-8")
        with self.assertRaises(ValueError):
            ler.run_proposal_from_json(f)

    def test_libu_bool_nan_and_gongbu_escape_rejected(self) -> None:
        f = self.root / "e2.json"
        for bad in ({"case_id": "C1", "passed": "false", "cost_usd": 0.1, "latency_ms": 1},
                    {"case_id": "C1", "passed": True, "cost_usd": float("nan"), "latency_ms": 1}):
            f.write_text(json.dumps({"baseline": {"candidate_id": "v1", "seat": "s", "version": "1",
                                                  "outcomes": [bad]}, "candidates": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                ler.run_proposal_from_json(f)
        vfn = gmr.make_worktree_verifier(scan_rel_paths=["../outside.py"])
        ok, reason = vfn(self.root)
        self.assertFalse(ok); self.assertIn("escapes_worktree", reason)

    def test_shape_route_403_without_token_and_200_with(self) -> None:
        import http.client, os
        sys.path.insert(0, str(REPO_ROOT / "backend" / "orca"))
        from sse_server import SSEServer
        db = self.root / "shape.sqlite3"
        conn = shape_log.open_shape_db(db)
        shape_log.append_change(conn, shape_key="tasks", op="insert", entity_id="T-1", payload={"s": "new"})
        conn.close()
        old = os.environ.get("SHAPE_LOG_DB"); os.environ["SHAPE_LOG_DB"] = str(db)
        srv = SSEServer("127.0.0.1", 0, watch={}, heartbeat=0.2, poll_interval=0.05,
                        host_files={}, token="test-token-cutover4").start()
        try:
            def get(headers):
                c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=4)
                try:
                    c.request("GET", "/shape?shape=tasks", headers=headers)
                    r = c.getresponse(); return r.status, r.read()
                finally:
                    c.close()
            self.assertEqual(get({})[0], 403)
            code, body = get({"X-Console-Token": "test-token-cutover4"})
            self.assertEqual(code, 200); self.assertIn(b"T-1", body)
        finally:
            srv.stop()
            if old is None: os.environ.pop("SHAPE_LOG_DB", None)
            else: os.environ["SHAPE_LOG_DB"] = old
