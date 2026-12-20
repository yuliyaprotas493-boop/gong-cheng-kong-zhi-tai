#!/usr/bin/env python3
"""reconcile 对账簇特征化测试（外审修复25 第十八刀，拆前先立
测试网）。

簇：FINISHED_UNLEDGERED_WINDOW_SEC + reconcile，共 2 名。按
外审修复24 已裁定放宽口径选依赖干净者中净减最大簇：reconcile
只读对账（read_ledger/load_workers/file_sha256/relay 投影读），
不牵账本写/mutate_ledger、不牵批次门可变全局，依赖仅已切
helpers/quota/workers/supervisor_alerts/pure_facts/ledger_read
+ stdlib，文件副作用仅入参派生（read_ledger 的 .lock/损坏备份，
同第十七刀已裁定），无循环导入。批次门簇仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，
留专项；adopt_legacy_ledger/mutate_ledger 直写账本不切。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后
仍须全绿）。夹具全在临时目录，不读生产账本、不靠 monkeypatch。
跑法：python3 scripts/test_execution_loop_reconcile.py"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = datetime(2026, 12, 20, 5, 0, 0, tzinfo=timezone.utc)


def _fmt(dt):
    return el.fmt_time(dt)


class Reconcile(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ledger = self.dir / "commitments.json"
        self.workers = self.dir / "workers-live.json"

    def tearDown(self):
        self._tmp.cleanup()

    def _write_ledger(self, items, batches=None, weld=True):
        doc = {"commitments": items,
               "meta": {"version": 3, "daily_spawn": {}}}
        if batches is not None:
            doc["batches"] = batches
        if weld:
            doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        return self.ledger.read_bytes()

    def _write_workers(self, workers):
        self.workers.write_text(
            json.dumps({"workers": workers}, ensure_ascii=False),
            encoding="utf-8")

    def _item(self, cid, status, wid=None, **kw):
        it = {"id": cid, "状态": status, "目标": f"目标{cid}",
              "登记id": wid or f"route-{cid}"}
        it.update(kw)
        return it

    def _worker(self, wid, ago_min=1, finished_hours_ago=None, **kw):
        w = {"id": wid, "name": wid, "fn": "工部", "task": "自测",
             "heartbeatAt": _fmt(NOW - timedelta(minutes=ago_min))}
        if finished_hours_ago is not None:
            w["finishedAt"] = _fmt(
                NOW - timedelta(hours=finished_hours_ago))
            w["heartbeatAt"] = w["finishedAt"]
        w.update(kw)
        return w

    def _types(self, rep):
        return [(a["type"], a["id"]) for a in rep["alerts"]]

    def test_constant_and_default_ttl(self):
        self.assertEqual(el.FINISHED_UNLEDGERED_WINDOW_SEC, 24 * 3600)
        import inspect
        sig = inspect.signature(el.reconcile)
        self.assertEqual(sig.parameters["ttl_sec"].default,
                         el.HEARTBEAT_TTL_SEC)

    def test_ttl_illegal_refused(self):
        for bad in (None, 0, -1, el.HEARTBEAT_TTL_SEC + 1):
            with self.assertRaises(ValueError):
                el.reconcile(self.ledger, self.workers, NOW,
                             ttl_sec=bad)

    def test_missing_files_alert_not_silent(self):
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertEqual(rep["schema"], "execution-loop-reconcile/v1")
        self.assertFalse(rep["ok"])
        self.assertIn(("登记表不可读", ""), self._types(rep))
        self.assertNotIn(("账本未焊CAS", ""), self._types(rep))
        self.assertEqual(rep["commitments"], 0)
        self.assertEqual(rep["finished_unledgered_window_hours"], 24)

    def test_empty_ledger_without_fingerprint_alerts_cas(self):
        self.ledger.write_text(json.dumps(
            {"commitments": [],
             "meta": {"version": 0, "daily_spawn": {}}}),
            encoding="utf-8")
        self._write_workers([])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("账本未焊CAS", ""), self._types(rep))

    def test_clean_running_ok_and_ledger_unchanged(self):
        before = self._write_ledger([self._item("T1", "在跑")])
        self._write_workers([self._worker("route-T1")])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertTrue(rep["ok"], rep["alerts"])
        self.assertEqual(rep["ledger_running"], ["T1"])
        self.assertEqual(rep["workers_running"], ["route-T1"])
        self.assertEqual(rep["ledger_version"], 3)
        self.assertTrue(rep["ledger_fingerprint"])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_running_without_registration(self):
        self._write_ledger([self._item("T1", "在跑")])
        self._write_workers([])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("说了没派-在跑无登记", "T1"), self._types(rep))

    def test_running_stale_heartbeat(self):
        self._write_ledger([self._item("T1", "在跑")])
        self._write_workers([self._worker("route-T1", ago_min=11)])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("心跳过期-在跑无活心跳", "T1"),
                      self._types(rep))
        self.assertNotIn(("登记过期未收工", "route-T1"),
                         self._types(rep))

    def test_running_ghost_unledgered(self):
        self._write_ledger([])
        self._write_workers([self._worker("ghost")])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("登记无账", "ghost"), self._types(rep))

    def test_running_status_mismatch(self):
        self._write_ledger([self._item(
            "T1", "待派", 巡检时间=_fmt(NOW + timedelta(hours=1)))])
        self._write_workers([self._worker("route-T1")])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("状态错位", "T1"), self._types(rep))

    def test_expired_unfinished_named(self):
        self._write_ledger([])
        self._write_workers([self._worker("old", ago_min=11)])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("登记过期未收工", "old"), self._types(rep))
        self.assertEqual(rep["workers_expired_unfinished"], ["old"])

    def test_finished_in_window_unledgered(self):
        self._write_ledger([])
        self._write_workers(
            [self._worker("fin", finished_hours_ago=1)])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("finished登记无账", "fin"), self._types(rep))
        self.assertEqual(rep["workers_finished_unledgered"], ["fin"])
        self.assertEqual(
            rep["finished_unledgered_outside_window_count"], 0)

    def test_finished_outside_window_count_only(self):
        self._write_ledger([])
        self._write_workers(
            [self._worker("fin", finished_hours_ago=25)])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertNotIn(("finished登记无账", "fin"),
                         self._types(rep))
        self.assertEqual(
            rep["finished_unledgered_outside_window_count"], 1)

    def test_backfill_double_condition_only(self):
        self._write_ledger([])
        self._write_workers([
            self._worker("backfill-a", finished_hours_ago=1,
                         name="补登已交付甲"),
            self._worker("backfill-b", finished_hours_ago=1),
        ])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertEqual(rep["finished_backfill_excluded_count"], 1)
        self.assertIn(("finished登记无账", "backfill-b"),
                      self._types(rep))

    def test_overdue_patrol_and_stale_dispatchable(self):
        self._write_ledger([
            self._item("T1", "阻塞",
                       巡检时间=_fmt(NOW - timedelta(hours=1))),
            self._item("T2", "待派", 可派=True,
                       任务书=str(self.dir / "不存在.md"),
                       任务书指纹="x",
                       巡检时间=_fmt(NOW + timedelta(hours=1))),
        ])
        self._write_workers([])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("阻塞超巡检", "T1"), self._types(rep))
        self.assertIn(("可派失效", "T2"), self._types(rep))

    def test_unknown_and_claim_alerts(self):
        self._write_ledger([
            self._item("T1", "未知",
                       巡检时间=_fmt(NOW + timedelta(hours=1))),
            self._item("T2", "待派",
                       巡检时间=_fmt(NOW + timedelta(hours=1)),
                       领取={"holder": "甲", "token_hash": "h",
                             "expires_at": _fmt(
                                 NOW - timedelta(hours=1))}),
            self._item("T3", "完成",
                       领取={"holder": "乙", "token_hash": "h",
                             "expires_at": _fmt(
                                 NOW + timedelta(hours=1))}),
        ])
        self._write_workers([])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("未知待裁定", "T1"), self._types(rep))
        self.assertIn(("领取过期可回收", "T2"), self._types(rep))
        self.assertIn(("领取状态错位", "T3"), self._types(rep))

    def test_auto_ledger_pending_prepare_and_dispose(self):
        self._write_ledger([
            self._item("T1", "阻塞", 开路自动入账=True,
                       巡检时间=_fmt(NOW + timedelta(hours=1))),
            self._item("T2", "阻塞", 开路自动入账=True,
                       巡检时间=_fmt(NOW + timedelta(hours=1))),
        ])
        self._write_workers([
            self._worker("route-T1"),
            self._worker("route-T2", finished_hours_ago=1),
        ])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("开路自动入账待prepare", "T1"),
                      self._types(rep))
        self.assertIn(("开路自动入账待处置", "T2"), self._types(rep))
        self.assertEqual(rep["auto_ledger_pending_prepare_count"], 2)
        self.assertEqual(rep["auto_ledger_pending_prepare_ids"],
                         ["T1", "T2"])

    def test_relay_projection_mismatch_and_unreadable(self):
        self._write_ledger([])
        self._write_workers([])
        (self.dir / "relay-status.json").write_text(
            json.dumps({"pending_authorized": ["NOPE"]}),
            encoding="utf-8")
        (self.dir / "relay-state.json").write_text(
            json.dumps({"packets": {"p1": {
                "commitment_id": "NOPE2"}}}), encoding="utf-8")
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("投影不一致-relay-status", "NOPE"),
                      self._types(rep))
        self.assertIn(("投影不一致-relay-state", "NOPE2"),
                      self._types(rep))
        (self.dir / "relay-status.json").write_text(
            "{坏", encoding="utf-8")
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertIn(("投影不可读-relay-status", ""),
                      self._types(rep))

    def test_batches_counted_open_listed(self):
        self._write_ledger([], batches=[
            {"batch_id": "B1", "状态": "已收口"},
            {"batch_id": "B2", "状态": "进行中",
             "成员承诺ids": [], "监督真id": "sup-1"},
        ])
        self._write_workers([self._worker("sup-1")])
        rep = el.reconcile(self.ledger, self.workers, NOW)
        self.assertEqual(rep["batches"], 2)
        self.assertEqual(rep["batches_open"], ["B2"])
        self.assertIsInstance(rep["batch_supervisor_alert_count"],
                              int)


if __name__ == "__main__":
    unittest.main(verbosity=2)
