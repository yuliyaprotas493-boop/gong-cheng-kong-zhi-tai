#!/usr/bin/env python3
"""家族/额度预检簇特征化测试（外审修复14 第七刀，拆前先立测试网）。

锁定 execution_loop 家族/额度预检现行为：_quota_remain 真读提取、
_age_fact 取整边界、_sanitize 非有限数净化、_bindings_facts/_quota_facts
事实提取（缺失/损坏/结构坏/指纹/过期）、_seat_binding_decide 绑定一致性
判定（未核实明标不拦、过期/指纹不符/同家族拦）、family_quota_precheck
额度 0 拦/未知拦/真读放行、worker_ids_of。经 execution_loop 入口导入，
拆分前后同一口径（re-export 后仍须全绿）。夹具全用临时文件，
不读生产 quota-live/seat-bindings 真值作断言。
跑法：python3 scripts/test_execution_loop_quota.py"""
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402
from seat_bindings import bindings_fingerprint  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone(timedelta(hours=8)))
FRESH = "2026-12-20T11:00:00+08:00"          # 1 小时前
STALE = "2026-12-18T00:00:00+08:00"          # >26 小时前
FUTURE = "2026-12-20T13:00:00+08:00"         # 未来 1 小时


def _write(td, name, doc):
    p = Path(td) / name
    p.write_text(doc if isinstance(doc, str)
                 else json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(p)


def _quota_doc(providers, fetched=FRESH, **extra):
    doc = {"providers": providers, "fetched_at": fetched}
    doc.update(extra)
    return doc


def _provider(name, remain):
    return {"provider": name, "ok": True,
            "lanes": [{"remain_week_pct": remain}]}


def _seat(slug, role, family, channel, verified=True):
    seat = {"slug": slug, "role": role, "family": family,
            "channel": channel, "claimedProvider": channel}
    if verified:
        seat.update({"verificationStatus": "已核实", "bindingVerified": True,
                     "verifiedAt": FRESH})
    else:
        seat.update({"verificationStatus": "未核实",
                     "bindingVerified": False})
    return seat


def _bindings_doc(seats, generated=FRESH, fingerprint="auto"):
    doc = {"seats": seats, "generatedAt": generated}
    if fingerprint == "auto":
        doc["fingerprint"] = bindings_fingerprint(doc)
    elif fingerprint is not None:
        doc["fingerprint"] = fingerprint
    return doc


def _good_seats():
    return [_seat("gongbu-1", "工部", "GLM", "glm"),
            _seat("xingbu", "刑部", "MiniMax", "minimax")]


def _item(**over):
    item = {"id": "T-1", "负责席": "工部一席", "审查席": "刑部",
            "负责家族": "GLM", "审查家族": "MiniMax",
            "负责通道": "glm", "审查通道": "minimax"}
    item.update(over)
    return item


class ConstantsCase(unittest.TestCase):
    def test_quota_constants(self):
        self.assertEqual(el.QUOTA_MAX_AGE_SEC, 26 * 3600)
        self.assertEqual(el.DEFAULT_QUOTA_LIVE.name, "quota-live.json")
        self.assertEqual(el.DEFAULT_QUOTA_LIVE.parent.name, "data")
        self.assertEqual(el.DEFAULT_QUOTA_LIVE.parent.parent.name, "backend")

    def test_binding_seat_aliases(self):
        self.assertEqual(el._BINDING_SEAT_ALIASES["工部一席"], "gongbu-1")
        self.assertEqual(el._BINDING_SEAT_ALIASES["吏部"], "libu-li")
        self.assertEqual(el._BINDING_SEAT_ALIASES["礼部"], "libu-li2")
        self.assertEqual(len(el._BINDING_SEAT_ALIASES), 8)


class QuotaRemainCase(unittest.TestCase):
    def test_lanes_min(self):
        v, note = el._quota_remain({"lanes": [
            {"remain_week_pct": 56, "remain_5h_pct": 80},
            {"remain_pct": 30}]})
        self.assertEqual(v, 30)
        self.assertIn("30", note)

    def test_zero_is_exhausted_read(self):
        v, _ = el._quota_remain({"lanes": [{"remain_week_pct": 0}]})
        self.assertEqual(v, 0)

    def test_raw_limits_and_balance(self):
        v, _ = el._quota_remain(
            {"raw": {"data": {"limits": [{"remaining": 12}, {"x": 1}]}},
             "balance": 99})
        self.assertEqual(v, 12)

    def test_no_readable_number_is_unknown(self):
        v, note = el._quota_remain({"lanes": [{"remain_week_pct": "56"}]})
        self.assertIsNone(v)
        self.assertIn("无可读", note)
        self.assertIsNone(el._quota_remain({})[0])

    def test_bool_not_a_number(self):
        v, _ = el._quota_remain({"lanes": [{"remain_week_pct": True}],
                                 "remaining": False})
        self.assertIsNone(v)


class AgeFactCase(unittest.TestCase):
    def test_rounding_boundaries(self):
        self.assertEqual(el._age_fact(0.1), 1)        # 正数向上
        self.assertEqual(el._age_fact(1.0), 1)
        self.assertEqual(el._age_fact(93600.2), 93601)
        self.assertEqual(el._age_fact(0), 0)
        self.assertEqual(el._age_fact(-0.1), -1)      # 负数向下
        self.assertEqual(el._age_fact(-300.0), -300)
        self.assertEqual(el._age_fact(-300.1), -301)


class SanitizeCase(unittest.TestCase):
    def test_nested_nonfinite_to_none(self):
        out = el._sanitize_json_numbers(
            {"a": float("nan"), "b": [float("inf"), {"c": -float("inf")}],
             "d": 1.5, "e": "x", "f": None})
        self.assertEqual(out, {"a": None, "b": [None, {"c": None}],
                               "d": 1.5, "e": "x", "f": None})

    def test_provider_entry_str_coerced(self):
        out = el._sanitize_provider_entry(
            {"provider": 123, "lanes": [{"remain_pct": float("nan")}]})
        self.assertEqual(out["provider"], "123")
        self.assertIsNone(out["lanes"][0]["remain_pct"])
        self.assertEqual(el._sanitize_provider_entry("raw"), "raw")
        self.assertEqual(
            el._sanitize_provider_entry({"provider": "glm"})["provider"],
            "glm")


class BindingsFactsCase(unittest.TestCase):
    def test_missing(self):
        with tempfile.TemporaryDirectory() as td:
            facts, meta = el._bindings_facts(str(Path(td) / "no.json"), NOW)
        self.assertEqual(facts["state"], "missing")
        self.assertEqual(facts["seats"], [])
        self.assertIsNone(meta["fingerprint"])

    def test_corrupt_and_bad_structure(self):
        with tempfile.TemporaryDirectory() as td:
            bad = _write(td, "b.json", "{not json")
            facts, meta = el._bindings_facts(bad, NOW)
            self.assertEqual(facts["state"], "unreadable")
            self.assertEqual(meta["error_type"], "JSONDecodeError")
            empty = _write(td, "e.json", {"seats": []})
            facts, _ = el._bindings_facts(empty, NOW)
            self.assertEqual(facts["state"], "bad_structure")

    def test_normal_fingerprint_and_seat_fields(self):
        with tempfile.TemporaryDirectory() as td:
            path = _write(td, "s.json", _bindings_doc(_good_seats()))
            facts, meta = el._bindings_facts(path, NOW)
        self.assertEqual(facts["state"], "ok")
        self.assertEqual(facts["fingerprintState"], "ok")
        self.assertEqual(facts["generatedAgeSec"], 3600)
        self.assertEqual(meta["age_sec"], 3600)
        seat = facts["seats"][0]
        self.assertEqual(seat["slug"], "gongbu-1")
        self.assertTrue(seat["bindingVerified"])
        self.assertTrue(seat["verifiedAtOk"])

    def test_fingerprint_mismatch_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            path = _write(td, "s.json",
                          _bindings_doc(_good_seats(), fingerprint="deadbeef"))
            facts, _ = el._bindings_facts(path, NOW)
            self.assertEqual(facts["fingerprintState"], "mismatch")
            path = _write(td, "s2.json",
                          _bindings_doc(_good_seats(), fingerprint=None))
            facts, _ = el._bindings_facts(path, NOW)
            self.assertEqual(facts["fingerprintState"], "missing")


class SeatBindingDecideCase(unittest.TestCase):
    def _decide(self, td, doc, owner="工部一席", reviewer="刑部",
                och="glm", rch="minimax", ofam="GLM", rfam="MiniMax"):
        path = _write(td, "s.json", doc)
        facts, meta = el._bindings_facts(path, NOW)
        return el._seat_binding_decide(owner, reviewer, och, rch,
                                       ofam, rfam, facts, meta)

    def test_verified_ok_no_codes(self):
        with tempfile.TemporaryDirectory() as td:
            coded, detail = self._decide(td, _bindings_doc(_good_seats()))
        self.assertEqual(coded, [])
        self.assertEqual(detail["unverified"], [])
        self.assertEqual(detail["seats"]["负责席"]["slug"], "gongbu-1")

    def test_unverified_marked_not_blocked(self):
        seats = [_seat("gongbu-1", "工部", "GLM", "glm", verified=False),
                 _seat("xingbu", "刑部", "MiniMax", "minimax")]
        with tempfile.TemporaryDirectory() as td:
            coded, detail = self._decide(td, _bindings_doc(seats))
        self.assertEqual(coded, [])
        self.assertEqual(len(detail["unverified"]), 1)
        self.assertIn("未核实", detail["unverified"][0])

    def test_stale_generated_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            coded, _ = self._decide(
                td, _bindings_doc(_good_seats(), generated=STALE))
        self.assertIn("generated_stale", [c for c, _ in coded])

    def test_future_generated_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            coded, _ = self._decide(
                td, _bindings_doc(_good_seats(), generated=FUTURE))
        self.assertIn("generated_in_future", [c for c, _ in coded])

    def test_same_family_conflict(self):
        seats = [_seat("gongbu-1", "工部", "GLM", "glm"),
                 _seat("xingbu", "刑部", "GLM", "glm")]
        with tempfile.TemporaryDirectory() as td:
            coded, _ = self._decide(td, _bindings_doc(seats), rch="glm",
                                    rfam="GLM")
        self.assertIn("binding_family_conflict", [c for c, _ in coded])

    def test_missing_bindings_blocked(self):
        facts, meta = el._bindings_facts("/nonexistent-seat-bindings.json",
                                         NOW)
        coded, _ = el._seat_binding_decide("工部一席", "刑部", "glm",
                                           "minimax", "GLM", "MiniMax",
                                           facts, meta)
        self.assertEqual([c for c, _ in coded], ["bindings_missing"])

    def test_channel_mismatch_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            coded, _ = self._decide(td, _bindings_doc(_good_seats()),
                                    och="kimi", ofam="Kimi")
        self.assertIn("binding_channel_mismatch", [c for c, _ in coded])


class QuotaFactsCase(unittest.TestCase):
    def test_missing_and_corrupt(self):
        with tempfile.TemporaryDirectory() as td:
            facts, _ = el._quota_facts(str(Path(td) / "no.json"), NOW)
            self.assertEqual(facts["state"], "missing")
            bad = _write(td, "q.json", "[broken")
            facts, meta = el._quota_facts(bad, NOW)
            self.assertEqual(facts["state"], "unreadable")
            self.assertEqual(meta["error_type"], "JSONDecodeError")
            struct = _write(td, "q2.json", {"providers": {}})
            facts, _ = el._quota_facts(struct, NOW)
            self.assertEqual(facts["state"], "bad_structure")

    def test_fresh_and_stale_age(self):
        with tempfile.TemporaryDirectory() as td:
            path = _write(td, "q.json",
                          _quota_doc([_provider("glm", 56)]))
            facts, meta = el._quota_facts(path, NOW)
            self.assertEqual(facts["state"], "ok")
            self.assertFalse(facts["stale"])
            self.assertEqual(facts["fetchedAgeSec"], 3600)
            self.assertEqual(meta["age_sec"], 3600)
            path = _write(td, "q2.json",
                          _quota_doc([_provider("glm", 56)], fetched=STALE,
                                     stale=True))
            facts, _ = el._quota_facts(path, NOW)
            self.assertTrue(facts["stale"])
            self.assertGreater(facts["fetchedAgeSec"], el.QUOTA_MAX_AGE_SEC)

    def test_nan_literal_sanitized(self):
        raw = ('{"providers": [{"provider": "glm", "ok": true,'
               ' "lanes": [{"remain_week_pct": NaN}]}],'
               f' "fetched_at": "{FRESH}"}}')
        with tempfile.TemporaryDirectory() as td:
            facts, _ = el._quota_facts(_write(td, "q.json", raw), NOW)
        self.assertIsNone(facts["providers"][0]["lanes"][0]["remain_week_pct"])


class FamilyQuotaPrecheckCase(unittest.TestCase):
    def _precheck(self, td, quota_doc, item=None, bindings_doc=None):
        qpath = _write(td, "q.json", quota_doc)
        bpath = (_write(td, "s.json", bindings_doc)
                 if bindings_doc is not None else None)
        return el.family_quota_precheck(item or _item(), quota_live=qpath,
                                        now=NOW, seat_bindings=bpath)

    def test_true_read_passes(self):
        with tempfile.TemporaryDirectory() as td:
            ok, reasons, detail = self._precheck(
                td, _quota_doc([_provider("glm", 56),
                                _provider("minimax", 99)]))
        self.assertTrue(ok, reasons)
        self.assertEqual(reasons, [])
        self.assertIn("56", detail["负责通道额度"])

    def test_zero_quota_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            ok, reasons, _ = self._precheck(
                td, _quota_doc([_provider("glm", 0),
                                _provider("minimax", 99)]))
        self.assertFalse(ok)
        self.assertTrue(any("耗尽" in r for r in reasons))

    def test_unknown_quota_blocked_not_invented(self):
        with tempfile.TemporaryDirectory() as td:
            ok, reasons, _ = self._precheck(
                td, _quota_doc([{"provider": "glm", "ok": True},
                                _provider("minimax", 99)]))
            self.assertFalse(ok)
            self.assertTrue(any("额度未知" in r for r in reasons))
            ok, reasons, _ = el.family_quota_precheck(
                _item(), quota_live=str(Path(td) / "no.json"), now=NOW)
            self.assertFalse(ok)
            self.assertTrue(any("不存在" in r for r in reasons))

    def test_stale_reading_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            ok, reasons, _ = self._precheck(
                td, _quota_doc([_provider("glm", 56),
                                _provider("minimax", 99)], fetched=STALE))
        self.assertFalse(ok)
        self.assertTrue(any("未刷新" in r for r in reasons))

    def test_same_family_and_codex_blocked(self):
        doc = _quota_doc([_provider("glm", 56), _provider("minimax", 99)])
        with tempfile.TemporaryDirectory() as td:
            ok, reasons, _ = self._precheck(
                td, doc, item=_item(审查家族="GLM"))
            self.assertFalse(ok)
            self.assertTrue(any("家族相同" in r for r in reasons))
            ok, reasons, _ = self._precheck(
                td, doc, item=_item(负责通道="codex"))
            self.assertFalse(ok)
            self.assertTrue(any("Codex" in r for r in reasons))

    def test_with_bindings_passes_and_missing_bindings_block(self):
        doc = _quota_doc([_provider("glm", 56), _provider("minimax", 99)])
        with tempfile.TemporaryDirectory() as td:
            ok, reasons, detail = self._precheck(
                td, doc, bindings_doc=_bindings_doc(_good_seats()))
            self.assertTrue(ok, reasons)
            self.assertEqual(detail["seat_bindings"]["unverified"], [])
            qpath = _write(td, "q2.json", doc)
            ok, reasons, _ = el.family_quota_precheck(
                _item(), quota_live=qpath, now=NOW,
                seat_bindings=str(Path(td) / "no-bindings.json"))
            self.assertFalse(ok)
            self.assertTrue(any("真相源不存在" in r for r in reasons))


class WorkerIdsCase(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(el.worker_ids_of({"登记id": "w-1", "id": "T"}),
                         ["w-1"])
        self.assertEqual(el.worker_ids_of({"登记id": ["a", "", 7, None]}),
                         ["a", "7"])
        self.assertEqual(el.worker_ids_of({"id": "T-9"}), ["T-9"])
        self.assertEqual(el.worker_ids_of({}), [])
        self.assertEqual(el.worker_ids_of({"登记id": [], "id": "T"}), ["T"])


class PrecheckItemFactsCase(unittest.TestCase):
    def test_raw_fields_and_fallbacks(self):
        facts = el._precheck_item_facts(
            {"负责席": "工部", "审查席": 5, "施工家族": "GLM",
             "审查家族": "MiniMax", "施工通道": "glm", "审查通道": "minimax"})
        self.assertEqual(facts["owner"], "工部")
        self.assertEqual(facts["reviewer"], "5")
        self.assertEqual(facts["ownerFamilyRaw"], "GLM")
        self.assertEqual(facts["ownerChannelRaw"], "glm")
        self.assertEqual(el._precheck_item_facts({})["owner"], "")

    def test_raw_str_or_none(self):
        self.assertEqual(el._raw_str_or_none("x"), "x")
        self.assertIsNone(el._raw_str_or_none(""))
        self.assertIsNone(el._raw_str_or_none(3))
        self.assertIsNone(el._raw_str_or_none(None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
