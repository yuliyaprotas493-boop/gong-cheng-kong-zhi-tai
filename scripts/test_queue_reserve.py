#!/usr/bin/env python3
"""队列断档/储备回归（刑部审工作方式修复条件 C3 + 稳定收口5改法3
+ 稳定收口7条件1）：refill-plan/探针/交卷 queue 同一 refill 预检
真口径（额度/家族/依赖/锁/审查容量/claim/暂停/待批准/kill/单日
上限），临时目录夹具不碰真账本/真 quota。
跑法：python3 scripts/test_queue_reserve.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = el.now_dt("2026-12-19T15:00:00+08:00")


def item(cid, status, **extra):
    base = {"id": cid, "目标": f"夹具 {cid}", "授权来源": "隔离测试",
            "根目标及版本": "测试 v1", "范围/保留项": "只在临时目录",
            "预算": "零", "验收": "储备口径正确", "负责席": "工部",
            "审查席": "刑部", "状态": status, "下一动作": "处置",
            "巡检时间": "2026-12-19T18:00:00+08:00", "证据路径": "ev.md",
            "创建时间": "2026-12-19T15:00:00+08:00",
            "更新时间": "2026-12-19T15:00:00+08:00", "优先级": 1,
            "依赖": [], "写锁": [], "待批准": False, "登记id": "",
            "可派": False, "阻塞原因": "", "领取": "", "曾在跑": True,
            "负责家族": "GLM", "审查家族": "MiniMax",
            "负责通道": "glm", "审查通道": "minimax"}
    base.update(extra)
    return base


class ReserveCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"
        self.workers = self.dir / "workers-live.json"
        self.workers.write_text('{"workers": []}', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, items, daily_spawn=None):
        # 指南11：夹具统一登记进行中批次+监督席（未入批不可派）
        doc = {"schema": "console-commitments/v1",
               "meta": {"daily_spawn": daily_spawn or {}, "version": 1},
               "commitments": items,
               "batches": [{"batch_id": "B-FIXTURE", "成员承诺ids": [str(i.get("id")) for i in items], "监督真id": "sup-fixture", "尚书真id": "shang-fixture", "太子真id": "taizi-fixture", "首次检查期限": "2026-12-19T18:00:00+08:00", "失联接替人": "sup-fixture-b", "升级条件": "升级尚书", "心跳时间戳": "2026-12-19T15:00:00+08:00", "逐路核验记录": [{"at": "2026-12-19T15:00:00+08:00", "by": "sup-fixture", "detail": " ".join([str(i.get("id")) for i in items])}], "处置记录": [{"at": "2026-12-19T15:00:00+08:00", "by": "sup-fixture", "action": "登记", "detail": "夹具批次（指南11事前硬拦）"}], "状态": "进行中", "登记时刻": "2026-12-19T15:00:00+08:00"}]}
        doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")

    def refill(self, target=4, quota=None, bindings=None, **kw):
        return el.refill_plan(
            self.ledger, self.workers, target, NOW,
            quota_live=quota or self.dir / "no-quota.json",
            seat_bindings=bindings or self.dir / "no-bindings.json",
            **kw)

    def write_workers(self, n):
        self.workers.write_text(json.dumps({"workers": [
            {"id": f"w-{i}", "name": f"夹具{i}", "fn": "工部",
             "task": "夹具", "heartbeatAt": "2026-12-19T14:58:00+08:00"}
            for i in range(n)]}), encoding="utf-8")

    def quota_bindings(self, glm_remaining):
        """能过家族/额度预检的夹具（同 execution_loop selftest 口径）：
        工部 glm / 刑部 minimax，glm 剩余由参数定（0=额度耗尽挡派）。"""
        quota = self.dir / "quota-live.json"
        quota.write_text(json.dumps({
            "fetched_at": el.fmt_time(NOW), "stale": False, "providers": [
                {"provider": "glm", "ok": True, "raw": {"data": {"limits": [
                    {"remaining": glm_remaining}]}}},
                {"provider": "minimax", "ok": True, "lanes": [
                    {"remain_5h_pct": 99, "remain_week_pct": 99}]}]}),
            encoding="utf-8")
        bindings = self.dir / "seat-bindings.json"
        doc = {"schema": "seat-bindings/v1",
               "generatedAt": el.fmt_time(NOW), "seats": [
                   {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                    "channel": "glm", "claimedProvider": "glm",
                    "verificationStatus": "未核实", "bindingVerified": False},
                   {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
                    "channel": "minimax", "claimedProvider": "minimax",
                    "verificationStatus": "未核实",
                    "bindingVerified": False}]}
        doc["fingerprint"] = el.bindings_fingerprint(doc)
        bindings.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")
        return quota, bindings

    def test_refill_starved_blocked_only(self):
        self.write([item("T-B", "阻塞", 阻塞原因="等外部")])
        plan = self.refill()
        self.assertTrue(plan["queue_starved"])
        self.assertTrue(plan["reserve_needed"])
        self.assertIn("至少一批", plan["reserve_action"])
        self.assertTrue(any("队列断档" in a for a in plan["alerts"]))

    def test_refill_paused_or_pending_approval_not_reserve(self):
        # C1：暂停待派/待批准待派不许冒充储备
        self.write([item("T-B", "阻塞"),
                    item("T-P", "待派", 目标="暂停项目种种夹具")])
        plan = self.refill()
        self.assertTrue(plan["queue_starved"])
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        self.assertTrue(plan["reserve_blocked"])
        self.write([item("T-B", "阻塞"),
                    item("T-A", "待派", 待批准=True)])
        plan = self.refill()
        self.assertTrue(plan["queue_starved"])
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        self.assertTrue(plan["reserve_blocked"])

    def test_refill_not_starved_pending_done_unknown(self):
        # 真可派待派（额度/绑定夹具过预检）才算储备、不报断档
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertFalse(plan["queue_starved"])
        self.assertEqual(plan["dispatchable_pool_count"], 1)
        self.assertFalse(plan["reserve_blocked"])
        self.assertEqual(plan["warning"], "")
        self.write([item("T-D", "完成")])
        self.assertFalse(self.refill()["queue_starved"])
        # C2/K：唯一未完成是未知→不生成储备动作（先 adjudicate）
        self.write([item("T-U", "未知")])
        plan = self.refill()
        self.assertFalse(plan["queue_starved"])
        self.assertFalse(plan["reserve_blocked"])
        self.assertEqual(plan["reserve_action"], "")

    def test_refill_all_quota_blocked_running0_starved(self):
        # 改法3 核心假阴性：待派全被额度挡 + 无真在跑 → 断档报警，
        # 不许因名义待派池非空报 reserve_needed=false
        quota, bindings = self.quota_bindings(0)
        self.write([item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertEqual(plan["gap"], 4)
        self.assertEqual(plan["recommend_count"], 0)
        self.assertEqual(plan["nominal_pool_count"], 1)
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        self.assertTrue(plan["reserve_blocked"])
        self.assertTrue(plan["queue_starved"])
        self.assertTrue(plan["reserve_needed"])
        self.assertIn("全被挡", plan["reserve_action"])
        self.assertTrue(any("全被挡" in a for a in plan["alerts"]))
        self.assertFalse(plan["ok"])

    def test_refill_gap_positive_all_blocked_alerts(self):
        # gap>0、有账真在跑但待派全被挡：reserve_needed 可 false
        # （有账有人在跑），但 alerts 必须点名全被挡、ok=false
        quota, bindings = self.quota_bindings(0)
        self.write_workers(1)
        self.write([item("T-RUN", "在跑", 登记id="w-0"),
                    item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertEqual(plan["gap"], 3)
        self.assertFalse(plan["reserve_needed"])
        self.assertTrue(plan["reserve_blocked"])
        self.assertTrue(any("储备全被挡" in a for a in plan["alerts"]))
        self.assertFalse(plan["ok"])

    def test_refill_gap0_all_blocked_warning_not_silent(self):
        # gap=0（有账满员）+ 下一批全被挡：ok 可 true，但必须带 warning
        quota, bindings = self.quota_bindings(0)
        self.write_workers(4)
        self.write([item(f"T-RUN{i}", "在跑", 登记id=f"w-{i}")
                    for i in range(4)]
                   + [item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertEqual(plan["gap"], 0)
        self.assertTrue(plan["ok"])
        self.assertFalse(plan["reserve_needed"])
        self.assertTrue(plan["reserve_blocked"])
        self.assertIn("下一批储备全被挡", plan["warning"])
        self.assertIn("全被挡", plan["reserve_action"])

    def test_refill_dependency_blocked_not_dispatchable(self):
        # 依赖挡（额度过预检、只剩依赖挡）：不算可派储备
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-P", "待派", 依赖=["T-B"]),
                    item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        self.assertTrue(plan["reserve_blocked"])
        self.assertTrue(plan["queue_starved"])
        self.assertIn("依赖未满足", plan["skipped"][0]["reason"])

    def test_refill_quota_full_counts_dispatchable(self):
        # 名额已满/已达约定规模类 skipped 算可派：满员时 2 条待派
        # 全因名额已满跳过，dispatchable=2、不报全被挡
        quota, bindings = self.quota_bindings(1100)
        self.write_workers(1)
        self.write([item("T-RUN", "在跑", 登记id="w-0"),
                    item("T-P1", "待派"), item("T-P2", "待派")])
        plan = self.refill(target=1, quota=quota, bindings=bindings)
        self.assertEqual(plan["gap"], 0)
        self.assertEqual(plan["recommend_count"], 0)
        self.assertEqual(plan["dispatchable_pool_count"], 2)
        self.assertFalse(plan["reserve_blocked"])
        self.assertEqual(plan["warning"], "")
        self.assertTrue(plan["ok"])
        # 应补 1 路推荐 1 路、另 1 路名额已满：dispatchable 仍 2
        self.write_workers(0)
        plan = self.refill(target=1, quota=quota, bindings=bindings)
        self.assertEqual(plan["recommend_count"], 1)
        self.assertEqual(plan["dispatchable_pool_count"], 2)
        self.assertFalse(plan["reserve_blocked"])

    def test_refill_kill_and_daily_full_skipped_names_true_cause(self):
        # 刑部条件同步 refill-plan：kill/单日已满的 refill_quota_full
        # skipped 点名真因（与探针 queue.skipped/actions 同文案），
        # 不写「名额已满留待下一批」；dispatchable=0、断档不静默。
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-P", "待派"), item("T-B", "阻塞")])
        kill = self.dir / "execution-loop.kill"
        kill.write_text("kill", encoding="utf-8")
        plan = self.refill(quota=quota, bindings=bindings,
                           kill_switch=kill)
        skipped = {s["id"]: s for s in plan["skipped"]}
        self.assertEqual(skipped["T-P"]["reason"],
                         "kill switch 生效，只告警不派")
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        self.assertTrue(plan["reserve_needed"])
        kill.unlink()
        self.write([item("T-P", "待派"), item("T-B", "阻塞")],
                   daily_spawn={"2026-12-19": 1})
        plan = self.refill(quota=quota, bindings=bindings,
                           daily_spawn_limit=1)
        skipped = {s["id"]: s for s in plan["skipped"]}
        self.assertEqual(skipped["T-P"]["reason"],
                         "单日 spawn 上限已满，只告警不派")
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        self.assertTrue(plan["reserve_needed"])

    def test_reconcile_expired_unfinished_alarms(self):
        # 盲区一（稳定收口10）：无 finishedAt 心跳过期逐路点名；
        # finished 不报、新鲜走登记无账原口径、在跑引用不重复报
        self.write([item("T-B", "阻塞", 阻塞原因="等外部"),
                    item("T-RUN", "在跑", 登记id="w-exp-run"),
                    item("T-P", "待派", 登记id="w-exp-pending")])
        self.workers.write_text(json.dumps({"workers": [
            {"id": "w-expired", "name": "过期路", "fn": "工部",
             "task": "夹具", "heartbeatAt": "2026-12-19T14:39:00+08:00"},
            {"id": "w-finished", "name": "收工路", "fn": "工部",
             "task": "夹具", "heartbeatAt": "2026-12-19T14:00:00+08:00",
             "finishedAt": "2026-12-19T14:30:00+08:00"},
            {"id": "w-fresh", "name": "新鲜路", "fn": "工部",
             "task": "夹具", "heartbeatAt": "2026-12-19T14:58:00+08:00"},
            {"id": "w-exp-run", "name": "在跑过期路", "fn": "工部",
             "task": "夹具", "heartbeatAt": "2026-12-19T14:39:00+08:00"},
            {"id": "w-exp-pending", "name": "待派过期路", "fn": "工部",
             "task": "夹具", "heartbeatAt": "2026-12-19T14:40:00+08:00"},
        ]}), encoding="utf-8")
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertFalse(rep["ok"])
        by_type_id = {(a["type"], a["id"]) for a in rep["alerts"]}
        self.assertIn(("登记过期未收工", "w-expired"), by_type_id)
        self.assertIn(("登记过期未收工", "w-exp-pending"), by_type_id)
        self.assertNotIn(("登记过期未收工", "w-finished"), by_type_id)
        self.assertNotIn(("登记过期未收工", "w-fresh"), by_type_id)
        # 在跑引用过期已由原口径点名，不重复报登记过期未收工
        self.assertIn(("心跳过期-在跑无活心跳", "T-RUN"), by_type_id)
        self.assertNotIn(("登记过期未收工", "w-exp-run"), by_type_id)
        # 新鲜无账走原口径登记无账，不重复
        self.assertIn(("登记无账", "w-fresh"), by_type_id)
        self.assertEqual(set(rep["workers_expired_unfinished"]),
                         {"w-expired", "w-exp-run", "w-exp-pending"})
        detail = next(a["detail"] for a in rep["alerts"]
                      if a["type"] == "登记过期未收工"
                      and a["id"] == "w-expired")
        self.assertIn("w-expired", detail)
        self.assertIn("finished", detail)
        self.assertIn("续心跳", detail)

    def test_refill_unledgered_running_not_suppress_reserve(self):
        # 盲区二：2 路无账在跑不得压 reserve_needed/gap（收口9 现场）
        quota, bindings = self.quota_bindings(0)
        self.write_workers(2)
        self.write([item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertEqual(plan["workers_running_count"], 2)
        self.assertEqual(plan["ledger_running_counted"], 0)
        self.assertEqual(plan["running_count"], 0)
        self.assertEqual(plan["gap"], 4)
        self.assertTrue(plan["queue_starved"])
        self.assertTrue(plan["reserve_needed"])
        self.assertTrue(plan["reserve_blocked"])
        self.assertEqual(plan["unledgered_running_ids"], ["w-0", "w-1"])
        self.assertEqual(plan["unledgered_running_count"], 2)
        self.assertIn("无账在跑", plan["unledgered_running_warning"])
        self.assertIn("无账在跑", plan["warning"])
        self.assertTrue(any("队列断档" in a for a in plan["alerts"]))

    def test_refill_ledger_running_suppresses_blocked_marked(self):
        # 有账在跑压 reserve_needed 并缩小 gap；另一路无账单独明标，
        # reserve_blocked 与全被挡报警保留不静默
        quota, bindings = self.quota_bindings(0)
        self.write_workers(2)
        self.write([item("T-RUN", "在跑", 登记id="w-0"),
                    item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota=quota, bindings=bindings)
        self.assertEqual(plan["ledger_running_worker_ids"], ["w-0"])
        self.assertEqual(plan["ledger_running_counted"], 1)
        self.assertEqual(plan["gap"], 3)
        self.assertFalse(plan["queue_starved"])
        self.assertFalse(plan["reserve_needed"])
        self.assertTrue(plan["reserve_blocked"])
        self.assertEqual(plan["unledgered_running_ids"], ["w-1"])
        self.assertIn("无账在跑", plan["warning"])
        self.assertIn("w-1", plan["warning"])
        self.assertTrue(any("储备全被挡" in a for a in plan["alerts"]))

    def test_update_warning_when_queue_empties(self):
        receipt = self.dir / "receipt.json"
        receipt.write_text('{"schema":"console-receipt/v1",'
                           '"result":"通过","task_id":"T-R","seat":"刑部"}',
                           encoding="utf-8")
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-R", "待审"), item("T-B", "阻塞")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(receipt),
                               quota_live=quota, seat_bindings=bindings)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertIn("队列断档报警", out["queue_reserve_warning"])

    def test_update_no_warning_with_reserve_or_all_done(self):
        receipt = self.dir / "receipt.json"
        receipt.write_text('{"schema":"console-receipt/v1",'
                           '"result":"通过","task_id":"T-R","seat":"刑部"}',
                           encoding="utf-8")
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-R", "待审"), item("T-P", "待派")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(receipt),
                               quota_live=quota, seat_bindings=bindings)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 1)
        self.assertNotIn("queue_reserve_warning", out)
        self.write([item("T-R", "待审")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(receipt),
                               quota_live=quota, seat_bindings=bindings)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertEqual(out["queue"]["reserve_basis"],
                         "dispatchable_refill_precheck")

    def test_update_dependency_blocked_pending_warns(self):
        # 交卷 queue 同步：待派被依赖挡不算储备（refill 预检真口径）
        receipt = self.dir / "receipt.json"
        receipt.write_text('{"schema":"console-receipt/v1",'
                           '"result":"通过","task_id":"T-R","seat":"刑部"}',
                           encoding="utf-8")
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-R", "待审"),
                    item("T-P", "待派", 依赖=["T-B"]),
                    item("T-B", "阻塞")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(receipt),
                               quota_live=quota, seat_bindings=bindings)
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertEqual(out["queue"]["nominal_pool_count"], 1)
        self.assertTrue(out["queue"]["reserve_blocked"])
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertIn("全被挡", out["queue_reserve_warning"])

    def _receipt(self):
        receipt = self.dir / "receipt.json"
        receipt.write_text('{"schema":"console-receipt/v1",'
                           '"result":"通过","task_id":"T-R","seat":"刑部"}',
                           encoding="utf-8")
        return receipt

    def test_update_all_quota_blocked_running0_warns(self):
        # 稳定收口7条件1核心：交卷后待派全被额度挡+无在跑，
        # reserve_needed/warning 不静默（旧名义口径假阴性）
        quota, bindings = self.quota_bindings(0)
        self.write([item("T-R", "待审"), item("T-P", "待派"),
                    item("T-B", "阻塞")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(self._receipt()),
                               quota_live=quota, seat_bindings=bindings)
        q = out["queue"]
        self.assertEqual(q["ledger_running"], 0)
        self.assertEqual(q["dispatchable_pool_count"], 0)
        self.assertEqual(q["nominal_pool_count"], 1)
        self.assertTrue(q["reserve_blocked"])
        self.assertTrue(q["reserve_needed"])
        self.assertEqual(q["reserve_basis"],
                         "dispatchable_refill_precheck")
        self.assertIn("全被挡", out["queue_reserve_warning"])
        self.assertTrue(q["warning"] and q["alert"])
        self.assertEqual(q["skipped"][0]["code"],
                         "family_quota_blocked")
        self.assertIn("remain_exhausted",
                      q["skipped"][0]["precheck_codes"])

    def test_update_quota_recovered_and_missing_fail_closed(self):
        # 额度恢复可派不警告；quota 读不到 fail-closed 不造绿
        quota, bindings = self.quota_bindings(1100)
        self.write([item("T-R", "待审"), item("T-P", "待派"),
                    item("T-B", "阻塞")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(self._receipt()),
                               quota_live=quota, seat_bindings=bindings)
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 1)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertNotIn("queue_reserve_warning", out)
        self.write([item("T-R", "待审"), item("T-P", "待派"),
                    item("T-B", "阻塞")])
        out = el.update_status(
            self.ledger, "T-R", "完成", NOW,
            review_receipt=str(self._receipt()),
            quota_live=self.dir / "no-quota.json",
            seat_bindings=bindings)
        q = out["queue"]
        self.assertEqual(q["quota_state"], "missing")
        self.assertEqual(q["dispatchable_pool_count"], 0)
        self.assertTrue(q["reserve_blocked"])
        self.assertTrue(q["reserve_needed"])
        self.assertIn("全被挡", out["queue_reserve_warning"])

    def test_update_gap_warning_running_present(self):
        # 有账本在跑（gap 侧）+ 下一批全被额度挡：reserve_needed
        # 可 false，但 warning 必须明标不静默
        quota, bindings = self.quota_bindings(0)
        self.write([item("T-R", "待审"), item("T-RUN", "在跑"),
                    item("T-P", "待派")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(self._receipt()),
                               quota_live=quota, seat_bindings=bindings)
        q = out["queue"]
        self.assertEqual(q["ledger_running"], 1)
        self.assertFalse(q["reserve_needed"])
        self.assertTrue(q["reserve_blocked"])
        self.assertIn("下一批储备全被挡", out["queue_reserve_warning"])
        self.assertIn("下一批储备全被挡", q["warning"])

    def test_update_only_unknown_and_paused_not_regress(self):
        quota, bindings = self.quota_bindings(0)
        # 仅未知未完成：先 adjudicate，不生成储备、不警告
        self.write([item("T-R", "待审"), item("T-U", "未知")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(self._receipt()),
                               quota_live=quota, seat_bindings=bindings)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertFalse(out["queue"]["reserve_blocked"])
        self.assertNotIn("queue_reserve_warning", out)
        # 仅暂停未完成：不生成储备（暂停口径不退化）
        self.write([item("T-R", "待审"),
                    item("T-P", "待派", 目标="暂停项目种种夹具")])
        out = el.update_status(self.ledger, "T-R", "完成", NOW,
                               review_receipt=str(self._receipt()),
                               quota_live=quota, seat_bindings=bindings)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertFalse(out["queue"]["reserve_blocked"])
        self.assertNotIn("queue_reserve_warning", out)

    def test_reserve_assessment_matches_refill(self):
        # 同一 doc/quota：reserve_assessment 与 refill-plan 对照数一致
        quota, bindings = self.quota_bindings(0)
        items = [item("T-P", "待派"), item("T-B", "阻塞")]
        self.write(items)
        plan = self.refill(quota=quota, bindings=bindings)
        doc = el.read_ledger(self.ledger)
        assess = el.reserve_assessment(
            doc, 0, NOW, quota_live=quota, seat_bindings=bindings)
        for key in ("dispatchable_pool_count", "nominal_pool_count",
                    "reserve_blocked", "reserve_needed",
                    "reserve_basis"):
            self.assertEqual(assess[key], plan[key], key)
        quota, bindings = self.quota_bindings(1100)
        plan = self.refill(quota=quota, bindings=bindings)
        assess = el.reserve_assessment(
            doc, 0, NOW, quota_live=quota, seat_bindings=bindings)
        self.assertEqual(assess["dispatchable_pool_count"],
                         plan["dispatchable_pool_count"])
        self.assertEqual(assess["dispatchable_pool_count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
