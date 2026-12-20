#!/usr/bin/env python3
"""learning_alarms.py 隔离测试：python3 scripts/test_learning_alarms.py

全在临时目录跑（--store/--outbox 指向隔离区），不碰生产告警区。
覆盖：校验拦截/收件分工/空缺直达/指纹去重/解决重开/ack/逾期升级/
汇总卡一张+outbox 未真投递/summary 同刻重跑幂等（同 id 同指纹不重复
追加、内容变才新条）/并发去重/写侧隔离迁移（审查修复4：形状坏行
隔离 sidecar raw_b64 逐字保留+去重重跑不重复、审查修复5语义坏
逐行隔离好行继续+重复id全隔离防洗白、summary 隔离总数提醒同刻幂等、sidecar 写失败主
文件不动、严格只读版不变、审查修复6 sidecar 轮转 marker 累计/
去重跨归档/失败主文件不动）/默认路径口径/
deliver 真投递（publish_web 双发字节一致+回读 hash 后才回写
delivered、发布失败与回读不一致不标送达、损坏 outbox 拒绝、
已投递不重复发布）。
"""
import base64
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "learning_alarms.py"
T0 = "2026-12-19T09:00:00+08:00"


class LearningAlarmsTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.store = self.root / "alarms.jsonl"
        self.outbox = self.root / "alarm-outbox.jsonl"

    def tearDown(self):
        self.td.cleanup()

    def run_cli(self, *argv):
        p = subprocess.run([sys.executable, str(SCRIPT), *argv],
                           capture_output=True, text=True)
        out = {}
        if p.stdout.strip().startswith("{"):
            out = json.loads(p.stdout)
        return p.returncode, out, p.stdout, p.stderr

    def emit(self, now=T0, **kw):
        d = {"probe": "quota-glm", "reading": 0, "threshold": 10,
             "category": "额度", "auto_handled": "已自动换绑备用通道",
             "needs": "户部核额度重置时间"}
        d.update(kw)
        code, out, _, err = self.run_cli(
            "emit", "--store", str(self.store), "--now", now,
            "--data", json.dumps(d, ensure_ascii=False))
        return code, out, err

    def records(self):
        if not self.store.exists():
            return []
        return [json.loads(l) for l in
                self.store.read_text(encoding="utf-8").splitlines() if l.strip()]

    def outbox_entries(self):
        if not self.outbox.exists():
            return []
        return [json.loads(l) for l in
                self.outbox.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def summary(self, now=T0, as_json=True):
        argv = ["summary", "--store", str(self.store),
                "--outbox", str(self.outbox), "--now", now]
        if as_json:
            argv.append("--json")
        return self.run_cli(*argv)

    def deliver(self, now="2026-12-19T09:05:00+08:00", publish_web=None):
        argv = ["deliver", "--outbox", str(self.outbox), "--now", now,
                "--data-dir", str(self.root / "data"),
                "--out", str(self.root / "public"),
                "--out", str(self.root / "dist")]
        if publish_web:
            argv += ["--publish-web", str(publish_web)]
        return self.run_cli(*argv)

    def live_bytes(self, where):
        return (self.root / where / "alarm-summary-live.json").read_bytes()

    def test_validation_rejects_missing_fields(self):
        for kw, word in (({"probe": ""}, "探针名"),
                         ({"reading": ""}, "读数"),
                         ({"reading": None}, "读数"),
                         ({"threshold": ""}, "阈值"),
                         ({"needs": ""}, "还差谁"),
                         ({"category": "不存在的类别"}, "枚举"),
                         ({"severity": "fatal"}, "severity")):
            code, _, err = self.emit(**kw)
            self.assertEqual(code, 1, (kw, err))
            self.assertIn(word, err)
        self.assertEqual(self.records(), [], "校验不过不得落盘")
        # 读数/阈值 0 合法
        code, out, err = self.emit(reading=0, threshold=0)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["alarm"]["reading"], 0)

    def test_recipient_division_and_first_recipient(self):
        cases = [("额度", "hubu", "户部"), ("记忆", "libu-li", "吏部"),
                 ("技能", "libu-li", "吏部"), ("虚报", "xingbu", "刑部"),
                 ("审查", "xingbu", "刑部"), ("职能", "zhongshu", "中书"),
                 ("编制", "zhongshu", "中书"), ("其他", "shangshu", "尚书")]
        for i, (cat, slug, label) in enumerate(cases):
            code, out, err = self.emit(probe=f"probe-{i}", reading=i,
                                       category=cat, needs=f"{label}处置")
            self.assertEqual(code, 0, err)
            a = out["alarm"]
            self.assertEqual((a["recipient"], a["recipient_label"]),
                             (slug, label))
            self.assertEqual(a["first_recipient"], "shangshu",
                             "尚书恒为第一收件人")
            self.assertFalse(a["direct_to_user"])
        # 缺类别按关键词推断，推不出默认尚书
        code, out, _ = self.emit(probe="虚报册 nightly", reading=3,
                                 category=None, needs="刑部整改")
        self.assertEqual(out["alarm"]["recipient"], "xingbu")
        code, out, _ = self.emit(probe="mystery", reading=1,
                                 category=None, needs="有人看看")
        self.assertEqual(out["alarm"]["recipient"], "shangshu")

    def test_vacant_recipient_direct_to_user(self):
        code, out, err = self.emit(recipient_vacant=True)
        self.assertEqual(code, 0, err)
        a = out["alarm"]
        self.assertTrue(a["direct_to_user"])
        self.assertIn("收件席空缺：户部", a["direct_reason"])
        # 尚书空缺：Muse 汇总直达用户
        code, out, _ = self.emit(probe="mem", reading=201, category="记忆",
                                 needs="吏部合并", vacant_seats=["尚书"])
        a = out["alarm"]
        self.assertTrue(a["direct_to_user"])
        self.assertIn("尚书空缺，由 Muse 汇总直达用户", a["direct_reason"])
        # 无关席空缺不直达，但留痕
        code, out, _ = self.emit(probe="mem2", reading=202, category="记忆",
                                 needs="吏部合并", vacant_seats=["刑部"])
        self.assertFalse(out["alarm"]["direct_to_user"])
        self.assertEqual(out["alarm"]["vacant_labels"], ["刑部"])
        code, _, err = self.emit(probe="x", reading=1,
                                 vacant_seats=["不存在席"])
        self.assertEqual(code, 1)
        self.assertIn("空缺席", err)

    def test_fingerprint_dedup_updates_last_and_count(self):
        code, out, _ = self.emit()
        self.assertFalse(out["duplicate"])
        first_id = out["alarm"]["id"]
        # 同探针同读数（"0" 与 0 同一读数）不重复，只更新最近/次数
        code, out, err = self.emit(now="2026-12-19T10:00:00+08:00",
                                   reading="0", needs="户部确认重置时刻")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["duplicate"])
        self.assertEqual(out["alarm"]["id"], first_id)
        self.assertEqual(out["alarm"]["count"], 2)
        self.assertEqual(out["alarm"]["first_seen"], T0)
        self.assertEqual(out["alarm"]["last_seen"],
                         "2026-12-19T10:00:00+08:00")
        self.assertEqual(out["alarm"]["needs"], "户部确认重置时刻")
        self.assertEqual(len(self.records()), 1)
        # 同探针不同读数是新告警
        code, out, _ = self.emit(reading=5)
        self.assertFalse(out["duplicate"])
        self.assertEqual(len(self.records()), 2)
        # 原子写不留临时文件
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_ack_resolve_and_reopen(self):
        _, out, _ = self.emit()
        aid = out["alarm"]["id"]
        code, _, _, err = self.run_cli(
            "ack", "--store", str(self.store), "--id", "alarm-nope",
            "--by", "shangshu")
        self.assertEqual(code, 1)
        self.assertIn("未知告警", err)
        code, out, _, err = self.run_cli(
            "ack", "--store", str(self.store), "--id", aid,
            "--by", "shangshu", "--now", "2026-12-19T09:30:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["alarm"]["status"], "acked")
        # resolve 无处置结果拒绝
        code, _, _, err = self.run_cli(
            "resolve", "--store", str(self.store), "--id", aid,
            "--by", "hubu", "--resolution", "")
        self.assertEqual(code, 1)
        code, out, _, err = self.run_cli(
            "resolve", "--store", str(self.store), "--id", aid,
            "--by", "hubu", "--resolution", "额度已重置",
            "--now", "2026-12-19T11:00:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["alarm"]["status"], "resolved")
        # 重复 resolve 幂等；已解决不能 ack
        code, out, _, _ = self.run_cli(
            "resolve", "--store", str(self.store), "--id", aid,
            "--by", "hubu", "--resolution", "额度已重置")
        self.assertTrue(out["already_resolved"])
        code, _, _, _ = self.run_cli(
            "ack", "--store", str(self.store), "--id", aid, "--by", "hubu")
        self.assertEqual(code, 1)
        # 同指纹再发生：重新打开新一轮，保留上一轮解决留痕
        code, out, _ = self.emit(now="2026-12-20T09:00:00+08:00")
        self.assertTrue(out["reopened"])
        a = out["alarm"]
        self.assertEqual((a["status"], a["count"], a["reopen_count"]),
                         ("open", 1, 1))
        self.assertEqual(a["previous_resolved_at"],
                         "2026-12-19T11:00:00+08:00")
        self.assertEqual(len(self.records()), 1)

    def test_resolve_cas_expect_conditions(self):
        # 指南落地32: 条件关闭 CAS——快照后 duplicate/reopen 不关,
        # 未变正常关, 无条件旧调用照关, 畸形 expect 拒绝不落盘
        def resolve(aid, *extra):
            return self.run_cli(
                "resolve", "--store", str(self.store), "--id", aid,
                "--by", "refresh-quota-history",
                "--resolution", "登记已恢复", *extra)
        # 快照后 duplicate emit (count/last_seen 变): changed 不关
        _, out, _ = self.emit()
        aid = out["alarm"]["id"]
        snap = ("--expect-count", "1", "--expect-last-seen", T0,
                "--expect-reopen-count", "0")
        self.emit(now="2026-12-19T10:00:00+08:00")
        before = self.store.read_bytes()
        code, out, _, err = resolve(aid, *snap)
        self.assertEqual(code, 0, err)
        self.assertTrue(out["ok"] and out["changed"])
        self.assertFalse(out["already_resolved"])
        self.assertEqual(self.store.read_bytes(), before)  # 不改记录
        self.assertEqual(self.records()[0]["status"], "open")
        # 未变 (新快照 count=2): 正常关 changed=false
        code, out, _, err = resolve(
            aid, "--expect-count", "2",
            "--expect-last-seen", "2026-12-19T10:00:00+08:00",
            "--expect-reopen-count", "0")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["changed"] or out["already_resolved"])
        self.assertEqual(self.records()[0]["status"], "resolved")
        # 快照后 resolve+reopen 同 id (reopen_count 变): 不关新一轮
        _, out, _ = self.emit(probe="p-cas", reading=1)
        aid2 = out["alarm"]["id"]
        resolve(aid2)  # 无条件旧调用照关 (向后兼容)
        self.assertEqual(
            [r for r in self.records() if r["id"] == aid2][0]["status"],
            "resolved")
        self.emit(probe="p-cas", reading=1,
                  now="2026-12-20T09:00:00+08:00")  # reopen 同 id
        before = self.store.read_bytes()
        code, out, _, err = resolve(
            aid2, "--expect-count", "1", "--expect-last-seen", T0,
            "--expect-reopen-count", "0")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["changed"])
        self.assertFalse(out["already_resolved"])
        self.assertEqual(self.store.read_bytes(), before)
        rec = [r for r in self.records() if r["id"] == aid2][0]
        self.assertEqual((rec["status"], rec["reopen_count"]),
                         ("open", 1))
        # 部分条件亦可: 只 expect-reopen-count 对上即关
        code, out, _, err = resolve(aid2, "--expect-reopen-count", "1")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["changed"])
        # 畸形 expect: 负数/零 count/坏时间 Reject exit1, 非整数
        # argparse exit2, 均不落盘不 traceback
        _, out, _ = self.emit(probe="p-cas2", reading=1)
        aid3 = out["alarm"]["id"]
        before = self.store.read_bytes()
        for extra, want in ((("--expect-count", "-1"), 1),
                            (("--expect-count", "0"), 1),
                            (("--expect-reopen-count", "-2"), 1),
                            (("--expect-last-seen", "不是时间"), 1),
                            (("--expect-count", "1.5"), 2),
                            (("--expect-reopen-count", "x"), 2)):
            code, _, _, err = resolve(aid3, *extra)
            self.assertEqual(code, want, (extra, err))
            self.assertNotIn("Traceback", err)
        self.assertEqual(self.store.read_bytes(), before)
        # 无条件旧调用输出形状不变 (无 changed 字段)
        code, out, _, err = resolve(aid3)
        self.assertEqual(code, 0, err)
        self.assertNotIn("changed", out)
        self.assertFalse(out["already_resolved"])

    def test_overdue_escalation_with_now(self):
        # 截止 = 下一次每日汇总；--now 越过截止且未处置 -> 逾期升级直达
        _, out, _ = self.emit(next_daily_summary="2026-12-20T09:00:00+08:00")
        aid = out["alarm"]["id"]
        self.assertEqual(out["alarm"]["deadline_at"],
                         "2026-12-20T09:00:00+08:00")
        code, out, _, _ = self.run_cli(
            "list", "--store", str(self.store),
            "--now", "2026-12-20T08:00:00+08:00")
        self.assertFalse(out["alarms"][0]["overdue"])
        code, out, _, _ = self.run_cli(
            "list", "--store", str(self.store),
            "--now", "2026-12-20T09:00:01+08:00")
        a = out["alarms"][0]
        self.assertTrue(a["overdue"] and a["escalated"]
                        and a["direct_to_user"])
        self.assertIn("逾期未处置", "；".join(a["direct_reasons"]))
        # ack 不解除逾期（确认≠处置）
        self.run_cli("ack", "--store", str(self.store), "--id", aid,
                     "--by", "shangshu")
        code, out, _, _ = self.run_cli(
            "list", "--store", str(self.store),
            "--now", "2026-12-20T10:00:00+08:00")
        self.assertTrue(out["alarms"][0]["overdue"])
        # resolve 后不再逾期
        self.run_cli("resolve", "--store", str(self.store), "--id", aid,
                     "--by", "hubu", "--resolution", "已重置")
        code, out, _, _ = self.run_cli(
            "list", "--store", str(self.store),
            "--now", "2026-12-21T10:00:00+08:00")
        self.assertFalse(out["alarms"][0]["overdue"])
        # 默认时限：首次 + 24h；截止不晚于发生时间拒绝
        _, out, _ = self.emit(probe="p2", reading=1)
        self.assertEqual(out["alarm"]["deadline_at"],
                         "2026-12-20T09:00:00+08:00")
        code, _, err = self.emit(probe="p3", reading=1,
                                 next_daily_summary=T0)
        self.assertEqual(code, 1)
        self.assertIn("--immediate", err)
        # immediate/critical 当次即升级，不等逾期
        _, out, _ = self.emit(probe="channel-down", reading="失效",
                              immediate=True, needs="户部换通道")
        self.assertTrue(out["alarm"]["escalated"])
        self.assertFalse(out["alarm"]["overdue"])
        self.assertTrue(out["alarm"]["direct_to_user"])

    def test_summary_card_and_outbox_not_delivered(self):
        self.emit()  # 户部，普通
        self.emit(probe="skill-manifest", reading="哈希不符", category="技能",
                  needs="吏部核 manifest", unfixable=True)
        self.emit(probe="staffing", reading=2, category="编制",
                  needs="中书出编制候选", needs_decision=True)
        _, done, _ = self.emit(probe="done-one", reading=1, category="审查",
                               needs="刑部裁定")
        self.run_cli("resolve", "--store", str(self.store),
                     "--id", done["alarm"]["id"], "--by", "xingbu",
                     "--resolution", "已裁定")
        # emit 不写 outbox（不逐条刷屏）
        self.assertFalse(self.outbox.exists())
        code, out, _, err = self.run_cli(
            "summary", "--store", str(self.store),
            "--outbox", str(self.outbox), "--now", T0, "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["undisposed"], 3)
        self.assertTrue(out["direct_to_user"])
        self.assertEqual(out["delivery_status"], "not_delivered")
        self.assertFalse(out["delivered"])
        md = out["markdown"]
        self.assertEqual(md.count("# 告警汇总卡"), 1, "只出一张卡")
        self.assertIn("未处置：3 条", md)
        self.assertIn("【直达用户】skill-manifest", md)
        self.assertIn("修不了", md)
        self.assertIn("需用户拍板", md)
        self.assertIn("收件：户部（第一收件人尚书）", md)
        self.assertIn("已自动处置：已自动换绑备用通道", md)
        self.assertIn("还差谁做什么：户部核额度重置时间", md)
        self.assertIn("生成时未投递", md)
        self.assertIn("deliver 经 publish_web 发布", md)
        # 条件1/2：供给面≠用户已看到明标；markdown 不带本机绝对路径
        self.assertIn("≠用户已看到", md)
        self.assertNotIn(str(self.outbox), md)
        self.assertNotIn(str(Path.home()), md)
        self.assertIn("alarm-outbox.jsonl", md)
        self.assertNotIn("done-one", md, "已解决不进汇总卡刷屏")
        # outbox 落一条，明标未真投递
        entries = [json.loads(l) for l in
                   self.outbox.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["delivery_status"], "not_delivered")
        self.assertFalse(e["delivered"])
        self.assertEqual(e["channel"], "outbox-only")
        self.assertIn("不冒充送达", e["delivery_note"])
        self.assertIn("≠用户已看到", e["delivery_note"])
        self.assertEqual(e["undisposed_count"], 3)
        self.assertEqual(len(e["alarm_ids"]), 3)
        # 无 --json 时直接打印 markdown 卡
        code, _, stdout, _ = self.run_cli(
            "summary", "--store", str(self.store),
            "--outbox", str(self.outbox), "--now", T0)
        self.assertEqual(code, 0)
        self.assertTrue(stdout.startswith("# 告警汇总卡"))
        # 空 store 汇总：明写无未处置，仍只落 outbox 不冒充送达
        empty = self.root / "empty.jsonl"
        code, out, _, _ = self.run_cli(
            "summary", "--store", str(empty),
            "--outbox", str(self.outbox), "--now", T0, "--json")
        self.assertEqual(out["undisposed"], 0)
        self.assertIn("无。探针本轮无未处置告警", out["markdown"])

    def test_summary_same_moment_rerun_idempotent(self):
        # 刑部审加速学习6改法4：同刻连跑 summary 不得同 id 重复追加
        self.emit()
        code, first, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertFalse(first["duplicate"])
        self.assertTrue(first["outbox_appended"])
        code, again, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertTrue(again["duplicate"], "同刻同汇总重跑须明标 duplicate")
        self.assertFalse(again["outbox_appended"])
        self.assertEqual(again["outbox_id"], first["outbox_id"])
        self.assertEqual(again["summary_fingerprint"],
                         first["summary_fingerprint"])
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1, "同 id 同指纹不重复追加")
        self.assertEqual(entries[0]["id"], first["outbox_id"])
        self.assertEqual(entries[0]["summary_fingerprint"],
                         first["summary_fingerprint"])
        # 无 --json 重跑同样不追加，且明标 duplicate
        code, _, stdout, _ = self.summary(as_json=False)
        self.assertEqual(code, 0)
        self.assertIn("duplicate", stdout)
        self.assertIn("未重复追加", stdout)
        self.assertEqual(len(self.outbox_entries()), 1)
        # 同刻但汇总内容变了（新告警进卡）：指纹不同，追加新条
        self.emit(probe="channel-down", reading="失效", category="额度",
                  needs="户部换通道", immediate=True)
        code, changed, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertFalse(changed["duplicate"])
        self.assertTrue(changed["outbox_appended"])
        self.assertNotEqual(changed["outbox_id"], first["outbox_id"])
        self.assertEqual(len(self.outbox_entries()), 2)
        # 内容变后的新卡同刻再重跑：仍幂等，不追加第三条
        code, changed_again, _, _ = self.summary()
        self.assertTrue(changed_again["duplicate"])
        self.assertEqual(changed_again["outbox_id"], changed["outbox_id"])
        self.assertEqual(len(self.outbox_entries()), 2)
        # 不同时刻同批告警是新一轮卡：照常追加（幂等只管同刻重跑）
        code, later, _, err = self.summary(now="2026-12-20T09:00:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(later["duplicate"])
        self.assertEqual(len(self.outbox_entries()), 3)
        ids = [e["id"] for e in self.outbox_entries()]
        self.assertEqual(len(ids), len(set(ids)), "outbox 内 id 唯一")

    def test_summary_idempotent_legacy_collision_and_corrupt_outbox(self):
        self.emit()
        code, first, _, err = self.summary()
        self.assertEqual(code, 0, err)
        # 旧格式存量条目（无 summary_fingerprint 字段）：按
        # created_at+markdown 复算指纹，同刻重跑仍幂等
        legacy = self.outbox_entries()[0]
        del legacy["summary_fingerprint"]
        self.outbox.write_text(json.dumps(legacy, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        code, again, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertTrue(again["duplicate"])
        self.assertEqual(len(self.outbox_entries()), 1)
        # 同 id 但指纹不同（碰撞/存量被改）：内容不同必须新条，
        # 且新条 id 改名保持唯一；再重跑命中新条指纹，不追加第三条
        tampered = dict(legacy, markdown="# 别的卡\n",
                        summary_fingerprint="0" * 64)
        self.outbox.write_text(
            json.dumps(tampered, ensure_ascii=False) + "\n",
            encoding="utf-8")
        code, fresh, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertFalse(fresh["duplicate"])
        self.assertNotEqual(fresh["outbox_id"], first["outbox_id"])
        self.assertTrue(fresh["outbox_id"].startswith(first["outbox_id"]))
        self.assertEqual(len(self.outbox_entries()), 2)
        code, fresh_again, _, _ = self.summary()
        self.assertTrue(fresh_again["duplicate"])
        self.assertEqual(fresh_again["outbox_id"], fresh["outbox_id"])
        self.assertEqual(len(self.outbox_entries()), 2)
        # outbox 形状坏行：summary 隔离迁移后照常追加（审查修复4），
        # 坏行原文进 sidecar 不丢
        self.outbox.write_text("{坏 json\n", encoding="utf-8")
        code, out, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["bad_json"])
        self.assertEqual(len(self.outbox_entries()), 1)
        sidecar = self.root / "alarm-outbox.jsonl.quarantine.jsonl"
        qdoc = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(base64.b64decode(qdoc["raw_b64"]),
                         "{坏 json".encode("utf-8"))
        # 并发同刻 summary：锁内查+追加，只落一条、恰一轮非 duplicate
        self.outbox.unlink()
        sidecar.unlink()
        results = []

        def worker():
            results.append(self.summary()[1])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.outbox_entries()), 1,
                         "并发同刻 summary 只落一条")
        self.assertEqual(
            sum(1 for r in results if not r["duplicate"]), 1)
        self.assertEqual(
            {r["outbox_id"] for r in results},
            {self.outbox_entries()[0]["id"]})

    def test_summary_duplicate_semantic_bad_not_delivered(self):
        # 审查修复5返工条件2：summary duplicate 回读存量先过
        # _semantic_reason——delivered=true 但 status=not_delivered
        # 矛盾存量不报 delivered=true，带 stored_semantic_reason
        # 明标；已真送达 duplicate 仍报 true 不回归。
        self.emit()
        code, first, _, err = self.summary()
        self.assertEqual(code, 0, err)
        contra = dict(self.outbox_entries()[0], delivered=True)
        self.outbox.write_text(
            json.dumps(contra, ensure_ascii=False) + "\n",
            encoding="utf-8")
        code, out, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertTrue(out["duplicate"])
        self.assertFalse(out["delivered"],
                         "语义矛盾存量不得报已送达洗白")
        self.assertEqual(out["stored_semantic_reason"],
                         "delivered_contradiction")
        self.assertEqual(out["delivery_status"], "not_delivered")
        self.assertEqual(len(self.outbox_entries()), 1,
                         "summary 只明标不迁移，隔离在 deliver 把关")
        # 已真送达存量：duplicate 仍报 delivered=true、无明标
        done = dict(contra, delivery_status="delivered",
                    delivered_at=T0, delivery_evidence_hash="1" * 64)
        self.outbox.write_text(
            json.dumps(done, ensure_ascii=False) + "\n",
            encoding="utf-8")
        code, out, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertTrue(out["duplicate"])
        self.assertTrue(out["delivered"])
        self.assertNotIn("stored_semantic_reason", out)

    def test_concurrent_emit_dedup_under_lock(self):
        results = []

        def worker():
            results.append(self.emit()[0])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [0] * 8)
        recs = self.records()
        self.assertEqual(len(recs), 1, "并发同指纹只建一条")
        self.assertEqual(recs[0]["count"], 8)

    def test_corrupt_store_quarantined_not_lost(self):
        # 审查修复4：形状坏行隔离迁移，emit/list 不再整文件毒化，
        # 坏行原文在 sidecar 逐字保留
        self.store.write_text("{坏 json\n", encoding="utf-8")
        code, out, err = self.emit()
        self.assertEqual(code, 0, err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["bad_json"])
        self.assertEqual(len(self.records()), 1)
        self.store.write_text(json.dumps({"schema": "learning-alarm/v1"})
                              + "\n", encoding="utf-8")
        code, out, _, err = self.run_cli("list", "--store", str(self.store))
        self.assertEqual(code, 0, err)
        self.assertEqual(out["count"], 0)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["missing_fields"])
        sidecar = self.root / "alarms.jsonl.quarantine.jsonl"
        reasons = [json.loads(l)["reason"] for l in
                   sidecar.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(reasons, ["bad_json", "missing_fields"])

    def test_deliver_dual_publish_marks_delivered_and_idempotent(self):
        # 空 outbox deliver 幂等空转，不造同源文件
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertFalse(out["published"])
        self.assertEqual(out["delivered_now"], 0)
        self.assertFalse((self.root / "public").exists())
        self.emit()
        self.summary()
        self.summary(now="2026-12-19T10:00:00+08:00")
        self.assertEqual(len(self.outbox_entries()), 2)
        code, out, _, err = self.deliver(
            now="2026-12-19T10:05:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["published"])
        self.assertEqual(out["delivered_now"], 2, "全部未投递一次投递")
        self.assertEqual(out["already_delivered"], 0)
        # public/dist 双发与 data 源三处字节一致，hash 即证据 hash
        src = self.live_bytes("data")
        self.assertEqual(self.live_bytes("public"), src)
        self.assertEqual(self.live_bytes("dist"), src)
        evidence = hashlib.sha256(src).hexdigest()
        self.assertEqual(out["delivery_evidence_hash"], evidence)
        self.assertEqual([o["sha256"] for o in out["outs"]],
                         [evidence, evidence])
        doc = json.loads(src)
        self.assertEqual(doc["schema"], "alarm-summary-live/v1")
        self.assertEqual(doc["count"], 2)
        self.assertEqual(doc["delivery"]["outbox_ids"],
                         out["delivered_ids"])
        self.assertIn("quota-glm", doc["markdown"])
        # 条件1/2：outs 只写根名、发布字节不含本机 home 绝对路径、
        # payload note 与结果 note 明标供给面≠用户已看到
        self.assertEqual(doc["delivery"]["outs"], ["public", "dist"])
        self.assertIn("≠用户已看到", doc["delivery"]["note"])
        self.assertIn("≠用户已看到", out["note"])
        for where in ("data", "public", "dist"):
            self.assertNotIn(str(Path.home()).encode(),
                             self.live_bytes(where),
                             f"{where} 发布字节不得含 Path.home() 绝对路径")
        # outbox 回写 delivered/时刻/证据 hash
        for e in self.outbox_entries():
            self.assertTrue(e["delivered"])
            self.assertEqual(e["delivery_status"], "delivered")
            self.assertEqual(e["delivered_at"],
                             "2026-12-19T10:05:00+08:00")
            self.assertEqual(e["delivery_evidence_hash"], evidence)
            self.assertEqual(e["channel"],
                             "publish_web:alarm-summary-live.json")
            self.assertEqual(e["delivery_outs"], ["public", "dist"])
            self.assertIn("≠用户已看到", e["delivery_note"])
        # summary 同刻重跑 duplicate 且回读真实已投递状态
        code, again, _, _ = self.summary(now="2026-12-19T10:00:00+08:00")
        self.assertTrue(again["duplicate"])
        self.assertTrue(again["delivered"])
        self.assertEqual(again["delivery_status"], "delivered")
        # 幂等：已投递不重复发布，同源与 outbox 字节都不动
        before_outbox = self.outbox.read_bytes()
        code, out2, _, err = self.deliver(
            now="2026-12-19T11:05:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(out2["published"])
        self.assertEqual(out2["already_delivered"], 2)
        self.assertEqual(self.live_bytes("public"), src)
        self.assertEqual(self.outbox.read_bytes(), before_outbox)
        # 新一轮 summary 只投新条，旧条不重复进 payload
        self.summary(now="2026-12-20T09:00:00+08:00")
        code, out3, _, err = self.deliver(
            now="2026-12-20T09:05:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(out3["delivered_now"], 1)
        self.assertEqual(out3["already_delivered"], 2)
        self.assertEqual(json.loads(self.live_bytes("public"))["count"], 1)

    def test_deliver_publish_failure_keeps_not_delivered(self):
        self.emit()
        self.summary()
        fake = self.root / "fake_publish_fail.py"
        fake.write_text("import sys; print('boom', file=sys.stderr);"
                        " sys.exit(1)\n", encoding="utf-8")
        code, _, _, err = self.deliver(publish_web=fake)
        self.assertEqual(code, 1)
        self.assertIn("保持 not_delivered", err)
        e = self.outbox_entries()[0]
        self.assertFalse(e["delivered"])
        self.assertEqual(e["delivery_status"], "not_delivered")
        self.assertNotIn("delivered_at", e)
        self.assertFalse(
            (self.root / "public" / "alarm-summary-live.json").exists())
        # publish_web 缺失同样不标送达
        code, _, _, err = self.deliver(
            publish_web=self.root / "no-such-publish.py")
        self.assertEqual(code, 1)
        self.assertFalse(self.outbox_entries()[0]["delivered"])
        # 失败后真 publish_web 重跑可送达（失败不毒化状态）
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 1)
        self.assertTrue(self.outbox_entries()[0]["delivered"])

    def test_deliver_readback_mismatch_keeps_not_delivered(self):
        self.emit()
        self.summary()
        # 假 publish_web：exit 0 但写篡改字节（回读 hash 必不一致）
        fake = self.root / "fake_publish_tamper.py"
        fake.write_text(
            "import pathlib, sys\n"
            "outs = [sys.argv[i + 1] for i, a in enumerate(sys.argv)"
            " if a == '--out']\n"
            "for o in outs:\n"
            "    p = pathlib.Path(o) / 'alarm-summary-live.json'\n"
            "    p.parent.mkdir(parents=True, exist_ok=True)\n"
            "    p.write_text('{\"schema\": \"alarm-summary-live/v1\","
            " \"delivery\": {\"outbox_ids\": []}}', encoding='utf-8')\n",
            encoding="utf-8")
        code, _, _, err = self.deliver(publish_web=fake)
        self.assertEqual(code, 1)
        self.assertIn("回读校验失败", err)
        e = self.outbox_entries()[0]
        self.assertFalse(e["delivered"], "回读不一致绝不标送达")
        self.assertEqual(e["delivery_status"], "not_delivered")
        # 真发布重跑覆盖篡改字节并送达
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.live_bytes("public"),
                         self.live_bytes("dist"))
        self.assertTrue(self.outbox_entries()[0]["delivered"])

    def test_deliver_corrupt_outbox_rejected_not_overwritten(self):
        self.emit()
        self.summary()
        good = self.outbox_entries()[0]

        def expect_reject(raw_bytes, word):
            self.outbox.write_bytes(raw_bytes)
            code, _, _, err = self.deliver()
            self.assertEqual(code, 1, err)
            self.assertIn(word, err)
            self.assertEqual(self.outbox.read_bytes(), raw_bytes,
                             "损坏拒绝不覆盖原文件")
            self.assertFalse(
                (self.root / "public"
                 / "alarm-summary-live.json").exists(),
                "损坏拒绝不发布")

        # 形状坏行隔离后 deliver 照常（无好卡幂等空转、不发布）
        self.outbox.write_bytes(b"{bad json\n")
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 0)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["bad_json"])
        self.assertEqual(self.outbox.read_bytes(), b"")
        self.assertFalse(
            (self.root / "public" / "alarm-summary-live.json").exists())
        # 语义坏逐行隔离（审查修复5）：不发布、不标 delivered、
        # 主文件只留好行（此处无好行）、sidecar 原文保留
        def expect_quarantine(entry, reason):
            raw = (json.dumps(entry, ensure_ascii=False) + "\n").encode()
            self.outbox.write_bytes(raw)
            code, out, _, err = self.deliver()
            self.assertEqual(code, 0, err)
            self.assertEqual(out["delivered_now"], 0)
            self.assertFalse(out["published"])
            self.assertEqual(out["quarantined_count"], 1)
            self.assertEqual([q["reason"] for q in out["quarantined"]],
                             [reason])
            self.assertEqual(self.outbox.read_bytes(), b"")
            docs = self.sidecar_docs(
                "alarm-outbox.jsonl.quarantine.jsonl")
            self.assertEqual(base64.b64decode(docs[-1]["raw_b64"]),
                             raw.rstrip(b"\n"))
            self.assertFalse(
                (self.root / "public"
                 / "alarm-summary-live.json").exists(),
                "只有语义坏行时不发布、不假装送达")

        tampered = dict(good, markdown="# 被改过的卡\n")
        expect_quarantine(tampered, "fingerprint_mismatch")
        contra = dict(good, delivered=True)  # status 仍 not_delivered
        expect_quarantine(contra, "delivered_contradiction")
        no_md = {k: v for k, v in good.items() if k != "markdown"}
        self.outbox.write_text(json.dumps(no_md, ensure_ascii=False)
                               + "\n", encoding="utf-8")
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["missing_fields"], "缺 markdown 属形状坏行隔离")
        fake_done = dict(good, delivered=True,
                         delivery_status="delivered")  # 缺时刻/证据
        expect_quarantine(fake_done, "delivered_missing_evidence")

    def test_deliver_legacy_pending_home_path_migrated_with_trace(self):
        # 条件2旧条目：未投递旧条目 markdown 含本机 home 绝对路径，
        # deliver 整表指纹校验通过后机制迁移相对化+重算指纹留痕；
        # 已投递旧条目原样不动、不重发进 payload。
        home = str(Path.home())
        legacy_md = ("# 告警汇总卡（每日汇总，一张卡）\n\n"
                     f"- 本卡先落 outbox 文件 `{home}/workspace/x/"
                     "backend/data/learning/alarm-outbox.jsonl`；\n")
        legacy_fp = hashlib.sha256(
            f"{T0}\x00{legacy_md}".encode("utf-8")).hexdigest()
        legacy = {
            "schema": "learning-alarm-outbox/v1",
            "id": "alarm-summary-" + legacy_fp[:12],
            "summary_fingerprint": legacy_fp,
            "kind": "alarm_summary", "created_at": T0,
            "channel": "outbox-only",
            "delivery_status": "not_delivered", "delivered": False,
            "delivery_note": "未真投递", "direct_to_user": False,
            "undisposed_count": 0, "overdue_count": 0,
            "alarm_ids": [], "markdown": legacy_md,
        }
        done_md = f"# 旧卡\n\n路径 {home}/workspace/x/alarm-outbox.jsonl\n"
        done_fp = hashlib.sha256(
            f"{T0}\x00{done_md}".encode("utf-8")).hexdigest()
        done = dict(legacy, id="alarm-summary-" + done_fp[:12],
                    summary_fingerprint=done_fp, markdown=done_md,
                    delivered=True, delivery_status="delivered",
                    delivered_at=T0, delivery_evidence_hash="0" * 64,
                    channel="publish_web:alarm-summary-live.json")
        self.outbox.write_text(
            json.dumps(done, ensure_ascii=False) + "\n"
            + json.dumps(legacy, ensure_ascii=False) + "\n",
            encoding="utf-8")
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 1)
        self.assertEqual(out["already_delivered"], 1)
        for where in ("data", "public", "dist"):
            self.assertNotIn(home.encode(), self.live_bytes(where),
                             f"{where} 发布字节不得含 Path.home() 绝对路径")
        doc = json.loads(self.live_bytes("public"))
        self.assertEqual(doc["delivery"]["outs"], ["public", "dist"])
        self.assertEqual(doc["count"], 1, "已投递旧条目不重发")
        entries = {e["id"]: e for e in self.outbox_entries()}
        migrated = entries[legacy["id"]]
        self.assertTrue(migrated["delivered"])
        self.assertNotIn(home, migrated["markdown"])
        self.assertIn("alarm-outbox.jsonl", migrated["markdown"])
        self.assertEqual(
            migrated["summary_fingerprint"],
            hashlib.sha256(f"{T0}\x00{migrated['markdown']}"
                           .encode("utf-8")).hexdigest(),
            "迁移后指纹与 created_at+markdown 复算一致")
        trace = migrated["path_redaction"]
        self.assertEqual(trace["from_fingerprint"], legacy_fp)
        self.assertEqual(trace["to_fingerprint"],
                         migrated["summary_fingerprint"])
        self.assertGreaterEqual(trace["replacements"], 1)
        untouched = entries[done["id"]]
        self.assertEqual(untouched["markdown"], done_md,
                         "已投递历史条目不迁移、不改写")
        self.assertNotIn("path_redaction", untouched)

    def test_u2028_not_split_and_corrupt_bytes_rejected(self):
        # 审查修复3 writer侧：按 \n 切行，字面 U+2028 不拆行误判坏行
        code, out, err = self.emit(needs="户部核\u2028额度")
        self.assertEqual(code, 0, err)
        code, out, err = self.emit()   # load_records 回读不 Reject
        self.assertEqual(code, 0, err)
        self.assertEqual(out["alarm"]["count"], 2)
        # 非 UTF-8 store 坏行：隔离迁移（审查修复4）不抛栈不毒化，
        # 原始字节 raw_b64 逐字保留
        self.store.write_bytes(b'{"a":"\xff"}\n')
        code, out, err = self.emit()
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["non_utf8"])
        qdoc = json.loads((self.root / "alarms.jsonl.quarantine.jsonl")
                          .read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(base64.b64decode(qdoc["raw_b64"]),
                         b'{"a":"\xff"}')
        # 深嵌套 outbox：deliver 隔离 bad_json 不抛栈、不毒化
        deep = ("[" * 20000 + "]" * 20000 + "\n").encode()
        self.outbox.write_bytes(deep)
        code, out, _stdout, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["bad_json"])
        self.assertEqual(self.outbox.read_bytes(), b"")


    def sidecar_docs(self, name):
        path = self.root / name
        if not path.exists():
            return []
        return [json.loads(l) for l in
                path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def test_store_quarantine_emit_list_ack_and_rerun_dedup(self):
        self.emit()
        self.emit(probe="probe-b", reading=5, needs="尚书处置")
        good = self.store.read_bytes().split(b"\n")[:2]
        bad_json = b"{bad json"
        non_utf8 = b'{"x":"\xff\xfe"}'
        missing = json.dumps({"schema": "learning-alarm/v1"}).encode()
        self.store.write_bytes(
            good[0] + b"\n" + bad_json + b"\n" + non_utf8 + b"\n"
            + missing + b"\n\n" + good[1] + b"\n")
        # ack 好行成功，坏行隔离明细浮现
        rec_b = json.loads(good[1])
        code, out, _, err = self.run_cli(
            "ack", "--store", str(self.store), "--now", T0,
            "--id", rec_b["id"], "--by", "shangshu")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [(q["lineno"], q["reason"]) for q in out["quarantined"]],
            [(2, "bad_json"), (3, "non_utf8"), (4, "missing_fields")])
        for q in out["quarantined"]:
            self.assertEqual(len(q["sha256"]), 12)
            self.assertEqual(q["quarantine_file"],
                             "alarms.jsonl.quarantine.jsonl")
        # sidecar 原文逐字、字段齐、source_file 无绝对路径
        docs = self.sidecar_docs("alarms.jsonl.quarantine.jsonl")
        self.assertEqual([base64.b64decode(d["raw_b64"]) for d in docs],
                         [bad_json, non_utf8, missing])
        for d, raw in zip(docs, (bad_json, non_utf8, missing)):
            self.assertEqual(d["schema"], "learning-alarm-quarantine/v1")
            self.assertEqual(d["source_file"], "alarms.jsonl")
            self.assertEqual(d["sha256"],
                             hashlib.sha256(raw).hexdigest())
            self.assertEqual(d["byte_len"], len(raw))
            self.assertTrue(d["quarantined_at"])
        # 好行语义逐字保留（ack 只改第二条状态字段）
        recs = self.records()
        self.assertEqual(recs[0], json.loads(good[0]))
        self.assertEqual(recs[1]["status"], "acked")
        # 重跑 list：无新隔离，sidecar 不重复追加
        code, out, _, err = self.run_cli(
            "list", "--store", str(self.store), "--now", T0)
        self.assertEqual(code, 0, err)
        self.assertNotIn("quarantined", out)
        self.assertEqual(
            len(self.sidecar_docs("alarms.jsonl.quarantine.jsonl")), 3)
        # 崩溃窗口模拟：sidecar 已落、主文件坏行还在（同行号同内容
        # 再现）——重跑去重不重复追加，主文件照常清理
        lines = self.store.read_bytes().split(b"\n")
        self.store.write_bytes(
            lines[0] + b"\n" + bad_json + b"\n" + lines[1] + b"\n")
        code, out, _, err = self.run_cli(
            "list", "--store", str(self.store), "--now", T0)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out["quarantined"]), 1)
        self.assertEqual(
            len(self.sidecar_docs("alarms.jsonl.quarantine.jsonl")), 3,
            "(lineno,sha256) 去重：重跑不重复追加 sidecar")
        self.assertEqual(len(self.records()), 2)
        # sidecar 自身坏行不毒化去重读
        with open(self.root / "alarms.jsonl.quarantine.jsonl", "ab") as fh:
            fh.write(b"garbage-not-json\n")
        code, out, _, err = self.run_cli(
            "list", "--store", str(self.store), "--now", T0)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["count"], 2)

    def test_store_quarantine_reason_coverage(self):
        self.emit()
        good = self.records()[0]
        variants = [
            (b"[1,2]", "not_object"),
            (json.dumps(dict(good, schema="x/v9")).encode(),
             "bad_schema"),
            (json.dumps(dict(good, status="weird")).encode(),
             "bad_status"),
            (json.dumps(dict(good, category=[])).encode(),
             "bad_category"),
            (json.dumps(dict(good, first_seen="not-a-time")).encode(),
             "bad_time"),
            (("[" * 20000 + "]" * 20000).encode(), "bad_json"),
        ]
        raw = self.store.read_bytes().rstrip(b"\n") + b"\n" + \
            b"\n".join(v for v, _r in variants) + b"\n"
        self.store.write_bytes(raw)
        code, out, _, err = self.run_cli(
            "list", "--store", str(self.store), "--now", T0)
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         [r for _v, r in variants])
        self.assertEqual(len(self.records()), 1)

    def test_outbox_quarantine_append_deliver_and_failure_note(self):
        self.emit()
        code, _out, _, err = self.summary()
        self.assertEqual(code, 0, err)
        # append 路径（summary）：坏行隔离后新卡照常追加
        with open(self.outbox, "ab") as fh:
            fh.write(b"{bad\n" + json.dumps({"x": 1}).encode() + b"\n"
                     + b'{"y":"\xff"}\n')
        code, out, _, err = self.summary(
            now="2026-12-19T10:00:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["bad_json", "no_id", "non_utf8"])
        self.assertEqual(len(self.outbox_entries()), 2)
        # deliver 路径：再塞坏行，发布失败 Reject 带隔离数、好卡
        # 保持 not_delivered、坏行已移 sidecar 不丢
        with open(self.outbox, "ab") as fh:
            fh.write(b"{bad-again\n")
        fake = self.root / "fake_publish.py"
        fake.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
        code, _out, _stdout, err = self.deliver(publish_web=fake)
        self.assertEqual(code, 1)
        self.assertIn("已隔离 1 条", err)
        self.assertTrue(all(not e["delivered"]
                            for e in self.outbox_entries()))
        self.assertEqual(len(self.outbox_entries()), 2)
        # 真 deliver 好卡成功
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 2)
        self.assertTrue(all(e["delivered"]
                            for e in self.outbox_entries()))

    def test_semantic_quarantine_good_lines_continue(self):
        # 审查修复5：语义坏+形状坏并存逐行隔离，好行继续 deliver；
        # 重复 id 全隔离（delivered+pending critical 同 id 内容不同
        # 亦然），被隔离行不标 delivered、不进发布载荷 entries，
        # 载荷与结果带计数明细防洗白。
        self.emit()
        self.summary()
        good = self.outbox_entries()[0]
        # 第二张好卡（不同时刻 summary）
        code, _o, _, err = self.summary(
            now="2026-12-19T10:00:00+08:00")
        self.assertEqual(code, 0, err)
        good2 = self.outbox_entries()[1]
        tampered = dict(good, id="alarm-summary-tampered01",
                        markdown="# 被改过的卡\n")
        contra = dict(good, id="alarm-summary-contra0001",
                      delivered=True)  # status not_delivered 矛盾
        fake_done = dict(good, id="alarm-summary-fakedone01",
                         delivered=True, delivery_status="delivered")
        bad_time = dict(good, id="alarm-summary-badtime001",
                        delivered=True, delivery_status="delivered",
                        delivered_at="不是时间",
                        delivery_evidence_hash="0" * 64)
        # 重复 id：一已 delivered、一 pending critical 内容不同。
        # 两行指纹各自自洽（改 markdown 同步改指纹），只因同 id 隔离。
        dup_md = "# pending critical 卡\n"
        dup_fp = hashlib.sha256(
            f"{good['created_at']}\x00{dup_md}".encode()).hexdigest()
        dup_pending = dict(good, markdown=dup_md,
                           summary_fingerprint=dup_fp,
                           direct_to_user=True, undisposed_count=1)
        dup_delivered = dict(good, delivered=True,
                             delivery_status="delivered",
                             delivered_at=T0,
                             delivery_evidence_hash="1" * 64)
        lines = [tampered, good2, contra, fake_done, bad_time,
                 dup_delivered, dup_pending]
        raw = b"".join((json.dumps(e, ensure_ascii=False)
                        + "\n").encode() for e in lines) \
            + b"{bad json\n"
        self.outbox.write_bytes(raw)
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 1, "只有好卡投递")
        self.assertEqual(out["delivered_ids"], [good2["id"]])
        self.assertEqual(out["already_delivered"], 0,
                         "重复 id 的 delivered 行被隔离不算已送达")
        self.assertEqual(out["quarantined_count"], 7)
        self.assertEqual(
            [q["reason"] for q in out["quarantined"]],
            ["fingerprint_mismatch", "delivered_contradiction",
             "delivered_missing_evidence", "delivered_bad_time",
             "duplicate_id", "duplicate_id", "bad_json"])
        self.assertEqual([q["lineno"] for q in out["quarantined"]],
                         [1, 3, 4, 5, 6, 7, 8])
        entries = self.outbox_entries()
        self.assertEqual([e["id"] for e in entries], [good2["id"]])
        self.assertTrue(entries[0]["delivered"])
        # 发布载荷：entries 只含好卡，隔离计数明细随载荷明标
        doc = json.loads(self.live_bytes("public"))
        self.assertEqual([e["id"] for e in doc["entries"]],
                         [good2["id"]])
        self.assertEqual(doc["quarantined_count"], 7)
        self.assertEqual(len(doc["quarantined"]), 7)
        self.assertIn("隔离不算送达", doc["delivery"]["note"])
        # sidecar 原文逐字（语义坏行 raw_b64 与原行一致）
        docs = self.sidecar_docs("alarm-outbox.jsonl.quarantine.jsonl")
        self.assertEqual(len(docs), 7)
        raw_lines = raw.split(b"\n")
        for doc_q in docs:
            self.assertEqual(
                base64.b64decode(doc_q["raw_b64"]),
                raw_lines[doc_q["lineno"] - 1])
            self.assertEqual(doc_q["sha256"],
                             hashlib.sha256(raw_lines[
                                 doc_q["lineno"] - 1]).hexdigest())
        # 重跑 deliver：无新隔离、已投递不重复发布
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 0)
        self.assertNotIn("quarantined", out)
        self.assertEqual(
            len(self.sidecar_docs(
                "alarm-outbox.jsonl.quarantine.jsonl")), 7)

    def test_semantic_quarantine_crash_dedup_and_sidecar_failure(self):
        self.emit()
        self.summary()
        good = self.outbox_entries()[0]
        tampered = dict(good, markdown="# 被改过的卡\n")
        raw_line = (json.dumps(tampered, ensure_ascii=False)).encode()
        self.outbox.write_bytes(raw_line + b"\n")
        # 崩溃窗口模拟：sidecar 已落该行（lineno+sha）但主文件未重写，
        # 重跑不重复追加 sidecar、主文件清掉坏行
        sidecar = self.root / "alarm-outbox.jsonl.quarantine.jsonl"
        sidecar.write_text(json.dumps({
            "schema": "learning-alarm-quarantine/v1",
            "source_file": "alarm-outbox.jsonl", "lineno": 1,
            "sha256": hashlib.sha256(raw_line).hexdigest(),
            "byte_len": len(raw_line),
            "raw_b64": base64.b64encode(raw_line).decode(),
            "reason": "fingerprint_mismatch",
            "quarantined_at": T0}) + "\n", encoding="utf-8")
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["quarantined_count"], 1)
        self.assertEqual(self.outbox.read_bytes(), b"")
        self.assertEqual(
            len(self.sidecar_docs(
                "alarm-outbox.jsonl.quarantine.jsonl")), 1,
            "崩溃重跑去重不重复追加")
        # sidecar 写失败：语义坏亦 Reject、主文件逐字不动
        self.outbox.write_bytes(raw_line + b"\n")
        sidecar.unlink()
        sidecar.mkdir()
        code, _out, _stdout, err = self.deliver()
        self.assertEqual(code, 1)
        self.assertIn("sidecar", err)
        self.assertEqual(self.outbox.read_bytes(), raw_line + b"\n",
                         "sidecar 写失败主文件逐字不动")

    def test_duplicate_id_identical_lines_all_quarantined(self):
        # 完全相同的重复行亦全隔离：不留首条（真伪/状态不可判的
        # 统一口径），summary 同刻重跑可重新追加好卡不假报送达。
        self.emit()
        self.summary()
        line = self.outbox.read_bytes()
        self.outbox.write_bytes(line * 2)
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["delivered_now"], 0)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["duplicate_id", "duplicate_id"])
        self.assertEqual(self.outbox_entries(), [])
        code, out, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertTrue(out["outbox_appended"],
                        "隔离后同刻 summary 重新追加，不冒认 duplicate 已送达")
        self.assertFalse(out["delivered"])
        self.assertIn("隔离提醒", out["markdown"])
        self.assertIn("隔离不算送达", out["markdown"])

    def test_summary_quarantine_reminder_same_moment_idempotent(self):
        self.emit()
        with open(self.store, "ab") as fh:
            fh.write(b"{store-bad\n")
        self.outbox.write_bytes(b"{outbox-bad\n")
        code, first, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertIn("隔离提醒", first["markdown"])
        self.assertIn("共有 2 条", first["markdown"])
        self.assertEqual(first["quarantine_total"], 2)
        self.assertEqual(len(first["quarantined"]), 2)
        self.assertEqual(len(self.outbox_entries()), 1)
        # 同刻重试：sidecar 总数不变 -> markdown 指纹不变 -> duplicate
        code, again, _, err = self.summary()
        self.assertEqual(code, 0, err)
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["markdown"], first["markdown"])
        self.assertEqual(len(self.outbox_entries()), 1,
                         "同刻重试不追加第二卡")
        self.assertEqual(
            len(self.sidecar_docs("alarms.jsonl.quarantine.jsonl")), 1)
        self.assertEqual(
            len(self.sidecar_docs(
                "alarm-outbox.jsonl.quarantine.jsonl")), 1)

    def test_sidecar_write_failure_rejects_main_untouched(self):
        self.emit()
        with open(self.store, "ab") as fh:
            fh.write(b"{bad\n")
        before = self.store.read_bytes()
        (self.root / "alarms.jsonl.quarantine.jsonl").mkdir()
        code, _out, err = self.emit(probe="probe-c", reading=9)
        self.assertEqual(code, 1)
        self.assertIn("sidecar", err)
        self.assertIn("未动", err)
        self.assertEqual(self.store.read_bytes(), before,
                         "sidecar 写失败主文件逐字不动")

    def test_strict_loaders_unchanged_for_readonly_callers(self):
        spec = importlib.util.spec_from_file_location(
            "learning_alarms", SCRIPT)
        la = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(la)
        self.store.write_bytes(b"{bad\n")
        with self.assertRaises(la.Reject):
            la.load_records(self.store)
        self.assertEqual(self.store.read_bytes(), b"{bad\n")
        self.assertFalse(
            (self.root / "alarms.jsonl.quarantine.jsonl").exists(),
            "严格只读版不迁移、不建 sidecar")
        self.outbox.write_bytes(b"{bad\n")
        with self.assertRaises(la.Reject):
            la.load_outbox(self.outbox)
        self.assertEqual(self.outbox.read_bytes(), b"{bad\n")

    def test_store_dir_and_default_paths(self):
        # --store 给目录时取目录下 alarms.jsonl
        code, out, _, err = self.run_cli(
            "emit", "--store", str(self.root / "dir"), "--now", T0,
            "--probe", "p", "--reading", "1", "--threshold", "2",
            "--needs", "尚书处置")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.root / "dir" / "alarms.jsonl").exists())
        self.assertEqual(out["alarm"]["recipient"], "shangshu")
        # 默认路径口径（只查常量，不写生产区）
        code, out, _, err = self.run_cli(
            "list", "--store", str(self.store), "--now", T0)
        self.assertEqual(code, 0, err)
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('"backend" / "data" / "learning" / "alarms.jsonl"', src)
        self.assertIn('"alarm-outbox.jsonl"', src)
        self.assertIn('"alarm-summary-live.json"', src)
        self.assertIn('"backend" / "hud" / "publish_web.py"', src)


class QuarantineRotationTest(unittest.TestCase):
    """审查修复6 sidecar 轮转：进程内 monkeypatch 阈值/保留数，
    全在临时目录，不碰生产。"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.store = self.root / "alarms.jsonl"
        self.sidecar = self.root / "alarms.jsonl.quarantine.jsonl"
        spec = importlib.util.spec_from_file_location(
            "learning_alarms", SCRIPT)
        self.la = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.la)
        self.la.QUARANTINE_ROTATE_BYTES = 400
        self.la.QUARANTINE_KEEP_ARCHIVES = 2

    def tearDown(self):
        self.td.cleanup()

    def qline(self, lineno, raw, pad=0):
        return (json.dumps({
            "schema": "learning-alarm-quarantine/v1",
            "source_file": "alarms.jsonl", "lineno": lineno,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "byte_len": len(raw),
            "raw_b64": base64.b64encode(raw).decode("ascii"),
            "reason": "bad_json", "quarantined_at": T0,
            "pad": "x" * pad}, ensure_ascii=False) + "\n").encode()

    def marker(self, cumulative, tokens=()):
        return (json.dumps({
            "schema": "learning-alarm-quarantine-rotation/v1",
            "source_file": "alarms.jsonl",
            "dropped_cumulative": cumulative,
            "dropped_tokens": list(tokens), "rotated_at": T0,
            "keep_archives": 2, "rotate_bytes": 400}) + "\n").encode()

    def load(self):
        with self.la.locked(self.store):
            return self.la.load_records_isolated(self.store)

    def docs(self, path):
        if not path.exists():
            return []
        return [json.loads(l) for l in
                path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def archive(self, idx):
        return self.root / f"alarms.jsonl.quarantine.jsonl.{idx}"

    def test_rotate_at_threshold_new_line_lands_in_new_current(self):
        self.sidecar.write_bytes(self.qline(1, b"old-a", pad=400))
        self.store.write_bytes(b"{new-bad\n")
        _good, detail, total = self.load()
        self.assertEqual(len(detail), 1)
        self.assertEqual(total, 2, "轮转+新行总数=旧1+新1")
        current = self.docs(self.sidecar)
        self.assertEqual(current[0]["schema"],
                         "learning-alarm-quarantine-rotation/v1",
                         "新当前首行 rotation marker")
        self.assertEqual(current[0]["dropped_cumulative"], 0)
        self.assertEqual(current[1]["lineno"], 1, "新隔离行进新当前文件")
        self.assertEqual(
            base64.b64decode(current[1]["raw_b64"]), b"{new-bad")
        archived = self.docs(self.archive(1))
        self.assertEqual(len(archived), 1)
        self.assertEqual(base64.b64decode(archived[0]["raw_b64"]), b"old-a")
        self.assertEqual(self.store.read_bytes(), b"", "主文件只留好行")

    def test_below_threshold_no_rotate(self):
        self.sidecar.write_bytes(self.qline(1, b"old-a"))
        self.store.write_bytes(b"{new-bad\n")
        _good, _detail, total = self.load()
        self.assertEqual(total, 2)
        self.assertFalse(self.archive(1).exists(), "未达阈值不轮转")
        docs = self.docs(self.sidecar)
        self.assertEqual(len(docs), 2)
        self.assertNotIn("rotation", docs[0]["schema"])

    def test_archive_full_drop_marker_cumulative_total_not_regress(self):
        # keep=2：当前(1条,达阈值) + .1(1条) + .2(marker累计10+2条)
        # 总数=1+1+2+10=14；轮转淘汰 .2，.1->.2，当前->.1，
        # 新 marker 累计=10+2=12（旧 marker 不算条目、累计经 max
        # 并入），总数仍 14 不回退。
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        self.archive(2).write_bytes(
            self.marker(10) + self.qline(3, b"a2") + self.qline(4, b"a3"))
        self.store.write_bytes(b"")
        _good, detail, total = self.load()
        self.assertEqual(detail, [], "无新坏行不假报隔离")
        self.assertEqual(total, 14, "淘汰后总数不回退")
        self.assertFalse(self.archive(3).exists(), "不留超 keep 归档")
        current = self.docs(self.sidecar)
        self.assertEqual(len(current), 1, "新当前只有 marker")
        self.assertEqual(current[0]["dropped_cumulative"], 12)
        self.assertEqual(
            base64.b64decode(self.docs(self.archive(1))[0]["raw_b64"]),
            b"cur")
        self.assertEqual(
            base64.b64decode(self.docs(self.archive(2))[0]["raw_b64"]),
            b"a1")
        # 再轮转一轮：marker 进 .1，多份 marker 取 max 不取 sum，
        # 总数仍不回退不双计（淘汰 .2 的 a1 后累计 13，现存 cur 1）
        with open(self.sidecar, "ab") as fh:
            fh.write(self.qline(5, b"cur2", pad=400))
        _good, _detail, total = self.load()
        self.assertEqual(total, 15, "14+新追加1，marker 多份不双计")
        current = self.docs(self.sidecar)
        self.assertEqual(current[0]["dropped_cumulative"], 13)

    def test_dedup_across_archives_after_rotation_rerun(self):
        # 坏行已隔离且随轮转进归档：主文件同行号同内容再现
        # （崩溃在重写主文件前重跑）不重复追加、总数不变。
        bad = b"{dup-bad"
        self.sidecar.write_bytes(self.qline(1, bad, pad=400))
        self.store.write_bytes(bad + b"\n")
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 1))
        self.assertTrue(self.archive(1).exists(), "已轮转进归档")
        self.store.write_bytes(bad + b"\n")     # 崩溃窗口重演
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 1),
                         "去重键跨归档：重跑不重复追加")
        self.assertEqual(len(self.docs(self.sidecar)), 1,
                         "新当前只有 marker，无重复条目")
        self.assertEqual(self.store.read_bytes(), b"")

    def test_rotation_rename_failure_main_untouched_no_loss(self):
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        self.archive(2).write_bytes(self.qline(3, b"a2"))
        self.store.write_bytes(b"{new-bad\n")
        before = self.store.read_bytes()
        real_rename = self.la.os.rename
        calls = {"n": 0}

        def flaky_rename(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:     # 淘汰改名已发生、shift 时失败
                raise OSError("模拟 rename 失败")
            return real_rename(src, dst)

        self.la.os.rename = flaky_rename
        try:
            with self.assertRaises(self.la.Reject):
                self.load()
        finally:
            self.la.os.rename = real_rename
        self.assertEqual(self.store.read_bytes(), before,
                         "轮转失败主文件逐字不动")
        # 重跑：holding 未计条目照常计数，新行只追加一次，总数
        # =旧3+新1，不丢不重复。
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 4))
        self.assertEqual(self.store.read_bytes(), b"")

    def test_marker_write_failure_main_untouched_no_loss(self):
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        self.archive(2).write_bytes(self.qline(3, b"a2"))
        self.store.write_bytes(b"{new-bad\n")
        before = self.store.read_bytes()
        real_replace = self.la.os.replace

        def failing_replace(src, dst):
            raise OSError("模拟 marker 落位失败")

        self.la.os.replace = failing_replace
        try:
            with self.assertRaises(self.la.Reject):
                self.load()
        finally:
            self.la.os.replace = real_replace
        self.assertEqual(self.store.read_bytes(), before,
                         "marker 写失败主文件逐字不动")
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 4),
                         "重跑不丢条目不重复追加")
        # 未计 holding 留待下轮轮转并入累计（总数已正确计数）；
        # 填满当前再轮转一轮后 holding/tmp 清干净、总数不回退。
        with open(self.sidecar, "ab") as fh:
            fh.write(self.qline(9, b"fill", pad=400))
        _good, _detail, total = self.load()
        self.assertEqual(total, 5, "旧4+fill1，holding 并入不双计")
        leftovers = [p.name for p in self.root.iterdir()
                     if "dropping-" in p.name or "rotate-tmp-" in p.name]
        self.assertEqual(leftovers, [], "轮转后 holding/tmp 清干净")

    def test_rotate_without_new_bad_main_byte_identical(self):
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.store.write_bytes(b"")     # 无坏行（好行口径同理不动）
        before = self.store.read_bytes()
        _good, detail, total = self.load()
        self.assertEqual((detail, total), ([], 1))
        self.assertEqual(self.store.read_bytes(), before,
                         "无新坏行轮转不改主文件")
        self.assertTrue(self.archive(1).exists())
        # 主文件不存在也轮转、不建主文件
        self.store.unlink()
        with open(self.sidecar, "ab") as fh:
            fh.write(self.qline(2, b"cur2", pad=400))
        _good, detail, total = self.load()
        self.assertEqual((detail, total), ([], 2))
        self.assertFalse(self.store.exists())

    def test_single_line_over_threshold_no_loop(self):
        big_bad = b"{" + b"x" * 1000   # 单行远超阈值 400
        self.store.write_bytes(big_bad + b"\n")
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 1))
        self.assertFalse(self.archive(1).exists(),
                         "当前为空不轮转、照常写入")
        self.assertGreater(self.sidecar.stat().st_size, 400)
        _good, detail, total = self.load()   # 下轮轮转一次即返回
        self.assertEqual((detail, total), ([], 1))
        self.assertTrue(self.archive(1).exists())
        self.assertLess(self.sidecar.stat().st_size, 400)

    def test_strict_readonly_no_rotate_no_files(self):
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        before = self.sidecar.read_bytes()
        extras = {}
        for name in ("alarms.jsonl.quarantine.jsonl.1",
                     "alarms.jsonl.quarantine.jsonl.dropping-tok",
                     "alarms.jsonl.quarantine.jsonl.rotate-tmp-abc",
                     "alarms.jsonl.quarantine.jsonl.rotate-intent"):
            extras[name] = self.qline(2, b"keep-me")
            (self.root / name).write_bytes(extras[name])
        self.store.write_bytes(b"{bad\n")
        with self.assertRaises(self.la.Reject):
            self.la.load_records(self.store)
        self.assertEqual(self.sidecar.read_bytes(), before,
                         "严格只读版不轮转")
        for name, data in extras.items():
            self.assertEqual((self.root / name).read_bytes(), data,
                             f"严格只读版不动 {name}")
        outbox = self.root / "alarm-outbox.jsonl"
        outbox.write_bytes(b"{bad\n")
        with self.assertRaises(self.la.Reject):
            self.la.load_outbox(outbox)
        self.assertFalse(
            (self.root / "alarm-outbox.jsonl.quarantine.jsonl").exists())

    def test_crash_after_rotation_before_main_rewrite_dedup(self):
        # 轮转已落 marker、holding 未删、主文件坏行还在（崩溃在
        # 重写主文件前）：去重键在 counted holding 里，重跑不
        # 重复追加，总数不变，holding 随后清理。
        bad = b"{dropped-bad"
        self.sidecar.write_bytes(
            self.marker(1, tokens=["tok1"]))
        (self.root / "alarms.jsonl.quarantine.jsonl.dropping-tok1"
         ).write_bytes(self.qline(1, bad))
        self.store.write_bytes(bad + b"\n")
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 1),
                         "counted holding 去重键防重复追加")
        self.assertEqual(len(self.docs(self.sidecar)), 1,
                         "新当前只有 marker")
        self.assertFalse(
            (self.root / "alarms.jsonl.quarantine.jsonl.dropping-tok1"
             ).exists(), "主文件重写后 holding 清理")
        self.assertEqual(self.store.read_bytes(), b"")

    def test_holding_counted_vs_uncounted_and_archive_bad_lines(self):
        # 已被 marker 引用的 holding 条目已计入累计不双计；
        # 未引用 holding（崩溃在 marker 落位前）照常计数；
        # 归档内坏行计数不毒化。
        self.sidecar.write_bytes(self.marker(5, tokens=["tok-counted"]))
        (self.root / "alarms.jsonl.quarantine.jsonl.dropping-tok-counted"
         ).write_bytes(self.qline(1, b"counted-a")
                       + self.qline(2, b"counted-b"))
        (self.root / "alarms.jsonl.quarantine.jsonl.dropping-tok-orphan"
         ).write_bytes(self.qline(3, b"orphan"))
        self.archive(1).write_bytes(b"garbage-not-json\n"
                                    + self.qline(4, b"a1"))
        self.store.write_bytes(b"")
        _good, detail, total = self.load()
        # 累计5 + 未引用holding1 + 归档2（坏行计1）= 8
        self.assertEqual((detail, total), ([], 8))


    def residue(self):
        return sorted(q.name for q in self.root.iterdir()
                      if "dropping-" in q.name
                      or "rotate-tmp-" in q.name
                      or "rotate-intent" in q.name)

    def raw_of(self, path):
        for doc in self.docs(path):
            if "raw_b64" in doc:
                return base64.b64decode(doc["raw_b64"])
        return None

    def archive_indices(self):
        prefix = self.sidecar.name + "."
        return sorted(int(q.name[len(prefix):])
                      for q in self.root.iterdir()
                      if q.name.startswith(prefix)
                      and q.name[len(prefix):].isascii()
                      and q.name[len(prefix):].isdigit())

    def test_rotation_rename_failure_each_point_resume_keep5(self):
        # 返工条件一验收：keep=5 满归档，6 个 rename 点（淘汰
        # 改名/4 个 shift/current->.1）逐点失败且同点连败两次，
        # 重试按 intent 续跑不多淘汰：归档恰 .1-.5 内容
        # cur/a1/a2/a3/a4、cumulative=1、total=7、无残留；
        # 其后连转 2 轮归档恒 5 份。
        for fail_at in range(1, 7):
            with self.subTest(fail_at=fail_at):
                self.tearDown()
                self.setUp()
                self.la.QUARANTINE_KEEP_ARCHIVES = 5
                self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
                for idx in range(1, 6):
                    self.archive(idx).write_bytes(
                        self.qline(idx + 1, f"a{idx}".encode()))
                self.store.write_bytes(b"{new-bad\n")
                before = self.store.read_bytes()
                if fail_at == 1:
                    def hit(dst):
                        return ".dropping-" in str(dst)
                else:
                    suffix = f".{7 - fail_at}"
                    def hit(dst, suffix=suffix):
                        return str(dst).endswith(
                            "quarantine.jsonl" + suffix)
                real_rename = self.la.os.rename
                failures = {"left": 2}     # 同点连败两次

                def flaky_rename(src, dst):
                    if failures["left"] and hit(dst):
                        failures["left"] -= 1
                        raise OSError("模拟 rename 失败")
                    return real_rename(src, dst)

                self.la.os.rename = flaky_rename
                try:
                    for _ in range(2):
                        with self.assertRaises(self.la.Reject):
                            self.load()
                        self.assertEqual(
                            self.store.read_bytes(), before,
                            "失败时主文件逐字不动")
                    _good, detail, total = self.load()
                finally:
                    self.la.os.rename = real_rename
                self.assertEqual((len(detail), total), (1, 7))
                self.assertEqual(self.archive_indices(), [1, 2, 3, 4, 5])
                self.assertEqual(
                    [self.raw_of(self.archive(i)) for i in range(1, 6)],
                    [b"cur", b"a1", b"a2", b"a3", b"a4"],
                    "不多淘汰一代、无空洞")
                current = self.docs(self.sidecar)
                self.assertEqual(current[0]["dropped_cumulative"], 1)
                self.assertEqual(
                    base64.b64decode(current[1]["raw_b64"]), b"{new-bad")
                self.assertEqual(self.residue(), [], "无 holding/tmp/intent 残留")
                for round_no, want_total in ((1, 8), (2, 9)):
                    with open(self.sidecar, "ab") as fh:
                        fh.write(self.qline(20 + round_no,
                                            f"fill{round_no}".encode(),
                                            pad=400))
                    _good, _detail, total = self.load()
                    self.assertEqual(total, want_total)
                    self.assertEqual(self.archive_indices(),
                                     [1, 2, 3, 4, 5],
                                     "连转归档恒 5 份")
                    self.assertEqual(self.residue(), [])

    def test_marker_replace_failure_resumes_intent(self):
        # marker 落位失败：intent 保留，重试续跑补 marker，
        # holding 合并累计不双计（C2 总数口径不回归）。
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        self.archive(2).write_bytes(self.qline(3, b"a2"))
        self.store.write_bytes(b"{new-bad\n")
        before = self.store.read_bytes()
        real_replace = self.la.os.replace
        failures = {"left": 1}

        def flaky_replace(src, dst):
            if failures["left"] and str(dst) == str(self.sidecar):
                failures["left"] -= 1
                raise OSError("模拟 marker 落位失败")
            return real_replace(src, dst)

        self.la.os.replace = flaky_replace
        try:
            with self.assertRaises(self.la.Reject):
                self.load()
        finally:
            self.la.os.replace = real_replace
        self.assertEqual(self.store.read_bytes(), before)
        intent = self.root / "alarms.jsonl.quarantine.jsonl.rotate-intent"
        self.assertTrue(intent.exists(), "失败后 intent 保留供续跑")
        _good, detail, total = self.load()
        self.assertEqual((len(detail), total), (1, 4))
        self.assertEqual([self.raw_of(self.archive(i)) for i in (1, 2)],
                         [b"cur", b"a1"])
        self.assertEqual(self.docs(self.sidecar)[0]["dropped_cumulative"], 1)
        self.assertEqual(self.residue(), [])
        with open(self.sidecar, "ab") as fh:
            fh.write(self.qline(9, b"fill", pad=400))
        _good, _detail, total = self.load()
        self.assertEqual(total, 5, "填满再轮转总数不回退不双计")
        self.assertEqual(self.residue(), [])

    def test_legacy_uncounted_holding_merges_next_rotation(self):
        # 无 intent 的未计 holding（旧版崩溃残留，C2 口径）：
        # 下轮轮转与淘汰归档一并并入累计，总数不变。
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        self.archive(2).write_bytes(self.qline(3, b"a2"))
        (self.root / "alarms.jsonl.quarantine.jsonl.dropping-orphan"
         ).write_bytes(self.qline(4, b"orphan"))
        self.store.write_bytes(b"")
        _good, detail, total = self.load()
        self.assertEqual((detail, total), ([], 4))
        self.assertEqual(self.docs(self.sidecar)[0]["dropped_cumulative"], 2,
                         "淘汰 .2 与未计 holding 各 1 条并入累计")
        self.assertEqual([self.raw_of(self.archive(i)) for i in (1, 2)],
                         [b"cur", b"a1"])
        self.assertEqual(self.residue(), [])

    def test_noncanonical_archive_suffix_ignored_deterministic(self):
        # 返工条件三：.01/.0/unicode digit 与 .1 并存只计规范
        # 文件，多次 load 结果确定一致，不静默吞规范归档。
        self.sidecar.write_bytes(self.qline(1, b"cur"))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        (self.root / "alarms.jsonl.quarantine.jsonl.01").write_bytes(
            self.qline(3, b"x1") + self.qline(4, b"x2"))
        (self.root / "alarms.jsonl.quarantine.jsonl.0").write_bytes(
            self.qline(5, b"x0"))
        (self.root / "alarms.jsonl.quarantine.jsonl.\u00b2").write_bytes(
            self.qline(6, b"x9"))
        self.store.write_bytes(b"")
        for _ in range(2):
            _good, detail, total = self.load()
            self.assertEqual((detail, total), ([], 2),
                             "只计当前+.1 规范文件")

    def test_over_keep_archive_still_dropped_on_rotation(self):
        # 超 keep 序号（.6）轮转淘汰口径不回归。
        self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
        self.archive(1).write_bytes(self.qline(2, b"a1"))
        self.archive(2).write_bytes(self.qline(3, b"a2"))
        self.archive(6).write_bytes(self.qline(4, b"a6"))
        self.store.write_bytes(b"")
        _good, _detail, total = self.load()
        self.assertEqual(total, 4, "淘汰不回退总数")
        self.assertEqual(self.docs(self.sidecar)[0]["dropped_cumulative"], 2)
        self.assertEqual(self.archive_indices(), [1, 2])
        self.assertEqual(self.residue(), [])

    def write_intent(self, moves, tokens=(), keep=5, cumulative=1):
        intent = self.root / "alarms.jsonl.quarantine.jsonl.rotate-intent"
        intent.write_text(json.dumps({
            "schema": "learning-alarm-quarantine-rotation-intent/v1",
            "source_file": "alarms.jsonl", "rotation_token": "rottok",
            "moves": moves, "dropped_cumulative": cumulative,
            "dropped_tokens": list(tokens), "rotated_at": T0,
            "keep_archives": keep, "rotate_bytes": 400},
            ensure_ascii=False) + "\n", encoding="utf-8")
        return intent

    def test_semantically_impossible_intent_rejected_no_loss(self):
        # 复核 conditional 三例：形状合法但语义不可能的 intent
        # 不得静默覆盖当前 sidecar 丢 cur 条目——空 moves、缺
        # current move、完整计划+假 holding 预置（目标槽位全
        # 被占、续跑点误判全部完成，落 marker 前断言当前仍在
        # 兜底）均 Reject，主文件与当前 sidecar 逐字不动、
        # intent 保留。
        complete = [[".5", ".dropping-tokx"], [".4", ".5"],
                    [".3", ".4"], [".2", ".3"], [".1", ".2"],
                    ["", ".1"]]
        cases = [("empty-moves", [], [], False),
                 ("missing-current", [[".5", ".dropping-tokx"]],
                  ["tokx"], False),
                 ("fake-holding", complete, ["tokx"], True)]
        for name, moves, tokens, fake_holding in cases:
            with self.subTest(case=name):
                self.tearDown()
                self.setUp()
                self.la.QUARANTINE_KEEP_ARCHIVES = 5
                self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
                for idx in range(1, 6):
                    self.archive(idx).write_bytes(
                        self.qline(idx + 1, f"a{idx}".encode()))
                self.store.write_bytes(b"{new-bad\n")
                holding = (self.root
                           / "alarms.jsonl.quarantine.jsonl.dropping-tokx")
                if fake_holding:
                    holding.write_bytes(self.qline(99, b"fake"))
                intent = self.write_intent(moves, tokens)
                before_main = self.store.read_bytes()
                before_current = self.sidecar.read_bytes()
                before_intent = intent.read_bytes()
                before_holding = holding.read_bytes() \
                    if holding.exists() else None
                with self.assertRaises(self.la.Reject):
                    self.load()
                self.assertEqual(self.store.read_bytes(), before_main,
                                 "Reject 主文件逐字不动")
                self.assertEqual(self.sidecar.read_bytes(), before_current,
                                 "当前 sidecar 逐字不动、cur 条目不丢")
                self.assertTrue(intent.exists(), "intent 保留等人工处置")
                self.assertEqual(intent.read_bytes(), before_intent)
                if before_holding is not None:
                    self.assertEqual(holding.read_bytes(), before_holding)

    def test_implausible_intent_variants_rejected(self):
        # 计划合理性其余规则：current 目标与 keep 不一致、
        # keep=0 有 shift、归档目标非 .N+1、holding 作源、
        # holding 目标 token 不在 dropped_tokens，均 Reject
        # 且主文件/当前 sidecar 不动。
        cases = [
            ("current-dst-not-1", [["", ".2"]], [], 5),
            ("keep0-current-to-archive", [["", ".1"]], [], 0),
            ("keep0-shift", [[".1", ".2"], ["", ".dropping-tokx"]],
             ["tokx"], 0),
            ("archive-dst-not-next", [[".2", ".4"], ["", ".1"]], [], 5),
            ("holding-as-source",
             [[".dropping-tokx", ".1"], ["", ".dropping-toky"]],
             ["toky"], 5),
            ("holding-token-not-dropped",
             [[".5", ".dropping-tokx"], ["", ".1"]], [], 5),
        ]
        for name, moves, tokens, keep in cases:
            with self.subTest(case=name):
                self.tearDown()
                self.setUp()
                self.sidecar.write_bytes(self.qline(1, b"cur", pad=400))
                self.store.write_bytes(b"{new-bad\n")
                intent = self.write_intent(moves, tokens, keep=keep)
                before_main = self.store.read_bytes()
                before_current = self.sidecar.read_bytes()
                with self.assertRaises(self.la.Reject):
                    self.load()
                self.assertEqual(self.store.read_bytes(), before_main)
                self.assertEqual(self.sidecar.read_bytes(), before_current)
                self.assertTrue(intent.exists(), "intent 保留")

    def test_summary_markdown_quarantine_wording(self):
        # 返工条件二：文案提归档+淘汰累计，不无条件称原文
        # 完整保留。
        md = self.la.summary_markdown(
            [], self.la.parse_time(T0), self.root / "alarm-outbox.jsonl",
            quarantine_total=3)
        self.assertIn("归档", md)
        self.assertIn("已淘汰累计", md)
        self.assertIn("淘汰条目仅计入", md)
        self.assertNotIn("原文 raw_b64 完整保留", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
