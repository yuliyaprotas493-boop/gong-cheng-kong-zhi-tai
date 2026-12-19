#!/usr/bin/env python3
"""patrol_attribution 单测：临时构造留痕，不碰生产文件。
跑：python3 scripts/test_patrol_attribution.py"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patrol_attribution import classify, parse_ts, read_jsonl  # noqa: E402

ANCHOR = parse_ts("2026-12-19T20:46:52+08:00")
NOW = ANCHOR + timedelta(seconds=180)  # 窗口内判定（after=600 未闭合也够证据齐）


def iso_cst(dt):
    return dt.astimezone(timezone(timedelta(hours=8))).isoformat()


def iso_z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Fixture:
    """一轮 20:46 式留痕：机制步全好 + 队列断档/GLM 业务阻塞。"""

    def __init__(self, td):
        self.data = Path(td)
        (self.data / "learning").mkdir(parents=True)
        self.ensure = {"schema": "ensure-loops/v1", "mode": "ensure",
                       "at": iso_z(ANCHOR + timedelta(seconds=4)), "ok": True,
                       "steps": [{"name": "watchdog", "ok": True,
                                  "after": {"alive": True, "pid": 21113}}],
                       "recovered": []}
        self.relay = {"schema": "relay-loop-status/v1",
                      "at": iso_cst(ANCHOR + timedelta(seconds=17)),
                      "ledger_corrupt": False, "state_corrupt": False, "ok": False,
                      "alarms_new": [
                          {"kind": "家族/额度预检阻塞", "id": "X1",
                           "detail": "额度耗尽：负责通道 glm 真读剩余最小值 0≤0"},
                          {"kind": "对账:阻塞超巡检", "id": "X2", "detail": "阻塞超巡检"}]}
        self.succession = {"schema": "succession-probe-trace/v1",
                           "at": iso_cst(ANCHOR + timedelta(seconds=21)),
                           "caller": "watchdog-cron", "exit_code": 1, "alarm": None,
                           "wake_agent": True, "verdict": "有动作待处置",
                           "summary": {"待派受阻": 4, "阻塞待迁": 386},
                           "queue": {"reserve_needed": True, "reserve_blocked": True},
                           "actions": [{"category": "待派受阻", "id": "X1", "wake": False}]}
        self.routine = {"at": iso_z(ANCHOR + timedelta(seconds=58)),
                        "caller": "watchdog-cron", "ok": True, "eval_ok": True,
                        "eval_total": 13, "eval_new_failures": [], "apply_errors": []}
        self.alarm = {"at": iso_z(ANCHOR + timedelta(seconds=66)),
                      "caller": "watchdog-cron", "cmd": "tick", "ok": True,
                      "emitted": 1, "source_errors": 0}
        self.watchdog = None  # 默认不存在，靠 ensure 子步佐证（与真实 20:46 轮一致）

    def write(self):
        def jl(rel, obj):
            if obj is not None:
                rows = obj if isinstance(obj, list) else [obj]
                (self.data / rel).write_text(
                    "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8")
        jl("ensure-loops.jsonl", self.ensure)
        jl("succession-probe.jsonl", self.succession)
        jl("learning/routine-log.jsonl", self.routine)
        jl("learning/alarm-schedule-log.jsonl", self.alarm)
        if self.relay is not None:
            (self.data / "relay-status.json").write_text(
                json.dumps(self.relay, ensure_ascii=False), encoding="utf-8")
        if self.watchdog is not None:
            (self.data / "watchdog-status.json").write_text(
                json.dumps(self.watchdog, ensure_ascii=False), encoding="utf-8")
        return {
            "ensure": self.data / "ensure-loops.jsonl",
            "succession": self.data / "succession-probe.jsonl",
            "routine": self.data / "learning/routine-log.jsonl",
            "alarm": self.data / "learning/alarm-schedule-log.jsonl",
            "relay": self.data / "relay-status.json",
            "watchdog": self.data / "watchdog-status.json",
            "watchdog_explicit": False,
        }

    def run(self, now=NOW):
        return classify(ANCHOR, now, self.write())


def verdicts(result):
    return {s["step"]: s["verdict"] for s in result["steps"]}


class TestPatrolAttribution(unittest.TestCase):
    def test_2046_business_blocked_not_mechanism_failed(self):
        with tempfile.TemporaryDirectory() as td:
            r = Fixture(td).run()
            self.assertEqual(r["attribution"], "business_blocked")
            self.assertEqual(r["exit_code"], 3)
            self.assertEqual(r["mechanism_fail_steps"], [])
            v = verdicts(r)
            self.assertEqual(v[1], "mechanism_ok")   # ensure ok=true
            self.assertEqual(v[4], "mechanism_ok")   # watchdog 子步 alive
            self.assertEqual(v[5], "business_alarm")  # GLM 预检阻塞
            self.assertEqual(v[6], "business_alarm")  # reserve_needed/待派受阻
            self.assertEqual(v[7], "mechanism_ok")
            self.assertEqual(v[8], "mechanism_ok")   # ensure_watch 恰+1
            self.assertEqual(v[9], "business_alarm")  # GLM critical emit
            # 续批29观察项：单行succession明标无g收尾重跑、不改判定；
            # note明标caller自报不可区分手动冒充
            d6 = [s for s in r["steps"] if s["step"] == 6][0]["detail"]
            self.assertIn("仅1行、无g收尾重跑留痕（观察项，不改判定）", d6)
            self.assertIn("caller=watchdog-cron 系命令参数自报", r["note"])

    def test_all_good_ok(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.relay.update(ok=True, alarms_new=[])
            f.succession.update(exit_code=0, wake_agent=False, summary={},
                                queue={"reserve_needed": False}, actions=[])
            f.alarm.update(emitted=0)
            f.watchdog = {"at": iso_cst(ANCHOR + timedelta(seconds=30)),
                          "goalWakeup": "enabled"}
            r = f.run()
            self.assertEqual(r["attribution"], "ok")
            self.assertEqual(r["exit_code"], 0)
            self.assertTrue(all(v == "mechanism_ok" for v in verdicts(r).values()))

    def test_mechanism_failures(self):
        cases = []
        def case(name, mutate):
            cases.append((name, mutate))
        case("ensure ok=false", lambda f: f.ensure.update(ok=False))
        case("routine eval新失败",
             lambda f: f.routine.update(ok=False, eval_ok=False,
                                        eval_new_failures=[{"id": "c1"}]))
        case("alarm tick ok=false", lambda f: f.alarm.update(ok=False))
        case("alarm source_errors", lambda f: f.alarm.update(source_errors=2))
        case("账本损坏", lambda f: f.relay.update(ledger_corrupt=True))
        case("succession exit2", lambda f: f.succession.update(
            exit_code=2, alarm="账本损坏"))
        case("watchdog线断未恢复", lambda f: f.ensure["steps"][0].update(
            ok=False, after={"alive": False, "pid": None}))
        for name, mutate in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as td:
                f = Fixture(td)
                mutate(f)
                r = f.run()
                self.assertEqual(r["attribution"], "mechanism_failed", name)
                self.assertEqual(r["exit_code"], 1, name)
                self.assertTrue(r["mechanism_fail_steps"], name)

    def test_mixed_mechanism_priority_over_business(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)  # 本身带业务阻塞
            f.alarm.update(ok=False)  # 再叠机制失败
            r = f.run()
            self.assertEqual(r["attribution"], "mechanism_failed")
            self.assertEqual(r["exit_code"], 1)
            self.assertIn(9, r["mechanism_fail_steps"])
            self.assertTrue(r["business_alarm_steps"])  # 业务信号照列不吞

    def test_evidence_missing_unknown_not_ok(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td)
            paths = {"ensure": data / "ensure-loops.jsonl",
                     "succession": data / "succession-probe.jsonl",
                     "routine": data / "learning/routine-log.jsonl",
                     "alarm": data / "learning/alarm-schedule-log.jsonl",
                     "relay": data / "relay-status.json",
                     "watchdog": data / "watchdog-status.json",
                     "watchdog_explicit": False}
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(r["attribution"], "unknown")
            self.assertEqual(r["exit_code"], 2)
            self.assertNotIn("mechanism_ok", verdicts(r).values())

    def test_partial_missing_unknown_even_if_rest_good(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.relay.update(ok=True, alarms_new=[])
            f.succession.update(exit_code=0, wake_agent=False, summary={},
                                queue={"reserve_needed": False}, actions=[])
            f.alarm.update(emitted=0)
            f.routine = None  # 只缺 routine 一步证据
            r = f.run()
            self.assertEqual(r["attribution"], "unknown")
            self.assertEqual(r["exit_code"], 2)
            self.assertEqual(verdicts(r)[7], "unknown_missing")

    def test_window_open_pending_unknown_and_closed_missing_is_fail(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.alarm = None
            paths = f.write()
            (Path(td) / "learning/alarm-schedule-log.jsonl").write_text("", encoding="utf-8")
            r_open = classify(ANCHOR, ANCHOR + timedelta(seconds=120), paths)
            self.assertEqual(verdicts(r_open)[9], "unknown_missing")  # 窗口未闭合
            r_closed = classify(ANCHOR, ANCHOR + timedelta(seconds=900), paths)
            self.assertEqual(verdicts(r_closed)[9], "mechanism_fail")  # 闭合无行=断行
            self.assertEqual(r_closed["attribution"], "mechanism_failed")

    def test_watchdog_status_stale_explicit_fail(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.watchdog = {"at": iso_cst(ANCHOR - timedelta(hours=1))}
            paths = f.write()
            paths["watchdog_explicit"] = True
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[4], "mechanism_fail")
            self.assertEqual(r["attribution"], "mechanism_failed")

    def test_watchdog_anchor_window_p6(self):
        # 刑部续批24条件1：显式 --watchdog-status 按锚点窗口语义判，
        # 不按判定时刻新鲜度判（判定时刻不得推翻窗口内证据、
        # 后轮时间戳不得冒充本轮）。
        def all_good(f):
            f.relay.update(ok=True, alarms_new=[])
            f.succession.update(exit_code=0, wake_agent=False, summary={},
                                queue={"reserve_needed": False}, actions=[])
            f.alarm.update(emitted=0)
            return f

        # P6a：时间戳在本轮窗口内（锚点+30s）、判定时刻晚（锚点+900s）→ ok
        with tempfile.TemporaryDirectory() as td:
            f = all_good(Fixture(td))
            f.watchdog = {"at": iso_cst(ANCHOR + timedelta(seconds=30))}
            paths = f.write()
            paths["watchdog_explicit"] = True
            r = classify(ANCHOR, ANCHOR + timedelta(seconds=900), paths)
            self.assertEqual(verdicts(r)[4], "mechanism_ok")
            self.assertEqual(r["attribution"], "ok")
            self.assertEqual(r["exit_code"], 0)

        # P6b：时间戳是下一轮的（锚点+917s，新于窗口 hi）、判定+960s
        # → unknown_missing 明标后轮覆写，整轮 unknown/exit2，不冒充本轮
        with tempfile.TemporaryDirectory() as td:
            f = all_good(Fixture(td))
            f.watchdog = {"at": iso_cst(ANCHOR + timedelta(seconds=917))}
            paths = f.write()
            paths["watchdog_explicit"] = True
            r = classify(ANCHOR, ANCHOR + timedelta(seconds=960), paths)
            self.assertEqual(verdicts(r)[4], "unknown_missing")
            self.assertIn("后轮覆写",
                          [s for s in r["steps"] if s["step"] == 4][0]["detail"])
            self.assertEqual(r["attribution"], "unknown")
            self.assertEqual(r["exit_code"], 2)

        # P6c：时间戳旧于锚点 180s 以上 → mechanism_fail（线断未恢复）
        with tempfile.TemporaryDirectory() as td:
            f = all_good(Fixture(td))
            f.watchdog = {"at": iso_cst(ANCHOR - timedelta(seconds=181))}
            paths = f.write()
            paths["watchdog_explicit"] = True
            r = classify(ANCHOR, ANCHOR + timedelta(seconds=900), paths)
            self.assertEqual(verdicts(r)[4], "mechanism_fail")
            self.assertEqual(r["attribution"], "mechanism_failed")
            self.assertEqual(r["exit_code"], 1)

    # ---- 续批25 刑部审条件2：合法重跑多行口径 ----
    def _succession_row(self, offset, exit_code, **kw):
        row = {"at": iso_cst(ANCHOR + timedelta(seconds=offset)),
               "caller": "watchdog-cron", "exit_code": exit_code, "alarm": None,
               "wake_agent": False, "summary": {}, "queue": {}, "actions": []}
        row.update(kw)
        return row

    def _ensure_row(self, offset, ok):
        return {"schema": "ensure-loops/v1", "mode": "ensure",
                "at": iso_z(ANCHOR + timedelta(seconds=offset)), "ok": ok,
                "steps": [{"name": "watchdog", "ok": True,
                           "after": {"alive": True, "pid": 21113}}],
                "recovered": []}

    def test_succession_double_row_last_row_decides(self):
        # 双行末行业务阻塞：首 exit0、末 exit1+reserve_needed → business_alarm
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.succession = [self._succession_row(21, 0),
                            self._succession_row(
                                80, 1, wake_agent=True,
                                summary={"待派受阻": 4},
                                queue={"reserve_needed": True})]
            r = f.run()
            self.assertEqual(verdicts(r)[6], "business_alarm")
            detail = [s for s in r["steps"] if s["step"] == 6][0]["detail"]
            self.assertIn("窗口内 2 行", detail)
            self.assertIn("首 exit_code=0", detail)
            self.assertIn("末 exit_code=1", detail)
            self.assertNotIn(6, r["mechanism_fail_steps"])
        # 双行末行 ok：首 exit1 业务、末 exit0 无动作（g/h 收尾）→ mechanism_ok
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.succession = [self._succession_row(
                                21, 1, wake_agent=True,
                                queue={"reserve_needed": True}),
                            self._succession_row(80, 0)]
            r = f.run()
            self.assertEqual(verdicts(r)[6], "mechanism_ok")
            detail = [s for s in r["steps"] if s["step"] == 6][0]["detail"]
            self.assertIn("窗口内 2 行", detail)
            self.assertIn("首 exit_code=1", detail)
            self.assertIn("末 exit_code=0", detail)

    def test_succession_first_exit2_last_ok_still_fail(self):
        # 首 exit2（或 alarm 非空）末 ok 仍 fail，不被末行洗白
        for first in (self._succession_row(21, 2, alarm="账本损坏"),
                      self._succession_row(21, 0, alarm="探针异常")):
            with tempfile.TemporaryDirectory() as td:
                f = Fixture(td)
                f.succession = [first, self._succession_row(80, 0)]
                r = f.run()
                self.assertEqual(verdicts(r)[6], "mechanism_fail")
                self.assertEqual(r["attribution"], "mechanism_failed")
                self.assertIn("不被末行洗白",
                              [s for s in r["steps"] if s["step"] == 6][0]["detail"])

    def test_ensure_false_then_true_explained_ok(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.ensure = [self._ensure_row(4, False), self._ensure_row(40, True)]
            r = f.run()
            v = verdicts(r)
            self.assertEqual(v[1], "mechanism_ok")
            self.assertEqual(v[8], "mechanism_ok")
            for no in (1, 8):
                self.assertIn("已解释复验",
                              [s for s in r["steps"] if s["step"] == no][0]["detail"])
            self.assertEqual(r["attribution"], "business_blocked")  # 其余业务步照旧

    def test_ensure_true_then_true_repeat_fail(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.ensure = [self._ensure_row(4, True), self._ensure_row(40, True)]
            r = f.run()
            v = verdicts(r)
            self.assertEqual(v[1], "mechanism_fail")
            self.assertEqual(v[8], "mechanism_fail")
            self.assertEqual(r["attribution"], "mechanism_failed")

    def test_ensure_false_then_false_fail(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.ensure = [self._ensure_row(4, False), self._ensure_row(40, False)]
            r = f.run()
            v = verdicts(r)
            self.assertEqual(v[1], "mechanism_fail")
            self.assertEqual(v[8], "mechanism_fail")
            self.assertEqual(r["attribution"], "mechanism_failed")

    def test_ensure_over_two_rows_and_routine_double_still_fail(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            f.ensure = [self._ensure_row(4, False), self._ensure_row(40, True),
                        self._ensure_row(70, True)]
            r = f.run()
            self.assertEqual(verdicts(r)[1], "mechanism_fail")
            self.assertEqual(verdicts(r)[8], "mechanism_fail")
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)  # routine 无合法重跑，双行保持 fail
            f.routine = [dict(f.routine),
                         dict(f.routine, at=iso_z(ANCHOR + timedelta(seconds=90)))]
            r = f.run()
            self.assertEqual(verdicts(r)[7], "mechanism_fail")


    # ---- 审查修复1：坏行归属/strict解码/U+2028/深嵌套（刑部审P1/P2/P3）----
    def _write_ensure_raw(self, td, lines):
        f = Fixture(td)
        paths = f.write()
        (Path(td) / "ensure-loops.jsonl").write_bytes(
            b"\n".join(lines) + b"\n")
        return f, paths

    def _ensure_json(self, offset, **kw):
        row = self._ensure_row(offset, True)
        row.update(kw)
        return json.dumps(row, ensure_ascii=False).encode("utf-8")

    def test_bad_line_in_window_downgrades_unknown_named(self):
        # 窗内/相邻区间坏行：旧行→坏行→窗内行，有效行不遮蔽
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(-3600), b"{bad json", self._ensure_json(4)])
            r = classify(ANCHOR, NOW, paths)
            v = verdicts(r)
            self.assertEqual(v[1], "unknown_missing")
            self.assertEqual(v[8], "unknown_missing")
            detail = [s for s in r["steps"] if s["step"] == 1][0]["detail"]
            self.assertIn("行号 [2]", detail)
            self.assertEqual(r["attribution"], "unknown")
            self.assertEqual(r["exit_code"], 2)
        # 相邻区间另一侧：窗内行→坏行→后轮行，同样无法排除属本轮
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(4), b"not json", self._ensure_json(3600)])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")

    def test_bad_line_outside_window_marked_not_downgraded(self):
        # 窗外旧坏行：旧行→坏行→旧行→窗内行，detail 明标不降级，
        # 历史坏行不永久毒化（整轮仍 business_blocked 非 unknown）
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(-7200), b"{bad", self._ensure_json(-3600),
                self._ensure_json(4)])
            r = classify(ANCHOR, NOW, paths)
            v = verdicts(r)
            self.assertEqual(v[1], "mechanism_ok")
            self.assertEqual(v[8], "mechanism_ok")
            detail = [s for s in r["steps"] if s["step"] == 1][0]["detail"]
            self.assertIn("窗口外", detail)
            self.assertIn("明标不降级", detail)
            self.assertEqual(r["attribution"], "business_blocked")
            self.assertEqual(r["exit_code"], 3)

    # ---- 审查修复2：文件尾坏行保守 suspect detail 分型（判定不变）----
    def _step1_detail(self, r):
        return [s for s in r["steps"] if s["step"] == 1][0]["detail"]

    def test_tail_bad_line_detail_distinct_from_in_window(self):
        # 文件尾坏行：窗内好行→坏行（无下一好行），detail 明标尾部
        # 未闭合保守 suspect，不冒充窗内坏行；判定仍 unknown
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(4), b"{bad tail"])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")
            detail = self._step1_detail(r)
            self.assertIn("文件尾坏行（行号 [2]）区间未闭合保守 suspect",
                          detail)
            self.assertNotIn("落在窗口内/相邻区间", detail)
            self.assertEqual(r["exit_code"], 2)
        # prev 远早于窗的文件尾坏行同样保守 suspect（mtime/prev 早
        # 不作不降级依据），detail 仍标文件尾未闭合
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(-7200), b"{bad old tail"])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")
            self.assertIn("文件尾坏行（行号 [2]）", self._step1_detail(r))
        # 下一好行落盘闭合区间后归窗外自解：旧行→坏行→旧行→窗内行
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(-7200), b"{bad", self._ensure_json(-3600),
                self._ensure_json(4)])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "mechanism_ok")
            self.assertNotIn("文件尾坏行", self._step1_detail(r))
        # 文件尾坏行在窗后好行之后：区间全在窗外，明标不降级
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(4), self._ensure_json(3600), b"{bad later"])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "mechanism_ok")
            detail = self._step1_detail(r)
            self.assertIn("窗口外", detail)
            self.assertNotIn("保守 suspect", detail)

    def test_mixed_window_and_tail_bad_lines_named_separately(self):
        # 窗内坏行+文件尾坏行同文件：两类行号分开点名互不混报
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(-3600), b"{bad in", self._ensure_json(4),
                b"{bad tail"])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")
            detail = self._step1_detail(r)
            self.assertIn("坏行（行号 [2]）落在窗口内/相邻区间", detail)
            self.assertIn("文件尾坏行（行号 [4]）区间未闭合保守 suspect",
                          detail)

    def test_head_and_unanchored_bad_line_detail(self):
        # 文件头坏行：坏行→窗内行，左侧未闭合分型明标
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                b"{bad head", self._ensure_json(4)])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")
            detail = self._step1_detail(r)
            self.assertIn("文件头坏行（行号 [1]）左侧区间未闭合保守 suspect",
                          detail)
            self.assertNotIn("文件尾坏行", detail)
        # 无好行锚点：整文件只有坏行，无锚分型明标不冒充文件尾
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [b"{bad only"])
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")
            detail = self._step1_detail(r)
            self.assertIn("无好行锚点", detail)
            self.assertNotIn("文件尾坏行", detail)

    def test_non_utf8_and_deep_nesting_structured_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [b"\xff\xfe{bad"])
            rows, bad, err = read_jsonl(paths["ensure"])
            self.assertEqual((rows, bad), ([], []))
            self.assertIn("非 UTF-8", err)
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")
            self.assertEqual(r["attribution"], "unknown")
            self.assertEqual(r["exit_code"], 2)
        # 深嵌套 20000 层计坏行不抛栈，落在窗内行后降 unknown
        with tempfile.TemporaryDirectory() as td:
            deep = ("[" * 20000 + "]" * 20000).encode()
            _f, paths = self._write_ensure_raw(
                td, [self._ensure_json(4), deep])
            rows, bad, err = read_jsonl(paths["ensure"])
            self.assertIsNone(err)
            self.assertEqual(bad, [2])
            self.assertEqual(len(rows), 1)
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "unknown_missing")

    def test_u2028_in_json_string_not_split(self):
        with tempfile.TemporaryDirectory() as td:
            _f, paths = self._write_ensure_raw(td, [
                self._ensure_json(4, note="甲\u2028乙\u2029丙")])
            rows, bad, err = read_jsonl(paths["ensure"])
            self.assertIsNone(err)
            self.assertEqual((len(rows), bad), (1, []))
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[1], "mechanism_ok")

    def test_watchdog_relay_non_utf8_deep_nesting_fail_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            paths = f.write()
            (Path(td) / "relay-status.json").write_bytes(b"\xff\xfe")
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[5], "mechanism_fail")
        with tempfile.TemporaryDirectory() as td:
            f = Fixture(td)
            paths = f.write()
            (Path(td) / "watchdog-status.json").write_text(
                "[" * 20000 + "]" * 20000, encoding="utf-8")
            paths["watchdog_explicit"] = True
            r = classify(ANCHOR, NOW, paths)
            self.assertEqual(verdicts(r)[4], "mechanism_fail")
            self.assertIn("深嵌套",
                          [s for s in r["steps"] if s["step"] == 4][0]["detail"])

    def test_cli_usage_error_exit2_and_business_exit3(self):
        script = Path(__file__).resolve().parent / "patrol_attribution.py"
        bad = subprocess.run([sys.executable, str(script), "--anchor", "不是时刻"],
                             capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        with tempfile.TemporaryDirectory() as td:
            Fixture(td).write()
            ok = subprocess.run(
                [sys.executable, str(script), "--data-dir", td,
                 "--anchor", "2026-12-19T20:46:52+08:00",
                 "--now", "2026-12-19T20:49:52+08:00"],
                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 3, ok.stdout + ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["attribution"], "business_blocked")


if __name__ == "__main__":
    unittest.main(verbosity=2)
