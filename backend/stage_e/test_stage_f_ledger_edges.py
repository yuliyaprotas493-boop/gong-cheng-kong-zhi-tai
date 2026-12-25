"""T-20 zero-LLM ledger edge cases: rejected/blocked non-calls are excluded from goal summaries, and distinct real
calls are never dropped when no duplicate mirror records exist."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from stage_e import ledger, token_summary  # noqa: E402


class EdgeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-f-t20-"))
        self.old = os.environ.get("GENAI_SPANS_DB")
        os.environ["GENAI_SPANS_DB"] = str(self.tmp / "spans.sqlite3")
        self.gdir = self.tmp / "goal"
        self.gdir.mkdir()

    def tearDown(self):
        if self.old is None:
            os.environ.pop("GENAI_SPANS_DB", None)
        else:
            os.environ["GENAI_SPANS_DB"] = self.old

    def receipts(self, rows):
        with open(self.gdir / "unified-receipts.jsonl", "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def span(self, sid, goal, prompt, completion, meta, outcome="ok", created="2026-12-25T00:00:00.000Z"):
        conn = ledger._open()
        try:
            conn.execute("INSERT INTO spans(span_id, trace_id, task_id, seat, operation, provider, model, input_tokens,"
                         " output_tokens, outcome, created_at_utc, meta_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (sid, sid, goal, "stage-e", "chat." + str(meta.get("kind", "env_step")), "r", "m", prompt,
                          completion, outcome, created, json.dumps(meta)))
            conn.commit()
        finally:
            conn.close()

    def sync(self, m):
        m.setdefault("text", "t")
        m.setdefault("status", "completed")
        ledger.sync_goal(m, gdir=self.gdir)
        return ledger.read_goal(m["goalId"])


class RejectedCallsExcluded(EdgeBase):
    def test_rejected_receipts_and_denied_spans_do_not_count_or_nullify(self):
        gid = "g-rej"
        self.receipts([
            {"invocationId": "inv-1", "kind": "env_step", "outcome": "ok", "promptTokens": 100, "completionTokens": 20},
            {"invocationId": "inv-2", "kind": "env_step", "outcome": "ok", "promptTokens": 50, "completionTokens": 10},
            {"invocationId": "inv-3", "kind": "env_step", "outcome": "rejected", "promptTokens": None, "completionTokens": None},
            {"invocationId": "inv-4", "kind": "env_step", "outcome": "budget_exceeded_pre_call", "status": 403},
            {"invocationId": "inv-5", "kind": "env_step", "outcome": "blocked", "modelCallMade": False},
        ])
        self.span("inv-6-denied", gid, 0, 0, {"kind": "env_step", "authorization": "denied", "modelCallMade": False,
                                             "usageKnown": False}, outcome="rejected")
        m = {"goalId": gid, "modelCalls": [
            {"invocationId": "inv-1", "usage": {"prompt_tokens": 100, "completion_tokens": 20}},
            {"invocationId": "inv-2", "usage": {"prompt_tokens": 50, "completion_tokens": 10}},
            {"invocationId": "inv-7", "outcome": "refused", "usage": None},
        ]}
        s = token_summary.call_summary(m, self.gdir)
        self.assertEqual((s["modelCalls"], s["promptTokens"], s["completionTokens"]), (2, 150, 30))
        row = self.sync(m)
        self.assertEqual((row["model_calls"], row["prompt_tokens"], row["completion_tokens"]), (2, 150, 30))
        self.assertEqual(row["cost_known"], 0)
        self.assertIsNone(row["cost_micros"])

    def test_upstream_errors_after_invocation_still_count(self):
        m = {"goalId": "g-err", "modelCalls": [
            {"spanId": "s1", "outcome": "ok", "promptTokens": 10, "completionTokens": 2, "usageKnown": True},
            {"spanId": "s2", "outcome": "timeout", "promptTokens": None, "completionTokens": None, "usageKnown": False}]}
        s = token_summary.call_summary(m)
        self.assertEqual(s["modelCalls"], 2)  # a real upstream attempt that timed out is still a call
        self.assertIsNone(s["promptTokens"])


class NoFalseDeduplication(EdgeBase):
    def test_distinct_bridge_spans_kept_when_no_mirror(self):
        gid = "g-nomirror"
        # receipts exist, but the bridge spans are different real calls (different times / tokens), not mirrors
        self.receipts([{"invocationId": "inv-a", "kind": "env_step", "outcome": "ok", "promptTokens": 100,
                        "completionTokens": 20}])
        self.span("inv-a", gid, 100, 20, {"kind": "env_step", "unifiedReceipt": True, "invocationId": "inv-a",
                                         "usageKnown": True}, created="2026-12-25T00:00:00.000Z")
        self.span("b1", gid, 100, 20, {"kind": "env_step", "attempt": 1, "usageKnown": True},
                  created="2026-12-25T00:05:00.000Z")
        self.span("b2", gid, 100, 20, {"kind": "env_step", "attempt": 2, "usageKnown": True},
                  created="2026-12-25T00:06:00.000Z")
        s = token_summary.call_summary({"goalId": gid}, self.gdir)
        self.assertEqual((s["modelCalls"], s["promptTokens"], s["completionTokens"]), (3, 300, 60))

    def test_real_mirror_pairs_still_deduplicated(self):
        gid = "g-mirror"
        self.receipts([{"invocationId": "inv-a", "kind": "env_step", "outcome": "ok", "promptTokens": 100,
                        "completionTokens": 20}])
        self.span("inv-a", gid, 100, 20, {"kind": "env_step", "unifiedReceipt": True, "usageKnown": True},
                  created="2026-12-25T00:00:00.010Z")
        self.span("b1", gid, 100, 20, {"kind": "env_step", "attempt": 1, "usageKnown": True},
                  created="2026-12-25T00:00:00.000Z")
        s = token_summary.call_summary({"goalId": gid}, self.gdir)
        self.assertEqual((s["modelCalls"], s["promptTokens"]), (1, 100))

    def test_anonymous_model_calls_never_dropped(self):
        gid = "g-anon"
        self.receipts([{"invocationId": "inv-a", "kind": "plan", "outcome": "ok", "promptTokens": 30,
                        "completionTokens": 5}])
        m = {"goalId": gid, "modelCalls": [
            {"kind": "plan", "step": 1, "promptTokens": 30, "completionTokens": 5, "usageKnown": True},
            {"kind": "plan", "step": 2, "promptTokens": 40, "completionTokens": 6, "usageKnown": True}]}
        s = token_summary.call_summary(m, self.gdir)
        self.assertEqual(s["modelCalls"], 3)
        self.assertEqual((s["promptTokens"], s["completionTokens"]), (100, 16))

    def test_distinct_calls_same_kind_without_ids_all_counted(self):
        m = {"goalId": "g-noid", "modelCalls": [
            {"kind": "env_step", "step": 1, "usage": {"prompt_tokens": 120, "completion_tokens": 45}},
            {"kind": "env_step", "step": 2, "usage": {"prompt_tokens": 120, "completion_tokens": 45}},
            {"kind": "env_step", "step": 3, "usage": {"prompt_tokens": 130, "completion_tokens": 40}}]}
        s = token_summary.call_summary(m)
        self.assertEqual((s["modelCalls"], s["promptTokens"], s["completionTokens"]), (3, 370, 130))


if __name__ == "__main__":
    unittest.main()
