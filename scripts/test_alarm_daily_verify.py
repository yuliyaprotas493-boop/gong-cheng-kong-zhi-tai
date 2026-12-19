#!/usr/bin/env python3
"""alarm_daily_verify.py 隔离测试：python3 scripts/test_alarm_daily_verify.py

全在临时目录：真跑 alarm_schedule.py tick（隔离 store/outbox/state/
log/data/out）造 2026-12-20 每日卡场景，再用只读校验器对账。
覆盖：09:05 前 tick 不发卡、窗口后恰一张 delivered、重复 tick 不
重复发卡、校验器 pass、手动 caller 冒充 fail、state 日期错 fail、
重复每日卡 fail、未投递 fail 且文件不变（失败保持未投递）、
live 三处 sha 不一致 fail、基线 error 非空/ids 形状坏/lines 不一致
fail、manual daily_ran 坏 at 行 fail、三处 live 同坏 JSON/非对象
带 superseded 仍 fail、窗口前 intervening 卡明标不误判、
窗口后多一张 fail、无基线 fail、未到窗口 exit 3、deliver 失败
exit1 保持未投递→次轮重试成功仍一张卡且校验 pass、校验器只读
（跑前后全部文件 hash 不变）。不碰生产、不跑生产 daily/tick。
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from alarm_daily_verify import (  # noqa: E402
    bad_line_attribution, baseline_damage, collect, parse_jsonl,
    parse_ts)
VERIFY = HERE / "alarm_daily_verify.py"
SCHEDULE = HERE / "alarm_schedule.py"
DATE = "2026-12-20"


class DailyVerifyTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.data = self.root / "data"
        (self.data / "learning").mkdir(parents=True)
        self.store = self.root / "alarms.jsonl"
        self.outbox = self.root / "alarm-outbox.jsonl"
        self.state = self.root / "state.json"
        self.log = self.root / "log.jsonl"
        self.baseline = self.root / "baseline.json"
        # 前一日已完成状态（模拟 12-19 首轮后）
        self.state.write_text(json.dumps({
            "schema": "alarm-schedule-state/v1",
            "daily_first_attempt": {"date": "2026-12-19",
                                    "at": "2026-12-19T12:17:56+00:00"},
            "last_daily_date": "2026-12-19",
            "last_daily_delivered_at": "2026-12-19T12:17:56+00:00",
            "last_tick_at": "2026-12-19T12:17:56+00:00",
            "last_caller": "watchdog-cron"}, indent=2) + "\n",
            encoding="utf-8")
        self.log.write_text(json.dumps({
            "at": "2026-12-19T12:17:56+00:00", "caller": "watchdog-cron",
            "cmd": "tick", "ok": True, "emitted": 1, "daily_ran": True})
            + "\n", encoding="utf-8")

    def tearDown(self):
        self.td.cleanup()

    # ---------------------------------------------------------- 夹具
    def write_sources(self, at_utc):
        def w(name, doc):
            (self.data / name).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        w("quota-live.json", {"generatedAt": at_utc, "pending": {},
                              "providers": [{"provider": "glm", "ok": True,
                                             "lanes": [{"remain_pct": 44}]}]})
        w("health-live.json", {"at": at_utc, "ok": True,
                               "lines": {"collector": {"ok": True}}})
        w("freshness-live.json", {"at": at_utc, "level": "ok",
                                  "checks": [{"name": "sessions",
                                              "level": "ok"}]})
        w("relay-status.json", {"at": at_utc, "ledger_corrupt": False,
                                "state_corrupt": False,
                                "kill_switch_on": False, "unknown_ids": []})
        w("seat-bindings.json", {"generatedAt": at_utc})
        w("tasks-live.json", {"generatedAt": at_utc, "state": "ok"})
        (self.data / "learning" / "routine-log.jsonl").write_text(
            json.dumps({"at": at_utc, "caller": "watchdog-cron",
                        "ok": True, "eval_new_failures": [],
                        "apply_errors": []}) + "\n", encoding="utf-8")

    def tick(self, now_cst, at_utc, *extra):
        self.write_sources(at_utc)
        argv = [sys.executable, str(SCHEDULE), "tick", "--now", now_cst,
                "--caller", "watchdog-cron", "--data-dir", str(self.data),
                "--store", str(self.store), "--outbox", str(self.outbox),
                "--state", str(self.state), "--log", str(self.log),
                "--out", str(self.root / "public"),
                "--out", str(self.root / "dist"), *extra]
        p = subprocess.run(argv, capture_output=True, text=True)
        out = json.loads(p.stdout) if p.stdout.strip().startswith("{") \
            else {}
        return p.returncode, out, p.stderr

    def verify_args(self, now="2026-12-20T09:30:00+08:00", baseline=True,
                    extra=()):
        argv = [sys.executable, str(VERIFY), "verify", "--date", DATE,
                "--now", now, "--data-dir", str(self.data),
                "--state", str(self.state), "--log", str(self.log),
                "--outbox", str(self.outbox),
                "--public-dir", str(self.root / "public"),
                "--dist-dir", str(self.root / "dist"), *extra]
        if baseline:
            argv += ["--baseline", str(self.baseline)]
        return argv

    def run_verify(self, **kw):
        p = subprocess.run(self.verify_args(**kw),
                           capture_output=True, text=True)
        doc = json.loads(p.stdout) if p.stdout.strip().startswith("{") \
            else {}
        return p.returncode, doc, p.stderr

    def snapshot(self, now="2026-12-20T08:55:00+08:00"):
        p = subprocess.run(
            [sys.executable, str(VERIFY), "snapshot", "--now", now,
             "--data-dir", str(self.data), "--state", str(self.state),
             "--log", str(self.log), "--outbox", str(self.outbox),
             "--public-dir", str(self.root / "public"),
             "--dist-dir", str(self.root / "dist")],
            capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.baseline.write_text(p.stdout, encoding="utf-8")
        return json.loads(p.stdout)

    def outbox_entries(self):
        if not self.outbox.exists():
            return []
        return [json.loads(l) for l in
                self.outbox.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def build_pass_fixture(self):
        """08:50 窗口前 tick 不发卡→基线→09:10 发卡→09:25 重复不重发。"""
        code, out, err = self.tick("2026-12-20T08:50:00+08:00",
                                   "2026-12-20T00:49:00+00:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["daily"]["ran"])       # 09:05 前不发每日卡
        self.assertEqual(self.outbox_entries(), [])
        base = self.snapshot()
        self.assertEqual(base["outbox"]["lines"], 0)
        # outbox 文件尚不存在=空台账：missing 明标、error=null 非损坏
        self.assertTrue(base["outbox"]["missing"])
        self.assertIsNone(base["outbox"]["error"])
        self.assertEqual(base["state"]["last_daily_date"], "2026-12-19")
        code, out, err = self.tick("2026-12-20T09:10:00+08:00",
                                   "2026-12-20T01:09:00+00:00")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["daily"]["ran"])
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)           # 恰新增一张
        self.assertTrue(entries[0]["delivered"])
        code, out, err = self.tick("2026-12-20T09:25:00+08:00",
                                   "2026-12-20T01:24:00+00:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["daily"]["ran"])       # 重复 tick 不重发
        self.assertEqual(len(self.outbox_entries()), 1)
        return entries[0]

    def hashes(self):
        out = {}
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                out[str(p.relative_to(self.root))] = hashlib.sha256(
                    p.read_bytes()).hexdigest()
        return out

    def failed_checks(self, doc):
        return {c["name"] for c in doc.get("checks", []) if not c["ok"]}

    # ---------------------------------------------------------- 用例
    def test_pass_and_read_only(self):
        card = self.build_pass_fixture()
        before = self.hashes()
        code, doc, err = self.run_verify()
        self.assertEqual(code, 0, err + json.dumps(doc, ensure_ascii=False))
        self.assertEqual(doc["verdict"], "pass")
        self.assertEqual(doc["daily_card_id"], card["id"])
        self.assertEqual(self.hashes(), before)     # 校验器只读零写入

    def test_not_due_exit3(self):
        self.snapshot(now="2026-12-20T08:55:00+08:00")
        code, doc, _ = self.run_verify(now="2026-12-20T09:04:00+08:00")
        self.assertEqual(code, 3)
        self.assertEqual(doc["verdict"], "not_due")

    def test_manual_caller_fails(self):
        self.build_pass_fixture()
        lines = self.log.read_text(encoding="utf-8").splitlines()
        rows = [json.loads(l) for l in lines]
        for r in rows:
            if r.get("daily_ran") and r["at"].startswith("2026-12-20"):
                r["caller"] = "manual"
        self.log.write_text("".join(json.dumps(r) + "\n" for r in rows),
                            encoding="utf-8")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("log_daily_caller", self.failed_checks(doc))

    def test_state_date_wrong_fails(self):
        self.build_pass_fixture()
        state = json.loads(self.state.read_text(encoding="utf-8"))
        state["last_daily_date"] = "2026-12-19"
        self.state.write_text(json.dumps(state), encoding="utf-8")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("state_last_daily_date", self.failed_checks(doc))

    def test_duplicate_daily_card_fails(self):
        card = self.build_pass_fixture()
        dup = dict(card, id="alarm-summary-duplicate00")
        with open(self.outbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dup, ensure_ascii=False) + "\n")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("outbox_daily_card_exactly_one",
                      self.failed_checks(doc))

    def test_not_delivered_fails_and_unchanged(self):
        self.build_pass_fixture()
        entries = self.outbox_entries()
        entries[0]["delivered"] = False
        entries[0]["delivery_status"] = "not_delivered"
        self.outbox.write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n"
                    for e in entries), encoding="utf-8")
        before = self.hashes()
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)                   # 失败保持未投递
        self.assertIn("outbox_daily_delivered", self.failed_checks(doc))
        self.assertEqual(self.hashes(), before)

    def test_live_sha_mismatch_fails(self):
        self.build_pass_fixture()
        pub = self.root / "public" / "alarm-summary-live.json"
        pub.write_text(pub.read_text(encoding="utf-8") + " ",
                       encoding="utf-8")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("live_three_sha_equal", self.failed_checks(doc))

    def test_intervening_before_window_ok_extra_after_fails(self):
        card = self.build_pass_fixture()
        early = dict(card, id="alarm-summary-earlyimmed0",
                     created_at="2026-12-20T03:00:00+08:00")
        with open(self.outbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(early, ensure_ascii=False) + "\n")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 0, json.dumps(doc, ensure_ascii=False))
        late = dict(card, id="alarm-summary-lateextra00",
                    created_at="2026-12-20T10:00:00+08:00")
        with open(self.outbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(late, ensure_ascii=False) + "\n")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("outbox_baseline_delta", self.failed_checks(doc))

    def test_no_baseline_fails(self):
        self.build_pass_fixture()
        code, doc, _ = self.run_verify(baseline=False)
        self.assertEqual(code, 1)
        self.assertIn("baseline", self.failed_checks(doc))

    def test_deliver_failure_keeps_not_delivered_then_retry_passes(self):
        code, out, err = self.tick("2026-12-20T08:50:00+08:00",
                                   "2026-12-20T00:49:00+00:00")
        self.assertEqual(code, 0, err)
        self.snapshot()
        fake = self.root / "fake_publish.py"
        fake.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
        code, out, err = self.tick("2026-12-20T09:10:00+08:00",
                                   "2026-12-20T01:09:00+00:00",
                                   "--publish-web", str(fake))
        self.assertEqual(code, 1)                   # 失败不假报
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["delivered"])   # 保持未投递
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["last_daily_date"], "2026-12-19")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("state_last_daily_date", self.failed_checks(doc))
        # 次轮重试：同卡投递成功，不重复追加，校验 pass
        code, out, err = self.tick("2026-12-20T09:25:00+08:00",
                                   "2026-12-20T01:24:00+00:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.outbox_entries()), 1)
        self.assertTrue(self.outbox_entries()[0]["delivered"])
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 0, json.dumps(doc, ensure_ascii=False))

    def test_corrupt_outbox_line_fails_not_crashes(self):
        self.build_pass_fixture()
        with open(self.outbox, "a", encoding="utf-8") as fh:
            fh.write("{坏行\n")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("outbox_parse", self.failed_checks(doc))

    def test_damaged_baseline_fails(self):
        # 刑部条件1：基线 error 非空 / ids 形状坏 / lines 不一致不许造绿
        self.build_pass_fixture()
        good = json.loads(self.baseline.read_text(encoding="utf-8"))
        variants = []
        v = json.loads(json.dumps(good))
        v["outbox"]["error"] = "outbox 第 1 行不是合法 JSON"
        v["outbox"]["ids"] = []
        variants.append(("error非空", v))
        v = json.loads(json.dumps(good))
        v["state"]["error"] = "state 读不到"
        variants.append(("state error非空", v))
        v = json.loads(json.dumps(good))
        v["outbox"]["ids"] = [123]
        v["outbox"]["lines"] = 1
        variants.append(("ids非字符串列表", v))
        v = json.loads(json.dumps(good))
        v["outbox"]["ids"] = []
        v["outbox"]["lines"] = 2
        variants.append(("lines与ids不一致", v))
        for name, doc in variants:
            with self.subTest(name=name):
                self.baseline.write_text(json.dumps(doc), encoding="utf-8")
                code, out, _ = self.run_verify()
                self.assertEqual(code, 1)
                self.assertIn("baseline", self.failed_checks(out))
                detail = next(c["detail"] for c in out["checks"]
                              if c["name"] == "baseline")
                self.assertIn("基线损坏", detail)
                self.assertIn("重跑 snapshot", detail)

    def test_manual_bad_at_daily_row_fails(self):
        # 刑部条件2：坏 at 的 manual daily_ran 行不许静默丢弃藏匿
        self.build_pass_fixture()
        with open(self.log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": "不是时间", "caller": "manual",
                                 "cmd": "daily", "ok": True,
                                 "daily_ran": True}) + "\n")
        before = self.hashes()
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("log_daily_caller", self.failed_checks(doc))
        detail = next(c["detail"] for c in doc["checks"]
                      if c["name"] == "log_daily_caller")
        self.assertIn("at 不可解析的 daily_ran 行 1 行", detail)
        self.assertIn("manual", detail)
        self.assertEqual(self.hashes(), before)

    def test_live_all_corrupt_superseded_still_fails(self):
        # 刑部条件3：三处 live 同坏 sha 一致，superseded 不豁免损坏
        self.build_pass_fixture()
        live_paths = [self.data / "alarm-summary-live.json",
                      self.root / "public" / "alarm-summary-live.json",
                      self.root / "dist" / "alarm-summary-live.json"]
        for name, payload in (("坏JSON", "{坏"), ("非对象", "[]")):
            with self.subTest(name=name):
                for p in live_paths:
                    p.write_text(payload, encoding="utf-8")
                code, doc, _ = self.run_verify(
                    extra=("--allow-live-superseded",))
                self.assertEqual(code, 1)
                self.assertIn("live_three_sha_equal",
                              self.failed_checks(doc))
                self.assertIn("live_matches_daily_card",
                              self.failed_checks(doc))
        # 合法 live 被其后发布覆盖：superseded 明标放行不误拦
        for p in live_paths:
            p.write_text(json.dumps(
                {"delivery": {"outbox_ids": ["alarm-summary-later0000"]}}),
                encoding="utf-8")
        code, doc, _ = self.run_verify(extra=("--allow-live-superseded",))
        self.assertEqual(code, 0, json.dumps(doc, ensure_ascii=False))


    # ---- 审查修复1：strict解码/U+2028/深嵌套/baseline形状（刑部审A1/A2/A3/A-DS1/A-DS2）----
    def test_parse_jsonl_strict_utf8_u2028_deep_nesting(self):
        # 审查修复3口径变更：逐行 strict 解码，非法字节计坏行点名
        # （不洗替换符、整文件不再 error），归属判定见下组用例
        entries, bad, err = parse_jsonl(b'{"a":"\xff"}\n', "log")
        self.assertEqual(entries, [])
        self.assertIsNone(err)
        self.assertEqual([b["line"] for b in bad], [1])
        self.assertIn("不是合法 UTF-8", bad[0]["reason"])
        entries, bad, err = parse_jsonl(
            ('{"a":"甲\u2028乙\u2029丙"}\n').encode("utf-8"), "log")
        self.assertIsNone(err)
        self.assertEqual(bad, [])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][0], 1)          # 物理行号
        deep = ("[" * 20000 + "]" * 20000 + "\n").encode()
        entries, bad, err = parse_jsonl(deep, "outbox")
        self.assertEqual([b["line"] for b in bad], [1])
        self.assertIn("不是合法 JSON", bad[0]["reason"])
        entries, bad, err = parse_jsonl(None, "log")
        self.assertIn("不存在", err)                # 整面缺失仍 error

    def test_baseline_damage_shape_tightened(self):
        good = {"state": {"error": None},
                "log": {"error": None, "lines": 0, "missing": True},
                "outbox": {"error": None, "lines": 0, "missing": True,
                           "ids": []}}
        self.assertEqual(baseline_damage(good), [])
        self.assertTrue(baseline_damage([]))       # 非 dict 不抛
        self.assertTrue(baseline_damage(None))
        for name, mutate in (
                ("缺error键", lambda b: b["log"].pop("error")),
                ("三段全缺error", lambda b: [b[s].pop("error")
                                            for s in ("state", "log", "outbox")]),
                ("log lines=0.0", lambda b: b["log"].update(lines=0.0)),
                ("log lines=False", lambda b: b["log"].update(lines=False)),
                ("state lines=False", lambda b: b["state"].update(lines=False)),
                ("log lines=-1", lambda b: b["log"].update(lines=-1)),
                ("段非对象", lambda b: b.update(log=None))):
            with self.subTest(name=name):
                doc = json.loads(json.dumps(good))
                mutate(doc)
                self.assertTrue(baseline_damage(doc), name)
        doc = json.loads(json.dumps(good))
        doc["log"].pop("error")
        self.assertIn("缺 error 键", "；".join(baseline_damage(doc)))

    def test_collect_and_baseline_deep_nesting_no_crash(self):
        deep = "[" * 20000 + "]" * 20000
        self.state.write_text(deep, encoding="utf-8")
        live = self.data / "alarm-summary-live.json"
        live.write_text(deep, encoding="utf-8")
        paths = {"state": self.state, "log": self.log,
                 "outbox": self.outbox, "live_backend": live,
                 "live_public": self.root / "public" / "x.json",
                 "live_dist": self.root / "dist" / "x.json"}
        ev = collect(paths)  # state/live 深嵌套收口 error 不抛栈
        self.assertIsNotNone(ev["state"]["error"])
        self.assertIsNotNone(ev["live"]["live_backend"]["error"])
        # baseline 加载深嵌套：CLI 结构化 fail 无 traceback
        self.baseline.write_text(deep, encoding="utf-8")
        code, doc, err = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("baseline", self.failed_checks(doc))
        self.assertNotIn("Traceback", err)
        # snapshot 遇非 UTF-8 log：坏行入基线 bad_lines、error=null
        # 不崩（审查修复3，verify 归属判 suspect/outside）
        self.log.write_bytes(b'{"a":"\xff"}\n')
        base = self.snapshot()
        self.assertIsNone(base["log"]["error"])
        self.assertIn("UTF-8", base["log"]["bad_lines"][0]["reason"])

    # ---- 审查修复3：坏行位置归属（历史不毒化/窗内 fail-closed）----
    def detail_of(self, doc, name):
        return next(c["detail"] for c in doc["checks"]
                    if c["name"] == name)

    def build_historical_bad_log_fixture(self):
        """log 历史坏行夹在 12-18/12-19 好行间，snapshot 前已存在。"""
        old = json.dumps({"at": "2026-12-18T01:10:00+00:00",
                          "caller": "watchdog-cron", "cmd": "tick",
                          "ok": True, "daily_ran": True})
        cur = self.log.read_text(encoding="utf-8")
        self.log.write_text(old + "\n{历史坏行\n" + cur, encoding="utf-8")
        code, out, err = self.tick("2026-12-20T08:50:00+08:00",
                                   "2026-12-20T00:49:00+00:00")
        self.assertEqual(code, 0, err)
        base = self.snapshot()
        self.assertIsNone(base["log"]["error"])
        self.assertEqual([b["line"] for b in base["log"]["bad_lines"]],
                         [2])
        code, out, err = self.tick("2026-12-20T09:10:00+08:00",
                                   "2026-12-20T01:09:00+00:00")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["daily"]["ran"])

    def test_historical_bad_log_line_not_poisoning(self):
        self.build_historical_bad_log_fixture()
        code, doc, err = self.run_verify()
        self.assertEqual(code, 0, err + json.dumps(doc, ensure_ascii=False))
        detail = self.detail_of(doc, "log_daily_caller")
        self.assertIn("历史坏行", detail)           # 明标不降级
        self.assertIn("[2]", detail)

    def test_baseline_bad_line_vanished_fails(self):
        self.build_historical_bad_log_fixture()
        lines = self.log.read_text(encoding="utf-8").split("\n")
        del lines[1]                                # 删历史坏行造绿
        self.log.write_text("\n".join(lines), encoding="utf-8")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("log_daily_caller", self.failed_checks(doc))
        self.assertIn("消失/变更/移位",
                      self.detail_of(doc, "log_daily_caller"))

    def test_window_and_tail_bad_log_line_fail(self):
        self.build_pass_fixture()
        lines = self.log.read_text(encoding="utf-8").split("\n")
        # 目标日两好行间插入坏行（基线前缀之后）：窗内 suspect
        idx = next(i for i, l in enumerate(lines)
                   if "2026-12-20T01:09" in l or "2026-12-20T09:10" in l)
        lines.insert(idx + 1, "{窗内坏行")
        self.log.write_text("\n".join(lines), encoding="utf-8")
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("log_daily_caller", self.failed_checks(doc))
        self.assertIn("fail-closed",
                      self.detail_of(doc, "log_daily_caller"))
        # 文件尾坏行未闭合：同样 fail-closed 点名 tail 分型
        with open(self.log, "ab") as fh:
            fh.write(b'{"a":"\xff"}\n')             # 尾行非 UTF-8
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("文件尾坏行",
                      self.detail_of(doc, "log_daily_caller"))

    def test_historical_bad_at_manual_row_not_poisoning(self):
        # 坏 at 的 manual daily_ran 历史行夹在旧好行间：明标不降级；
        # 尾行同型仍 fail（test_manual_bad_at_daily_row_fails 不放松）
        old = json.dumps({"at": "2026-12-18T01:10:00+00:00",
                          "caller": "watchdog-cron", "cmd": "tick",
                          "ok": True, "daily_ran": True})
        bad_at = json.dumps({"at": "不是时间", "caller": "manual",
                             "cmd": "daily", "ok": True,
                             "daily_ran": True})
        cur = self.log.read_text(encoding="utf-8")
        self.log.write_text(old + "\n" + bad_at + "\n" + cur,
                            encoding="utf-8")
        code, _out, err = self.tick("2026-12-20T08:50:00+08:00",
                                    "2026-12-20T00:49:00+00:00")
        self.assertEqual(code, 0, err)
        self.snapshot()
        code, _out, err = self.tick("2026-12-20T09:10:00+08:00",
                                    "2026-12-20T01:09:00+00:00")
        self.assertEqual(code, 0, err)
        code, doc, _ = self.run_verify()
        self.assertEqual(code, 0, json.dumps(doc, ensure_ascii=False))
        self.assertIn("历史行", self.detail_of(doc, "log_daily_caller"))

    def test_bad_line_attribution_units(self):
        lo = parse_ts("2026-12-20T00:00:00+08:00")
        hi = parse_ts("2026-12-21T00:00:00+08:00")
        window = parse_ts("2026-12-20T09:05:00+08:00")

        def bad(*lines):
            return [{"line": ln, "sha256": "a" * 64} for ln in lines]

        def rows(*spec):
            return [(ln, parse_ts(at) if at else None)
                    for ln, at in spec]
        # 历史区间全在目标日前：outside
        s, o, v = bad_line_attribution(
            rows((1, "2026-12-18T09:10:00+08:00"),
                 (3, "2026-12-19T09:10:00+08:00")),
            bad(2), lo, hi)
        self.assertEqual((s, o, v), ([], [2], []))
        # 下一好行恰在 lo：边界闭口径 suspect
        s, o, _ = bad_line_attribution(
            rows((1, "2026-12-19T09:10:00+08:00"),
                 (3, "2026-12-20T00:00:00+08:00")), bad(2), lo, hi)
        self.assertEqual(s, [(2, "window")])
        # 上一好行恰在 hi（次日）：outside
        s, o, _ = bad_line_attribution(
            rows((1, "2026-12-21T00:00:00+08:00"),
                 (3, "2026-12-21T09:10:00+08:00")), bad(2), lo, hi)
        self.assertEqual(o, [2])
        # outbox 相关区间 [window,∞)：基线已存坏行 captured<window
        # 为上界 outside；无基线同位置（下一好行=每日卡）suspect
        captured = parse_ts("2026-12-20T08:55:00+08:00")
        ob_rows = rows((2, "2026-12-20T09:10:00+08:00"))
        s, o, _ = bad_line_attribution(ob_rows, bad(1), window, None,
                                       bad(1), captured)
        self.assertEqual(o, [1])
        s, o, _ = bad_line_attribution(ob_rows, bad(1), window, None)
        self.assertEqual(s, [(1, "head")])
        # 基线坏行消失单独返回
        s, o, v = bad_line_attribution(ob_rows, [], window, None,
                                       bad(1), captured)
        self.assertEqual([ln for ln, _h in v], [1])
        # tail/head/unanchored/disorder/unparsed 分型
        s, _, _ = bad_line_attribution(
            rows((1, "2026-12-20T09:10:00+08:00")), bad(2), lo, hi)
        self.assertEqual(s, [(2, "tail")])
        s, _, _ = bad_line_attribution([], bad(1), lo, hi)
        self.assertEqual(s, [(1, "unanchored")])
        s, _, _ = bad_line_attribution(
            rows((1, "2026-12-20T10:00:00+08:00"),
                 (3, "2026-12-19T09:10:00+08:00")), bad(2), lo, hi)
        self.assertEqual(s, [(2, "disorder")])
        s, _, _ = bad_line_attribution(
            rows((1, None), (3, "2026-12-20T09:10:00+08:00")),
            bad(2), lo, hi)
        self.assertEqual(s, [(2, "unparsed")])
        # 深嵌套坏行同归属（parse 定位行号）
        deep = ("[" * 20000 + "]" * 20000).encode()
        raw = (b'{"at":"2026-12-18T01:10:00+00:00"}\n' + deep
               + b'\n{"at":"2026-12-19T01:10:00+00:00"}\n')
        entries, bad_lines, err = parse_jsonl(raw, "log")
        self.assertIsNone(err)
        timed = [(ln, parse_ts(e.get("at"))) for ln, e in entries]
        s, o, _ = bad_line_attribution(timed, bad_lines, lo, hi)
        self.assertEqual(o, [2])

    def test_bad_line_attribution_rework_anchors(self):
        # 审查修复3返工条件2：最近可解析时刻锚点（跳 at=None，区间
        # 只变宽）+基线已证直接 outside，刑部三例
        lo = parse_ts("2026-12-20T00:00:00+08:00")
        hi = parse_ts("2026-12-21T00:00:00+08:00")

        def bad(*lines):
            return [{"line": ln, "sha256": "a" * 64} for ln in lines]

        def rows(*spec):
            return [(ln, parse_ts(at) if at else None)
                    for ln, at in spec]
        # 例1：历史坏行下一好行 at 不可解析、再下一行历史时刻：
        # 原恒 unparsed suspect 永久毒化，锚点跳过后 outside
        s, o, _ = bad_line_attribution(
            rows((1, "2026-12-18T09:10:00+08:00"), (3, None),
                 (4, "2026-12-19T09:10:00+08:00")), bad(2), lo, hi)
        self.assertEqual((s, o), ([], [2]))
        # 例2：基线已证坏行（captured_at<lo）邻居乱序仍 outside；
        # 同形非基线坏行仍 disorder suspect（残余明标不放松）
        captured = parse_ts("2026-12-19T23:00:00+08:00")
        disorder_rows = rows((1, "2026-12-20T10:00:00+08:00"),
                             (3, "2026-12-19T09:10:00+08:00"))
        s, o, _ = bad_line_attribution(disorder_rows, bad(2), lo, hi,
                                       bad(2), captured)
        self.assertEqual((s, o), ([], [2]))
        s, o, _ = bad_line_attribution(disorder_rows, bad(2), lo, hi)
        self.assertEqual((s, o), ([(2, "disorder")], []))
        # 例3：窗内坏行邻居 unparsed 仍 suspect（锚点区间仍重叠
        # 窗口，不放松）；上一侧 unparsed、锚点跨窗同 suspect
        s, o, _ = bad_line_attribution(
            rows((1, "2026-12-20T09:10:00+08:00"), (3, None),
                 (4, "2026-12-20T10:00:00+08:00")), bad(2), lo, hi)
        self.assertEqual((s, o), ([(2, "window")], []))
        s, o, _ = bad_line_attribution(
            rows((1, "2026-12-19T09:10:00+08:00"), (2, None),
                 (4, "2026-12-20T09:10:00+08:00")), bad(3), lo, hi)
        self.assertEqual(o, [])
        self.assertEqual(len(s), 1)

    def test_baseline_bad_lines_shape_damage(self):
        good = {"state": {"error": None},
                "log": {"error": None, "lines": 0, "missing": True,
                        "bad_lines": []},
                "outbox": {"error": None, "lines": 0, "missing": True,
                           "ids": [], "bad_lines": []}}
        self.assertEqual(baseline_damage(good), [])
        for name, mutate in (
                ("bad_lines非列表",
                 lambda b: b["log"].update(bad_lines={})),
                ("bad_lines行号0",
                 lambda b: b["log"].update(
                     bad_lines=[{"line": 0, "sha256": "a" * 64}])),
                ("bad_lines hash坏",
                 lambda b: b["log"].update(
                     bad_lines=[{"line": 1, "sha256": "xyz"}])),
                ("bad_lines行号重复",
                 lambda b: b["outbox"].update(bad_lines=[
                     {"line": 1, "sha256": "a" * 64},
                     {"line": 1, "sha256": "b" * 64}])),
                ("missing但bad_lines非空",
                 lambda b: b["log"].update(
                     bad_lines=[{"line": 1, "sha256": "a" * 64}])),
                ("bytes形状坏",
                 lambda b: b["log"].update(bytes=1.5)),
                ("sha256形状坏",
                 lambda b: b["log"].update(sha256="XYZ"))):
            with self.subTest(name=name):
                doc = json.loads(json.dumps(good))
                mutate(doc)
                self.assertTrue(baseline_damage(doc), name)

    def test_usage_error_exit2(self):
        p = subprocess.run([sys.executable, str(VERIFY), "verify",
                            "--date", "20-12-20"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
