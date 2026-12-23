"""A verified preflight can wait. An uncertain delivery cannot trigger another send."""
import json
import unittest
from unittest.mock import patch

import handoff_session
import handoff_target
import model_resources as mr
import spend_account as account
import test_handoff_session as fixture


class Preflight(unittest.TestCase):
    setUp = fixture.Session.setUp
    request = fixture.Session.request
    response = fixture.Session.response
    invoke = fixture.Session.invoke
    write_grant = fixture.Session.write_grant

    def waiting(self):
        scope = self.invoke("scope")
        policy = dict(unit="CNY", capMicros=20, routes=[
            dict(sourceId="agent", model="writer", funding="free", reserveMicros=10)],
            scopeLimits=dict(version=1, requests=[dict(**scope, capMicros=10, maxCalls=1),
                                                  dict(scope="a"*64, capMicros=20)]))
        account.configure(self.root, policy, expected_revision=0)
        mr.atomic_json(self.permit, self.invoke("describe"))
        for i in range(2):
            hold, reason = account.reserve(self.root, dict(sourceId="agent", model="writer"), dict(funding="free"),
                                           "earlier"+str(i), "b"*64, "a"*64)
            self.assertEqual(hold["reservedMicros"], 10)
            self.assertIsNone(reason)
        for _ in range(2):
            self.assertEqual(self.invoke(), {"state": "resource_waiting"})
            self.assertFalse(self.calls)
        account.settle(self.root, "earlier0", 0, "c"*64)
        path, = (self.root / "resource-receipts").glob("*.json")
        return path

    def test_resume_original_after_capacity_recovers(self):
        path = self.waiting()
        fingerprint = json.loads(path.read_text())["fingerprint"]
        result = self.invoke()
        self.assertEqual(result["state"], "review_required")
        self.assertEqual(result, self.invoke())
        self.assertEqual(fingerprint, json.loads(path.read_text())["fingerprint"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(account.status(self.root)["heldMicros"], 20)

    def test_changed_preflight_is_never_retried(self):
        path = self.waiting()
        original = json.loads(path.read_text())
        with patch.object(handoff_session.mr, "run_bound", side_effect=AssertionError("invoked")):
            for change in (dict(attempts=[dict(state="response_received")]), dict(state="in_flight"),
                           dict(output="changed"), dict(fingerprint="other")):
                mr.atomic_json(path, dict(original, **change))
                self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
            self.assertFalse(self.calls)

    def test_held_target_reservation_blocks_reentry(self):
        path = self.waiting()
        record = json.loads(path.read_text())
        invocation, scope = handoff_target.scope(self.grant)
        hold, reason = account.reserve(self.root, dict(sourceId="agent", model="writer"), dict(funding="free"),
                                       invocation, record["fingerprint"], scope)
        self.assertIsNone(reason)
        self.assertEqual(hold["reservedMicros"], 10)
        with patch.object(handoff_session.mr, "run_bound", side_effect=AssertionError("invoked")):
            self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
        self.assertFalse(self.calls)

    def test_crash_at_start_of_retry_leaves_no_fresh_permission(self):
        self.waiting()
        with patch.object(mr, "run_bound", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.invoke()
        self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
        self.assertFalse(self.calls)
