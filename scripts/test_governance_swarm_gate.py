#!/usr/bin/env python3
"""data_governance 僵尸/校验/熔断 + swarm + 减法闸门 + 编译器单测。"""
import gzip
import json
import pathlib
import sys
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import context_compiler as cc      # noqa: E402
import data_governance as dg       # noqa: E402
import subtraction_gate as sg      # noqa: E402
import swarm_board as sb           # noqa: E402


class TmpData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.old = (dg.DATA, dg.ARCHIVE, sb.DATA)
        dg.DATA, dg.ARCHIVE = root, root / "archive"
        sb.DATA = root

    def tearDown(self):
        dg.DATA, dg.ARCHIVE, sb.DATA = self.old
        self.tmp.cleanup()


class Governance(TmpData):
    def _workers(self, workers):
        (dg.DATA / "workers-live.json").write_text(
            json.dumps({"workers": workers}), encoding="utf-8")

    def test_zombie_expired_and_verified_archive(self):
        now = time.time()
        self._workers([
            {"id": "alive", "heartbeatAt": "2999-01-01T00:00:00+00:00"},
            {"id": "zombie", "startedAt": "2020-01-01T00:00:00+00:00"},
            {"id": "notime"}])
        out = dg.archive_workers(True, now=now)
        self.assertEqual(out["expired_zombies"], 1)
        self.assertTrue(out["archived"]["verified"])
        left = json.loads((dg.DATA / "workers-live.json")
                          .read_text())["workers"]
        self.assertEqual({w["id"] for w in left}, {"alive", "notime"})
        blob = dg.ARCHIVE / out["archived"]["archive"]
        dropped = json.loads(gzip.open(blob, "rb").read())
        self.assertEqual(dropped[0]["status"], "expired")

    def test_circuit_breaker(self):
        now = time.time()
        self._workers([{"id": f"z{i}",
                        "startedAt": "2020-01-01T00:00:00+00:00"}
                       for i in range(200)])
        out = dg.archive_workers(True, now=now)
        self.assertEqual(out["skipped"], "circuit-breaker-large-archive")
        out2 = dg.archive_workers(True, now=now, force_large=True)
        self.assertEqual(out2["expired_zombies"], 200)


class Swarm(TmpData):
    def test_owner_clash_monitor_destroy(self):
        self.assertTrue(sb.claim("a", ["src/App.tsx"])["ok"])
        self.assertFalse(sb.claim("b", ["src/App.tsx"])["ok"])
        self.assertTrue(sb.claim("b", ["src/x.ts"])["ok"])
        self.assertIsNone(sb.monitor(now=time.time()))
        far = time.time() + sb.STALL_SEC + 10
        self.assertIsNotNone(sb.monitor(now=far))
        self.assertTrue(sb.finish("a", "done")["ok"])
        self.assertTrue(sb.claim("c", ["src/App.tsx"])["ok"])


class Subtraction(unittest.TestCase):
    def test_growth_without_gain_rejected(self):
        old = {"text": "x" * 100, "holdout_pass": 8, "holdout_total": 10}
        new = {"text": "x" * 105, "holdout_pass": 8, "holdout_total": 10}
        self.assertFalse(sg.judge(old, new)["admit"])

    def test_shorter_equal_rate_admitted(self):
        old = {"text": "x" * 100, "holdout_pass": 8, "holdout_total": 10}
        new = {"text": "x" * 80, "holdout_pass": 8, "holdout_total": 10}
        self.assertTrue(sg.judge(old, new)["admit"])

    def test_regression_rejected(self):
        old = {"text": "x" * 100, "holdout_pass": 9, "holdout_total": 10}
        new = {"text": "x" * 50, "holdout_pass": 7, "holdout_total": 10}
        self.assertFalse(sg.judge(old, new)["admit"])


class Compiler(unittest.TestCase):
    def test_inject_budget(self):
        rules = [{"title": "铁律", "body": "真通" * 2000,
                  "tags": ["铁律", "工部", "src/"]}]
        out = cc.inject("工部", "src/App.tsx", rules=rules)
        self.assertLessEqual(len(out.encode()), cc.BUDGET)


if __name__ == "__main__":
    unittest.main()
