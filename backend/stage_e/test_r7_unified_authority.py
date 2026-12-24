"""Stage E Closure · Track 3 统一底座测试：经真实 D goal_web /api/goal-control 验证暂停/恢复、撤销、改口与统一回执。

运行：PYTHONPATH=backend:backend/orca python3 -m unittest stage_e.test_r7_unified_authority -v
不发起任何真实模型调用（$0）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path

ORCA = Path(__file__).resolve().parents[1] / "orca"
sys.path.insert(0, str(ORCA))

import channel_tasks  # noqa: E402
from stage_e import d_authority as da  # noqa: E402
from stage_e import d_receipts as dr  # noqa: E402
from stage_e import test_d_authority_constrains_e as _dfix  # noqa: E402

_DFixture = _dfix.DAuthorityConstrainsE


class R7UnifiedAuthority(unittest.TestCase):
    setUp = _DFixture.setUp
    start_web = _DFixture.start_web
    post = _DFixture.post
    owner_token = _DFixture.owner_token
    d_command = _DFixture.d_command

    def spans_db(self) -> Path:
        db = self.root / "r7-spans.sqlite3"
        os.environ["GENAI_SPANS_DB"] = str(db)
        self.addCleanup(os.environ.pop, "GENAI_SPANS_DB", None)
        return db

    def egdir(self, name="e-goal-1") -> Path:
        g = self.root / "stage-e" / name
        g.mkdir(parents=True, exist_ok=True)
        return g

    def authorize(self, g, iid, **kw):
        return dr.authorize_invocation(g, iid, d_goal_id=self.id, config_path=str(self.file),
                                       e_goal_id=g.name, **kw)

    def d_state(self):
        return channel_tasks.ChannelTasks(self.db).get_task(self.id)["state"]

    def test_pause_blocks_then_resume_restores(self):
        self.spans_db()
        port, key = self.start_web()
        g = self.egdir()
        first = self.authorize(g, dr.new_invocation_id(g.name, "env_step", 1))
        self.assertTrue(first["allowed"], first)
        self.assertEqual(first["control"], "active")
        st, paused = self.d_command(port, key, "pause")
        self.assertEqual(st, 200, paused)
        self.assertEqual(self.d_state(), "paused")
        iid = dr.new_invocation_id(g.name, "env_step", 2)
        for action in ("model_call", "file_write", "sandbox_run", "candidate_commit"):
            d = self.authorize(g, iid, action=action)
            self.assertFalse(d["allowed"], (action, d))
            self.assertEqual(d["control"], "paused_by_authority")
        st, resumed = self.d_command(port, key, "resume")
        self.assertEqual(st, 200, resumed)
        back = self.authorize(g, dr.new_invocation_id(g.name, "env_step", 3))
        self.assertTrue(back["allowed"], back)
        self.assertEqual(back["control"], "active")
        audit = da.read_jsonl(g / "d-authority-audit.jsonl")
        self.assertEqual(sum(1 for a in audit if a["decision"] == "denied"), 4)

    def test_cancel_via_d_authority_is_terminal_and_blocks_commit(self):
        db = self.spans_db()
        port, key = self.start_web()
        g = self.egdir("e-goal-cancel")
        st, cancelled = self.d_command(port, key, "cancel")
        self.assertEqual(st, 200, cancelled)
        self.assertEqual(self.d_state(), "cancelled")
        iid = dr.new_invocation_id(g.name, "env_step", 1)
        d = self.authorize(g, iid)
        self.assertFalse(d["allowed"])
        self.assertEqual(d["control"], "revoked_by_authority")
        c = dr.authorize_commit(g, iid + "-commit", d_goal_id=self.id, config_path=str(self.file), e_goal_id=g.name)
        self.assertFalse(c["allowed"])
        self.assertEqual(c["control"], "revoked_by_authority")
        self.assertTrue((g / da.TERMINAL_FILE).is_file(), "撤销必须被记为终态")
        again = da.read_d_goal_authority(self.id, str(self.file), e_goal_dir=g)
        self.assertEqual(again["control"], "revoked_by_authority")
        conn = sqlite3.connect(str(db))
        rows = conn.execute("SELECT span_id, outcome, actual_cost_usd, meta_json FROM spans WHERE outcome='rejected'").fetchall()
        conn.close()
        self.assertEqual(len(rows), 2, rows)
        self.assertTrue(all(r[2] is None for r in rows))
        self.assertEqual({json.loads(r[3])["invocationId"] for r in rows}, {iid, iid + "-commit"})
        self.assertEqual({r[0] for r in rows}, {iid + "-denied", iid + "-commit-denied"})
        self.assertTrue(all(json.loads(r[3])["modelCallMade"] is False for r in rows))

    def test_classification_of_revoke_synonyms(self):
        for s in ("cancelled", "canceled", "revoked", "stopped", "aborted", "unenrolled", "authorization_changed"):
            self.assertEqual(da.classify({"ok": True, "state": s})["control"], "revoked_by_authority", s)
        self.assertEqual(da.classify({"ok": True, "state": "paused"})["control"], "paused_by_authority")
        self.assertEqual(da.classify({"ok": True, "state": "waiting", "planRevision": 1})["control"], "active")
        self.assertEqual(da.classify({"ok": False, "error": "x"})["control"], "authority_unreadable")

    def revise_in_d(self):
        store = channel_tasks.ChannelTasks(self.db)
        root = store.get_task(self.id)
        steps = [dict(s) for s in root["goalContract"]["contract"]["steps"]]
        steps[1]["instruction"] = "根据 A 写说明，并追加约束：结论必须注明适用边界"
        from goal_planner import gc  # noqa: F401
        import goal_runner as gr  # noqa: F401
        try:
            import goal_contract as gcm
            snap = gcm.plan_snapshot(store, root) if hasattr(gcm, "plan_snapshot") else None
        except Exception:
            snap = None
        if snap is None:
            import goal_planner
            snap = goal_planner.gc.plan_snapshot(store, root)
        store.revise_goal_plan(self.id, steps=steps, expected_snapshot=snap, evidence="用户改口：追加适用边界约束")

    def test_revise_surfaces_plan_revision_and_instruction(self):
        self.start_web()
        g = self.egdir("e-goal-revise")
        before = da.read_d_goal_authority(self.id, str(self.file), e_goal_dir=g)
        self.assertEqual(before["planRevision"], 1)
        self.assertEqual(before["control"], "active")
        self.revise_in_d()
        after = da.read_d_goal_authority(self.id, str(self.file), e_goal_dir=g)
        self.assertEqual(after["planRevision"], 2)
        self.assertEqual(after["knownPlanRevision"], 1)
        self.assertEqual(after["control"], "revised")
        self.assertTrue(after["allowed"])
        self.assertTrue(after["revised"])
        self.assertIn("结论必须注明适用边界", after["revisedInstruction"])
        self.assertIn("用户改口", after["revisedInstruction"])
        d = self.authorize(g, dr.new_invocation_id(g.name, "env_step", 1))
        self.assertTrue(d["allowed"])
        self.assertEqual(d["revisedInstruction"], after["revisedInstruction"])
        da.adopt_revision(g, after)
        adopted = da.read_d_goal_authority(self.id, str(self.file), e_goal_dir=g)
        self.assertEqual(adopted["control"], "active")
        self.assertEqual(adopted["knownPlanRevision"], 2)

    def test_unified_invocation_receipts(self):
        db = self.spans_db()
        self.start_web()
        g = self.egdir("e-goal-receipt")
        iid = dr.new_invocation_id(g.name, "env_step", 1)
        self.assertEqual(iid, dr.new_invocation_id(g.name, "env_step", 1), "invocationId 必须确定性")
        self.assertNotEqual(iid, dr.new_invocation_id(g.name, "env_step", 2))
        d = self.authorize(g, iid)
        self.assertTrue(d["allowed"], d)
        route = {"id": "relay-test", "model": "test-model", "funding": "user_authorized_test"}
        rec = dr.record_unified_receipt(g, d["invocationId"], d_goal_id=self.id, e_goal_id=g.name,
                                        plan_revision=d["planRevision"], route=route,
                                        res={"usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}},
                                        latency_ms=42, d_db_path=db)
        self.assertEqual(rec["spanId"], iid, rec)
        conn = sqlite3.connect(str(db))
        row = conn.execute("SELECT typeof(actual_cost_usd), actual_cost_usd, estimated_cost_usd, cost_source,"
                           " input_tokens, output_tokens, meta_json FROM spans WHERE span_id=?", (iid,)).fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "null", "未知费用必须是 SQL NULL，而不是 0")
        self.assertIsNone(row[2])
        self.assertEqual(row[3], "unpriced")
        self.assertEqual((row[4], row[5]), (120, 30))
        meta = json.loads(row[6])
        self.assertEqual(meta["dGoalId"], self.id)
        self.assertEqual(meta["eGoalId"], g.name)
        self.assertEqual(meta["planRevision"], 1)
        self.assertEqual(meta["invocationId"], iid)
        audit = [a for a in da.read_jsonl(g / "d-authority-audit.jsonl") if a["decision"] == "allowed"]
        self.assertEqual(audit[0]["invocationId"], iid)
        v = dr.verify_receipt_consistency(db, g)
        self.assertTrue(v["ok"], v)
        self.assertEqual(v["checked"], 1)

    def test_verify_detects_missing_and_fabricated_cost(self):
        db = self.spans_db()
        self.start_web()
        g = self.egdir("e-goal-bad")
        iid = dr.new_invocation_id(g.name, "env_step", 1)
        dr.record_unified_receipt(g, iid, d_goal_id=self.id, e_goal_id=g.name, plan_revision=1, d_db_path=db)
        da.append_jsonl(g / dr.RECEIPTS, {"invocationId": "inv-never-recorded", "dGoalId": self.id})
        v = dr.verify_receipt_consistency(db, g)
        self.assertFalse(v["ok"])
        self.assertIn("missing_in_d_genai_spans", [p["error"] for p in v["problems"]])
        conn = sqlite3.connect(str(db))
        conn.execute("UPDATE spans SET actual_cost_usd=0 WHERE span_id=?", (iid,))
        conn.commit()
        conn.close()
        v2 = dr.verify_receipt_consistency(db, g)
        self.assertIn("unknown_cost_fabricated", [p["error"] for p in v2["problems"]])

    def test_call_cap_denies_before_model_call(self):
        self.spans_db()
        self.start_web()
        g = self.egdir("e-goal-cap")
        ledger_file = self.root / "cap.json"
        ledger_file.write_text(json.dumps({"used": 2, "cap": 2}))
        d = self.authorize(g, dr.new_invocation_id(g.name, "env_step", 1),
                           route={"callCap": 2, "callLedger": str(ledger_file)})
        self.assertFalse(d["allowed"])
        self.assertTrue(d["reason"].startswith("model_call_cap_reached"))
        self.assertEqual(json.loads(ledger_file.read_text())["used"], 2, "预授权只读，不得重复占用额度")


if __name__ == "__main__":
    unittest.main(verbosity=2)
