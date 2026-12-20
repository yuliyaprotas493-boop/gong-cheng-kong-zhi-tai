#!/usr/bin/env python3
"""夜刷新回归: bot_quota 显示读现绑真相源, 不按旧候选序自作主张换绑。"""
import datetime
import os
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "orca"),
                str(HERE.parent / "collector")]
import bot_quota  # noqa: E402

# 动态时钟：写死日期会随真实时间推进过期（freshness 上限 900s），
# 任何走系统时钟的路径都会把夹具判 stale。NOW 取运行时刻，
# fetched_at/generatedAt 与注入的 now 同源，永不过期。
NOW = datetime.datetime.now(datetime.timezone.utc)


def quota():
    return {"fetched_at": NOW.isoformat(), "providers": [
        {"provider": "minimax", "ok": True, "lanes": [
            {"model": "general", "remain_5h_pct": 0, "remain_week_pct": 0}]},
        {"provider": "glm", "ok": True, "lanes": [
            {"unit": 6, "percentage": 10}]},
    ]}


def registry_index():
    # 旧候选序: 主 minimax(周0) -> 候选 glm(有额度), 旧判定给 fallback glm
    import model_resources as mr
    sources = [
        {"id": "mm", "adapter": "opencode", "platform": mr.ADAPTERS["opencode"],
         "quotaPool": "mm-pool", "funding": "subscription",
         "quotaProvider": "minimax",
         "models": [{"id": "minimax/M4", "effortOrder": ["low", "high"],
                     "capabilities": ["text"]}]},
        {"id": "glm", "adapter": "opencode", "platform": mr.ADAPTERS["opencode"],
         "quotaPool": "glm-pool", "funding": "subscription",
         "quotaProvider": "glm",
         "models": [{"id": "glm-5.3", "effortOrder": ["low", "high"],
                     "capabilities": ["text"]}]},
    ]
    bindings = [
        {"sourceId": "mm", "platform": mr.ADAPTERS["opencode"],
         "model": "minimax/M4", "minEffort": "low", "maxEffort": "high"},
        {"sourceId": "glm", "platform": mr.ADAPTERS["opencode"],
         "model": "glm-5.3", "minEffort": "low", "maxEffort": "high"},
    ]
    registry = {"seats": {"hu.1": {"displayName": "户部·1",
                                   "bindings": bindings}}}
    return registry, mr.source_index({"version": 1, "sources": sources})


TRUTH = {"generatedAt": NOW.isoformat(), "summary": {}, "seats": [
    {"orgSeatId": "hu.1", "truthChannel": "deepseek-flash",
     "verificationStatus": "已核实", "routeState": "verified"}]}


class CurrentBinding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env_bin = os.environ.get("CONSOLE_CORE_BIN", "").strip()
        core_bin = pathlib.Path(env_bin) if env_bin else (
            HERE.parent / "core-rust" / "target" / "release" / "console-core"
        )
        if not (core_bin.is_file() and os.access(core_bin, os.X_OK)):
            raise AssertionError(
                f"console-core binary missing or not executable: {core_bin} "
                "(set CONSOLE_CORE_BIN or run: "
                "cargo build --release --manifest-path backend/core-rust/Cargo.toml)"
            )

    def test_truth_wins_over_candidate_order(self):
        registry, index = registry_index()
        doc = bot_quota._evaluate_python(quota(), registry, index,
                                         now=NOW, truth=TRUTH)
        doc["seats"], doc["alerts"] = bot_quota._apply_current_bindings(
            doc["seats"], doc["alerts"], quota(), NOW, None, TRUTH)
        seat = doc["seats"][0]
        self.assertEqual(seat["configuredProvider"], "deepseek-flash")
        self.assertEqual(seat["currentProvider"], "deepseek-flash")
        self.assertEqual(seat["candidates"], ["deepseek-flash"])
        self.assertNotIn("recommendedProvider", seat)
        self.assertNotEqual(seat["status"], "fallback_candidate")
        self.assertIsNone(seat["boundProvider"])
        # deepseek-flash 不在 quota 真读内: 只报警明标, 不换绑到 glm
        self.assertEqual(seat["status"], "provider_missing")
        self.assertEqual(len(doc["alerts"]), 1)
        self.assertIsNone(doc["alerts"][0]["to"])
        self.assertIn("不自动换绑", doc["alerts"][0]["reason"])

    def test_no_truth_keeps_candidate_judgement(self):
        registry, index = registry_index()
        doc = bot_quota._evaluate_python(quota(), registry, index, now=NOW)
        seat = doc["seats"][0]
        self.assertEqual(seat["status"], "fallback_candidate")
        self.assertEqual(seat["recommendedProvider"], "glm")

    def test_current_glm_quota_ok_no_alert(self):
        registry, index = registry_index()
        truth = {"generatedAt": NOW.isoformat(), "summary": {}, "seats": [
            {"orgSeatId": "hu.1", "truthChannel": "glm",
             "verificationStatus": "已核实", "routeState": "verified"}]}
        doc = bot_quota._evaluate_python(quota(), registry, index,
                                         now=NOW, truth=truth)
        doc["seats"], doc["alerts"] = bot_quota._apply_current_bindings(
            doc["seats"], doc["alerts"], quota(), NOW, None, truth)
        self.assertEqual(doc["seats"][0]["status"], "quota_ok")
        self.assertEqual(doc["seats"][0]["weekRemainPct"], 90)
        self.assertEqual(doc["alerts"], [])


if __name__ == "__main__":
    unittest.main()
