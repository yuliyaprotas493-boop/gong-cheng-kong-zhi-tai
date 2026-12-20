#!/usr/bin/env python3
"""reserve_candidates 不依赖 GLM 储备候选簇特征化测试（外审修复21
第十四刀，拆前先立测试网）。

簇：non_glm_reserve_candidates（建议-only 纯计算：reserve_needed
且待派被额度挡时，按 quota/bindings 已提取事实给非 GLM 可拆子项
候选+不同厂商家族组配对；不自动入账/派发/绕预检）。依赖仅已切
reserve_scan/quota/refill_facts + seat_bindings.PROVIDER_FAMILY
常量表（quota 簇同先例），无可变全局读写、无账本写、无文件写、
无循环导入。批次门簇本刀仍避开：_BATCH_GATE_SELFTEST_BYPASS 被
_selftest 四处 global 重绑，纯切必漂移，留专项。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。夹具为内存 dict，不读生产账本/quota、不靠 monkeypatch。
跑法：python3 scripts/test_execution_loop_reserve_candidates.py"""
import copy
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402


def seat(slug, role, family, chan, **over):
    row = {"slug": slug, "role": role, "family": family,
           "channel": chan, "claimedProvider": chan,
           "verificationStatus": "已核实", "bindingVerified": True,
           "verifiedAtOk": True}
    row.update(over)
    return row


def seats_ok():
    return [seat("gongbu-2", "工部", "GLM", "glm"),
            seat("gongbu-1", "工部", "MiniMax", "minimax"),
            seat("xingbu", "刑部", "MiniMax", "minimax"),
            seat("bingbu-1", "兵部", "Google Gemini（反重力）",
                 "antigravity")]


def quota_ok(**over):
    facts = {"state": "ok", "stale": False, "fetchedAgeSec": 60,
             "providers": [
                 {"provider": "glm", "ok": True,
                  "lanes": [{"remain_pct": 0}]},
                 {"provider": "minimax", "ok": True,
                  "lanes": [{"remain_week_pct": 96}]},
                 {"provider": "antigravity", "ok": True,
                  "lanes": [{"remain_pct": 19}]}]}
    facts.update(over)
    return facts


def bindings_ok(seats=None, **over):
    facts = {"state": "ok", "fingerprintState": "ok",
             "generatedAgeSec": 60,
             "seats": seats_ok() if seats is None else seats}
    facts.update(over)
    return facts


def item(cid="T1", **over):
    row = {"id": cid, "目标": "只读核查现状清单",
           "下一动作": "现在可独立做：只读核查",
           "负责席": "工部", "审查席": "刑部",
           "验收": "候选口径正确", "阻塞原因": "",
           "范围/保留项": "隔离测试"}
    row.update(over)
    return row


def blocked(cid="T1", code="family_quota_blocked", **over):
    row = {"id": cid, "code": code,
           "precheck_coded": [["remain_exhausted", "GLM额度耗尽"]]}
    row.update(over)
    return row


def call(doc=None, skipped=None, needed=True, qf=None, bf="ok"):
    return el.non_glm_reserve_candidates(
        {"commitments": [item()]} if doc is None else doc,
        [blocked()] if skipped is None else skipped,
        needed,
        quota_ok() if qf is None else qf,
        {"source": "quota-src", "fetched_at": "2026-12-20T04:00:00+08:00"},
        bindings_ok() if bf == "ok" else bf,
        {"source": "bindings-src",
         "generatedAt": "2026-12-20T04:00:00+08:00"})


class ReserveCandidatesCase(unittest.TestCase):
    def test_not_needed(self):
        out = call(needed=False)
        self.assertEqual(out["status"], "not_applicable")
        self.assertEqual(out["schema"],
                         "non-glm-reserve-candidates/v1")
        self.assertTrue(out["suggestion_only"])
        self.assertFalse(out["auto_ledger"])
        self.assertFalse(out["auto_dispatch"])
        self.assertFalse(out["bypasses_precheck"])
        self.assertIn("降级未达标", out["glm_coding_routes"])
        self.assertEqual(out["candidates"], [])
        self.assertIn("reserve_needed=false", out["reason"])

    def test_fail_closed_entry(self):
        out = call(skipped=[blocked(code="fail_closed"),
                            blocked("T2")])
        self.assertEqual(out["status"], "fail_closed")
        self.assertEqual(out["blocked_item_ids"], ["T1", "T2"])
        self.assertIn("判定不可用", out["reason"])

    def test_no_quota_blocked(self):
        for skipped in ([], [blocked(code="paused")],
                        [blocked(precheck_coded=[["other", "x"]])],
                        ["junk", 1]):
            out = call(skipped=skipped)
            self.assertEqual(out["status"], "not_applicable",
                             skipped)
            self.assertIn("无待派被额度挡", out["reason"])

    def test_quota_problems_fail_closed(self):
        cases = [
            (quota_ok(state="missing"), "quota-live 状态=missing"),
            (quota_ok(stale=True), "明标 stale"),
            (quota_ok(fetchedAgeSec=None), "缺 fetched_at"),
            (quota_ok(fetchedAgeSec=-301), "fetched_at 在未来"),
            (quota_ok(fetchedAgeSec=el.QUOTA_MAX_AGE_SEC + 3600),
             "按 stale 处理"),
            (None, "quota-live 状态=未知"),
        ]
        for qf, needle in cases:
            out = call(qf={} if qf is None else qf)
            self.assertEqual(out["status"], "fail_closed", needle)
            self.assertIn(needle, out["reason"])
            self.assertEqual(out["blocked_item_ids"], ["T1"])
            self.assertEqual(out["available_non_glm_seats"], [])

    def test_bindings_problems_fail_closed(self):
        cases = [
            (None, "真相源未传/缺失"),
            (bindings_ok(state="missing"), "真相源状态=missing"),
            (bindings_ok(fingerprintState="mismatch"), "指纹mismatch"),
            (bindings_ok(generatedAgeSec=None), "缺 generatedAt"),
            (bindings_ok(generatedAgeSec=-301), "generatedAt 在未来"),
            (bindings_ok(
                generatedAgeSec=el.QUOTA_MAX_AGE_SEC + 3600),
             "旧绑定不装现状"),
        ]
        for bf, needle in cases:
            out = call(bf=bf)
            self.assertEqual(out["status"], "fail_closed", needle)
            self.assertIn(needle, out["reason"])

    def test_generated(self):
        out = call()
        self.assertEqual(out["status"], "generated")
        self.assertEqual(out["glm_quota_remain"], 0)
        self.assertEqual(out["quota_source"], "quota-src")
        self.assertEqual(out["seat_bindings_source"],
                         "bindings-src")
        self.assertEqual(out["blocked_item_ids"], ["T1"])
        avail = {s["slug"]: s
                 for s in out["available_non_glm_seats"]}
        self.assertEqual(set(avail),
                         {"gongbu-1", "xingbu", "bingbu-1"})
        self.assertEqual(avail["gongbu-1"]["quota_remain"], 96)
        self.assertEqual(avail["bingbu-1"]["quota_remain"], 19)
        self.assertEqual(avail["bingbu-1"]["vendor_family_group"],
                         "google-gemini")
        self.assertEqual([s["slug"] for s in
                          out["unavailable_seats"]], ["gongbu-2"])
        self.assertIn("GLM 通道",
                      out["unavailable_seats"][0]["reason"])
        cand = out["candidates"][0]
        self.assertTrue(cand["splittable"])
        self.assertEqual(cand["blocked_reason"],
                         "家族/额度预检阻塞：GLM额度耗尽")
        self.assertEqual([t["type"] for t in
                          cand["suggested_subtasks"]], ["只读核查"])
        self.assertTrue(all(
            not t["depends_on_glm_coding"]
            for t in cand["suggested_subtasks"]))
        self.assertLessEqual(len(cand["pairings"]), 3)
        first = cand["pairings"][0]
        self.assertEqual(
            (first["owner_seat"], first["reviewer_seat"]),
            ("bingbu-1", "xingbu"))
        self.assertTrue(first["keeps_original_reviewer"])
        for pair in cand["pairings"]:
            self.assertNotEqual(pair["owner_seat"],
                                pair["reviewer_seat"])
            self.assertNotEqual(
                pair["owner_vendor_family_group"],
                pair["reviewer_vendor_family_group"])
            self.assertNotIn("glm", (pair["owner_channel"],
                                     pair["reviewer_channel"]))

    def test_unavailable_reasons(self):
        seats = [
            seat("s-none", "吏部", "", None, claimedProvider=None),
            seat("s-codex", "吏部", "Codex", "codex"),
            seat("s-shell", "吏部", "ZCode", "zcode"),
            seat("s-mismatch", "吏部", "MiniMax", "minimax",
                 claimedProvider="kimi"),
            seat("s-family", "吏部", "GLM", "minimax"),
            seat("s-absent", "吏部", "Kimi", "kimi"),
        ]
        out = call(bf=bindings_ok(seats=seats))
        self.assertEqual(out["status"], "no_available_non_glm_seat")
        reasons = {s["slug"]: s["reason"]
                   for s in out["unavailable_seats"]}
        self.assertIn("无绑定通道", reasons["s-none"])
        self.assertIn("Codex 通道禁用", reasons["s-codex"])
        self.assertIn("壳通道 zcode", reasons["s-shell"])
        self.assertIn("不一致", reasons["s-mismatch"])
        self.assertIn("家族字段", reasons["s-family"])
        self.assertIn("不在 quota-live", reasons["s-absent"])
        self.assertIn("无可用非 GLM 席位",
                      out["candidates"][0]["unsplittable_reason"])

    def test_remain_unknown_and_exhausted(self):
        qf = quota_ok()
        qf["providers"][1] = {"provider": "minimax", "ok": True,
                              "lanes": []}
        qf["providers"][2] = {"provider": "antigravity",
                              "ok": True,
                              "lanes": [{"remain_pct": 0}]}
        out = call(qf=qf)
        self.assertEqual(out["status"], "no_available_non_glm_seat")
        reasons = {s["slug"]: s["reason"]
                   for s in out["unavailable_seats"]}
        self.assertIn("额度未知不编数", reasons["gongbu-1"])
        self.assertIn("额度耗尽", reasons["bingbu-1"])

    def test_no_splittable_noncanonical_and_paused(self):
        doc = {"commitments": [item(下一动作="处置"),
                               item("T2")]}
        out = call(doc=doc,
                   skipped=[blocked(), blocked("T2", code="paused")])
        self.assertEqual(out["status"], "no_splittable_candidate")
        self.assertTrue(out["available_non_glm_seats"])
        by_id = {c["id"]: c for c in out["candidates"]}
        self.assertFalse(by_id["T1"]["splittable"])
        self.assertTrue(by_id["T1"]["unsplittable_reason"])
        self.assertIn("暂停项目不可拆",
                      by_id["T2"]["unsplittable_reason"])

    def test_single_seat_no_pairing(self):
        seats = [seat("gongbu-1", "工部", "MiniMax", "minimax")]
        out = call(bf=bindings_ok(seats=seats))
        self.assertEqual(out["status"], "no_splittable_candidate")
        self.assertIn("无不同家族审查配对",
                      out["candidates"][0]["unsplittable_reason"])

    def test_muse_alias_and_unverified_mark(self):
        seats = [seat("muse", "Muse", "Muse 本体", "muse-host",
                      verificationStatus="未核实",
                      bindingVerified=False, verifiedAtOk=False),
                 seat("bingbu-1", "兵部", "Google Gemini（反重力）",
                      "antigravity")]
        qf = quota_ok()
        qf["providers"].append({"provider": "muse", "ok": True,
                                "lanes": [{"remain_pct": 50}]})
        out = call(qf=qf, bf=bindings_ok(seats=seats))
        self.assertEqual(out["status"], "generated")
        avail = {s["slug"]: s
                 for s in out["available_non_glm_seats"]}
        self.assertEqual(avail["muse"]["quota_remain"], 50)
        self.assertEqual(avail["muse"]["verification_status"],
                         "未核实")

    def test_inputs_not_mutated(self):
        doc = {"commitments": [item()]}
        skipped = [blocked()]
        qf, bf = quota_ok(), bindings_ok()
        snapshot = copy.deepcopy((doc, skipped, qf, bf))
        el.non_glm_reserve_candidates(
            doc, skipped, True, qf, {}, bf, {})
        self.assertEqual((doc, skipped, qf, bf), snapshot)


if __name__ == "__main__":
    unittest.main(verbosity=2)
