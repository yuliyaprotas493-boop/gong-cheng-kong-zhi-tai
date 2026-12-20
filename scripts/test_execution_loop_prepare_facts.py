#!/usr/bin/env python3
"""prepare 事实/判定簇特征化测试（外审修复15 第八刀，拆前先立测试网）。

原定批次门簇因依赖原文件可变全局 _BATCH_GATE_SELFTEST_BYPASS 与未切
find_item 不干净，改选本簇：_claim_of/_strip_private_facts/_claim_facts/
_guard_facts/_guard_decide/_idempotent_facts/_prepare_claim_facts/
_prepare_item_facts/_shared_precheck_facts/_prepare_facts/_prepare_decide
及常量 CLAIM_STALE_SEC/DEFAULT_SEAT_BINDINGS。经 execution_loop 入口
导入，拆分前后同一口径（re-export 后仍须全绿）。夹具全用临时文件，
不读生产账本/quota-live/seat-bindings 真值作断言。
跑法：python3 scripts/test_execution_loop_prepare_facts.py"""
import hashlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

TZ8 = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=TZ8)
DAY = "2026-12-20"


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def base_facts(**over):
    facts = {
        "phase": "claim",
        "now": int(NOW.timestamp()),
        "nowUs": str(int(NOW.timestamp()) * 1_000_000),
        "item": {
            "status": "待派", "pendingApproval": False, "fields": [],
            "claim": {"tokenHash": None, "providedTokenHash": sha(""),
                      "expiresAt": None, "expiresAtUs": None},
            "owner": "", "reviewer": "", "ownerFamilyRaw": "",
            "reviewerFamilyRaw": "", "ownerChannelRaw": "",
            "reviewerChannelRaw": "",
        },
        "guard": {"killOn": False, "dailySpawnLimit": 50,
                  "spawnedToday": 0, "hardCap": 50, "_killPath": "/tmp/k"},
        "quota": {"state": "missing"},
        "_quota_meta": {"source": "/tmp/q.json", "error_type": None},
        "bindings": None, "_bindings_meta": None,
        "idempotent": {"force": False, "dispatchable": False,
                       "taskPathSame": False, "seatsSame": False,
                       "preparedToday": False, "fingerprintSame": False},
        "prepareClaim": {"hasToken": False, "ageSec": None},
    }
    facts.update(over)
    return facts


class ConstantsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(el.CLAIM_STALE_SEC, 600)
        p = el.DEFAULT_SEAT_BINDINGS
        self.assertEqual(p.name, "seat-bindings.json")
        self.assertEqual(p.parent.name, "data")
        self.assertEqual(p.parent.parent.name, "backend")


class ClaimOfStripTest(unittest.TestCase):
    def test_claim_of(self):
        self.assertEqual(el._claim_of({"准备中": {"token": "t"}}),
                         {"token": "t"})
        self.assertEqual(el._claim_of({"准备中": "x"}), {})
        self.assertEqual(el._claim_of({}), {})

    def test_strip_private(self):
        obj = {"a": 1, "_b": 2, "c": [{"_d": 3, "e": 4}, 5],
               "f": {"_g": {"h": 6}}}
        self.assertEqual(el._strip_private_facts(obj),
                         {"a": 1, "c": [{"e": 4}, 5], "f": {}})
        self.assertEqual(el._strip_private_facts("x"), "x")
        self.assertEqual(el._strip_private_facts(None), None)
        # tuple 不是 list，原样透传（现行为锁定）
        self.assertEqual(el._strip_private_facts(({"_a": 1},)),
                         ({"_a": 1},))


class ClaimFactsTest(unittest.TestCase):
    def test_no_claim(self):
        f = el._claim_facts({}, NOW)
        self.assertIsNone(f["tokenHash"])
        self.assertEqual(f["providedTokenHash"], sha(""))
        self.assertIsNone(f["expiresAt"])
        self.assertIsNone(f["expiresAtUs"])

    def test_with_claim(self):
        exp = "2026-12-20T12:10:00+08:00"
        item = {"领取": {"token_hash": sha("tok"), "expires_at": exp,
                         "holder": "w1"}}
        f = el._claim_facts(item, NOW, "tok")
        self.assertEqual(f["tokenHash"], sha("tok"))
        self.assertEqual(f["providedTokenHash"], sha("tok"))
        self.assertEqual(f["expiresAt"],
                         int(datetime(2026, 12, 20, 12, 10,
                                      tzinfo=TZ8).timestamp()))
        self.assertEqual(int(f["expiresAtUs"]), f["expiresAt"] * 1_000_000)
        self.assertEqual(f["_holder"], "w1")
        self.assertEqual(f["_expiresAtRaw"], exp)

    def test_bad_token_hash(self):
        for bad in ("", 123, None):
            f = el._claim_facts({"领取": {"token_hash": bad}}, NOW)
            self.assertIsNone(f["tokenHash"])


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"
        self.kill = self.dir / "kill"

    def test_guard_facts_no_kill(self):
        doc = {"meta": {"daily_spawn": {DAY: 7}}}
        f = el._guard_facts(self.ledger, doc, NOW, kill_switch=self.kill)
        self.assertFalse(f["killOn"])
        self.assertEqual(f["spawnedToday"], 7)
        self.assertEqual(f["dailySpawnLimit"], el.DAILY_SPAWN_HARD_CAP)
        self.assertEqual(f["hardCap"], el.DAILY_SPAWN_HARD_CAP)
        self.assertEqual(f["_killPath"], str(self.kill))

    def test_guard_facts_kill_and_limit_none(self):
        self.kill.write_text("x")
        f = el._guard_facts(self.ledger, None, NOW, kill_switch=self.kill,
                            daily_spawn_limit=None)
        self.assertTrue(f["killOn"])
        self.assertIsNone(f["dailySpawnLimit"])
        self.assertEqual(f["spawnedToday"], 0)

    def test_guard_facts_malformed_daily_fail_closed(self):
        doc = {"meta": {"daily_spawn": {DAY: "很多"}}}
        with self.assertRaises(ValueError):
            el._guard_facts(self.ledger, doc, NOW, kill_switch=self.kill)

    def test_guard_decide_order_and_pass(self):
        g = {"killOn": True, "dailySpawnLimit": 999, "spawnedToday": 999,
             "hardCap": 50, "_killPath": "/tmp/k"}
        self.assertEqual(el._guard_decide(g)[0],
                         "daily_limit_over_hard_cap")
        g["dailySpawnLimit"] = 50
        self.assertEqual(el._guard_decide(g)[0], "kill_switch_on")
        g["killOn"] = False
        g["spawnedToday"] = 50
        self.assertEqual(el._guard_decide(g)[0], "daily_spawn_full")
        g["spawnedToday"] = 49
        self.assertIsNone(el._guard_decide(g))
        g["dailySpawnLimit"] = None
        g["spawnedToday"] = 9999
        self.assertIsNone(el._guard_decide(g))


class IdempotentFactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.task = Path(self.tmp.name) / "task.md"
        self.task.write_text("任务书正文", encoding="utf-8")
        self.fp = hashlib.sha256(
            "任务书正文".encode("utf-8")).hexdigest()

    def item(self, **over):
        it = {"可派": True, "任务书": str(self.task),
              "准备席位": ["工部", "刑部"],
              "准备时刻": "2026-12-20T09:00:00+08:00",
              "任务书指纹": self.fp}
        it.update(over)
        return it

    def test_all_same(self):
        f = el._idempotent_facts(self.item(), str(self.task),
                                 ["工部", "刑部"], NOW)
        self.assertEqual(f, {"force": False, "dispatchable": True,
                             "taskPathSame": True, "seatsSame": True,
                             "preparedToday": True,
                             "fingerprintSame": True})

    def test_mismatches(self):
        f = el._idempotent_facts(
            self.item(准备席位=["工部"],
                      准备时刻="2026-12-19T09:00:00+08:00",
                      任务书指纹="0" * 64, 可派=False),
            str(self.task), ["工部", "刑部"], NOW, force=True)
        self.assertTrue(f["force"])
        self.assertFalse(f["dispatchable"])
        self.assertTrue(f["taskPathSame"])
        self.assertFalse(f["seatsSame"])
        self.assertFalse(f["preparedToday"])
        self.assertFalse(f["fingerprintSame"])

    def test_missing_task_file(self):
        f = el._idempotent_facts(self.item(), str(self.task) + ".nope",
                                 ["工部", "刑部"], NOW)
        self.assertFalse(f["taskPathSame"])
        self.assertFalse(f["fingerprintSame"])


class PrepareFactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.task = self.dir / "task.md"
        self.task.write_text("x", encoding="utf-8")

    def test_prepare_claim_facts(self):
        item = {"准备中": {"token": "t",
                           "at": "2026-12-20T11:55:00+08:00"}}
        f = el._prepare_claim_facts(item, NOW)
        self.assertTrue(f["hasToken"])
        self.assertEqual(f["ageSec"], 300)
        f2 = el._prepare_claim_facts({}, NOW)
        self.assertFalse(f2["hasToken"])
        self.assertIsNone(f2["ageSec"])
        f3 = el._prepare_claim_facts(
            {"准备中": {"token": "t", "at": "不是时间"}}, NOW)
        self.assertTrue(f3["hasToken"])
        self.assertIsNone(f3["ageSec"])

    def test_prepare_item_facts(self):
        item = {"状态": "待派", "待批准": True, "负责席": "工部",
                "审查席": "刑部", "负责家族": "甲", "审查家族": "乙"}
        f = el._prepare_item_facts(item, "tok")
        self.assertEqual(f["status"], "待派")
        self.assertTrue(f["pendingApproval"])
        self.assertEqual(f["owner"], "工部")
        self.assertEqual(f["reviewer"], "刑部")
        self.assertEqual(f["ownerFamilyRaw"], "甲")
        self.assertIn(["状态", "待派"], f["fields"])
        self.assertEqual(f["claim"]["providedTokenHash"], sha("tok"))

    def test_shared_precheck_missing_files(self):
        q, qm, b, bm = el._shared_precheck_facts(
            self.dir / "no-quota.json", None, NOW)
        self.assertEqual(q["state"], "missing")
        self.assertIsNone(b)
        self.assertIsNone(bm)
        q2, qm2, b2, bm2 = el._shared_precheck_facts(
            self.dir / "no-quota.json", self.dir / "no-bindings.json", NOW)
        self.assertIsNotNone(b2)
        self.assertIsNotNone(bm2)

    def test_prepare_facts_shared_injected(self):
        shared = ({"state": "ok"}, {"source": "q", "error_type": None},
                  None, None)
        item = {"状态": "待派"}
        f = el._prepare_facts("pre", item, {"meta": {}},
                              self.dir / "commitments.json",
                              str(self.task), ["工部"], NOW,
                              kill_switch=self.dir / "kill", shared=shared)
        self.assertEqual(f["phase"], "pre")
        self.assertEqual(f["now"], int(NOW.timestamp()))
        self.assertEqual(f["quota"], {"state": "ok"})
        self.assertEqual(f["quotaMeta"],
                         {"source": "q", "errorType": ""})
        self.assertIsNone(f["bindingsMeta"])
        self.assertEqual(f["item"]["status"], "待派")
        self.assertFalse(f["guard"]["killOn"])

    def test_prepare_facts_unshared_temp_paths(self):
        f = el._prepare_facts(
            "claim", {"状态": "阻塞"}, {}, self.dir / "commitments.json",
            str(self.task), [], NOW, kill_switch=self.dir / "kill",
            quota_live=self.dir / "no-quota.json",
            seat_bindings=self.dir / "no-bindings.json")
        self.assertEqual(f["quota"]["state"], "missing")
        self.assertIsNotNone(f["bindingsMeta"])


class PrepareDecideTest(unittest.TestCase):
    def test_proceed(self):
        self.assertEqual(el._prepare_decide(base_facts()),
                         ("proceed", "proceed", []))

    def test_status_not_preparable(self):
        f = base_facts()
        f["item"]["status"] = "在跑"
        self.assertEqual(el._prepare_decide(f)[1], "status_not_preparable")
        for ok in ("待派", "阻塞", "封驳返工"):
            f["item"]["status"] = ok
            self.assertEqual(el._prepare_decide(f)[0], "proceed")

    def test_paused(self):
        f = base_facts()
        f["item"]["fields"] = [["项目", "种种"]]
        self.assertEqual(el._prepare_decide(f), ("reject", "paused", []))

    def _claim(self, f, expires_offset, provided="tok"):
        exp = NOW + timedelta(seconds=expires_offset)
        f["item"]["claim"] = {
            "tokenHash": sha("tok"), "providedTokenHash": sha(provided),
            "expiresAt": int(exp.timestamp()),
            "expiresAtUs": str(int(exp.timestamp()) * 1_000_000)}

    def test_active_claim_token_mismatch_and_match(self):
        f = base_facts()
        self._claim(f, 600, provided="别人")
        self.assertEqual(el._prepare_decide(f)[1],
                         "claim_active_token_mismatch")
        self._claim(f, 600, provided="tok")
        self.assertEqual(el._prepare_decide(f)[0], "proceed")

    def test_expired_claim_both_phases(self):
        for phase in ("pre", "claim"):
            f = base_facts(phase=phase)
            self._claim(f, -1)
            self.assertEqual(el._prepare_decide(f)[1], "claim_expired")

    def test_pending_approval_and_guard(self):
        f = base_facts()
        f["item"]["pendingApproval"] = True
        self.assertEqual(el._prepare_decide(f)[1], "pending_approval")
        f = base_facts()
        f["guard"]["killOn"] = True
        self.assertEqual(el._prepare_decide(f)[1], "kill_switch_on")

    def test_pre_phase_family_quota_blocked(self):
        f = base_facts(phase="pre")
        outcome, code, coded = el._prepare_decide(f)
        self.assertEqual((outcome, code), ("reject", "family_quota_blocked"))
        self.assertTrue(coded)
        # claim 阶段不重跑预检：同 facts 放行
        f["phase"] = "claim"
        self.assertEqual(el._prepare_decide(f)[0], "proceed")

    def test_idempotent_and_force(self):
        f = base_facts()
        f["idempotent"] = {"force": False, "dispatchable": True,
                           "taskPathSame": True, "seatsSame": True,
                           "preparedToday": True, "fingerprintSame": True}
        self.assertEqual(el._prepare_decide(f),
                         ("idempotent", "idempotent", []))
        f["idempotent"]["force"] = True
        self.assertEqual(el._prepare_decide(f)[0], "proceed")
        f["idempotent"]["force"] = False
        f["item"]["status"] = "阻塞"
        self.assertEqual(el._prepare_decide(f)[0], "proceed")

    def test_prepare_in_progress_stale_boundary(self):
        f = base_facts()
        f["prepareClaim"] = {"hasToken": True, "ageSec": 600}
        self.assertEqual(el._prepare_decide(f)[1], "prepare_in_progress")
        f["prepareClaim"] = {"hasToken": True, "ageSec": 601}
        self.assertEqual(el._prepare_decide(f)[0], "proceed")
        f["prepareClaim"] = {"hasToken": True, "ageSec": None}
        self.assertEqual(el._prepare_decide(f)[0], "proceed")
        f["prepareClaim"] = {"hasToken": False, "ageSec": 0}
        self.assertEqual(el._prepare_decide(f)[0], "proceed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
