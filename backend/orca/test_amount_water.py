#!/usr/bin/env python3
"""金额口径 + 水位未知真因回归测试 (2026-12-15)。纯本地 fixture,不碰真账。"""
import json, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import context_guard as cg
import cost_amount


def write_jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return str(path)


class AmountTest(unittest.TestCase):
    def _base(self, cfg_channels):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "cost_config.json").write_text(json.dumps(
            {"schema": "cost-config/v1", "effectiveFrom": "2026-12-15",
             "basis": "test", "channels": cfg_channels}), encoding="utf-8")
        rows = [
            {"countInTotals": True, "agent": "codex", "who": "codex",
             "model": "gpt-x", "tokens": {"input": 100, "output": 10, "total": 110}},
            {"countInTotals": True, "agent": "claude-code", "who": "claude-code",
             "model": "claude-sonnet-5",
             "tokens": {"input": 1000000, "output": 0, "cacheRead": 0,
                        "cacheWrite": 0, "total": 1000000}},
            {"countInTotals": False, "agent": "codex", "model": "gpt-x",
             "tokens": {"total": 999}},
        ]
        write_jsonl(tmp / "cost-ledger.jsonl", rows)
        (tmp / "sessions-live.json").write_text(json.dumps({"sessions": [
            {"agent": "qoder-cn", "model": "auto",
             "tokens": {"total": 0, "credits": 10}}]}), encoding="utf-8")
        (tmp / "price_map.json").write_text('{"models":{}}', encoding="utf-8")
        return tmp

    def test_amortization_metered_credits_and_reconciliation(self):
        tmp = self._base([
            {"id": "sub", "billingType": "subscription", "currency": "USD",
             "match": {"agents": ["codex"]}, "monthlyFee": 20},
            {"id": "met", "billingType": "metered", "currency": "USD",
             "match": {"agents": ["claude-code"]},
             "ratesPer1M": {"input": 2, "output": 10, "cacheRead": 0.2,
                            "cacheWrite": 2.5, "reasoning": 0}},
            {"id": "cred", "billingType": "credits", "currency": "CNY",
             "match": {"agents": ["qoder-cn"]}, "monthlyFee": 59,
             "monthlyCreditsAllowance": 1000},
        ])
        s = cost_amount.summary(tmp)
        by_id = {c["id"]: c for c in s["channels"]}
        self.assertEqual(by_id["sub"]["amount"], 20.0)  # 整月费摊账本期
        self.assertAlmostEqual(by_id["sub"]["perTokenRate"], 20 / 110)
        self.assertEqual(by_id["met"]["amount"], 2.0)
        self.assertEqual(by_id["cred"]["amount"], 0.59)
        self.assertEqual(s["reconciliation"]["diff"], 0)
        self.assertEqual(s["unknownAmountChannels"], [])

    def test_missing_config_is_null_not_invented(self):
        tmp = self._base([
            {"id": "sub", "billingType": "subscription", "currency": "USD",
             "match": {"agents": ["codex"]}, "monthlyFee": None,
             "referencePrice": {"amount": 20}},
            {"id": "met", "billingType": "metered", "currency": "USD",
             "match": {"agents": ["claude-code"]},
             "ratesPer1M": {"input": None}},
            {"id": "cred", "billingType": "credits", "currency": "CNY",
             "match": {"agents": ["qoder-cn"]}, "monthlyFee": None,
             "monthlyCreditsAllowance": None},
        ])
        s = cost_amount.summary(tmp)
        for c in s["channels"]:
            self.assertIsNone(c["amount"], c["id"])
            self.assertTrue(c["missingConfig"], c["id"])
        self.assertEqual(sorted(s["unknownAmountChannels"]),
                         ["cred", "met", "sub"])


class WaterTest(unittest.TestCase):
    def test_qoder_cn_ratio_derives_tokens_with_evidence_window(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_jsonl(Path(d) / "s.jsonl", [
                {"type": "runtime-config", "model": "auto", "contextWindow": None},
                {"type": "assistant", "timestamp": "2026-12-15T00:00:00Z",
                 "message": {"content": "ok", "usage": {
                     "input_tokens": 0, "output_tokens": 0,
                     "context_usage_ratio": 0.1}}},
            ])
            r = cg.read_claude_like(p, agent="qoder-cn")
            self.assertEqual(r["contextTokens"], 20000)
            self.assertEqual(r["usedPct"], 10.0)
            self.assertTrue(r["contextEstimated"])

    def test_qoder_trial_model_ratio_only_no_invented_window(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_jsonl(Path(d) / "s.jsonl", [
                {"type": "runtime-config", "model": "dfmodel", "contextWindow": None},
                {"type": "assistant", "timestamp": "2026-12-15T00:00:00Z",
                 "message": {"content": "ok", "usage": {
                     "input_tokens": 0, "context_usage_ratio": 0.02}}},
            ])
            r = cg.read_claude_like(p, agent="qoder-cn")
            self.assertIsNone(r["contextTokens"])
            self.assertEqual(r["usedPct"], 2.0)
            self.assertEqual(r["unknownReason"], "window-unknown-ratio-only")

    def test_qoder_intl_api_error_reason(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_jsonl(Path(d) / "s.jsonl", [
                {"type": "runtime-config", "model": "auto", "contextWindow": None},
                {"type": "user", "message": {"content": "hi"}},
                {"type": "assistant", "isApiErrorMessage": True,
                 "error": "authentication_failed", "displayErrorCode": "112",
                 "errorDetails": "403 pricing",
                 "message": {"content": "err"}},
            ])
            r = cg.read_claude_like(p, agent="qoder")
            self.assertIsNone(r["contextTokens"])
            self.assertEqual(r["unknownReason"], "api-error:authentication_failed")
            self.assertIsNotNone(r["fallbackEstimate"])

    def test_codex_window_from_task_started_and_error_reason(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_jsonl(Path(d) / "r.jsonl", [
                {"type": "event_msg", "payload": {
                    "type": "task_started", "model_context_window": 258400}},
                {"type": "event_msg", "payload": {
                    "type": "task_complete",
                    "error": {"message": "You've hit your usage limit."}}},
            ])
            r = cg.read_codex(p)
            self.assertEqual(r["windowTokens"], 258400)
            self.assertEqual(r["unknownReason"], "api-error:usage-limit")


if __name__ == "__main__":
    unittest.main(verbosity=2)
