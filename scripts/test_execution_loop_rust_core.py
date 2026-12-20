#!/usr/bin/env python3
"""rust_core Rust 单判定调用簇特征化测试（外审修复18 第十一刀，拆前先立测试网）。

簇：PREPARE_RUST_TIMEOUT_SEC、REFILL_RUST_TIMEOUT_SEC、_rust_core_call、
_rust_prepare_check_coded、_rust_prepare_check、_prepare_single、
_prepare_check_note、_guard_message、_rust_refill_check。
依赖仅已切模块（prepare_facts 的 _strip_private_facts/_prepare_decide/
_guard_decide、refill_facts 的 _refill_skip_detail）+stdlib，REPO 按
本文件位置推导（同 claim_decide/transition 口径），不读原文件可变
全局、无账本写路径（只调 console-core 子进程单判定，fail-closed）。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须全绿）。
夹具为临时目录里的假 console-core 脚本（CONSOLE_CORE_BIN 指向它），
不调真 Rust 二进制、不读生产账本、不靠 monkeypatch 簇内互调。
跑法：python3 scripts/test_execution_loop_rust_core.py"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

FAKE_BIN = r'''#!/usr/bin/env python3
import json, sys, time
payload = sys.stdin.read()
try:
    facts = json.loads(payload)
except Exception:
    facts = {}
mode = facts.get("mode", "")
if mode == "sleep":
    time.sleep(3)
    print(json.dumps({"ok": True}))
elif mode == "bad_json":
    print("not-json{")
elif mode == "missing_ok":
    print(json.dumps({"ok": "yes"}))
elif mode == "echo":
    print(json.dumps({"ok": True, "argv": sys.argv[1:],
                      "received": facts}))
elif mode == "ok_proceed":
    print(json.dumps({"ok": True, "outcome": "proceed"}))
elif mode == "ok_idempotent":
    print(json.dumps({"ok": True, "outcome": "idempotent"}))
elif mode == "ok_unknown_outcome":
    print(json.dumps({"ok": True, "outcome": "whatever"}))
elif mode == "reject_coded":
    print(json.dumps({"ok": False, "code": "c" * 100,
                      "precheckCodes": ["a" * 100, "b_code"],
                      "precheckMessages": ["m" * 600]}))
    sys.exit(1)
elif mode == "reject_no_lists":
    print(json.dumps({"ok": False, "code": "plain_reject",
                      "precheckCodes": "nope", "precheckMessages": 7}))
    sys.exit(1)
elif mode == "reject_no_code":
    print(json.dumps({"ok": False}))
    sys.exit(1)
elif mode == "contradict":
    print(json.dumps({"ok": True, "outcome": "proceed"}))
    sys.exit(1)
elif mode == "refill_ok":
    print(json.dumps({
        "ok": True, "gap": 2.9, "want": 3, "dailyLeft": 1.7,
        "recommend": ["A", "B"],
        "skipped": [
            {"id": "S1", "code": "dependency_unmet",
             "precheckCodes": ["x" * 100, 5, "y_code"],
             "precheckMessages": ["n" * 600],
             "detail": {"unmet": ["D1", 9, "D2"], "other": 1}},
            {"id": "S2", "code": "z" * 100},
        ]}))
elif mode == "refill_no_daily":
    print(json.dumps({"ok": True, "gap": 0, "want": 0,
                      "recommend": [], "skipped": []}))
elif mode == "refill_bad_skipped":
    print(json.dumps({"ok": True, "gap": 1, "want": 1,
                      "recommend": [], "skipped": [{"id": "S1"}]}))
elif mode == "refill_bad_recommend":
    print(json.dumps({"ok": True, "gap": 1, "want": 1,
                      "recommend": [1], "skipped": []}))
else:
    print(json.dumps({"ok": True}))
'''

ENV_KEYS = ("CONSOLE_CORE_BIN", "PREPARE_RUST_CHECK", "REFILL_RUST_CHECK",
            "CUSTOM_RUST_CHECK")


class RustCoreCase(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self.tmp.name) / "console-core"
        self.bin.write_text(FAKE_BIN, encoding="utf-8")
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IXUSR)
        os.environ["CONSOLE_CORE_BIN"] = str(self.bin)
        for k in ENV_KEYS[1:]:
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()


class TestConstants(RustCoreCase):
    def test_timeout_values(self):
        self.assertEqual(el.PREPARE_RUST_TIMEOUT_SEC, 5)
        self.assertEqual(el.REFILL_RUST_TIMEOUT_SEC, 5)


class TestRustCoreCall(RustCoreCase):
    def test_disabled_short_circuits_even_without_binary(self):
        os.environ["CUSTOM_RUST_CHECK"] = "0"
        os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
        self.assertEqual(
            el._rust_core_call("prepare-check", {}, "CUSTOM_RUST_CHECK", 5),
            ("disabled", None))

    def test_echo_strips_private_and_passes_argv(self):
        proc, out = el._rust_core_call(
            "prepare-check",
            {"mode": "echo", "_secret": "x", "nested": {"_a": 1, "b": 2},
             "lst": [{"_c": 3, "d": 4}]},
            "CUSTOM_RUST_CHECK", 5)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out["argv"], ["prepare-check", "--stdin"])
        self.assertEqual(out["received"],
                         {"mode": "echo", "nested": {"b": 2},
                          "lst": [{"d": 4}]})

    def test_missing_binary_fail_closed(self):
        os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
        with self.assertRaises(ValueError) as cm:
            el._rust_core_call("prepare-check", {}, "CUSTOM_RUST_CHECK", 5)
        msg = str(cm.exception)
        self.assertIn("二进制缺失/不可执行", msg)
        self.assertIn("fail-closed", msg)
        self.assertIn("CUSTOM_RUST_CHECK=0", msg)

    def test_timeout_fail_closed(self):
        with self.assertRaises(ValueError) as cm:
            el._rust_core_call("prepare-check", {"mode": "sleep"},
                               "CUSTOM_RUST_CHECK", 0.2)
        self.assertIn("子进程超时 0.2s", str(cm.exception))

    def test_bad_json_fail_closed(self):
        with self.assertRaises(ValueError) as cm:
            el._rust_core_call("prepare-check", {"mode": "bad_json"},
                               "CUSTOM_RUST_CHECK", 5)
        self.assertIn("输出畸形非 JSON（rc=0）", str(cm.exception))

    def test_missing_ok_bool_fail_closed(self):
        with self.assertRaises(ValueError) as cm:
            el._rust_core_call("prepare-check", {"mode": "missing_ok"},
                               "CUSTOM_RUST_CHECK", 5)
        self.assertIn("输出畸形缺 ok 布尔（rc=0）", str(cm.exception))

    def test_serialization_failure_fail_closed(self):
        with self.assertRaises(ValueError) as cm:
            el._rust_core_call("prepare-check", {"x": object()},
                               "CUSTOM_RUST_CHECK", 5)
        self.assertIn("事实序列化异常 TypeError", str(cm.exception))


class TestPrepareCheck(RustCoreCase):
    def test_disabled(self):
        os.environ["PREPARE_RUST_CHECK"] = "0"
        self.assertEqual(el._rust_prepare_check_coded({}),
                         ("disabled", None, None, []))
        self.assertEqual(el._rust_prepare_check({}),
                         ("disabled", None, None, []))

    def test_proceed_and_idempotent(self):
        self.assertEqual(el._rust_prepare_check_coded({"mode": "ok_proceed"}),
                         ("ok", "proceed", "proceed", []))
        self.assertEqual(
            el._rust_prepare_check_coded({"mode": "ok_idempotent"}),
            ("ok", "idempotent", "idempotent", []))

    def test_reject_coded_truncates_and_fills_message(self):
        check, outcome, code, coded = el._rust_prepare_check_coded(
            {"mode": "reject_coded"})
        self.assertEqual((check, outcome), ("rejected", "reject"))
        self.assertEqual(code, "c" * 64)
        self.assertEqual(coded, [("a" * 64, "m" * 500),
                                 ("b_code", "b_code")])

    def test_reject_without_lists(self):
        self.assertEqual(el._rust_prepare_check_coded(
            {"mode": "reject_no_lists"}),
            ("rejected", "reject", "plain_reject", []))

    def test_compat_signature_drops_messages(self):
        self.assertEqual(el._rust_prepare_check({"mode": "reject_coded"}),
                         ("rejected", "reject", "c" * 64,
                          ["a" * 64, "b_code"]))

    def test_contradiction_fail_closed(self):
        for mode in ("contradict", "ok_unknown_outcome", "reject_no_code"):
            with self.assertRaises(ValueError) as cm:
                el._rust_prepare_check_coded({"mode": mode})
            self.assertIn("输出与退出码矛盾", str(cm.exception))
            self.assertIn("PREPARE_RUST_CHECK=0", str(cm.exception))


class TestPrepareSingle(RustCoreCase):
    def test_rust_proceed(self):
        self.assertEqual(el._prepare_single({"mode": "ok_proceed"}),
                         ("proceed", "proceed", [], "ok", ""))

    def test_rust_reject_still_reports_ok_check(self):
        outcome, code, coded, check, drift = el._prepare_single(
            {"mode": "reject_no_lists"})
        self.assertEqual((outcome, code, coded, check, drift),
                         ("reject", "plain_reject", [], "ok", ""))

    def test_disabled_falls_back_to_python_decide(self):
        os.environ["PREPARE_RUST_CHECK"] = "0"
        self.assertEqual(
            el._prepare_single({"item": {"status": "在跑"}}),
            ("reject", "status_not_preparable", [], "disabled", ""))


class TestNotesAndGuard(RustCoreCase):
    def test_prepare_check_note(self):
        self.assertEqual(el._prepare_check_note("ok"),
                         "prepare判定=rust单判定")
        for other in ("disabled", "rejected", None):
            self.assertIn("降级非等价", el._prepare_check_note(other))

    def _guard_facts(self, **guard):
        base = {"dailySpawnLimit": None, "hardCap": 50, "killOn": False,
                "_killPath": "/tmp/x.kill", "spawnedToday": 0}
        base.update(guard)
        return {"guard": base}

    def test_guard_message_kill_switch(self):
        self.assertIn("kill switch 生效（/tmp/x.kill 存在）",
                      el._guard_message(self._guard_facts(killOn=True)))

    def test_guard_message_daily_full(self):
        self.assertIn("单日 spawn 上限已满：今日已派 3 ≥ 上限 3",
                      el._guard_message(self._guard_facts(
                          dailySpawnLimit=3, spawnedToday=3)))

    def test_guard_message_fallback(self):
        self.assertEqual(
            el._guard_message(self._guard_facts()),
            "guard 护栏拦截（kill switch/单日上限），不注入不过闸不派")


class TestRefillCheck(RustCoreCase):
    def test_disabled(self):
        os.environ["REFILL_RUST_CHECK"] = "0"
        self.assertEqual(el._rust_refill_check({}), ("disabled", None))

    def test_ok_shape_truncation_and_detail(self):
        check, out = el._rust_refill_check({"mode": "refill_ok"})
        self.assertEqual(check, "ok")
        self.assertEqual(out["gap"], 2)
        self.assertEqual(out["want"], 3)
        self.assertEqual(out["daily_left"], 1)
        self.assertEqual(out["recommend"], ["A", "B"])
        s1, s2 = out["skipped"]
        self.assertEqual(s1["precheck_codes"], ["x" * 64, "y_code"])
        self.assertEqual(s1["precheck_coded"],
                         [("x" * 64, "n" * 500), ("y_code", "y_code")])
        self.assertEqual(s1["detail"], {"unmet": ["D1", "D2"]})
        self.assertEqual(s2["code"], "z" * 64)
        self.assertEqual(s2["precheck_coded"], [])
        self.assertEqual(s2["detail"], {})

    def test_no_daily_left_is_none(self):
        check, out = el._rust_refill_check({"mode": "refill_no_daily"})
        self.assertEqual(check, "ok")
        self.assertIsNone(out["daily_left"])

    def test_malformed_fail_closed(self):
        for mode in ("refill_bad_skipped", "refill_bad_recommend",
                     "contradict"):
            with self.assertRaises(ValueError) as cm:
                el._rust_refill_check({"mode": mode})
            self.assertIn("输出畸形", str(cm.exception))
            self.assertIn("REFILL_RUST_CHECK=0", str(cm.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
