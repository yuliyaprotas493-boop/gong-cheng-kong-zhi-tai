#!/usr/bin/env python3
"""supervisor_liveness 免费池8 display 附加字段单测（返工后待刑部复核）。

覆盖五函数真调用：mask_middle(member_id_masked)/fmt_dur(quiet_text、
threshold_text)/clamp_percent(quiet_of_threshold_percent)/
pct_text(quiet_of_threshold_text)/clamp_int(threshold_clamped_sec)；
免费池10 补 quiet_over_threshold_multiple（原始倍数不钳制、round 2 位，
非数值/bool/非有限/零或负阈值→None，percent 仍钳 100；
刑部conditional返工待复核：商溢出 inf/超大 int 溢出→percent 与
multiple 均 None、不抛错、严格 JSON 可序列化）；
判定面 assess_member 结果无 display 键、CLI 文本模式不变、
display 计算异常（含 SystemExit）明标 display_error 且 exit 不变。临时文件注入，
不读不写生产账本/登记表。
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import supervisor_liveness as sl  # noqa: E402

NOW = datetime(2026, 12, 19, 23, 0, 0, tzinfo=sl._tz())


def row(**kw):
    base = {"member_id": "AUTO-freepool8-1219", "quiet_sec": 900,
            "threshold_sec": 1200, "verdict": "ok"}
    base.update(kw)
    return base


class DisplayFieldsTest(unittest.TestCase):
    def test_normal_all_five_functions(self):
        d = sl._display_fields(row())
        self.assertEqual(d["member_id_masked"], "AUTO***1219")
        self.assertEqual(d["quiet_text"], "15m00s")
        self.assertEqual(d["threshold_text"], "20m00s")
        self.assertEqual(d["quiet_of_threshold_percent"], 75)
        self.assertEqual(d["quiet_of_threshold_text"], "75%")
        self.assertEqual(d["threshold_clamped_sec"], 1200)
        self.assertEqual(d["quiet_over_threshold_multiple"], 0.75)

    def test_over_threshold_percent_clamped_100(self):
        d = sl._display_fields(row(quiet_sec=10800))
        self.assertEqual(d["quiet_text"], "3h00m00s")
        self.assertEqual(d["quiet_of_threshold_percent"], 100)
        self.assertEqual(d["quiet_of_threshold_text"], "100%")
        # 免费池10：percent 钳 100 的同时原始倍数不钳制（10800/1200=9）
        self.assertEqual(d["quiet_over_threshold_multiple"], 9.0)
        self.assertGreater(d["quiet_over_threshold_multiple"], 1)

    def test_multiple_exactly_at_threshold_is_one(self):
        d = sl._display_fields(row(quiet_sec=1200, threshold_sec=1200))
        self.assertEqual(d["quiet_over_threshold_multiple"], 1.0)
        self.assertEqual(d["quiet_of_threshold_percent"], 100)

    def test_multiple_under_threshold_below_one(self):
        d = sl._display_fields(row())  # 900/1200
        self.assertEqual(d["quiet_over_threshold_multiple"], 0.75)
        self.assertLess(d["quiet_over_threshold_multiple"], 1)

    def test_multiple_rounded_two_decimals(self):
        d = sl._display_fields(row(quiet_sec=1000, threshold_sec=300))
        self.assertEqual(d["quiet_over_threshold_multiple"], 3.33)

    def test_multiple_none_for_invalid_inputs(self):
        for kw in ({"quiet_sec": None}, {"threshold_sec": None},
                   {"quiet_sec": "900"}, {"threshold_sec": "1200"},
                   {"quiet_sec": True}, {"threshold_sec": True},
                   {"quiet_sec": True, "threshold_sec": True},
                   {"threshold_sec": 0}, {"threshold_sec": -1200},
                   {"quiet_sec": float("nan")},
                   {"quiet_sec": float("inf")},
                   {"threshold_sec": float("inf")}):
            with self.subTest(kw=kw):
                d = sl._display_fields(row(**kw))
                self.assertIsNone(d["quiet_over_threshold_multiple"])

    def test_multiple_none_when_ratio_overflows_to_inf(self):
        # 刑部conditional必改1：双有限但商溢出 inf，不得出 JSON Infinity
        d = sl._display_fields(row(quiet_sec=1e308, threshold_sec=1e-308))
        self.assertIsNone(d["quiet_over_threshold_multiple"])
        self.assertIsNone(d["quiet_of_threshold_percent"])
        json.dumps(d, allow_nan=False)

    def test_multiple_none_for_huge_int_no_overflow_error(self):
        # 刑部conditional必改2：超大 int 在 isfinite 处溢出，不得抛错
        d = sl._display_fields(row(quiet_sec=10 ** 400))
        self.assertIsNone(d["quiet_over_threshold_multiple"])
        self.assertIsNone(d["quiet_of_threshold_percent"])
        json.dumps(d, allow_nan=False)

    def test_quiet_none_unknown_not_crash(self):
        d = sl._display_fields(row(quiet_sec=None))
        self.assertEqual(d["quiet_text"], "未知")
        self.assertIsNone(d["quiet_of_threshold_percent"])
        self.assertEqual(d["quiet_of_threshold_text"], "未知")

    def test_mask_short_and_none_id(self):
        self.assertEqual(
            sl._display_fields(row(member_id="M9"))["member_id_masked"],
            "***")
        self.assertEqual(
            sl._display_fields(row(member_id=None))["member_id_masked"],
            "")

    def test_threshold_out_of_bounds_clamped_display_only(self):
        d = sl._display_fields(row(threshold_sec=99999))
        self.assertEqual(d["threshold_clamped_sec"], 3600)
        d = sl._display_fields(row(threshold_sec=10))
        self.assertEqual(d["threshold_clamped_sec"], 600)

    def test_threshold_zero_no_division_by_zero(self):
        d = sl._display_fields(row(threshold_sec=0))
        self.assertIsNone(d["quiet_of_threshold_percent"])
        self.assertEqual(d["quiet_of_threshold_text"], "未知")
        self.assertEqual(d["threshold_text"], "0s")
        self.assertEqual(d["threshold_clamped_sec"], 600)

    def test_bool_values_not_treated_as_numbers(self):
        d = sl._display_fields(row(quiet_sec=True, threshold_sec=True))
        self.assertIsNone(d["quiet_of_threshold_percent"])
        self.assertEqual(d["quiet_text"], "未知")
        self.assertIsNone(d["threshold_clamped_sec"])

    def test_assess_member_result_has_no_display_key(self):
        r = sl.assess_member(None, {}, [], NOW)
        self.assertNotIn("display", r)
        self.assertEqual(r["verdict"], "unknown")


class CliDisplayTest(unittest.TestCase):
    def _run_cli(self, extra_args):
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            member = {"id": "AUTO-freepool8-1219", "登记id": "w1",
                      "负责席": "工部一席", "状态": "在跑",
                      "证据路径": "",
                      "更新时间": sl.fmt_time(NOW - timedelta(hours=3))}
            ledger.write_text(json.dumps({
                "commitments": [member],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["AUTO-freepool8-1219"]}],
            }, ensure_ascii=False), encoding="utf-8")
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3)),
                "heartbeatAt": sl.fmt_time(NOW)}]},
                ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sl.main(["--ledger", str(ledger),
                              "--workers", str(workers),
                              "--now", sl.fmt_time(NOW)] + extra_args)
            return rc, buf.getvalue()

    def test_cli_json_display_and_exit_unchanged(self):
        rc, out = self._run_cli(["--json"])
        self.assertEqual(rc, 1)  # suspected_stuck，判定 exit 不变
        doc = json.loads(out)
        self.assertEqual(doc["suspected_stuck"], 1)
        m = doc["members"][0]
        self.assertEqual(m["verdict"], "suspected_stuck")
        self.assertEqual(m["quiet_sec"], 10800)
        self.assertEqual(m["threshold_sec"], 1800)
        d = m["display"]
        self.assertEqual(d["member_id_masked"], "AUTO***1219")
        self.assertEqual(d["quiet_text"], "3h00m00s")
        self.assertEqual(d["threshold_text"], "30m00s")
        self.assertEqual(d["quiet_of_threshold_percent"], 100)
        self.assertEqual(d["quiet_of_threshold_text"], "100%")
        self.assertEqual(d["quiet_over_threshold_multiple"], 6.0)
        self.assertEqual(d["threshold_clamped_sec"], 1800)

    def test_cli_text_mode_has_no_display(self):
        rc, out = self._run_cli([])
        self.assertEqual(rc, 1)
        self.assertIn("verdict=suspected_stuck", out)
        self.assertNotIn("display", out)
        self.assertNotIn("AUTO***1219", out)

    def test_cli_json_from_other_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            ledger.write_text(json.dumps({
                "commitments": [{"id": "AUTO-freepool8-1219",
                                 "登记id": "w1", "负责席": "工部一席",
                                 "状态": "在跑", "证据路径": "",
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["AUTO-freepool8-1219"]}],
            }, ensure_ascii=False), encoding="utf-8")
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(
                [sys.executable,
                 str(Path(sl.__file__).resolve()),
                 "--ledger", str(ledger), "--workers", str(workers),
                 "--now", sl.fmt_time(NOW), "--json"],
                capture_output=True, text=True, cwd=td, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            d = json.loads(r.stdout)["members"][0]["display"]
            self.assertEqual(d["member_id_masked"], "AUTO***1219")
            self.assertEqual(d["quiet_of_threshold_text"], "100%")

    def test_cli_display_error_marked_exit_unchanged(self):
        with mock.patch.object(sl, "_display_fields",
                               side_effect=RuntimeError("boom")):
            rc, out = self._run_cli(["--json"])
        self.assertEqual(rc, 1)
        m = json.loads(out)["members"][0]
        self.assertEqual(m["verdict"], "suspected_stuck")
        self.assertEqual(m["display"], {"display_error": "RuntimeError"})

    def test_cli_display_systemexit_marked_exit_unchanged(self):
        with mock.patch.object(sl, "_display_fields",
                               side_effect=SystemExit(3)):
            rc, out = self._run_cli(["--json"])
        self.assertEqual(rc, 1)
        m = json.loads(out)["members"][0]
        self.assertEqual(m["verdict"], "suspected_stuck")
        self.assertEqual(m["display"], {"display_error": "SystemExit"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
