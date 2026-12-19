#!/usr/bin/env python3
"""领取判定簇特征化测试（外审修复12 第五刀，拆前先立测试网）。

锁定 execution_loop 独占领取判定现行为：字符串键值对提取（非字符串键
下字符串值不丢）、claim 参数校验边界、epoch 微秒整数运算、Python 原
判定拒绝序（暂停>未知>非待派>待批准>活跃租约）与 Rust claim-check
包装（disabled 回滚、事实 payload 形态、ok/rejected、缺二进制
fail-closed）。经 execution_loop 入口导入，拆分前后同一口径
（re-export 后仍须全绿）。不碰真账本：Rust 侧用临时假二进制。
跑法：python3 scripts/test_execution_loop_claim_decide.py"""
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


def _item(**kw):
    base = {"id": "T-1", "状态": "待派", "目标": "普通任务"}
    base.update(kw)
    return base


class StringPairsCase(unittest.TestCase):
    def test_dict_str_keys_and_values(self):
        self.assertEqual(list(el._string_pairs({"a": "x", "b": 3})),
                         [["a", "x"], ["b", ""]])

    def test_non_str_key_string_value_not_dropped(self):
        self.assertEqual(list(el._string_pairs({7: "v", ("k",): "w"})),
                         [["", "v"], ["", "w"]])

    def test_nested_list_tuple_dict(self):
        obj = {"a": ["x", {"b": "y"}, 5, ("z",)]}
        self.assertEqual(list(el._string_pairs(obj)),
                         [["a", ""], ["", "x"], ["b", "y"], ["", "z"]])

    def test_scalar_and_empty(self):
        self.assertEqual(list(el._string_pairs("x")), [])
        self.assertEqual(list(el._string_pairs(None)), [])
        self.assertEqual(list(el._string_pairs({})), [])


class ClaimParamsCase(unittest.TestCase):
    def test_constant(self):
        self.assertEqual(el.CLAIM_RUST_TIMEOUT_SEC, 5)

    def test_blank_holder_rejected(self):
        for holder in ("", "  ", None):
            self.assertIn("holder", el._claim_params_reject(holder, 900))

    def test_lease_bounds(self):
        self.assertIsNone(el._claim_params_reject("工部", 60))
        self.assertIsNone(el._claim_params_reject("工部", 3600))
        self.assertIsNone(el._claim_params_reject("工部", "900"))
        for bad in (59, 3601, 0, -1):
            self.assertIn("60–3600", el._claim_params_reject("工部", bad))

    def test_lease_malformed(self):
        for bad in (None, "abc", [900]):
            self.assertIn("非法", el._claim_params_reject("工部", bad))


class EpochUsCase(unittest.TestCase):
    def test_epoch_and_offsets(self):
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(el._epoch_us(epoch), 0)
        self.assertEqual(el._epoch_us(epoch + timedelta(seconds=1)),
                         1000000)
        self.assertEqual(el._epoch_us(epoch - timedelta(microseconds=1)),
                         -1)
        self.assertEqual(el._epoch_us(NOW),
                         int(NOW.timestamp()) * 1000000)


class ClaimRejectReasonCase(unittest.TestCase):
    def test_clean_pending_claimable(self):
        self.assertIsNone(el._claim_reject_reason(_item(), "T-1", NOW))

    def test_paused_first_even_if_unknown(self):
        item = _item(状态="未知", 项目="zhongzhong")
        self.assertIn("暂停项目不领取",
                      el._claim_reject_reason(item, "T-1", NOW))

    def test_unknown_not_redispatched(self):
        self.assertIn("未知不重派", el._claim_reject_reason(
            _item(状态="未知"), "T-1", NOW))

    def test_non_pending_rejected(self):
        for st in ("在跑", "待审", "完成", "阻塞", "封驳返工"):
            self.assertIn("非待派", el._claim_reject_reason(
                _item(状态=st), "T-1", NOW), st)

    def test_pending_approval_rejected(self):
        self.assertIn("待批准", el._claim_reject_reason(
            _item(待批准=True), "T-1", NOW))

    def test_active_claim_rejected_expired_claimable(self):
        active = _item(领取={"holder": "路1", "token_hash": "h",
                             "expires_at": "2026-12-19T12:10:00+00:00"})
        reason = el._claim_reject_reason(active, "T-1", NOW)
        self.assertIn("重复触发不双派", reason)
        self.assertIn("路1", reason)
        expired = _item(领取={"holder": "路1", "token_hash": "h",
                              "expires_at": "2026-12-19T11:50:00+00:00"})
        self.assertIsNone(el._claim_reject_reason(expired, "T-1", NOW))


FAKE_BIN = """#!/usr/bin/env python3
import json, os, sys
payload = sys.stdin.read()
cap = os.environ.get("FAKE_CLAIM_CAPTURE")
if cap:
    with open(cap, "w", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "payload": payload}))
mode = os.environ.get("FAKE_CLAIM_MODE", "ok")
if mode == "ok":
    print(json.dumps({"ok": True, "reclaimed": True}))
elif mode == "rejected":
    print(json.dumps({"ok": False, "error": "Rust 说不"}))
    sys.exit(1)
else:
    print("not-json")
"""


class RustClaimCheckCase(unittest.TestCase):
    def _fake_bin(self, td):
        p = Path(td) / "console-core"
        p.write_text(FAKE_BIN, encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
        return str(p)

    def test_disabled_rollback(self):
        with mock.patch.dict(os.environ, {"CLAIM_RUST_CHECK": "0"}):
            self.assertEqual(
                el._rust_claim_check(_item(), "工部", NOW, 900),
                ("disabled", None, None))

    def test_ok_and_payload_facts(self):
        with tempfile.TemporaryDirectory() as td:
            cap = str(Path(td) / "cap.json")
            item = _item(领取={"holder": "旧路", "token_hash": "hash-1",
                               "expires_at": "2026-12-19T11:50:00+00:00",
                               "reclaims": 2})
            env = {"CONSOLE_CORE_BIN": self._fake_bin(td),
                   "FAKE_CLAIM_MODE": "ok", "FAKE_CLAIM_CAPTURE": cap}
            env.pop("CLAIM_RUST_CHECK", None)
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CLAIM_RUST_CHECK", None)
                self.assertEqual(
                    el._rust_claim_check(item, "工部", NOW, 900),
                    ("ok", None, True))
            got = json.loads(Path(cap).read_text(encoding="utf-8"))
            self.assertEqual(got["argv"], ["claim-check", "--stdin"])
            payload = json.loads(got["payload"])
            self.assertEqual(payload["status"], "待派")
            self.assertEqual(payload["pendingApproval"], False)
            self.assertEqual(payload["holder"], "工部")
            self.assertEqual(payload["leaseSeconds"], 900)
            self.assertEqual(payload["nowUs"], str(el._epoch_us(NOW)))
            self.assertIn(["目标", "普通任务"], payload["fields"])
            self.assertEqual(payload["existing"]["tokenHash"], "hash-1")
            self.assertEqual(payload["existing"]["reclaims"], 2)

    def test_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            env = {"CONSOLE_CORE_BIN": self._fake_bin(td),
                   "FAKE_CLAIM_MODE": "rejected"}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CLAIM_RUST_CHECK", None)
                self.assertEqual(
                    el._rust_claim_check(_item(), "工部", NOW, 900),
                    ("rejected", "Rust 说不", None))

    def test_malformed_output_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = {"CONSOLE_CORE_BIN": self._fake_bin(td),
                   "FAKE_CLAIM_MODE": "garbage"}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CLAIM_RUST_CHECK", None)
                with self.assertRaises(ValueError) as cm:
                    el._rust_claim_check(_item(), "工部", NOW, 900)
            self.assertIn("fail-closed", str(cm.exception))

    def test_missing_binary_fail_closed(self):
        env = {"CONSOLE_CORE_BIN": "/nonexistent/console-core-xyz"}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("CLAIM_RUST_CHECK", None)
            with self.assertRaises(ValueError) as cm:
                el._rust_claim_check(_item(), "工部", NOW, 900)
        self.assertIn("二进制缺失", str(cm.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
