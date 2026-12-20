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
import os
import re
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
    @classmethod
    def setUpClass(cls):
        env_bin = os.environ.get("CONSOLE_CORE_BIN", "").strip()
        core_bin = Path(env_bin) if env_bin else (
            HERE.parent / "backend" / "core-rust" / "target" / "release" / "console-core"
        )
        if not (core_bin.is_file() and os.access(core_bin, os.X_OK)):
            raise AssertionError(
                f"console-core binary missing or not executable: {core_bin} "
                "(set CONSOLE_CORE_BIN or run: "
                "cargo build --release --manifest-path backend/core-rust/Cargo.toml)"
            )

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
        # 指南11：批次监督 sup-fixture 独立真登记新鲜（与施工 w-live
        # 分开，监督不兼任施工；监督登记算无账在跑明标，断言已同步）
        self.workers.write_text(json.dumps({"workers": [{
            "id": "w-live", "name": "夹具路", "fn": "工部", "task": "夹具",
            "startedAt": "2026-12-19T14:55:00+08:00",
            "heartbeatAt": "2026-12-19T14:58:00+08:00",
        }, {
            "id": "sup-fixture", "name": "夹具监督", "fn": "刑部",
            "task": "夹具监督", "startedAt": "2026-12-19T14:55:00+08:00",
            "heartbeatAt": "2026-12-19T14:58:00+08:00",
        }]}, ensure_ascii=False), encoding="utf-8")
        # quota/bindings 夹具（稳定收口7：探针真预检，隔离不读真 quota）
        # advisory 供给夹具（编码7：默认 ok 隔离真供给，状态用例覆写）
        self.advisory = self.dir / "advisory-live.json"
        self.write_advisory()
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

    def write_advisory(self, generated_at="2026-12-19T14:59:30+08:00",
                       **over):
        sec = {"advisory_only": True, "ok": True, "degraded": False,
               "consistent": True, "warning": ""}
        doc = {"schema": "advisory-live/v1", "generatedAt": generated_at,
               "state": "ok", "degraded": False, "reasons": [],
               "advisory_only": True}
        for name in ("deepseek_reserve", "isolated_queue_plan",
                     "deepseek_freshness", "deepseek_dedup",
                     "isolated_health_summary"):
            doc[name] = dict(sec)
        doc["isolated_health_summary"]["consistent"] = None
        doc.update(over)
        self.advisory.write_text(json.dumps(doc, ensure_ascii=False),
                                 encoding="utf-8")
        return doc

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

    def write_ledger(self, items, version=1, daily_spawn=None,
                     batch_at=NOW):
        # 指南11：待派/封驳成员统一登记进行中批次+监督席（未入批
        # 不可派、探针不标可领）；在跑/待审/完成存量不入批（迁收尾
        # 不追溯、且监督 w-live 与在跑登记 id 兼任报警）；无池不建批。
        pool = [str(i.get("id")) for i in items
                if i.get("状态") in ("待派", "封驳返工")]
        batches = []
        if pool:
            batches = [{
                "batch_id": "B-FIXTURE", "成员承诺ids": pool,
                "监督真id": "sup-fixture", "尚书真id": "shang-fixture",
                "太子真id": "taizi-fixture",
                "首次检查期限": "2026-12-19T18:00:00+08:00",
                "失联接替人": "sup-fixture-b", "升级条件": "升级尚书",
                "心跳时间戳": batch_at,
                "逐路核验记录": [{"at": batch_at, "by": "sup-fixture",
                                  "detail": " ".join(pool)}],
                "处置记录": [{"at": batch_at, "by": "sup-fixture", "action": "登记",
                              "detail": "夹具批次（指南11事前硬拦）"}],
                "状态": "进行中", "登记时刻": batch_at}]
        doc = {"schema": "console-commitments/v1",
               "meta": {"daily_spawn": daily_spawn or {},
                        "version": version},
               "commitments": items, "batches": batches}
        doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        return doc

    def run_probe(self, now=NOW, extra=()):
        extra = list(extra)
        if "--advisory-live" not in extra:
            extra += ["--advisory-live", str(self.advisory)]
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
        }, {
            "id": "sup-fixture", "name": "夹具监督", "fn": "刑部",
            "task": "夹具监督", "startedAt": "2026-12-19T14:55:00+08:00",
            "heartbeatAt": "2026-12-19T15:14:00+08:00",
        }]}, ensure_ascii=False), encoding="utf-8")
        # 监督心跳/核验同步续到 15:14（批次记录重写夹具）
        self.write_ledger([item("T-1", "待派", 领取={
            "holder": "gongbu-test", "token_hash": "ab" * 32,
            "claimed_at": NOW, "heartbeat_at": NOW,
            "expires_at": "2026-12-19T15:15:00+08:00",
            "lease_seconds": 900, "reclaims": 0}), running], version=3,
            batch_at="2026-12-19T15:14:00+08:00")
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
        # 波6分片D 留痕裁剪：非 wake 列明项不进 trace actions，
        # 计数在 summary、总数/省略数明标；stdout actions 全量不变
        self.assertEqual(rows[0]["summary"].get("阻塞待迁"), 1)
        self.assertGreaterEqual(rows[0]["actions_omitted"], 1)
        self.assertEqual(rows[0]["actions_total"],
                         len(rows[0]["actions"])
                         + rows[0]["actions_omitted"])
        self.assertTrue(all(a["wake"] or a["category"] == "报警"
                            for a in rows[0]["actions"]))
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
        # 指南11：只清施工登记，批次监督 sup-fixture 仍真登记新鲜
        # 在岗（监督无登记报警会压队列断档动作，非本夹具要测语义）
        self.workers.write_text(json.dumps({"workers": [{
            "id": "sup-fixture", "name": "夹具监督", "fn": "刑部",
            "task": "夹具监督", "startedAt": "2026-12-19T14:55:00+08:00",
            "heartbeatAt": "2026-12-19T14:58:00+08:00"}]}),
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
        self.assertEqual(out["queue"]["unledgered_running_ids"],
                         ["sup-fixture"])  # 仅监督登记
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
        self.assertIn("无账在跑 1 路（sup-fixture）",
                      out["queue"]["warning"])  # 仅监督登记明标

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
        # workers_running=1 仅批次监督 sup-fixture，施工登记已清零
        self.assertEqual(q["workers_running"], 1)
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
        self.assertIn("无账在跑 1 路（sup-fixture）", q["warning"])

    def test_reserve_gap_warning_and_quota_fail_closed(self):
        # 有账真在跑（gap 侧）+ 下一批全被额度挡：reserve_needed
        # 可 false，但 warning 明标不静默
        self.write_quota(0)
        self.write_ledger([item("T-RUNNING", "在跑", 登记id="w-live"),
                           item("T-P", "待派"),
                           item("T-B", "阻塞", 阻塞原因="等外部")])
        proc, out = self.run_probe(extra=("--no-trace",))
        q = out["queue"]
        self.assertEqual(q["workers_running"], 2)  # 施工+监督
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
        self.assertEqual(q["workers_running"], 2)  # 施工+监督
        self.assertEqual(q["ledger_running"], 0)
        self.assertEqual(q["ledger_running_counted"], 0)
        self.assertEqual(q["unledgered_running_ids"],
                         ["w-live", "sup-fixture"])
        self.assertEqual(q["unledgered_running_count"], 2)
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
        self.assertEqual(q["unledgered_running_ids"], ["sup-fixture"])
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


    # ---- DeepSeek编码7：advisory 审计接巡检 ----
    def _adv_actions(self, out):
        return [a for a in out["actions"]
                if a["category"] == "advisory供给"]

    def test_advisory_ok_field_no_action_wake_unchanged(self):
        self.write_ledger([item("T-DONE", "完成")])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 0)
        aa = out["advisory_audit"]
        self.assertEqual((aa["state"], aa["audit_exit_code"],
                          aa["warnings_count"]), ("ok", 0, 0))
        self.assertEqual(aa["age_sec"], 30)
        self.assertEqual(self._adv_actions(out), [])
        self.assertFalse(out["wake_agent"])

    def test_advisory_five_states_visible_never_wake(self):
        # 无事账本（全完成）：五态中非 ok 恒 wake=false/exit0 可见列明
        self.write_ledger([item("T-DONE", "完成")])
        def make(state):
            if state == "stale":
                self.write_advisory(
                    generated_at="2026-12-19T14:00:00+08:00")
            else:
                doc = self.write_advisory()
                doc["deepseek_dedup"] = {
                    "advisory_only": True, "ok": False,
                    "degraded": True, "consistent": None,
                    "warning": "x /home/secret/path"}
                doc.update(state="degraded", degraded=True,
                           reasons=["段降级"])
                self.advisory.write_text(
                    json.dumps(doc, ensure_ascii=False),
                    encoding="utf-8")
        for state, arc in (("stale", 1), ("degraded", 1)):
            make(state)
            proc, out = self.run_probe(extra=("--no-trace",))
            self.assertEqual(out["advisory_audit"]["state"], state)
            self.assertEqual(out["advisory_audit"]["audit_exit_code"], arc)
            self.assertGreater(out["advisory_audit"]["warnings_count"], 0)
            acts = self._adv_actions(out)
            self.assertEqual(len(acts), 1)
            self.assertFalse(acts[0]["wake"])
            self.assertFalse(out["wake_agent"])  # 不改既有判定
            self.assertEqual(proc.returncode, 0)
            self.assertNotIn("/home/secret", json.dumps(out))
        # missing / invalid
        self.advisory.unlink()
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual((out["advisory_audit"]["state"],
                          out["advisory_audit"]["audit_exit_code"],
                          proc.returncode), ("missing", 2, 0))
        self.assertEqual(len(self._adv_actions(out)), 1)
        self.advisory.write_text("{坏", encoding="utf-8")
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual((out["advisory_audit"]["state"],
                          proc.returncode), ("invalid", 0))
        self.assertFalse(out["wake_agent"])

    def test_advisory_does_not_suppress_real_wake(self):
        # 真唤醒动作在场时 stale 供给不压 wake、不改 reserve 口径
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        self.write_ledger([item("T-PENDING", "待派")])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out["wake_agent"])
        self.assertEqual(out["advisory_audit"]["state"], "stale")
        self.assertFalse(self._adv_actions(out)[0]["wake"])

    def test_advisory_missing_ledger_still_audited(self):
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        proc, out = self.run_probe(extra=("--no-trace",))  # 无账本
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(out["ledger"]["exists"])
        self.assertEqual(out["advisory_audit"]["state"], "stale")
        self.assertEqual(len(self._adv_actions(out)), 1)

    def test_advisory_crash_degraded_probe_survives(self):
        import succession_probe as sp
        from datetime import datetime
        now = datetime.fromisoformat(NOW)
        orig = sys.modules.get("advisory_audit")
        import types
        fake = types.ModuleType("advisory_audit")
        def boom(*a, **k):
            raise SystemExit("secret /home/x")
        fake.audit = boom
        sys.modules["advisory_audit"] = fake
        try:
            aa = sp._advisory_audit_summary(self.advisory, 300, now)
        finally:
            if orig is not None:
                sys.modules["advisory_audit"] = orig
            else:
                del sys.modules["advisory_audit"]
        self.assertEqual(aa["state"], "degraded")
        self.assertIsNone(aa["audit_exit_code"])
        self.assertNotIn("/home/x", json.dumps(aa))
        self.assertIn("SystemExit", aa["warnings"][0])

    def test_advisory_trace_and_no_trace_identical(self):
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        self.write_ledger([item("T-DONE", "完成")])
        p1, o1 = self.run_probe(extra=("--no-trace",))
        p2, o2 = self.run_probe(extra=("--no-trace",))
        self.assertEqual(p1.stdout, p2.stdout)
        trace = self.dir / "trace.jsonl"
        proc, out = self.run_probe(extra=("--trace", str(trace)))
        row = json.loads(trace.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["advisory_audit"]["state"], "stale")
        self.assertEqual(row["advisory_audit"]["warnings_count"],
                         out["advisory_audit"]["warnings_count"])

    def test_advisory_max_age_cli(self):
        self.write_ledger([item("T-DONE", "完成")])
        proc, out = self.run_probe(extra=(
            "--no-trace", "--advisory-max-age-sec", "10"))
        self.assertEqual(out["advisory_audit"]["state"], "stale")
        # nan 比较恒假、inf 永不过期：只判 <=0 会把 stale 供给报
        # ok 假绿（刑部审编码7必改），一律用法错 exit2 不得 ok。
        for bad in ("0", "-5", "nan", "inf", "-inf"):
            proc = subprocess.run(
                [sys.executable, str(PROBE),
                 "--advisory-max-age-sec", bad],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2, bad)
            self.assertNotIn('"state": "ok"', proc.stdout)

    def test_advisory_max_age_direct_degraded_not_ok(self):
        # probe() 直调入口守法：非有限/非正/非数值转 degraded
        # 明标不进审计，stale 供给（age=3600s）绝不报 ok，
        # max_age_sec 回显 null 保 json 合法（无 NaN/Infinity）。
        import succession_probe as sp
        from datetime import datetime
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        now = datetime.fromisoformat(NOW)
        for bad in (float("nan"), float("inf"), float("-inf"),
                    0, -5, True, "300", None):
            aa = sp._advisory_audit_summary(self.advisory, bad, now)
            self.assertEqual(aa["state"], "degraded", bad)
            self.assertNotEqual(aa["state"], "ok")
            self.assertIsNone(aa["max_age_sec"])
            self.assertIsNone(aa["audit_exit_code"])
            self.assertTrue(aa["degraded"])
            self.assertEqual(aa["warnings_count"], 1)
            json.dumps(aa, allow_nan=False)  # 不产非法 JSON
        # 合法上限不回归：3600s 供给对 300s 上限仍 stale。
        aa = sp._advisory_audit_summary(self.advisory, 300, now)
        self.assertEqual(aa["state"], "stale")

    # ---- DeepSeek编码8：advisory_line 一行定式 ----
    _LINE_RE = re.compile(
        r"advisory_audit state=(ok|stale|degraded|missing|invalid) "
        r"age_sec=(-?\d+|none) warnings=(\d+)")

    def _assert_line(self, out, state, age_s):
        line = out["advisory_line"]
        m = self._LINE_RE.fullmatch(line)
        self.assertIsNotNone(m, line)
        self.assertNotIn("\n", line)
        self.assertEqual(m.group(1), state)
        self.assertEqual(m.group(1), out["advisory_audit"]["state"])
        self.assertEqual(m.group(2), age_s)
        self.assertEqual(int(m.group(3)),
                         out["advisory_audit"]["warnings_count"])
        return line

    def test_advisory_line_five_states_wake_unchanged(self):
        # 无事账本：五态一行格式恒在，wake/exit 恒不被 advisory 改
        self.write_ledger([item("T-DONE", "完成")])
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(self._assert_line(out, "ok", "30"),
                         "advisory_audit state=ok age_sec=30 warnings=0")
        self.assertEqual((proc.returncode, out["wake_agent"]), (0, False))
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        proc, out = self.run_probe(extra=("--no-trace",))
        self._assert_line(out, "stale", "3600")
        self.assertEqual((proc.returncode, out["wake_agent"]), (0, False))
        doc = self.write_advisory()
        doc["deepseek_dedup"] = {
            "advisory_only": True, "ok": False, "degraded": True,
            "consistent": None, "warning": "x /home/secret/path"}
        doc.update(state="degraded", degraded=True, reasons=["段降级"])
        self.advisory.write_text(json.dumps(doc, ensure_ascii=False),
                                 encoding="utf-8")
        proc, out = self.run_probe(extra=("--no-trace",))
        line = self._assert_line(out, "degraded", "30")
        self.assertNotIn("/home/secret", line)  # warnings 只计数
        self.assertEqual((proc.returncode, out["wake_agent"]), (0, False))
        self.advisory.unlink()
        proc, out = self.run_probe(extra=("--no-trace",))
        self._assert_line(out, "missing", "none")
        self.assertEqual((proc.returncode, out["wake_agent"]), (0, False))
        self.advisory.write_text("{坏", encoding="utf-8")
        proc, out = self.run_probe(extra=("--no-trace",))
        self._assert_line(out, "invalid", "none")
        self.assertEqual((proc.returncode, out["wake_agent"]), (0, False))

    def test_advisory_line_bad_ledger_exit2_always_present(self):
        # 坏账本 exit2 输出亦恒带 advisory_line（stale 供给照实）
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        self.ledger.write_text("{坏账本", encoding="utf-8")
        proc, out = self.run_probe(extra=("--no-trace",))
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(out["wake_agent"])
        self._assert_line(out, "stale", "3600")

    def test_advisory_line_trace_and_no_trace_identical(self):
        self.write_advisory(generated_at="2026-12-19T14:00:00+08:00")
        self.write_ledger([item("T-DONE", "完成")])
        p1, o1 = self.run_probe(extra=("--no-trace",))
        p2, o2 = self.run_probe(extra=("--no-trace",))
        self.assertEqual(p1.stdout, p2.stdout)  # 两轮逐字节一致
        self.assertEqual(o1["advisory_line"], o2["advisory_line"])
        trace = self.dir / "trace.jsonl"
        proc, out = self.run_probe(extra=("--trace", str(trace)))
        row = json.loads(trace.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["advisory_line"], out["advisory_line"])
        self._assert_line(row, "stale", "3600")

    def test_advisory_line_age_untrusted_none_not_ok(self):
        import succession_probe as sp
        # 纯派生：age 非有限/非数值/超界一律 none，未知 state 降
        # degraded 不报 ok，warnings 原文不进一行。
        for age in (float("nan"), float("inf"), float("-inf"), True,
                    "30", None, 10 ** 13):
            line = sp._advisory_line(
                {"state": "ok", "age_sec": age, "warnings_count": 0})
            self.assertEqual(
                line, "advisory_audit state=ok age_sec=none warnings=0",
                age)
        self.assertEqual(
            sp._advisory_line({"state": "bogus", "age_sec": 30.5,
                               "warnings": ["secret /home/x", "y"]}),
            "advisory_audit state=degraded age_sec=31 warnings=2")
        self.assertEqual(
            sp._advisory_line({"state": "ok", "age_sec": -30.4,
                               "warnings_count": -1, "warnings": []}),
            "advisory_audit state=ok age_sec=-30 warnings=0")
        self.assertEqual(
            sp._advisory_line(None),
            "advisory_audit state=degraded age_sec=none warnings=0")
        # 审计返回 ok 却 age 非有限/缺失：摘要转 degraded 不假绿，
        # 输出可 allow_nan=False 序列化（无非法 JSON）。
        from datetime import datetime
        import types
        now = datetime.fromisoformat(NOW)
        orig = sys.modules.get("advisory_audit")
        for bad_age in (float("nan"), float("inf"), None, "30"):
            fake = types.ModuleType("advisory_audit")
            fake.audit = lambda *a, _age=bad_age, **k: (
                {"state": "ok", "age_sec": _age, "warnings": []}, 0)
            sys.modules["advisory_audit"] = fake
            try:
                aa = sp._advisory_audit_summary(self.advisory, 300, now)
            finally:
                if orig is not None:
                    sys.modules["advisory_audit"] = orig
                else:
                    del sys.modules["advisory_audit"]
            self.assertEqual(aa["state"], "degraded", bad_age)
            self.assertIsNone(aa["age_sec"])
            self.assertEqual(
                sp._advisory_line(aa),
                "advisory_audit state=degraded age_sec=none warnings=1")
            json.dumps(aa, allow_nan=False)

    def test_huge_int_age_max_age_no_overflow(self):
        # 编码8返工（刑部 conditional）：age/max_age=10**400 超大
        # int 原使 math.isfinite 抛 OverflowError，三处直调崩。
        import succession_probe as sp
        import advisory_audit as aa_mod
        from datetime import datetime
        huge = 10 ** 400
        # ① _advisory_line 直调：age 超界明标 none 不抛，nan/inf 仍挡
        self.assertEqual(
            sp._advisory_line({"state": "degraded", "age_sec": huge,
                               "warnings_count": 0}),
            "advisory_audit state=degraded age_sec=none warnings=0")
        for bad in (float("nan"), float("inf"), float("-inf"), -huge):
            self.assertFalse(sp._valid_age_sec(bad), bad)
            self.assertFalse(sp._valid_max_age_sec(bad), bad)
            self.assertFalse(aa_mod._valid_max_age_sec(bad), bad)
        self.assertTrue(sp._valid_age_sec(10 ** 12))
        self.assertTrue(sp._valid_max_age_sec(300))
        # warnings_count 同型：10**5000 原撞 int 转 str 位数限崩，
        # 超界回退 len(warnings)
        self.assertEqual(
            sp._advisory_line({"state": "ok", "age_sec": 1,
                               "warnings_count": 10 ** 5000,
                               "warnings": ["a", "b"]}),
            "advisory_audit state=ok age_sec=1 warnings=2")
        # ② append_trace 带超大 age 摘要落行成功、行内 none
        trace = self.dir / "trace-huge.jsonl"
        out = {"advisory_audit": {"state": "degraded",
                                  "age_sec": huge, "warnings_count": 1}}
        self.assertEqual(
            sp.append_trace(trace, out, 0, "test", None), 1)
        row = json.loads(trace.read_text(encoding="utf-8"))
        self.assertEqual(
            row["advisory_line"],
            "advisory_audit state=degraded age_sec=none warnings=1")
        # ③ probe() 直调 advisory_max_age_sec=10**400 转 degraded
        # 不崩、不报 ok、回显 null 保 json 合法；audit() 同型 invalid
        self.write_ledger([item("T-DONE", "完成")])
        now = datetime.fromisoformat(NOW)
        result = sp.probe(
            self.ledger, self.relay, self.workers, now,
            sp.RELAY_MAX_AGE_MIN, quota_live=self.quota,
            seat_bindings=self.bindings, advisory_live=self.advisory,
            advisory_max_age_sec=huge)
        aa = result["advisory_audit"]
        self.assertEqual(aa["state"], "degraded")
        self.assertIsNone(aa["max_age_sec"])
        self.assertEqual(
            result["advisory_line"],
            "advisory_audit state=degraded age_sec=none warnings=1")
        json.dumps(result, allow_nan=False)
        summary, rc = aa_mod.audit(self.advisory, huge, now)
        self.assertEqual((summary["state"], rc), ("invalid", 2))
        self.assertIsNone(summary["max_age_sec"])

    def test_append_trace_forged_advisory_huge_nan_inf(self):
        # 编码9（编码8残余）：伪造 advisory_audit 含超大 int
        # （10**5000 位数>4300 撞 int 转 str 限）/nan/inf 任意
        # 嵌套位置，append_trace 直调原抛 ValueError 或落 NaN
        # 非法 JSON 且 state=ok 假绿；现落行成功、合法 JSON、
        # advisory_line degraded age_sec=none、坏值置 null。
        import succession_probe as sp

        def strict_loads(line):
            def boom(x):
                raise AssertionError(f"非法 JSON 常量 {x}")
            return json.loads(line, parse_constant=boom)

        huge = 10 ** 5000
        cases = [
            {"state": "ok", "age_sec": huge, "warnings_count": 0},
            {"state": "ok", "age_sec": 1, "warnings_count": huge,
             "warnings": ["a"]},
            {"state": "ok", "age_sec": 1, "max_age_sec": huge},
            {"state": "ok", "age_sec": 1,
             "sections": {"total": 3, "detail": [{"n": huge}]}},
            {"state": "ok", "age_sec": float("nan")},
            {"state": "ok", "age_sec": 1,
             "sections": {"x": float("inf"), "y": [float("-inf")]}},
            {"state": "ok", "age_sec": 1, huge: "bad-key"},
        ]
        for i, aa in enumerate(cases):
            trace = self.dir / f"trace-forged-{i}.jsonl"
            out = {"advisory_audit": aa,
                   "advisory_line": "advisory_audit state=ok "
                                    "age_sec=1 warnings=0"}
            self.assertEqual(
                sp.append_trace(trace, out, 0, "test", None), 1, i)
            row = strict_loads(trace.read_text(encoding="utf-8"))
            self.assertTrue(
                row["advisory_line"].startswith(
                    "advisory_audit state=degraded age_sec=none "),
                (i, row["advisory_line"]))
            self.assertEqual(row["advisory_audit"]["state"],
                             "degraded", i)
        # 坏值置 null 明标（age/嵌套），不回显超大原文
        trace = self.dir / "trace-forged-null.jsonl"
        sp.append_trace(trace, {"advisory_audit": cases[3]},
                        0, "test", None)
        row = strict_loads(trace.read_text(encoding="utf-8"))
        self.assertIsNone(
            row["advisory_audit"]["sections"]["detail"][0]["n"])
        self.assertEqual(row["advisory_audit"]["sections"]["total"], 3)
        # 正常输入逐字不变：摘要等值、行定式照常、整行可重派生
        normal = {"advisory_only": True, "state": "ok",
                  "audit_exit_code": 0, "age_sec": 107.0,
                  "max_age_sec": 300, "generatedAt": "2026-12-20",
                  "degraded": False, "stale": False,
                  "sections": {"total": 5, "present": 5, "ok": 5},
                  "warnings": [], "warnings_count": 0}
        trace = self.dir / "trace-normal.jsonl"
        sp.append_trace(trace, {"advisory_audit": normal},
                        0, "test", None)
        line = trace.read_text(encoding="utf-8")
        row = strict_loads(line)
        self.assertEqual(row["advisory_audit"], normal)
        self.assertEqual(
            row["advisory_line"],
            "advisory_audit state=ok age_sec=107 warnings=0")
        self.assertEqual(
            line, json.dumps(row, ensure_ascii=False,
                             sort_keys=True) + "\n")

    def test_append_trace_forged_record_other_fields(self):
        # 编码10（编码9残余）：record 非 advisory 字段伪造超大
        # int（>4300 位）/nan/inf/非 str 键/set/bytes/object/
        # 环/超深/伪造容器，append_trace 直调原崩或落非法
        # JSON；现整行净化落行成功、合法 JSON、坏值 null、
        # 非 str 键丢弃；advisory state 不被整行净化改色
        # （ok 仍 ok、degraded 仍 degraded），原对象不就地改，
        # 正常 record 逐字不变。
        import copy

        import succession_probe as sp

        def strict_loads(line):
            def boom(x):
                raise AssertionError(f"非法 JSON 常量 {x}")
            return json.loads(line, parse_constant=boom)

        huge = 10 ** 5000
        deep = cur = []
        for _ in range(200):
            nxt = []
            cur.append(nxt)
            cur = nxt
        cur.append(huge)
        summary = {"n": huge, "x": float("nan"), huge: "bad-key",
                   "s": {1, 2}, "b": b"xy", "o": object(),
                   "deep": deep, "ok": 3}
        summary["self"] = summary
        prev = {"seq": 1}
        prev["self"] = prev
        out = {"at": "2026-12-20", "verdict": huge,
               "wake_agent": True,
               "ledger": {"exists": True, "version": huge,
                          "fingerprint": "f", "count": 2,
                          "by_status": {"a": huge, 1: "bad",
                                        "b": 2}},
               "relay": {"at": None, "goal_wakeup": False,
                         "ok": {1}},
               "summary": summary,
               "advisory_audit": {"state": "ok", "age_sec": 1,
                                  "warnings_count": 0},
               "idle_refill_shadow": {"ok": True,
                                      "gap": float("inf")},
               "queue": {"q": [huge, float("-inf")]},
               "actions": [{"id": huge, "category": {1},
                            "wake": float("nan")}, {1, 2}],
               "alarm": object()}
        trace = self.dir / "trace-forged-record.jsonl"
        self.assertEqual(
            sp.append_trace(trace, out, huge, b"caller", prev), 2)
        row = strict_loads(trace.read_text(encoding="utf-8"))
        self.assertIsNone(row["verdict"])
        self.assertIsNone(row["caller"])
        self.assertIsNone(row["exit_code"])
        self.assertIsNone(row["alarm"])
        self.assertIsNone(row["ledger"]["version"])
        self.assertEqual(row["ledger"]["by_status"],
                         {"a": None, "b": 2})
        self.assertIsNone(row["relay"]["ok"])
        self.assertIsNone(row["idle_refill_shadow"]["gap"])
        self.assertEqual(row["queue"], {"q": [None, None]})
        self.assertEqual(
            row["actions"],
            [{"id": None, "category": None, "wake": None}] * 2)
        self.assertEqual(row["summary"]["ok"], 3)
        for k in ("n", "x", "s", "b", "o", "self"):
            self.assertIsNone(row["summary"][k], k)
        self.assertEqual(set(row["summary"]),
                         {"n", "x", "s", "b", "o", "deep", "ok",
                          "self"})
        self.assertIsNone(row["prev"]["self"])
        self.assertEqual(row["prev"]["seq"], 1)
        # 非 advisory 净化不改 advisory 色：ok 仍 ok
        self.assertEqual(row["advisory_audit"]["state"], "ok")
        self.assertEqual(
            row["advisory_line"],
            "advisory_audit state=ok age_sec=1 warnings=0")
        # 原对象不就地改
        self.assertIs(summary["n"], huge)
        self.assertIs(summary["self"], summary)
        self.assertIs(prev["self"], prev)
        self.assertIn(huge, summary)
        # degraded 不被整行净化改绿
        trace = self.dir / "trace-forged-record-deg.jsonl"
        sp.append_trace(
            trace,
            {"summary": {"n": huge},
             "advisory_audit": {"state": "degraded",
                                "age_sec": None,
                                "warnings_count": 0}},
            0, "test", None)
        row = strict_loads(trace.read_text(encoding="utf-8"))
        self.assertEqual(row["advisory_audit"]["state"], "degraded")
        self.assertTrue(row["advisory_line"].startswith(
            "advisory_audit state=degraded age_sec=none "))
        self.assertIsNone(row["summary"]["n"])
        # 伪造容器/孤代理/prev seq 超大不抛错
        for i, (o, pr) in enumerate([
                ({"ledger": {1}, "relay": object(),
                  "idle_refill_shadow": "x", "actions": {"a": 1},
                  "queue": {1}, "alarm": b"x"}, {1}),
                ({"actions": {1, 2}}, "prev"),
                ({"summary": "\ud800",
                  "queue": {"\ud800": 1}}, None),
                ({}, {"seq": huge})]):
            trace = self.dir / f"trace-forged-cont-{i}.jsonl"
            sp.append_trace(trace, o, 0, "test", pr)
            row = strict_loads(trace.read_text(encoding="utf-8"))
            if i == 2:
                self.assertIsNone(row["summary"])
                self.assertEqual(row["queue"], {})
            if i == 3:
                self.assertIsNone(row["seq"])
                self.assertEqual(row["prev"], {"seq": None})
        # 正常 record 逐字不变、原对象不变、整行可重派生
        normal = {"at": "2026-12-20T00:00:00+08:00",
                  "verdict": "无事跳过", "wake_agent": False,
                  "ledger": {"exists": True, "version": 3,
                             "fingerprint": "abc", "count": 2,
                             "by_status": {"done": 2}},
                  "relay": {"at": "x", "goal_wakeup": False,
                            "ok": True},
                  "summary": {"done": 2},
                  "advisory_audit": {"state": "ok", "age_sec": 1,
                                     "warnings_count": 0},
                  "idle_refill_shadow": {"ok": True, "gap": 0},
                  "queue": {"target": 1},
                  "actions": [{"id": "a", "category": "c",
                               "wake": False}],
                  "alarm": None}
        before = copy.deepcopy(normal)
        trace = self.dir / "trace-normal-record.jsonl"
        self.assertEqual(
            sp.append_trace(trace, normal, 0, "cron",
                            {"seq": 4, "at": "y"}), 5)
        line = trace.read_text(encoding="utf-8")
        row = strict_loads(line)
        self.assertEqual(normal, before)
        self.assertEqual(row["seq"], 5)
        self.assertEqual(row["summary"], {"done": 2})
        self.assertEqual(row["ledger"]["by_status"], {"done": 2})
        self.assertEqual(
            line, json.dumps(row, ensure_ascii=False,
                             sort_keys=True) + "\n")

    def test_missing_ledger_not_enabled_exit0(self):
        proc, out = self.run_probe()  # setUp 未写账本
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out["verdict"], "无事跳过")
        self.assertFalse(out["ledger"]["exists"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
