#!/usr/bin/env python3
"""succession_probe 隔离测试：临时目录夹具，不碰真账本/真投影/真登记。

跑法：python3 scripts/test_succession_probe.py
覆盖：同一输入两轮输出逐字节一致且文件不被改（幂等只读）、状态变化后
动作正确推进（待派可领→已领取跳过、阻塞/待审超巡检才唤醒、未知待裁、
暂停跳过）、无事跳过 exit 0、坏账本（指纹不符/缺指纹/JSON 损坏）exit 2
大声报警且原文件不被改。
"""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

PROBE = HERE / "succession_probe.py"
NOW = "2026-12-19T15:00:00+08:00"


def item(cid, status, patrol="2026-12-19T18:00:00+08:00", **extra):
    base = {
        "id": cid, "目标": f"夹具 {cid}", "授权来源": "隔离测试",
        "根目标及版本": "测试 v1", "范围/保留项": "只在临时目录",
        "预算": "零", "验收": "探针分类正确", "负责席": "工部",
        "审查席": "刑部", "状态": status, "下一动作": "按探针动作处置",
        "巡检时间": patrol, "证据路径": "", "创建时间": NOW,
        "更新时间": NOW, "优先级": 1, "依赖": [], "写锁": [],
        "待批准": False, "登记id": "", "可派": False, "阻塞原因": "",
        "领取": "", "负责家族": "GLM", "审查家族": "MiniMax",
        "负责通道": "glm", "审查通道": "minimax",
    }
    base.update(extra)
    return base


class ProbeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"
        self.relay = self.dir / "relay-status.json"
        self.workers = self.dir / "workers-live.json"
        self.relay.write_text(json.dumps({
            "schema": "relay-loop-status/v1", "at": NOW,
            "mode": "read-only-patrol", "ok": True,
            "goal_wakeup": "disabled", "ledger_corrupt": False,
            "kill_switch_on": False, "alarms_new": [],
        }, ensure_ascii=False), encoding="utf-8")
        self.workers.write_text(json.dumps({"workers": [{
            "id": "w-live", "name": "夹具路", "fn": "工部", "task": "夹具",
            "startedAt": "2026-12-19T14:55:00+08:00",
            "heartbeatAt": "2026-12-19T14:58:00+08:00",
        }]}, ensure_ascii=False), encoding="utf-8")
        # quota/bindings 夹具（稳定收口7：探针真预检，隔离不读真 quota）
        self.quota = self.dir / "quota-live.json"
        self.bindings = self.dir / "seat-bindings.json"
        self.write_quota(1100)
        bdoc = {"schema": "seat-bindings/v1", "generatedAt": NOW,
                "seats": [
                    {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                     "channel": "glm", "claimedProvider": "glm",
                     "verificationStatus": "未核实",
                     "bindingVerified": False},
                    {"slug": "xingbu", "role": "刑部",
                     "family": "MiniMax", "channel": "minimax",
                     "claimedProvider": "minimax",
                     "verificationStatus": "未核实",
                     "bindingVerified": False}]}
        bdoc["fingerprint"] = el.bindings_fingerprint(bdoc)
        self.bindings.write_text(json.dumps(bdoc, ensure_ascii=False),
                                 encoding="utf-8")

    def write_quota(self, glm_remaining, stale=False):
        self.quota.write_text(json.dumps({
            "fetched_at": NOW, "stale": stale, "providers": [
                {"provider": "glm", "ok": True,
                 "raw": {"data": {"limits": [
                     {"remaining": glm_remaining}]}}},
                {"provider": "minimax", "ok": True, "lanes": [
                    {"remain_5h_pct": 99, "remain_week_pct": 99}]}]}),
            encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write_ledger(self, items, version=1, daily_spawn=None):
        doc = {"schema": "console-commitments/v1",
               "meta": {"daily_spawn": daily_spawn or {},
                        "version": version},
               "commitments": items}
        doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        return doc

    def run_probe(self, now=NOW, extra=()):
        extra = list(extra)
        if "--quota-live" not in extra:
            extra += ["--quota-live", str(self.quota),
                      "--seat-bindings", str(self.bindings)]
        proc = subprocess.run(
            [sys.executable, str(PROBE), "--ledger", str(self.ledger),
             "--relay-status", str(self.relay), "--workers", str(self.workers),
             "--now", now, *extra], capture_output=True, text=True)
        return proc, json.loads(proc.stdout)

    def hashes(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (self.ledger, self.relay, self.workers)}

    def test_two_rounds_identical_and_readonly(self):
        self.write_ledger([
            item("T-PENDING", "待派"),
            item("T-BLOCKED", "阻塞", 阻塞原因="等外部条件"),
            item("T-REVIEW", "待审"),
            item("T-DONE", "完成", patrol="2026-12-19T10:00:00+08:00"),
        ])
        before = self.hashes()
        p1, out1 = self.run_probe(extra=("--no-trace",))
        p2, out2 = self.run_probe(extra=("--no-trace",))
        self.assertFalse((self.dir / "succession-probe.jsonl").exists())
        self.assertEqual(p1.returncode, 1)  # 待派可领须唤醒
        self.assertEqual(p1.returncode, p2.returncode)
        self.assertEqual(p1.stdout, p2.stdout)  # 同一输入两轮逐字节一致
        self.assertEqual(out1, out2)
        self.assertEqual(before, self.hashes())  # 只读：三文件未被改
        cats = {a["id"]: (a["category"], a["wake"]) for a in out1["actions"]}
        self.assertEqual(cats["T-PENDING"], ("待派可领", True))
        self.assertEqual(cats["T-BLOCKED"], ("阻塞待迁", False))  # 未超巡检不唤醒
        self.assertEqual(cats["T-REVIEW"], ("待审等待", False))
        self.assertNotIn("T-DONE", cats)
        self.assertEqual(out1["verdict"], "有动作待处置")

    def test_state_change_advances_actions(self):
        # 第一轮：待派可领（另有有账在跑路 w-live 压储备判定）
        running = item("T-RUNNING", "在跑", 登记id="w-live")
        self.write_ledger([item("T-1", "待派"), running])
        _, out = self.run_probe()
        self.assertEqual(out["actions"][0]["category"], "待派可领")
        # 领取后：活跃租约→已领取跳过、无事跳过（不双派）
        self.write_ledger([item("T-1", "待派", 领取={
            "holder": "gongbu-test", "token_hash": "ab" * 32,
            "claimed_at": NOW, "heartbeat_at": NOW,
            "expires_at": "2026-12-19T15:15:00+08:00",
            "lease_seconds": 900, "reclaims": 0}), running], version=2)
        proc, out = self.run_probe()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out["verdict"], "无事跳过")
        self.assertEqual(out["actions"][0]["category"], "已领取跳过")
        # 租约过期后：可回收重领（w-live 心跳同步续到 15:14）
        self.workers.write_text(json.dumps({"workers": [{
            "id": "w-live", "name": "夹具路", "fn": "工部", "task": "夹具",
            "startedAt": "2026-12-19T14:55:00+08:00",
            "heartbeatAt": "2026-12-19T15:14:00+08:00",
        }]}, ensure_ascii=False), encoding="utf-8")
        proc, out = self.run_probe(now="2026-12-19T15:16:00+08:00")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(out["actions"][0]["category"], "待派可领")
        self.assertIn("回收重领", out["actions"][0]["reason"])

    def test_overdue_and_unknown_and_paused(self):
        self.write_ledger([
            item("T-BLOCKED", "阻塞", patrol="2026-12-19T14:00:00+08:00",
                 阻塞原因="等外部条件"),
            item("T-REVIEW", "待审", patrol="2026-12-19T14:00:00+08:00"),
            item("T-UNKNOWN", "未知"),
            item("T-PAUSED", "待派", 目标="暂停项目种种夹具"),
            item("T-RUNNING", "在跑", 登记id="w-live"),
            item("T-STALE", "在跑", 登记id="w-ghost"),
        ])
        proc, out = self.run_probe()
        self.assertEqual(proc.returncode, 1)
        cats = {a["id"]: (a["category"], a["wake"]) for a in out["actions"]}
        self.assertEqual(cats["T-BLOCKED"], ("阻塞待迁", True))   # 超巡检唤醒
        self.assertEqual(cats["T-REVIEW"], ("待审超巡检", True))
        self.assertEqual(cats["T-UNKNOWN"], ("未知待裁", True))
        self.assertEqual(cats["T-PAUSED"], ("暂停跳过", False))
        self.assertEqual(cats["T-RUNNING"], ("在跑正常", False))
        self.assertEqual(cats["T-STALE"], ("在跑待核", True))

    def test_nothing_to_do_exit0(self):
        # 有账在跑（w-live 登记新鲜且账本在跑对应）才算储备侧在跑
        self.write_ledger([
            item("T-BLOCKED", "阻塞", 阻塞原因="等空间部署"),
            item("T-RUNNING", "在跑", 登记id="w-live"),
            item("T-DONE", "完成", patrol="2026-12-19T10:00:00+08:00"),
        ])
        proc, out = self.run_probe()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out["verdict"], "无事跳过")
        self.assertFalse(out["wake_agent"])

    def test_corrupt_ledger_loud_exit2(self):
        doc = self.write_ledger([item("T-1", "待派")])
        doc["commitments"][0]["状态"] = "完成"  # 手改不重焊→指纹不符
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        before = self.hashes()
        proc, out = self.run_probe()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(out["verdict"], "坏账本报警")
        self.assertIn("指纹不符", out["alarm"])
        self.assertIn("报警", proc.stderr)
        self.assertEqual(before, self.hashes())  # 探针不写备份不覆盖

        doc["meta"].pop("fingerprint")  # 删指纹同样拒绝
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        proc, out = self.run_probe()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("缺 meta.fingerprint", out["alarm"])

        self.ledger.write_text("{不是JSON", encoding="utf-8")
        proc, out = self.run_probe()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(out["verdict"], "坏账本报警")

    def test_trace_chain_links_rounds_and_keeps_ledger(self):
        self.write_ledger([
            item("T-BLOCKED", "阻塞", 阻塞原因="等外部条件"),
            item("T-RUNNING", "在跑", 登记id="w-live")])
        before = self.hashes()
        trace = self.dir / "succession-probe.jsonl"
        p1, out1 = self.run_probe(extra=("--caller", "watchdog-cron"))
        self.assertEqual(p1.returncode, 0)
        self.assertIsNone(out1["prev_trace"])  # 首轮无前轮
        self.assertEqual(out1["trace"]["seq"], 1)
        # 第二轮读回前轮：prev 指向第一轮，seq 递增，账本三文件不变
        # 第二轮夹具心跳已过期（14:58→15:15 超 10 分钟）：有账在跑
        # 计数归零、reserve_needed=true，在跑待核唤醒，留痕链连续
        p2, out2 = self.run_probe(now="2026-12-19T15:15:00+08:00",
                                  extra=("--caller", "watchdog-cron"))
        self.assertEqual(p2.returncode, 1)
        self.assertIn("在跑待核", [a["category"] for a in out2["actions"]])
        self.assertTrue(out2["queue"]["reserve_needed"])
        self.assertEqual(out2["queue"]["ledger_running_counted"], 0)
        self.assertEqual(out2["trace"]["seq"], 2)
        self.assertEqual(out2["prev_trace"]["seq"], 1)
        self.assertEqual(out2["prev_trace"]["at"], NOW)
        self.assertEqual(out2["prev_trace"]["caller"], "watchdog-cron")
        self.assertEqual(before, self.hashes())  # 留痕不写账本/投影/登记
        rows = [json.loads(ln) for ln in
                trace.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["seq"] for r in rows], [1, 2])
        self.assertEqual(rows[1]["prev"]["seq"], 1)
        self.assertEqual(rows[0]["ledger"]["version"], 1)
        self.assertEqual(rows[0]["actions"][0]["category"], "阻塞待迁")
        # 手动跑默认 caller=manual，不冒充无人触发
        _, out3 = self.run_probe(now="2026-12-19T15:16:00+08:00")
        self.assertEqual(out3["caller"], "manual")
        self.assertEqual(out3["prev_trace"]["caller"], "watchdog-cron")
        # 留痕尾行损坏：探针不崩、prev 置空明标、照常追加
        with open(trace, "a", encoding="utf-8") as f:
            f.write("{坏尾行\n")
        p4, out4 = self.run_probe(now="2026-12-19T15:17:00+08:00")
        self.assertEqual(p4.returncode, 1)  # 心跳仍过期，断档持续唤醒
        self.assertIsNone(out4["prev_trace"])
        self.assertIn("尾行损坏", out4["prev_trace_note"])

    def clear_workers(self):
        self.workers.write_text(json.dumps({"workers": []}),
                                encoding="utf-8")

    def test_queue_starved_alarms_and_generates_reserve_action(self):
        # 2026-12-19 断档复现：只剩阻塞未完成、无在跑无待派无登记
        self.clear_workers()
        self.write_ledger([
            item("T-BLOCKED", "阻塞", 阻塞原因="等空间部署"),
            item("T-DONE", "完成", patrol="2026-12-19T10:00:00+08:00"),
        ])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["wake_agent"])
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertEqual(out["queue"]["unfinished_ids"], ["T-BLOCKED"])
        starved = [a for a in out["actions"] if a["category"] == "队列断档"]
        self.assertEqual(len(starved), 1)
        # MiniMax编码4：isolated queue_plan 交叉核对附加字段真走生产路径
        iso = out["queue"]["isolated_queue_plan"]
        self.assertTrue(iso["ok"])
        self.assertTrue(iso["consistent"])
        self.assertTrue(iso["advisory_only"])
        self.assertEqual(iso["mapped_count"], 1)
        self.assertEqual(iso["ranked_top"][0]["id"], "T-BLOCKED")
        self.assertIn("至少一批", starved[0]["next"])
        self.assertIn("add 入账", starved[0]["next"])

    def test_queue_not_starved_when_worker_running_or_all_done_or_paused(self):
        # 有账真在跑（夹具 w-live 登记新鲜+账本在跑对应）→不报断档
        self.write_ledger([item("T-BLOCKED", "阻塞", 阻塞原因="等外部"),
                           item("T-RUNNING", "在跑", 登记id="w-live")])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertEqual(out["queue"]["ledger_running_counted"], 1)
        self.assertEqual(out["queue"]["unledgered_running_ids"], [])
        # 全完成→无事；仅暂停未完成→无事（暂停不生成储备）
        self.clear_workers()
        self.write_ledger([item("T-DONE", "完成",
                                patrol="2026-12-19T10:00:00+08:00")], version=2)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 0)
        self.write_ledger([item("T-PAUSED", "阻塞", 目标="暂停项目种种夹具")],
                          version=3)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(out["queue"]["reserve_needed"])
        # 有待派储备→走待派可领，不重复报断档
        self.write_ledger([item("T-PENDING", "待派"),
                           item("T-BLOCKED", "阻塞", 阻塞原因="等外部")],
                          version=4)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("队列断档", [a["category"] for a in out["actions"]])

    def test_reserve_c1_c2_cases(self):
        # C1/G 暂停待派不冒充储备；C1/H 待批准待派同
        self.clear_workers()
        self.write_ledger([item("T-B", "阻塞", 阻塞原因="等外部"),
                           item("T-P", "待派", 目标="暂停项目种种夹具")])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertIn("队列断档", [a["category"] for a in out["actions"]])
        self.write_ledger([item("T-B", "阻塞", 阻塞原因="等外部"),
                           item("T-A", "待派", 待批准=True)], version=2)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["queue"]["reserve_needed"])
        # C2/F 阻塞超巡检：reserve_needed 仍 true（不被其他唤醒抑制）
        self.write_ledger([item("T-B", "阻塞",
                                patrol="2026-12-19T14:00:00+08:00",
                                阻塞原因="等外部")], version=3)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["queue"]["reserve_needed"])
        # C2/I 账本在跑无心跳：不算储备
        self.write_ledger([item("T-R", "在跑", 登记id="w-ghost")], version=4)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["queue"]["reserve_needed"])
        # C2/K 未知 only：先 adjudicate，不生成储备
        self.write_ledger([item("T-U", "未知")], version=5)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertNotIn("队列断档", [a["category"] for a in out["actions"]])

    def test_reserve_dependency_blocked_pending(self):
        # 待派被依赖挡不算储备（refill 预检真口径），无在跑时
        # reserve_needed=true 且 reserve_blocked=true
        self.clear_workers()
        self.write_ledger([
            item("T-P", "待派", 依赖=["T-B"]),
            item("T-B", "阻塞", 阻塞原因="等外部"),
        ])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertEqual(out["queue"]["nominal_pool_count"], 1)
        self.assertTrue(out["queue"]["reserve_blocked"])
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertEqual(out["queue"]["reserve_basis"],
                         "dispatchable_refill_precheck")
        self.assertIn("队列断档", [a["category"] for a in out["actions"]])
        # 真可派待派（额度夹具过预检）不报断档
        self.write_ledger([item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")],
                          version=2)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 1)
        self.assertFalse(out["queue"]["reserve_blocked"])
        self.assertFalse(out["queue"]["reserve_needed"])
        self.assertEqual(out["queue"]["reserve_basis"],
                         "dispatchable_refill_precheck")
        self.assertEqual(out["queue"]["warning"], "")

    def test_reserve_all_quota_blocked_running0_not_silent(self):
        # 稳定收口7条件1核心：待派全被额度挡+登记无真在跑，
        # reserve_needed=true、warning/alert 明标，不静默报健康
        self.clear_workers()
        self.write_quota(0)
        self.write_ledger([item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["wake_agent"])
        self.assertEqual(q["workers_running"], 0)
        self.assertEqual(q["dispatchable_pool_count"], 0)
        self.assertEqual(q["nominal_pool_count"], 1)
        self.assertTrue(q["reserve_blocked"])
        self.assertTrue(q["reserve_needed"])
        self.assertEqual(q["reserve_basis"],
                         "dispatchable_refill_precheck")
        self.assertIn("全被挡", q["warning"])
        self.assertIn("全被挡", q["alert"])
        self.assertEqual(q["skipped"][0]["code"],
                         "family_quota_blocked")
        self.assertIn("remain_exhausted",
                      q["skipped"][0]["precheck_codes"])
        # 额度恢复：同一账本真可派，不报断档
        self.write_quota(1100)
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertEqual(q["dispatchable_pool_count"], 1)
        self.assertFalse(q["reserve_blocked"])
        self.assertFalse(q["reserve_needed"])
        self.assertEqual(q["warning"], "")

    def test_reserve_gap_warning_and_quota_fail_closed(self):
        # 有账真在跑（gap 侧）+ 下一批全被额度挡：reserve_needed
        # 可 false，但 warning 明标不静默
        self.write_quota(0)
        self.write_ledger([item("T-RUNNING", "在跑", 登记id="w-live"),
                           item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertEqual(q["workers_running"], 1)
        self.assertFalse(q["reserve_needed"])
        self.assertTrue(q["reserve_blocked"])
        self.assertIn("下一批储备全被挡", q["warning"])
        # quota 读不到：fail-closed dispatchable=0 明标 quota_state
        self.clear_workers()
        proc, out = self.run_probe(extra=(
            "--no-trace", "--quota-live", str(self.dir / "no-quota.json"),
            "--seat-bindings", str(self.bindings)))
        q = out["queue"]
        self.assertEqual(q["quota_state"], "missing")
        self.assertEqual(q["dispatchable_pool_count"], 0)
        self.assertTrue(q["reserve_blocked"])
        self.assertTrue(q["reserve_needed"])
        # quota stale：旧读数不装新鲜，同样 fail-closed
        self.write_quota(1100, stale=True)
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertTrue(q["quota_stale"])
        self.assertEqual(q["dispatchable_pool_count"], 0)
        self.assertTrue(q["reserve_needed"])
        self.assertIn("quota_stale",
                      q["skipped"][0]["precheck_codes"])

    def test_unledgered_running_not_suppress_reserve(self):
        # 盲区二（收口9 现场）：无账在跑 w-live 不得压
        # reserve_needed=false，单独明标；reserve_blocked/warning 保留
        self.write_quota(0)
        self.write_ledger([item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(q["workers_running"], 1)
        self.assertEqual(q["ledger_running"], 0)
        self.assertEqual(q["ledger_running_counted"], 0)
        self.assertEqual(q["unledgered_running_ids"], ["w-live"])
        self.assertEqual(q["unledgered_running_count"], 1)
        self.assertIn("无账在跑", q["unledgered_running_warning"])
        self.assertTrue(q["reserve_needed"])
        self.assertTrue(q["reserve_blocked"])
        self.assertIn("全被挡", q["warning"])
        self.assertIn("无账在跑", q["warning"])
        # 补账后（账本在跑对应 w-live）：有账在跑压 reserve_needed，
        # blocked 与下一批 warning 明标保留
        self.write_ledger([item("T-RUNNING", "在跑", 登记id="w-live"),
                           item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")],
                          version=2)
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertEqual(q["ledger_running_counted"], 1)
        self.assertEqual(q["unledgered_running_ids"], [])
        self.assertFalse(q["reserve_needed"])
        self.assertTrue(q["reserve_blocked"])
        self.assertIn("下一批储备全被挡", q["warning"])
        # 池空+无账在跑：队列断档唤醒，reason 点名无账不计入
        self.write_ledger([item("T-B", "阻塞", 阻塞原因="等外部")],
                          version=3)
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["queue"]["reserve_needed"])
        starved = [a for a in out["actions"]
                   if a["category"] == "队列断档"]
        self.assertEqual(len(starved), 1)
        self.assertIn("无账在跑", starved[0]["reason"])
        self.assertIn("w-live", starved[0]["reason"])

    def test_actions_same_precheck_as_queue_quota_blocked(self):
        # 指南v3硬差距1：actions 与 queue 同口径。额度挡→待派受阻
        # wake=false 点名挡因（超巡检也不唤醒领活），不标可领；
        # reserve_needed 仍 true、队列断档唤醒生成补位不造绿。
        self.clear_workers()
        self.write_quota(0)
        self.write_ledger([
            item("T-P", "待派", patrol="2026-12-19T14:00:00+08:00"),
            item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=("--no-trace",))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        self.assertEqual(cats["T-P"]["category"], "待派受阻")
        self.assertFalse(cats["T-P"]["wake"])
        self.assertIn("额度耗尽", cats["T-P"]["reason"])
        self.assertIn("glm", cats["T-P"]["reason"])
        self.assertIn("额度耗尽", cats["T-P"]["next"])
        self.assertNotIn("待派可领",
                         [a["category"] for a in out["actions"]])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertIn("队列断档", [a["category"] for a in out["actions"]])
        self.assertEqual(proc.returncode, 1)  # 断档唤醒，不静默
        # 额度够→同一条待派可领 wake=true，与 dispatchable 一致
        self.write_quota(1100)
        proc, out = self.run_probe(extra=("--no-trace",))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        self.assertEqual(cats["T-P"]["category"], "待派可领")
        self.assertTrue(cats["T-P"]["wake"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 1)
        self.assertEqual(out["queue"]["dispatchable_ids"], ["T-P"])
        self.assertFalse(out["queue"]["reserve_needed"])

    def test_actions_quota_missing_or_stale_fail_closed_blocked(self):
        # quota 缺失/stale：fail-closed 受阻不唤醒，不标可领
        self.clear_workers()
        self.write_ledger([item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=(
            "--no-trace", "--quota-live", str(self.dir / "no-quota.json"),
            "--seat-bindings", str(self.bindings)))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        self.assertEqual(cats["T-P"]["category"], "待派受阻")
        self.assertFalse(cats["T-P"]["wake"])
        self.assertIn("额度未知", cats["T-P"]["reason"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.write_quota(1100, stale=True)
        proc, out = self.run_probe(extra=("--no-trace",))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        self.assertEqual(cats["T-P"]["category"], "待派受阻")
        self.assertFalse(cats["T-P"]["wake"])
        self.assertIn("stale", cats["T-P"]["reason"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)

    def test_actions_same_family_blocked_named(self):
        # 同家族预检不过→受阻点名，不标可领（额度够也不放行）
        self.clear_workers()
        self.write_ledger([
            item("T-P", "待派", 负责家族="MiniMax", 审查家族="MiniMax",
                 负责通道="minimax", 审查通道="minimax"),
            item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=("--no-trace",))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        self.assertEqual(cats["T-P"]["category"], "待派受阻")
        self.assertFalse(cats["T-P"]["wake"])
        self.assertIn("相同", cats["T-P"]["reason"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertTrue(out["queue"]["reserve_needed"])

    def test_kill_and_daily_full_skipped_reason_matches_actions(self):
        # 刑部条件：kill/单日已满时 actions 与 queue.skipped 同点名
        # 真因（单一文案源），skipped 不再写「名额已满留待下一批」；
        # dispatchable=0、reserve_needed=true、wake 口径不变。
        self.clear_workers()
        self.write_ledger([item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")])
        (self.dir / "execution-loop.kill").write_text(
            "kill", encoding="utf-8")
        proc, out = self.run_probe(extra=("--no-trace",))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        skipped = {s["id"]: s for s in out["queue"]["skipped"]}
        self.assertEqual(cats["T-P"]["category"], "待派受阻")
        self.assertFalse(cats["T-P"]["wake"])
        self.assertEqual(skipped["T-P"]["code"], "refill_quota_full")
        self.assertEqual(cats["T-P"]["reason"],
                         "kill switch 生效，只告警不派")
        self.assertEqual(skipped["T-P"]["reason"],
                         cats["T-P"]["reason"])
        self.assertNotIn("本轮补满名额已满", skipped["T-P"]["reason"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertIn("报警", [a["category"] for a in out["actions"]])
        self.assertEqual(proc.returncode, 1)
        # 单日上限已满（当日已派 1 ≥ 上限 1）：同断言，另有队列
        # 断档唤醒（无其他 wake 动作时）。
        (self.dir / "execution-loop.kill").unlink()
        self.write_ledger([item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")],
                          version=2,
                          daily_spawn={"2026-12-19": 1})
        proc, out = self.run_probe(extra=(
            "--no-trace", "--daily-spawn-limit", "1"))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        skipped = {s["id"]: s for s in out["queue"]["skipped"]}
        self.assertEqual(cats["T-P"]["category"], "待派受阻")
        self.assertFalse(cats["T-P"]["wake"])
        self.assertEqual(skipped["T-P"]["code"], "refill_quota_full")
        self.assertEqual(cats["T-P"]["reason"],
                         "单日 spawn 上限已满，只告警不派")
        self.assertEqual(skipped["T-P"]["reason"],
                         cats["T-P"]["reason"])
        self.assertNotIn("本轮补满名额已满", skipped["T-P"]["reason"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertIn("队列断档", [a["category"] for a in out["actions"]])
        self.assertEqual(proc.returncode, 1)

    def test_daily_left_partial_cap_reason_not_overclaimed(self):
        # 刑部观察：daily_left=1、真可派池 2 条均标待派可领，但
        # reason 不宣称「单日上限全过」，明标余量封顶；dispatchable
        # 的名额已满类 skipped 仍写名额已满（不误点名单日已满）。
        self.clear_workers()
        self.write_ledger([item("T-P1", "待派"), item("T-P2", "待派")],
                          daily_spawn={"2026-12-19": 0})
        proc, out = self.run_probe(extra=(
            "--no-trace", "--daily-spawn-limit", "1"))
        cats = {a["id"]: a for a in out["actions"] if a["id"]}
        for cid in ("T-P1", "T-P2"):
            self.assertEqual(cats[cid]["category"], "待派可领")
            self.assertTrue(cats[cid]["wake"])
            self.assertNotIn("单日上限全过", cats[cid]["reason"])
            self.assertIn("单日 spawn 余量只剩 1", cats[cid]["reason"])
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 2)
        self.assertEqual(out["queue"]["daily_left"], 1)
        quota_full = [s for s in out["queue"]["skipped"]
                      if s["code"] == "refill_quota_full"]
        self.assertEqual(len(quota_full), 1)
        self.assertIn("本轮补满名额已满", quota_full[0]["reason"])
        self.assertEqual(proc.returncode, 1)

    def test_missing_ledger_not_enabled_exit0(self):
        proc, out = self.run_probe()  # setUp 未写账本
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out["verdict"], "无事跳过")
        self.assertFalse(out["ledger"]["exists"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
