#!/usr/bin/env python3
"""账本写簇特征化测试（外审修复28 第二十一刀，拆前先立测试网）。

簇：LedgerNoOp + mutate_ledger（flock+CAS+指纹唯一写者）+
adopt_legacy_ledger + 17 命令函数（add/ensure/update_status/
update_fields/record_delivery/record_intervention/claim/heartbeat/
release/adjudicate/remove_test/batch_register/supervisor_heartbeat/
supervisor_handover/batch_close/_finalize_prepare/dispatch_prepare）
+ _PrepareRefuse/_PrepareIdempotent + 4 常量（DEFAULT_LEDGER/
DEFAULT_WORKERS/DEFAULT_KILL/PREPARE_TIMEOUT_SEC），共 26 名。
整簇逐字搬至 execution_loop_ledger_write.py，execution_loop
re-export 同一对象；唯一 monkeypatch 点 _selftest 内
globals()["mutate_ledger"] 竞态打桩 3 处改走新模块属性。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。夹具全在临时目录，不读/不写生产账本；Rust 单判定开关
置 0 走 Python 原判定（降级明标口径，判定等价性由矩阵套件锁，
本套只锁写簇行为）。批次门 bypass 经判定函数 __globals__ 解析
真持有者置位、每例恢复 False。
跑法：python3 scripts/test_execution_loop_ledger_write.py"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = el.now_dt("2026-12-20T07:00:00+08:00")


def fields(cid, **extra):
    base = {"id": cid, "目标": f"夹具 {cid}", "授权来源": "隔离测试",
            "根目标及版本": "测试 v1", "范围/保留项": "只在临时目录",
            "预算": "零", "验收": "写簇口径正确", "负责席": "工部",
            "审查席": "刑部", "状态": "待派", "下一动作": "处置",
            "巡检时间": "2026-12-20T12:00:00+08:00", "证据路径": "ev.md",
            "优先级": 1, "依赖": [], "写锁": [], "待批准": False,
            "登记id": "", "负责家族": "GLM", "审查家族": "MiniMax",
            "负责通道": "glm", "审查通道": "minimax"}
    base.update(extra)
    return base


class LedgerWriteCase(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in
                     ("CLAIM_RUST_CHECK", "TRANSITION_RUST_CHECK")}
        os.environ["CLAIM_RUST_CHECK"] = "0"
        os.environ["TRANSITION_RUST_CHECK"] = "0"
        holder = el._batch_gate_reason.__globals__
        self.assertIs(holder["_BATCH_GATE_SELFTEST_BYPASS"], False)
        holder["_BATCH_GATE_SELFTEST_BYPASS"] = True
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"

    def tearDown(self):
        el._batch_gate_reason.__globals__[
            "_BATCH_GATE_SELFTEST_BYPASS"] = False
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def version(self):
        return el.read_ledger(self.ledger)["meta"]["version"]

    def item(self, cid):
        return el.find_item(el.read_ledger(self.ledger), cid)

    # ---- mutate_ledger 核心：锁/CAS/指纹/no-op ----
    def test_mutate_creates_welds_version_fingerprint(self):
        out = el.mutate_ledger(self.ledger, lambda doc: "ok")
        self.assertEqual(out, "ok")
        doc = el.read_ledger(self.ledger)
        self.assertEqual(doc["meta"]["version"], 1)
        self.assertEqual(doc["meta"]["fingerprint"],
                         el._ledger_fingerprint(doc))
        self.assertEqual(doc["batches"], [])

    def test_mutate_cas_version_conflict_rejects_unchanged(self):
        el.mutate_ledger(self.ledger, lambda doc: None)
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "CAS 冲突"):
            el.mutate_ledger(self.ledger, lambda doc: None,
                             expected_version=99)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_mutate_cas_fingerprint_conflict_and_match(self):
        el.mutate_ledger(self.ledger, lambda doc: None)
        fp = el.read_ledger(self.ledger)["meta"]["fingerprint"]
        with self.assertRaisesRegex(ValueError, "CAS 冲突"):
            el.mutate_ledger(self.ledger, lambda doc: None,
                             expected_fingerprint="0" * 64)
        el.mutate_ledger(self.ledger, lambda doc: None,
                         expected_version=1, expected_fingerprint=fp)
        self.assertEqual(self.version(), 2)

    def test_mutate_noop_no_version_bump(self):
        el.mutate_ledger(self.ledger, lambda doc: None)
        out = el.mutate_ledger(
            self.ledger, lambda doc: el.LedgerNoOp({"hit": True}))
        self.assertEqual(out, {"hit": True})
        self.assertEqual(self.version(), 1)

    def test_mutate_fn_raises_no_write(self):
        el.add_item(self.ledger, fields("W1"), NOW)
        before = self.ledger.read_bytes()

        def boom(doc):
            doc["commitments"].clear()
            raise ValueError("boom")
        with self.assertRaisesRegex(ValueError, "boom"):
            el.mutate_ledger(self.ledger, boom)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_tampered_ledger_rejected_on_mutate(self):
        el.add_item(self.ledger, fields("W2"), NOW)
        doc = json.loads(self.ledger.read_text(encoding="utf-8"))
        doc["commitments"][0]["目标"] = "手改"
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        with self.assertRaises(el.LedgerCorrupt):
            el.mutate_ledger(self.ledger, lambda d: None)

    # ---- adopt_legacy_ledger ----
    def _legacy(self):
        doc = {"commitments": [], "meta": {"version": 3,
                                           "daily_spawn": {}}}
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")

    def test_adopt_legacy_success_audit(self):
        self._legacy()
        out = el.adopt_legacy_ledger(self.ledger, NOW, reason="真旧账本")
        self.assertTrue(out["adopted"])
        self.assertEqual(out["prior_version"], 3)
        self.assertEqual(self.version(), 4)
        audit = (self.dir / "commitments-audit.jsonl").read_text(
            encoding="utf-8")
        self.assertIn("adopt-legacy", audit)

    def test_adopt_rejects_no_reason_welded_tampered(self):
        self._legacy()
        with self.assertRaisesRegex(ValueError, "reason"):
            el.adopt_legacy_ledger(self.ledger, NOW, reason="")
        el.adopt_legacy_ledger(self.ledger, NOW, reason="采纳")
        with self.assertRaisesRegex(ValueError, "无需采纳"):
            el.adopt_legacy_ledger(self.ledger, NOW, reason="再采")
        doc = json.loads(self.ledger.read_text(encoding="utf-8"))
        doc["meta"]["version"] = 99
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "洗白"):
            el.adopt_legacy_ledger(self.ledger, NOW, reason="洗白试")

    # ---- 命令函数关键路径 ----
    def test_add_item_dup_and_missing(self):
        item = el.add_item(self.ledger, fields("A1"), NOW)
        self.assertEqual(item["状态"], "待派")
        with self.assertRaisesRegex(ValueError, "重复"):
            el.add_item(self.ledger, fields("A1"), NOW)
        bad = fields("A2")
        del bad["授权来源"]
        with self.assertRaisesRegex(ValueError, "授权来源"):
            el.add_item(self.ledger, bad, NOW)

    def test_ensure_worker_idempotent_noop(self):
        out = el.ensure_worker_commitment(
            self.ledger, "route-1", "路一", "工部", "任务", NOW)
        self.assertTrue(out["created"])
        self.assertEqual(out["status"], "阻塞")
        v = self.version()
        out2 = el.ensure_worker_commitment(
            self.ledger, "route-1", "路一", "工部", "任务", NOW)
        self.assertFalse(out2["created"])
        self.assertEqual(out2["commitment_id"], out["commitment_id"])
        self.assertEqual(self.version(), v, "幂等命中不涨版")

    def test_claim_heartbeat_release_cycle(self):
        el.add_item(self.ledger, fields("C1"), NOW)
        claim = el.claim_item(self.ledger, "C1", "工部路", NOW)
        token = claim["claim_token"]
        self.assertNotIn(token, self.ledger.read_text(encoding="utf-8"),
                         "账本只存 token sha256")
        with self.assertRaises(ValueError):
            el.claim_item(self.ledger, "C1", "另一路", NOW)
        hb = el.heartbeat_claim(self.ledger, "C1", token, NOW)
        self.assertIn("expires_at", hb)
        with self.assertRaises(ValueError):
            el.release_claim(self.ledger, "C1", "wrong-token", NOW)
        rel = el.release_claim(self.ledger, "C1", token, NOW)
        self.assertTrue(rel["released"])
        self.assertEqual(self.item("C1")["领取"], "")

    def test_claim_cas_conflict(self):
        el.add_item(self.ledger, fields("C2"), NOW)
        with self.assertRaisesRegex(ValueError, "CAS 冲突"):
            el.claim_item(self.ledger, "C2", "工部路", NOW,
                          expected_version=99)

    def test_update_status_legal_and_illegal(self):
        el.add_item(self.ledger, fields("S1"), NOW)
        out = el.update_status(self.ledger, "S1", "阻塞", NOW,
                               reason="等额度")
        self.assertEqual(out["状态"], "阻塞")
        with self.assertRaises(ValueError):
            el.update_status(self.ledger, "S1", "完成", NOW)

    def test_update_fields_and_cas(self):
        el.add_item(self.ledger, fields("F1", 状态="阻塞"), NOW)
        out = el.update_fields(self.ledger, "F1", NOW, reason="条件变",
                               next_action="重跑 prepare")
        self.assertEqual(out["下一动作"], "重跑 prepare")
        with self.assertRaisesRegex(ValueError, "CAS 冲突"):
            el.update_fields(self.ledger, "F1", NOW, reason="x",
                             next_action="y", expected_version=99)

    def test_record_intervention_idempotent(self):
        el.add_item(self.ledger, fields("R1"), NOW)
        kw = dict(kind="催办", by="尚书", note="催一下", at=None)
        el.record_intervention(self.ledger, "R1", now=NOW, **kw)
        v = self.version()
        el.record_intervention(self.ledger, "R1", now=NOW, **kw)
        self.assertEqual(self.version(), v, "同值幂等不涨版")
        self.assertEqual(self.item("R1")["干预次数"], 1)

    def test_record_delivery_rejects_unfinished(self):
        el.add_item(self.ledger, fields("R2"), NOW)
        with self.assertRaises(ValueError):
            el.record_delivery(self.ledger, "R2",
                               "2026-12-20T07:00:00+08:00", "聊天",
                               "ev.md", NOW)

    def test_batch_register_heartbeat_close(self):
        el.add_item(self.ledger, fields("B1"), NOW)
        el.batch_register(self.ledger, "BAT1", ["B1"], "sup-1",
                          "2026-12-20T08:00:00+08:00", "sup-2",
                          "心跳过期升级", NOW)
        el.supervisor_heartbeat(self.ledger, "BAT1", "sup-1",
                                "B1已开工落盘", "无处置", NOW)
        out = el.batch_close(self.ledger, "BAT1", "sup-1",
                             "证据收齐", NOW)
        self.assertEqual(out["状态"], "已收口")

    def test_supervisor_handover_wrong_successor_rejects(self):
        el.add_item(self.ledger, fields("B2"), NOW)
        el.batch_register(self.ledger, "BAT2", ["B2"], "sup-1",
                          "2026-12-20T08:00:00+08:00", "sup-2",
                          "心跳过期升级", NOW)
        with self.assertRaises(ValueError):
            el.supervisor_handover(self.ledger, "BAT2", "sup-x",
                                   "已对账", "失联", NOW)

    def test_remove_test_item_prefix_guard(self):
        el.add_item(self.ledger, fields("TEST-1"), NOW)
        with self.assertRaisesRegex(ValueError, "测试前缀"):
            el.remove_test_item(self.ledger, "REAL-1", NOW, reason="清")
        out = el.remove_test_item(self.ledger, "TEST-1", NOW,
                                  reason="清理")
        self.assertTrue(out["removed"])
        self.assertIsNone(self.item("TEST-1"))

    def test_adjudicate_illegal_target_rejects(self):
        el.add_item(self.ledger, fields("J1"), NOW)
        with self.assertRaisesRegex(ValueError, "裁定目标非法"):
            el.adjudicate(self.ledger, "J1", "在跑", NOW,
                          reason="x", evidence="ev.md")

    def test_dispatch_prepare_missing_item_refuses(self):
        el.add_item(self.ledger, fields("P1"), NOW)
        rc, out = el.dispatch_prepare(
            self.ledger, "NOPE", self.dir / "task.md",
            ["gongbu-1", "xingbu"], self.dir / "seats", NOW)
        self.assertEqual(rc, 1)
        self.assertNotIn("可 spawn", out)

    def test_constants_shape(self):
        self.assertEqual(el.DEFAULT_LEDGER.name, "commitments.json")
        self.assertEqual(el.DEFAULT_WORKERS.name, "workers-live.json")
        self.assertEqual(el.DEFAULT_KILL.name, "execution-loop.kill")
        self.assertEqual(el.PREPARE_TIMEOUT_SEC, 120)
        self.assertTrue(issubclass(el._PrepareRefuse, Exception))
        self.assertTrue(issubclass(el._PrepareIdempotent, Exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
