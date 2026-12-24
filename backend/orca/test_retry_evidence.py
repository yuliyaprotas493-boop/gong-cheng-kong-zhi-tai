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

    def test_switched_route_must_not_retry_after_publication_or_cancel(self):
        # A stale waiting label cannot invalidate stronger evidence left on
        # disk. Use a different provider for re-entry and count actual sends.
        ready = self.prepare_receipt()
        del ready["output"]
        self.bindings = self.bindings[1:]
        failed = dict(state="preflight_failed", reason="adapter_error")
        for note in (dict(budget={"reservedMicros": 2}, attempts=[]),
                     dict(action="document", attempts=[]),
                     dict(protocolCancelSent=True, attempts=[]),
                     dict(protocolCancelError="unknown", attempts=[]),
                     dict(providerStopVerified=False, attempts=[]),
                     dict(attempts=[dict(failed, reason="budget_changed", sessionId="already-sent")]),
                     dict(attempts=[dict(failed, reason="reply_received", protocol="other", modelVerified=False)]),
                     dict(attempts=[dict(failed, protocol="acp")]),
                     dict(attempts=[dict(failed, protocolCancelSent=True)]),
                     dict(attempts=[dict(failed, providerStopVerified=False)]),
                     dict(attempts=[dict(failed, sessionId="sent")]),
                     dict(attempts=[dict(failed, modelVerified=True)]),
                     dict(attempts=[dict(failed, output="reply")]),
                     dict(attempts=[dict(state="preflight_failed")])):
            with self.subTest(note=note):
                self.path.write_text(json.dumps(dict(ready, **note)))
                result = self.run_job()
                self.assertEqual(result["state"], "needs_review")
                self.assertEqual(result["recoveryReason"], "prior_send_unverified")
                self.assertEqual(self.run_job(), result)
                self.assertEqual(len(self.clients), 1)
                self.assertEqual(len(self.prompts()), 1)

    def test_switched_route_can_resume_before_publication(self):
        # A generation change can block publication after ACP opened a
        # session. Its preflight failure is safe to redirect once.
        with patch("model_resources.spend_intent.publish", return_value=False):
            waiting = self.run_job()
        self.assertEqual(waiting["state"], "resource_waiting")
        self.assertEqual(waiting["attempts"][0]["reason"], "budget_changed")
        self.assertEqual(self.prompts(), [])
        self.bindings = self.bindings[1:]
        done = self.run_job()
        self.assertEqual(done["state"], "completed")
        self.assertEqual(self.run_job(), done)
        self.assertEqual([route for route, _ in self.prompts()], ["cx"])

    def test_process_exit_during_prompt_then_restart_with_another_provider(self):
        import subprocess
        import sys
        from pathlib import Path

        # Exit during the simulated transport call, after the locked
        # publication. SystemExit also lets any local helper process reap.
        child = """
import sys
from pathlib import Path
import test_model_resources as suite
case = suite.ResourceTests()
case.setUp()
try:
    case.root = Path(sys.argv[1])
    class Interrupted(suite.Fake):
        def call(self, method, params, timeout):
            if method == "session/prompt":
                (case.root / "sent").write_text(self.source["id"])
                raise SystemExit(37)
            return super().call(method, params, timeout)
    case.factory = lambda source, cwd: Interrupted(source)
    case.run_job()
finally:
    case.doCleanups()
"""
        result = subprocess.run([sys.executable, "-B", "-c", child, str(self.root)],
                                cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertEqual((self.root / "sent").read_text(), "oc")
        path = self.root / "resource-receipts" / "job.json"
        self.assertEqual(json.loads(path.read_bytes())["state"], "in_flight")
        self.bindings = self.bindings[1:]
        result = self.run_job()
        self.assertEqual(result["state"], "needs_review")
        self.assertEqual(result["recoveryReason"], "previous_prompt_outcome_unknown")
        self.assertEqual(self.run_job(), result)
        self.assertEqual(self.clients, [])

    def test_prepared_session_must_match_protocol_and_effort(self):
        waiting = dict(state="resource_waiting", invocation="job", seat="bing.1")
        acp = dict(protocol="acp", sourceId="oc", model="model", platform="code", quotaPool="pool",
                   state="preflight_failed", reason="budget_changed", sessionId="one",
                   effort="high", requestedEffort="high", observedEffort="high")
        external = dict(acp, protocol="ag-ui", observedEffort=None, runId="run", modelVerified=False)

        def safe(row):
            return rr.retry_safe(dict(waiting, attempts=[row]), "job", "bing.1")

        for row in (acp, external):
            self.assertTrue(safe(row))
            for field in row:
                with self.subTest(protocol=row["protocol"], missing=field):
                    self.assertFalse(safe({k: v for k, v in row.items() if k != field}))
            for change in (dict(protocol="other"), dict(requestedEffort="low"), dict(modelVerified=True),
                           dict(observedEffort="low"), dict(sessionId=""), dict(quotaPool=None)):
                with self.subTest(protocol=row["protocol"], change=change):
                    self.assertFalse(safe(dict(row, **change)))
