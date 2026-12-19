#!/usr/bin/env python3
"""learning_alarms.py 隔离测试：python3 scripts/test_learning_alarms.py

全在临时目录跑（--store/--outbox 指向隔离区），不碰生产告警区。
覆盖：校验拦截/收件分工/空缺直达/指纹去重/解决重开/ack/逾期升级/
汇总卡一张+outbox 未真投递/summary 同刻重跑幂等（同 id 同指纹不重复
追加、内容变才新条）/并发去重/写侧隔离迁移（审查修复4：形状坏行
隔离 sidecar raw_b64 逐字保留+去重重跑不重复、语义坏仍整文件
Reject 不隔离、summary 隔离总数提醒同刻幂等、sidecar 写失败主
文件不动、严格只读版不变）/默认路径口径/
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
        tampered = dict(good, markdown="# 被改过的卡\n")
        expect_reject((json.dumps(tampered, ensure_ascii=False)
                       + "\n").encode(), "复算不符")
        contra = dict(good, delivered=True)  # status 仍 not_delivered
        expect_reject((json.dumps(contra, ensure_ascii=False)
                       + "\n").encode(), "自相矛盾")
        no_md = {k: v for k, v in good.items() if k != "markdown"}
        self.outbox.write_text(json.dumps(no_md, ensure_ascii=False)
                               + "\n", encoding="utf-8")
        code, out, _, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertEqual([q["reason"] for q in out["quarantined"]],
                         ["missing_fields"], "缺 markdown 属形状坏行隔离")
        dup = (json.dumps(good, ensure_ascii=False) + "\n") * 2
        expect_reject(dup.encode(), "id 重复")
        fake_done = dict(good, delivered=True,
                         delivery_status="delivered")  # 缺时刻/证据
        expect_reject((json.dumps(fake_done, ensure_ascii=False)
                       + "\n").encode(), "缺 delivered_at")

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

    def test_semantic_corrupt_rejected_not_quarantined(self):
        self.emit()
        self.summary()
        good = self.outbox_entries()[0]
        sidecar = self.root / "alarm-outbox.jsonl.quarantine.jsonl"
        # 指纹不符 + 形状坏行并存：语义坏整文件 Reject，
        # 形状坏行亦不隔离、主文件逐字不动、无 sidecar
        tampered = dict(good, markdown="# 被改过的卡\n")
        raw = (json.dumps(tampered, ensure_ascii=False) + "\n"
               ).encode() + b"{bad json\n"
        self.outbox.write_bytes(raw)
        code, _out, _stdout, err = self.deliver()
        self.assertEqual(code, 1)
        self.assertIn("复算不符", err)
        self.assertIn("不隔离", err)
        self.assertEqual(self.outbox.read_bytes(), raw)
        self.assertFalse(sidecar.exists())
        # id 重复同口径
        dup = (json.dumps(good, ensure_ascii=False) + "\n").encode() * 2
        self.outbox.write_bytes(dup)
        code, _out, _stdout, err = self.deliver()
        self.assertEqual(code, 1)
        self.assertIn("id 重复", err)
        self.assertEqual(self.outbox.read_bytes(), dup)
        self.assertFalse(sidecar.exists())
        # delivered/status 矛盾同口径
        contra = dict(good, delivered=True)
        raw = (json.dumps(contra, ensure_ascii=False) + "\n").encode()
        self.outbox.write_bytes(raw)
        code, _out, _stdout, err = self.deliver()
        self.assertEqual(code, 1)
        self.assertIn("自相矛盾", err)
        self.assertEqual(self.outbox.read_bytes(), raw)
        self.assertFalse(sidecar.exists())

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
