#!/usr/bin/env python3
"""test_rollover.py — 带交接说明迁移的自测 (2026-12-17 工部接力, 机制二).

覆盖汲取方案 A2 的三条铁律与红线:
  铁律1 同会话单飞 + 终态防洗回 (人处置后同一证据不得重开 pending);
  铁律2 说明空/缺节必拒;
  铁律3 任一步失败源会话 untouched 且明标到达阶段;
  红线   未批准不注入 (切换是人定的)。
另测: 触发源 quota-hit/replaced 稳定 ref 去重、size 并入在途轮、
     新证据另起 round=2 带 prevDecision、注入幂等 (原地更新不叠加)。
跑: python3 -m unittest test_rollover -v  (在 backend/orca 目录下)
"""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import rollover

_PATCHED = ("HITS_F", "BOTQUOTA_F", "SESSIONS_F", "CONTEXT_F", "STATE_F", "LIVE_F",
            "LOG_F", "HANDOFF_DIR", "LOCK_F", "BOTS_DIR", "DATA")


def future_iso(hours=0):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def hit(hid, sid="s1", seat="太子", cwd=None, kind="usage_limit_reached"):
    return {"id": hid, "agent": "claude-code", "sessionId": sid, "seat": seat,
            "model": "glm-4.7", "cwd": cwd, "errorKind": kind, "errorText": "weekly limit",
            "firstSeenAt": future_iso(), "lastSeenAt": future_iso(),
            "switchHint": {"text": "席位已自动换绑到 minimax", "to": "minimax"}}


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="rv-data-"))
        self.bots = Path(tempfile.mkdtemp(prefix="rv-bots-"))
        bot = self.bots / "taizi"
        bot.mkdir()
        (bot / "BOT.md").write_text("# 太子（用户沟通）\n", encoding="utf-8")
        (bot / "MEMORY.md").write_text("# 太子 专业记忆\n\n既有内容\n", encoding="utf-8")
        self.bot = bot
        self._save = {n: getattr(rollover, n) for n in _PATCHED}
        rollover.DATA = self.data
        rollover.HITS_F = self.data / "quota-hit-live.json"
        rollover.BOTQUOTA_F = self.data / "bot-quota-live.json"
        rollover.SESSIONS_F = self.data / "sessions-live.json"
        rollover.CONTEXT_F = self.data / "context-live.json"
        rollover.STATE_F = self.data / "rollover-state.json"
        rollover.LIVE_F = self.data / "rollover-live.json"
        rollover.LOG_F = self.data / "rollover-log.jsonl"
        rollover.HANDOFF_DIR = self.data / "handoff"
        rollover.LOCK_F = self.data / ".rollover.lock"
        rollover.BOTS_DIR = self.bots
        self.seed(hits=[hit("claude-code:s1:e1")], alerts=[
            {"seat": "太子", "from": "glm", "to": "minimax", "reason": "周剩3%"}],
            sessions=[{"agent": "claude-code", "sessionId": "s1", "title": "活",
                       "cwd": str(self.bot), "model": "glm-4.7"}])

    def tearDown(self):
        for n, v in self._save.items():
            setattr(rollover, n, v)
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.bots, ignore_errors=True)

    def seed(self, hits=None, alerts=None, sessions=None, context=None, seats=None):
        if hits is not None:
            rollover.HITS_F.write_text(json.dumps({"hits": hits}, ensure_ascii=False))
        if alerts is not None or seats is not None:
            rollover.BOTQUOTA_F.write_text(json.dumps(
                {"checkedAt": "c1", "stale": False, "alerts": alerts or [],
                 "seats": seats or []}, ensure_ascii=False))
        if sessions is not None:
            rollover.SESSIONS_F.write_text(json.dumps({"sessions": sessions}, ensure_ascii=False))
        if context is not None:
            rollover.CONTEXT_F.write_text(json.dumps({"sessions": context}, ensure_ascii=False))

    def state(self):
        return rollover.load_state()

    def one(self):
        ps = [p for p in self.state()["proposals"]
              if p["status"] in rollover.ACTIVE_STATUSES]
        return ps[0] if ps else None

    # ---------- 铁律1: 单飞 + 终态防洗回 ----------

    def test_single_flight_and_no_duplicate_on_rescan(self):
        r1 = rollover.cycle()
        self.assertEqual(len(r1["created"]), 1)
        r2 = rollover.cycle()  # 同一批证据再扫: 只并, 不新建
        self.assertEqual(r2["created"], [])
        self.assertEqual(len(self.state()["proposals"]), 1)
        p = self.state()["proposals"][0]
        self.assertEqual(len([t for t in p["triggers"] if t["type"] == "quota-hit"]), 1)  # 同 ref 不叠加
        self.assertEqual(p["seat"], "太子")  # quota-hit 与 replaced 告警同会话: 只开一飞

    def test_rejected_is_not_washed_back(self):
        rollover.cycle()
        pid = self.state()["proposals"][0]["id"]
        rollover._decide(self.state(), pid, "rejected", "绽", "不迁")
        st = self.state()  # _decide 已落盘, 重读核实裁决真实在账
        self.assertEqual(rollover.find(st, pid)["status"], "rejected")
        r = rollover.cycle()
        self.assertEqual(r["created"], [])
        self.assertIn(pid, r["skippedStale"])  # 陈旧证据不得把人驳回洗回 pending
        self.assertEqual(rollover.find(self.state(), pid)["status"], "rejected")

    def test_injected_same_evidence_not_reopened_new_evidence_starts_round2(self):
        rollover.cycle()
        pid = self.state()["proposals"][0]["id"]
        rollover._decide(self.state(), pid, "approved", "绽")
        p = rollover.find(self.state(), pid)
        p["facts"] = rollover.session_facts("claude-code", "s1")
        note, origin = rollover.ensure_note(p)
        rollover.inject_note(self.bot, p, note, origin)
        st = self.state()
        st["proposals"][0]["status"] = "injected"
        rollover.save_state(st)
        r = rollover.cycle()  # 同一 hit id 残留台账: 跳过
        self.assertEqual(r["created"], [])
        self.assertIn(pid, r["skippedStale"])
        self.seed(hits=rollover.load_json(rollover.HITS_F, {}).get("hits", [])
                  + [hit("claude-code:s1:e2")])  # 迁移后又爆新命中: 合法新轮
        r2 = rollover.cycle()
        self.assertEqual(r2["created"], [pid])
        p2 = rollover.find(self.state(), pid)
        self.assertEqual(p2["round"], 2)
        self.assertEqual(p2["prevStatus"], "injected")

    # ---------- 红线: 未批准不注入 ----------

    def test_execute_requires_approval(self):
        rollover.cycle()
        pid = self.state()["proposals"][0]["id"]
        rc = self._cli("execute", "--id", pid)
        self.assertEqual(rc, 1)  # pending 直接 execute 被拒
        self.assertEqual(self.state()["proposals"][0]["status"], "pending")

    def _cli(self, *args):
        old = list(__import__("sys").argv)
        __import__("sys").argv = ["rollover.py", *args]
        try:
            return rollover.main()
        except SystemExit:
            return 1
        finally:
            __import__("sys").argv = old

    # ---------- 全流程: 提案→批准→注入档案, 源会话 untouched ----------

    def test_full_lifecycle_injects_and_keeps_source_untouched(self):
        rollover.cycle()
        pid = self.state()["proposals"][0]["id"]
        self.assertEqual(self._cli("approve", "--id", pid, "--by", "绽"), 0)
        self.assertEqual(self._cli("execute", "--id", pid, "--by", "绽"), 0)
        p = rollover.find(self.state(), pid)
        self.assertEqual(p["status"], "injected")
        self.assertTrue(p["sourceUntouched"])
        arch = self.bot / "handoffs" / f"{pid}.md"
        self.assertTrue(arch.exists())
        mem = (self.bot / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn(f"<!-- muse-handoff:{pid} -->", mem)
        self.assertIn("既有内容", mem)  # 只加块不毁旧文
        self.assertTrue((self.bot / ".handoff-backups").is_dir())
        live = json.loads(rollover.LIVE_F.read_text(encoding="utf-8"))
        self.assertEqual(live["counts"]["injected"], 1)
        # 同 id 块原地更新不叠加 (直接测注入幂等)
        note = arch.read_text(encoding="utf-8").split("-->\n", 1)[1]
        rollover.inject_note(self.bot, p, note, "session-written")
        mem2 = (self.bot / "MEMORY.md").read_text(encoding="utf-8")
        self.assertEqual(mem2.count(f"<!-- muse-handoff:{pid} -->"), 1)

    def test_execute_missing_bot_dir_fails_with_stage(self):
        # 隔离触发源 A: 清空席位告警, 免得 B 把合法席位并回同一提案
        self.seed(hits=[hit("claude-code:s1:e1", seat="不存在席位", cwd=None)], alerts=[])
        rollover.cycle()
        pid = self.state()["proposals"][0]["id"]
        self._cli("approve", "--id", pid)
        self.assertEqual(self._cli("execute", "--id", pid), 1)
        p = rollover.find(self.state(), pid)
        self.assertEqual(p["status"], "failed")
        self.assertTrue(p["sourceUntouched"])
        self.assertIn("无对应目录", p["lastError"])
        # 失败后同一证据不重开, 但 failed 可人工改判重试 (红线不破)
        r = rollover.cycle()
        self.assertIn(pid, r["skippedStale"])

    # ---------- 铁律2: 空/缺节说明必拒 ----------

    def test_note_validation(self):
        ok, _ = rollover.validate_note("")
        self.assertFalse(ok)
        ok, errs = rollover.validate_note("## 1. 现状\n短")
        self.assertFalse(ok)
        self.assertTrue(any("缺节" in e for e in errs))
        ok, errs = rollover.validate_note("## 1. 现状\n" + "甲" * 400)
        self.assertFalse(ok)  # 齐一节但缺三节
        self.seed()
        rollover.cycle()
        p = self.state()["proposals"][0]
        p["facts"] = rollover.session_facts("claude-code", "s1")
        note, origin = rollover.ensure_note(p)
        self.assertEqual(origin, "facts-snapshot")
        ok, errs = rollover.validate_note(note)
        self.assertTrue(ok, errs)

    def test_instruction_has_four_elements_and_wait_clause(self):
        rollover.cycle()
        ins = self.state()["proposals"][0]["instruction"]
        for frag in ("现状", "下一步", "仍有效的决定与规则", "路径/分支/主机", "后台子代理"):
            self.assertIn(frag, ins)

    # ---------- size 触发: 只并到在途轮, 不另开 ----------

    def test_size_merges_into_active_proposal(self):
        self.seed(hits=[], alerts=[], context=[{"agent": "claude-code", "sessionId": "s1",
                                     "overLine": True, "contextTokens": 190000,
                                     "usedPct": 95, "action": "await-approval",
                                     "lastActivityAt": "x"}])
        rollover.cycle()
        self.assertEqual(len(self.state()["proposals"]), 0)  # 无在途轮时 size 不开新卡 (纯过线归 context_guard)
        self.seed(hits=[hit("claude-code:s1:e9")])
        rollover.cycle()
        r = rollover.cycle()
        self.assertIn(self.state()["proposals"][0]["id"], r["merged"])
        kinds = {t["type"] for t in self.state()["proposals"][0]["triggers"]}
        self.assertIn("size", kinds)


class TestBotsMap(unittest.TestCase):
    def test_seat_lookup(self):
        import bots_map
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            a = root / "a"
            a.mkdir()
            (a / "BOT.md").write_text("# 星辰（研发）\n", encoding="utf-8")
            sm = bots_map.load_seat_map(root)
            self.assertEqual(set(sm), {"星辰"})  # 只认有一级 BOT.md 头行的目录
            self.assertEqual(bots_map.seat_for_cwd(str(a / "x" / "y"), sm)[0], "星辰")  # 子目录归属
            self.assertEqual(bots_map.seat_for_cwd(str(root), sm)[0], None)  # 落不到明标 None
            self.assertEqual(bots_map.seat_for_cwd(None, sm), (None, None))
            # 嵌套档案: 取最深归属 (深席位不被浅前缀抢走)
            deep = a / "sub"
            sm2 = {"星辰": a, "大地": deep}
            self.assertEqual(bots_map.seat_for_cwd(str(deep), sm2)[0], "大地")
            hint = bots_map.switch_hint({"stale": True, "seats": []}, "星辰")
            self.assertIn("陈旧", hint["text"])  # stale 不出换道结论


if __name__ == "__main__":
    unittest.main()
