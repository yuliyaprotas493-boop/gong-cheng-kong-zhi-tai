"""Do not replay a waiting label that contradicts an earlier attempt."""
import json
import os
import unittest
from unittest.mock import patch

import receipt_recovery as rr
import test_model_resources as suite


class RetryProofTests(unittest.TestCase):
    setUp = suite.ResourceTests.setUp
    run_job = suite.ResourceTests.run_job
    factory = suite.ResourceTests.factory
    prompts = suite.ResourceTests.prompts

    def prepare_receipt(self):
        completed = self.run_job()
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(len(self.prompts()), 1)
        self.path = self.root / "resource-receipts" / "job.json"
        return {**completed, "state": "resource_waiting"}

    def test_ambiguous_attempts_are_not_replayed_even_through_direct_adapter(self):
        ready = self.prepare_receipt()
        del ready["output"]
        for update in ({"attempts": [{"state": "uncertain"}]}, {"attempts": [{"state": "prompt_started"}]},
                       {"attempts": [{"state": "cancel_requested"}]}, {"attempts": [{}]},
                       {"attempts": [None]}, {"attempts": None}, {"seat": "other", "attempts": []},
                       {"attempts": [], "output": ""}, {"attempts": [], "cancellation": {}},
                       {"attempts": [{"state": "preflight_failed", "elapsedMs": 1}]},
                       {"attempts": [], "invocation": "other"}):
            with self.subTest(update=update):
                self.path.write_text(json.dumps({**ready, **update}))
                outcome = self.run_job()
                self.assertEqual(outcome["state"], "needs_review")
                self.assertEqual(outcome["recoveryReason"], "prior_send_unverified")
                self.assertEqual(self.run_job(), outcome)
                self.assertEqual(len(self.prompts()), 1)
                self.assertEqual(len(self.clients), 1)

    def test_inconsistent_waiting_after_delivery_is_not_retried(self):
        row = self.prepare_receipt()
        self.path.write_text(json.dumps(row))
        returned = self.run_job()
        self.assertEqual(returned["state"], "needs_review")
        self.assertEqual(returned["attempts"], row["attempts"])
        self.assertEqual(len(self.clients), 1)

    def test_preflight_and_empty_wait_are_retryable_in_both_modes(self):
        empty = dict(state="resource_waiting", invocation="job", seat="bing.1", attempts=[])
        started = dict(protocol="acp", sourceId="oc", model="model", platform="code", quotaPool="pool")
        for mode in ("0", "1"):
            with patch.dict(os.environ, RECEIPT_RECOVERY_RUST_CHECK=mode):
                for attempts in ([], [started], [dict(state="preflight_failed", reason="budget_changed")]):
                    self.assertTrue(rr.retry_safe(dict(empty, attempts=attempts), "job", "bing.1"))
                self.assertFalse(rr.retry_safe(dict(empty, attempts=[dict(started, sessionId="a")]), "job", "bing.1"))

    def test_rust_contradiction_blocks_even_when_host_thinks_unsent(self):
        empty = dict(state="resource_waiting", invocation="job", seat="bing.1", attempts=[])
        with patch.dict(os.environ, RECEIPT_RECOVERY_RUST_CHECK="1"), \
                patch.object(rr.core_decisions, "judge", return_value=dict(status="ok", value='{"retrySafe":false}')):
            self.assertFalse(rr.retry_safe(empty, "job", "bing.1"))
            self.assertIn("contradict", rr.LAST_RUST_ERROR)

    def test_only_booleans_and_category_reach_rust(self):
        receipt = dict(state="resource_waiting", invocation="local-only", seat="private-seat", attempts=[
            dict(state="preflight_failed", reason="local reason")])
        with patch.dict(os.environ, RECEIPT_RECOVERY_RUST_CHECK="1"), \
                patch.object(rr.core_decisions, "judge", wraps=rr.core_decisions.judge) as rpc:
            self.assertTrue(rr.retry_safe(receipt, "local-only", "private-seat"))
        facts = rpc.call_args.args[2]
        self.assertEqual(facts, dict(kind="retry", identityMatches=True, noDelivery=True,
                                     attemptsKnown=True, preflightOnly=True))
