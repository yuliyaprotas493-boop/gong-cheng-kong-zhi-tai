#!/usr/bin/env python3
"""workers 登记表读取/在跑判定簇特征化测试（外审修复17 第十刀，拆前先立测试网）。

簇：HEARTBEAT_TTL_SEC、load_workers、worker_state、
ledger_running_worker_ids、unledgered_running_warning。
依赖仅已切模块（helpers 的 parse_time/is_paused、quota 的
worker_ids_of）+stdlib，不读原文件可变全局、无账本写路径
（ledger_running_worker_ids 只读传入 doc dict）。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须全绿）。
夹具全为内存 dict 与临时目录，不读生产账本/workers-live 真值。
跑法：python3 scripts/test_execution_loop_workers.py"""
import inspect
import json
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


def ts(dt):
    return dt.astimezone(TZ8).isoformat(timespec="seconds")


def worker(wid, hb_age_sec=60, **over):
    w = {"id": wid, "heartbeatAt": ts(NOW - timedelta(seconds=hb_age_sec))}
    w.update(over)
    return w


def item(cid, **over):
    d = {"id": cid, "状态": "在跑", "目标": "工程控制台维护"}
    d.update(over)
    return d


class TestConstant(unittest.TestCase):
    def test_ttl_value_and_defaults(self):
        self.assertEqual(el.HEARTBEAT_TTL_SEC, 600)
        self.assertEqual(
            inspect.signature(el.worker_state).parameters["ttl_sec"].default,
            600)
        self.assertEqual(
            inspect.signature(el.ledger_running_worker_ids)
            .parameters["ttl_sec"].default, 600)


class TestLoadWorkers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file(self):
        workers, err = el.load_workers(self.dir / "nope.json")
        self.assertIsNone(workers)
        self.assertIn("登记表不存在", err)

    def test_ok_list_and_extra_keys(self):
        p = self.dir / "w.json"
        p.write_text(json.dumps({"workers": [{"id": "a"}], "meta": 1}),
                     encoding="utf-8")
        workers, err = el.load_workers(str(p))  # str 路径亦可
        self.assertEqual(workers, [{"id": "a"}])
        self.assertEqual(err, "")

    def test_empty_list_ok(self):
        p = self.dir / "w.json"
        p.write_text('{"workers": []}', encoding="utf-8")
        self.assertEqual(el.load_workers(p), ([], ""))

    def test_bad_json(self):
        p = self.dir / "w.json"
        p.write_text("{bad", encoding="utf-8")
        workers, err = el.load_workers(p)
        self.assertIsNone(workers)
        self.assertIn("登记表读不了", err)
        self.assertIn("不假装无人登记", err)

    def test_workers_not_list(self):
        for payload in ('{"workers": {}}', '{"workers": "x"}', '{}'):
            p = self.dir / "w.json"
            p.write_text(payload, encoding="utf-8")
            workers, err = el.load_workers(p)
            self.assertIsNone(workers, payload)
            self.assertIn("登记表读不了", err, payload)

    def test_doc_not_dict(self):
        p = self.dir / "w.json"
        p.write_text('[{"id": "a"}]', encoding="utf-8")
        workers, err = el.load_workers(p)
        self.assertIsNone(workers)
        self.assertIn("登记表读不了", err)


class TestWorkerState(unittest.TestCase):
    def test_fresh_running(self):
        self.assertEqual(el.worker_state(worker("a", 60), NOW), "running")

    def test_exactly_ttl_running_ttl_plus_one_expired(self):
        self.assertEqual(el.worker_state(worker("a", 600), NOW), "running")
        self.assertEqual(el.worker_state(worker("a", 601), NOW), "expired")

    def test_finished_takes_precedence_over_fresh_heartbeat(self):
        w = worker("a", 10, finishedAt=ts(NOW))
        self.assertEqual(el.worker_state(w, NOW), "finished")

    def test_finished_empty_string_not_finished(self):
        w = worker("a", 10, finishedAt="")
        self.assertEqual(el.worker_state(w, NOW), "running")

    def test_started_at_fallback(self):
        w = {"id": "a", "startedAt": ts(NOW - timedelta(seconds=30))}
        self.assertEqual(el.worker_state(w, NOW), "running")
        w2 = {"id": "a", "heartbeatAt": "", "startedAt": ts(NOW)}
        self.assertEqual(el.worker_state(w2, NOW), "running")

    def test_missing_or_unparseable_heartbeat_expired(self):
        self.assertEqual(el.worker_state({"id": "a"}, NOW), "expired")
        self.assertEqual(
            el.worker_state({"id": "a", "heartbeatAt": "不是时间"}, NOW),
            "expired")

    def test_future_heartbeat_running(self):
        w = {"id": "a", "heartbeatAt": ts(NOW + timedelta(seconds=3600))}
        self.assertEqual(el.worker_state(w, NOW), "running")

    def test_custom_ttl(self):
        self.assertEqual(el.worker_state(worker("a", 120), NOW, ttl_sec=60),
                         "expired")
        self.assertEqual(el.worker_state(worker("a", 120), NOW, ttl_sec=120),
                         "running")


class TestLedgerRunningWorkerIds(unittest.TestCase):
    def test_counted_vs_unledgered(self):
        doc = {"commitments": [item("P1", 登记id="w1")]}
        counted, unledgered = el.ledger_running_worker_ids(
            doc, [worker("w1"), worker("w2")], NOW)
        self.assertEqual(counted, ["w1"])
        self.assertEqual(unledgered, ["w2"])

    def test_fallback_to_commitment_id(self):
        doc = {"commitments": [item("w1")]}
        counted, unledgered = el.ledger_running_worker_ids(
            doc, [worker("w1")], NOW)
        self.assertEqual((counted, unledgered), (["w1"], []))

    def test_registration_id_list(self):
        doc = {"commitments": [item("P1", 登记id=["w1", "w2"])]}
        counted, unledgered = el.ledger_running_worker_ids(
            doc, [worker("w1"), worker("w2"), worker("w3")], NOW)
        self.assertEqual(counted, ["w1", "w2"])
        self.assertEqual(unledgered, ["w3"])

    def test_non_running_status_not_counted(self):
        for status in ("待派", "待审", "完成", "阻塞", "未知"):
            doc = {"commitments": [item("P1", 状态=status, 登记id="w1")]}
            counted, unledgered = el.ledger_running_worker_ids(
                doc, [worker("w1")], NOW)
            self.assertEqual((counted, unledgered), ([], ["w1"]), status)

    def test_paused_running_item_not_counted(self):
        doc = {"commitments": [item("P1", 目标="种种开发", 登记id="w1")]}
        counted, unledgered = el.ledger_running_worker_ids(
            doc, [worker("w1")], NOW)
        self.assertEqual((counted, unledgered), ([], ["w1"]))

    def test_expired_and_finished_workers_excluded(self):
        doc = {"commitments": [item("P1", 登记id="w1"),
                               item("P2", 登记id="w2")]}
        workers = [worker("w1", 601),
                   worker("w2", 10, finishedAt=ts(NOW))]
        self.assertEqual(el.ledger_running_worker_ids(doc, workers, NOW),
                         ([], []))

    def test_duplicate_registration_dedup_first_wins(self):
        doc = {"commitments": [item("P1", 登记id="w1")]}
        workers = [worker("w1", 10), worker("w1", 20)]
        counted, unledgered = el.ledger_running_worker_ids(doc, workers, NOW)
        self.assertEqual((counted, unledgered), (["w1"], []))

    def test_workers_none_and_empty(self):
        doc = {"commitments": [item("P1", 登记id="w1")]}
        self.assertEqual(el.ledger_running_worker_ids(doc, None, NOW),
                         ([], []))
        self.assertEqual(el.ledger_running_worker_ids(doc, [], NOW),
                         ([], []))

    def test_worker_without_id_unledgered_none(self):
        doc = {"commitments": []}
        w = {"heartbeatAt": ts(NOW)}
        counted, unledgered = el.ledger_running_worker_ids(doc, [w], NOW)
        self.assertEqual((counted, unledgered), ([], [None]))

    def test_custom_ttl_passed_through(self):
        doc = {"commitments": [item("P1", 登记id="w1")]}
        counted, unledgered = el.ledger_running_worker_ids(
            doc, [worker("w1", 120)], NOW, ttl_sec=60)
        self.assertEqual((counted, unledgered), ([], []))


class TestUnledgeredWarning(unittest.TestCase):
    def test_empty_and_none_blank(self):
        self.assertEqual(el.unledgered_running_warning([]), "")
        self.assertEqual(el.unledgered_running_warning(None), "")

    def test_warning_content(self):
        msg = el.unledgered_running_warning(["w1", "w2"])
        self.assertIn("无账在跑 2 路", msg)
        self.assertIn("w1、w2", msg)
        self.assertIn("不计入储备/gap", msg)
        self.assertIn("不得以无账在跑压 reserve_needed=false", msg)

    def test_non_string_ids_stringified(self):
        msg = el.unledgered_running_warning([None, 7])
        self.assertIn("无账在跑 2 路", msg)
        self.assertIn("None、7", msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
