#!/usr/bin/env python3
"""ledger_read 账本读簇特征化测试（外审修复24 第十七刀，拆前先立
测试网）。

簇：_load_ledger + read_ledger，共 2 名。纯干净簇已抽尽（余孤立
常量/哨兵例外散落五处、净减近零），本刀按口径放宽选牵文件读但
不牵账本写/mutate_ledger 的最小簇：依赖仅已切 pure_facts
（LedgerCorrupt/empty_ledger/_ledger_fingerprint）+ stdlib
（json/time/fcntl/Path），无可变全局读写、无账本写（原账本文件
永不改写；文件副作用仅损坏时写 .corrupt-* 备份副本、read_ledger
建 .lock 锁文件加共享锁）、无循环导入。批次门簇仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，留专项。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。夹具全在临时目录，不读生产账本、不靠 monkeypatch。
跑法：python3 scripts/test_execution_loop_ledger_read.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402


def _welded(doc):
    doc.setdefault("meta", {}).setdefault("daily_spawn", {})
    doc["meta"].setdefault("version", 0)
    doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
    return doc


class LedgerRead(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "commitments.json"

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, doc):
        self.path.write_text(json.dumps(doc, ensure_ascii=False),
                             encoding="utf-8")
        return self.path.read_bytes()

    def _backups(self):
        return sorted(self.dir.glob("commitments.json.corrupt-*"))

    def test_load_missing_returns_empty_no_side_effect(self):
        doc = el._load_ledger(self.path)
        self.assertEqual(doc, el.empty_ledger())
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_read_missing_returns_empty_no_lock_no_mkdir(self):
        missing = self.dir / "sub" / "commitments.json"
        doc = el.read_ledger(str(missing))
        self.assertEqual(doc, el.empty_ledger())
        self.assertFalse((self.dir / "sub").exists())

    def test_load_valid_welded_roundtrip_bytes_unchanged(self):
        doc = _welded({"commitments": [{"id": "A-1"}],
                       "meta": {"version": 3}, "batches": []})
        before = self._write(doc)
        got = el._load_ledger(self.path)
        self.assertEqual(got["commitments"], [{"id": "A-1"}])
        self.assertEqual(got["meta"]["version"], 3)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self._backups(), [])
        self.assertFalse((self.dir / "commitments.json.lock").exists())

    def test_read_valid_str_path_creates_lock_bytes_unchanged(self):
        doc = _welded({"commitments": [{"id": "A-1"}],
                       "meta": {"version": 1}, "batches": []})
        before = self._write(doc)
        got = el.read_ledger(str(self.path))
        self.assertEqual(got["commitments"], [{"id": "A-1"}])
        self.assertTrue((self.dir / "commitments.json.lock").exists())
        self.assertEqual(self.path.read_bytes(), before)

    def test_load_empty_without_meta_fills_defaults(self):
        self._write({"commitments": []})
        got = el._load_ledger(self.path)
        self.assertEqual(got["meta"]["daily_spawn"], {})
        self.assertEqual(got["meta"]["version"], 0)

    def test_load_meta_partial_fills_defaults(self):
        self._write({"commitments": [], "meta": {"note": "x"}})
        got = el._load_ledger(self.path)
        self.assertEqual(got["meta"]["note"], "x")
        self.assertEqual(got["meta"]["daily_spawn"], {})
        self.assertEqual(got["meta"]["version"], 0)

    def test_load_batches_and_compass_welded(self):
        doc = _welded({"commitments": [], "meta": {"version": 2},
                       "batches": [{"id": "B-1"}],
                       "compass_baseline": {"sha": "abc"}})
        self._write(doc)
        got = el._load_ledger(self.path)
        self.assertEqual(got["batches"], [{"id": "B-1"}])
        self.assertEqual(got["compass_baseline"], {"sha": "abc"})

    def test_load_string_version_welded_kept_as_is(self):
        doc = _welded({"commitments": [], "meta": {"version": "2"},
                       "batches": []})
        self._write(doc)
        got = el._load_ledger(self.path)
        self.assertEqual(got["meta"]["version"], "2")

    def test_load_invalid_json_corrupt_backup_original_kept(self):
        self.path.write_bytes(b"{not json")
        with self.assertRaises(el.LedgerCorrupt) as cm:
            el._load_ledger(self.path)
        self.assertIn("承诺账本损坏", str(cm.exception))
        backups = self._backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"{not json")
        self.assertEqual(self.path.read_bytes(), b"{not json")

    def test_load_shape_errors_corrupt_with_backup(self):
        bad_docs = [
            ["not", "dict"],
            {"commitments": "nope"},
            {"commitments": [], "meta": "nope"},
            {"commitments": [], "batches": "nope"},
            {"commitments": [], "compass_baseline": "nope"},
            {"meta": {}},
        ]
        for bad in bad_docs:
            with self.subTest(bad=bad):
                before = self._write(bad)
                with self.assertRaises(el.LedgerCorrupt):
                    el._load_ledger(self.path)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertTrue(self._backups())

    def test_load_version_non_int_refused(self):
        doc = {"commitments": [], "meta": {"version": "x"}}
        self._write(doc)
        with self.assertRaises(el.LedgerCorrupt) as cm:
            el._load_ledger(self.path)
        self.assertIn("meta.version 不是整数", str(cm.exception))

    def test_load_nonempty_missing_fingerprint_refused(self):
        for doc in (
                {"commitments": [{"id": "A-1"}], "meta": {"version": 0}},
                {"commitments": [], "meta": {"version": 5}},
                {"commitments": [],
                 "meta": {"version": 0, "daily_spawn": {"2026-12-20": 1}}},
                {"commitments": [], "meta": {"version": 0},
                 "batches": [{"id": "B-1"}]},
        ):
            with self.subTest(doc=doc):
                before = self._write(doc)
                with self.assertRaises(el.LedgerCorrupt) as cm:
                    el._load_ledger(self.path)
                self.assertIn("缺 meta.fingerprint", str(cm.exception))
                self.assertIn("adopt-legacy", str(cm.exception))
                self.assertEqual(self.path.read_bytes(), before)

    def test_load_fingerprint_mismatch_refused(self):
        doc = _welded({"commitments": [{"id": "A-1"}],
                       "meta": {"version": 1}, "batches": []})
        doc["commitments"].append({"id": "HAND-EDIT"})
        before = self._write(doc)
        with self.assertRaises(el.LedgerCorrupt) as cm:
            el._load_ledger(self.path)
        self.assertIn("账本指纹不符", str(cm.exception))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(self._backups())

    def test_read_corrupt_raises_backup_and_lock(self):
        self.path.write_bytes(b"\xff\xfe broken")
        with self.assertRaises(el.LedgerCorrupt):
            el.read_ledger(self.path)
        self.assertTrue(self._backups())
        self.assertTrue((self.dir / "commitments.json.lock").exists())
        self.assertEqual(self.path.read_bytes(), b"\xff\xfe broken")


if __name__ == "__main__":
    unittest.main(verbosity=2)
