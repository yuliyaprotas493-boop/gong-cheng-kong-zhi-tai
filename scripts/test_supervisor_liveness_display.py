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
import os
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

    def test_malformed_inputs_no_throw_strict_json(self):
        # 免费池15 调用方韧性：NaN/±Inf/超大整数/None/非字符串/bool
        # 入 quiet/threshold/member_id 均不抛、哨兵回退、严格 JSON 可序列化
        bad = [float("nan"), float("inf"), float("-inf"), 10 ** 5000,
               -(10 ** 5000), None, "900", True, False, [900],
               {"x": 1}, b"900"]
        for v in bad:
            for field in ("quiet_sec", "threshold_sec"):
                with self.subTest(field=field, v=type(v).__name__):
                    d = sl._display_fields(row(**{field: v}))
                    json.dumps(d, allow_nan=False)
                    self.assertIsNone(d["quiet_over_threshold_multiple"])
                    self.assertIsNone(d["quiet_of_threshold_percent"])
                    self.assertEqual(d["quiet_of_threshold_text"], "未知")
        for v in [None, True, 12345, 10 ** 5000, ["SECRET"], {"id": 1},
                  b"SECRET", "A" * 10000]:
            with self.subTest(member_id=type(v).__name__):
                d = sl._display_fields(row(member_id=v))
                json.dumps(d, allow_nan=False)
                self.assertLessEqual(len(d["member_id_masked"]), 11)
        # 超大有限数 quiet_text 超长为现行语义（免费池14裁决不设 cap），
        # 只锁不抛与严格 JSON，不锁长度
        d = sl._display_fields(row(quiet_sec=1e308))
        json.dumps(d, allow_nan=False)
        self.assertGreater(len(d["quiet_text"]), 300)

    def test_huge_finite_ratio_percent_100_not_none(self):
        # 免费池16：ratio 有限极大时 ratio*100 溢出 inf，原 percent=None
        # 与 multiple=1e308 并列；ratio>=1 percent 恒钳 100
        for q in (1e308, 1.7e308):
            d = sl._display_fields(row(quiet_sec=q, threshold_sec=1))
            self.assertEqual(d["quiet_of_threshold_percent"], 100)
            self.assertEqual(d["quiet_of_threshold_text"], "100%")
            self.assertEqual(d["quiet_over_threshold_multiple"], q)
            json.dumps(d, allow_nan=False)
        # 临界与正常路径不变：恰 1→100、<1 按原 clamp、负 quiet→0
        self.assertEqual(sl._display_fields(
            row(quiet_sec=1, threshold_sec=1))["quiet_of_threshold_percent"], 100)
        self.assertEqual(sl._display_fields(
            row())["quiet_of_threshold_percent"], 75)
        self.assertEqual(sl._display_fields(
            row(quiet_sec=-5, threshold_sec=100))["quiet_of_threshold_percent"], 0)

    def test_display_fields_direct_surrogate_masked_sanitized(self):
        # 免费池17：直调 _display_fields（不经 CLI 打印边界）时
        # member_id 孤代理原漏进 masked、utf-8 编码抛错；出口
        # 替换 U+FFFD，其余字段与正常输出逐字不变
        for mid, expect in (("M\ud800X12345678", "M\ufffdX1***5678"),
                            ("\ud800ABC1234WXYZ", "\ufffdABC***WXYZ"),
                            ("ABCD1234\udfffXYZ", "ABCD***\ufffdXYZ")):
            with self.subTest(mid=mid.encode("unicode_escape")):
                d = sl._display_fields(row(member_id=mid))
                self.assertEqual(d["member_id_masked"], expect)
                for v in d.values():
                    if isinstance(v, str):
                        self.assertFalse(any(
                            0xD800 <= ord(c) <= 0xDFFF for c in v))
                        v.encode("utf-8")  # 不抛 UnicodeEncodeError
                json.dumps(d, ensure_ascii=False, allow_nan=False
                           ).encode("utf-8")
                self.assertEqual(d["quiet_text"], "15m00s")
                self.assertEqual(d["quiet_of_threshold_percent"], 75)
                self.assertEqual(d["quiet_over_threshold_multiple"], 0.75)
        # 正常输入逐字不变
        d = sl._display_fields(row())
        self.assertEqual(d, {
            "member_id_masked": "AUTO***1219", "quiet_text": "15m00s",
            "threshold_text": "20m00s", "quiet_of_threshold_percent": 75,
            "quiet_of_threshold_text": "75%",
            "quiet_over_threshold_multiple": 0.75,
            "threshold_clamped_sec": 1200})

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


    def test_cli_surrogate_member_id_no_encode_crash(self):
        # 免费池16：账本 JSON \ud800 转义造孤代理 member_id，原 CLI
        # 文本/--json 整行 print 抛 UnicodeEncodeError；打印边界替换
        # U+FFFD，verdict/exit 不变（子进程真编码才证得了）
        mid = "M\ud800X12345678"
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            ledger.write_text(json.dumps({
                "commitments": [{"id": mid, "登记id": "w1",
                                 "负责席": "工部一席", "状态": "在跑",
                                 "证据路径": "",
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": [mid]}],
            }, ensure_ascii=True), encoding="utf-8")
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(Path(sl.__file__).resolve()),
                    "--ledger", str(ledger), "--workers", str(workers),
                    "--now", sl.fmt_time(NOW)]
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)  # suspected_stuck
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("\ufffd", r.stdout)
            self.assertIn("verdict=suspected_stuck", r.stdout)
            r = subprocess.run(base + ["--json"], capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            doc = json.loads(r.stdout)
            self.assertEqual(doc["members"][0]["verdict"], "suspected_stuck")
            self.assertIn("\ufffd", doc["members"][0]["member_id"])
            self.assertIn("\ufffd",
                          doc["members"][0]["display"]["member_id_masked"])

    def test_cli_evidence_path_nul_no_traceback(self):
        # 免费池18：账本证据路径含 NUL（JSON \u0000 转义）时
        # Path.stat() 抛 ValueError 非 OSError，原漏捕整批
        # traceback 且 exit1 冒充疑似卡死；改回 None 走既有
        # 证据缺失口径，其余实际动作照判（子进程真跑才证得了）
        self.assertIsNone(sl._evidence_mtime("a\x00b.md"))
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            ledger.write_text(json.dumps({
                "commitments": [{"id": "M1", "登记id": "w1",
                                 "负责席": "工部一席", "状态": "在跑",
                                 "证据路径": "a\u0000b.md",
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["M1"]}],
            }, ensure_ascii=True), encoding="utf-8")
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(Path(sl.__file__).resolve()),
                    "--ledger", str(ledger), "--workers", str(workers),
                    "--now", sl.fmt_time(NOW)]
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("verdict=suspected_stuck", r.stdout)
            r = subprocess.run(base + ["--json"], capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            m = json.loads(r.stdout)["members"][0]
            self.assertEqual(m["verdict"], "suspected_stuck")
            self.assertTrue(m["evidence_missing"])
            self.assertTrue(any("不存在或不可 stat" in n
                                for n in m["notes"]))

    def test_cli_extreme_time_no_overflow_traceback(self):
        # 免费池19：账本更新时间 9999-12-31T23:00:00+00:00
        # parse 可解析、fmt_time 换算 +08 越界原抛 OverflowError
        # 整批 traceback exit1 冒充卡死；改回原时区 isoformat，
        # 未来时刻照旧不参与判定、其余实际动作照判
        self.assertEqual(
            sl.fmt_time(sl.parse_time("9999-12-31T23:00:00+00:00")),
            "9999-12-31T23:00:00+00:00")
        self.assertEqual(
            sl.fmt_time(sl.parse_time("0001-01-01T00:00:00+14:00")),
            "0001-01-01T00:00:00+14:00")
        self.assertEqual(sl.fmt_time(NOW), "2026-12-19T23:00:00+08:00")
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            ledger.write_text(json.dumps({
                "commitments": [{"id": "M1", "登记id": "w1",
                                 "负责席": "工部一席", "状态": "在跑",
                                 "证据路径": "",
                                 "更新时间": "9999-12-31T23:00:00+00:00"}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["M1"]}],
            }, ensure_ascii=False), encoding="utf-8")
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(Path(sl.__file__).resolve()),
                    "--ledger", str(ledger), "--workers", str(workers),
                    "--now", sl.fmt_time(NOW)]
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("verdict=suspected_stuck", r.stdout)
            r = subprocess.run(base + ["--json"], capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            m = json.loads(r.stdout)["members"][0]
            self.assertEqual(m["verdict"], "suspected_stuck")
            self.assertTrue(any("9999-12-31T23:00:00+00:00" in n
                                for n in m["notes"]))

    def test_cli_evidence_mtime_out_of_range_no_traceback(self):
        # 免费池20：证据 mtime 年≥10000（utime 253402300800）
        # fromtimestamp 抛 ValueError 原漏捕整批 traceback
        # exit1 冒充卡死；改回 None 走证据缺失不免检，
        # 其余实际动作照判；正常 mtime 逐字对照不进新分支
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "evidence.md"
            ev.write_text("x", encoding="utf-8")
            os.utime(ev, (253402300799, 253402300799))
            self.assertEqual(sl._evidence_mtime(str(ev)).isoformat(),
                             "9999-12-31T23:59:59+00:00")
            os.utime(ev, (253402300800, 253402300800))
            self.assertIsNone(sl._evidence_mtime(str(ev)))
            os.utime(ev, (-62167219201, -62167219201))
            self.assertIsNone(sl._evidence_mtime(str(ev)))
            os.utime(ev, (253402300800, 253402300800))
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            ledger.write_text(json.dumps({
                "commitments": [{"id": "M1", "登记id": "w1",
                                 "负责席": "工部一席", "状态": "在跑",
                                 "证据路径": str(ev),
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["M1"]}],
            }, ensure_ascii=False), encoding="utf-8")
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(Path(sl.__file__).resolve()),
                    "--ledger", str(ledger), "--workers", str(workers),
                    "--now", sl.fmt_time(NOW)]
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("verdict=suspected_stuck", r.stdout)
            r = subprocess.run(base + ["--json"], capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            m = json.loads(r.stdout)["members"][0]
            self.assertEqual(m["verdict"], "suspected_stuck")
            self.assertTrue(m["evidence_missing"])

    def test_cli_malformed_ledger_shape_no_fake_green(self):
        # 免费池21：doc=[]/null、batches={}/"x"/[123] 原 rc0 报
        # 「无进行中批次」假绿，doc="x"/123 原 traceback exit1
        # 冒充卡死；CLI 加载入口形状校验后畸形一律 exit2 明标
        # 「账本形状不对」、无 traceback、不报无批次；正常空
        # batches 与正常进行中批次输出逐字不变（子进程真跑）
        malformed = [[], "x", 123, None, {"batches": {}},
                     {"batches": "x"}, {"batches": [123]},
                     {"commitments": "x", "batches": []},
                     {"batches": [{"状态": "进行中",
                                   "成员承诺ids": "M1"}]}]
        for doc in malformed:
            with self.assertRaises(ValueError):
                sl._validate_ledger_shape(doc)
        sl._validate_ledger_shape({"batches": []})  # 正常不抛
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(Path(sl.__file__).resolve()),
                    "--ledger", str(ledger), "--workers", str(workers),
                    "--now", sl.fmt_time(NOW)]
            for doc in malformed:
                ledger.write_text(json.dumps(doc, ensure_ascii=False),
                                  encoding="utf-8")
                for extra in ([], ["--json"]):
                    with self.subTest(doc=repr(doc)[:40], extra=extra):
                        r = subprocess.run(base + extra,
                                           capture_output=True, text=True,
                                           timeout=60)
                        self.assertEqual(r.returncode, 2, r.stderr)
                        self.assertNotIn("Traceback", r.stderr)
                        self.assertIn("账本形状不对", r.stderr)
                        self.assertNotIn("无进行中批次", r.stdout)
            # 正常对照：空 batches 逐字不变
            ledger.write_text(json.dumps({"batches": []}),
                              encoding="utf-8")
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                r.stdout,
                "无进行中批次成员可判（batches 为空或全已收口/"
                "监督中断），不假报全员存活\n")
            r = subprocess.run(base + ["--json"], capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads(r.stdout)
            self.assertEqual(doc["members"], [])
            self.assertEqual(doc["suspected_stuck"], 0)
            # 正常对照：进行中批次判定不变
            ledger.write_text(json.dumps({
                "commitments": [{"id": "M1", "登记id": "w1",
                                 "负责席": "工部一席", "状态": "在跑",
                                 "证据路径": "",
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["M1"]}],
            }, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("B1 M1 verdict=suspected_stuck", r.stdout)

    def test_cli_malformed_id_element_types_no_traceback(self):
        # 免费池21返工（刑部conditional）：成员ids=[["M1"]] 与
        # commitments id=["M1"] 原不可哈希 TypeError traceback
        # exit1 冒充卡死，成员ids=[123] 原 rc0 unknown 未明标
        # 形状畸形；_validate_ledger_shape 同层补 id 元素须 str
        # 后文本/--json/--member 全 exit2 明标、无 traceback、
        # 不报无批次。缺 id 保留现行 unknown 口径，正常对照不变
        malformed = [
            {"batches": [{"batch_id": "B1", "状态": "进行中",
                          "成员承诺ids": [["M1"]]}]},
            {"commitments": [{"id": ["M1"], "状态": "在跑"}],
             "batches": [{"batch_id": "B1", "状态": "进行中",
                          "成员承诺ids": ["M1"]}]},
            {"batches": [{"batch_id": "B1", "状态": "进行中",
                          "成员承诺ids": [123]}]},
        ]
        for doc in malformed:
            with self.assertRaises(ValueError):
                sl._validate_ledger_shape(doc)
        # 缺 id 不抛（保留 unknown 口径）；正常 str id 不抛
        sl._validate_ledger_shape(
            {"commitments": [{"状态": "在跑"}],
             "batches": [{"状态": "进行中", "成员承诺ids": ["M1"]}]})
        sl._validate_ledger_shape({"batches": []})
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "commitments.json"
            workers = Path(td) / "workers-live.json"
            workers.write_text(json.dumps({"workers": [{
                "id": "w1", "fn": "工部",
                "startedAt": sl.fmt_time(NOW - timedelta(hours=3))}]},
                ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, str(Path(sl.__file__).resolve()),
                    "--ledger", str(ledger), "--workers", str(workers),
                    "--now", sl.fmt_time(NOW)]
            for doc in malformed:
                ledger.write_text(json.dumps(doc, ensure_ascii=False),
                                  encoding="utf-8")
                for extra in ([], ["--json"], ["--member", "M1"]):
                    with self.subTest(doc=repr(doc)[:40], extra=extra):
                        r = subprocess.run(base + extra,
                                           capture_output=True, text=True,
                                           timeout=60)
                        self.assertEqual(r.returncode, 2, r.stderr)
                        self.assertNotIn("Traceback", r.stderr)
                        self.assertIn("账本形状不对", r.stderr)
                        self.assertIn("应为字符串", r.stderr)
                        self.assertNotIn("无进行中批次", r.stdout)
            # 缺 id 对照：现行 unknown 口径保留，rc0 不变
            ledger.write_text(json.dumps({
                "commitments": [{"状态": "在跑", "登记id": "w1",
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["M1"]}],
            }, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("B1 M1 verdict=unknown", r.stdout)
            # 正常对照：空 batches 逐字不变、进行中批次判定不变
            ledger.write_text(json.dumps({"batches": []}),
                              encoding="utf-8")
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                r.stdout,
                "无进行中批次成员可判（batches 为空或全已收口/"
                "监督中断），不假报全员存活\n")
            ledger.write_text(json.dumps({
                "commitments": [{"id": "M1", "登记id": "w1",
                                 "负责席": "工部一席", "状态": "在跑",
                                 "证据路径": "",
                                 "更新时间": sl.fmt_time(
                                     NOW - timedelta(hours=3))}],
                "batches": [{"batch_id": "B1", "状态": "进行中",
                             "成员承诺ids": ["M1"]}],
            }, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(base, capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("B1 M1 verdict=suspected_stuck", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
