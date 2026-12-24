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

    def test_lost_preflight_under_lock_cannot_spend(self):
        path = self.waiting()
        dispatch = mr.run_bound

        def race(*args, **kwargs):
            path.rename(path.with_suffix(".moved"))
            return dispatch(*args, **kwargs)

        with patch.object(mr, "run_bound", side_effect=race):
            self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
        self.assertFalse(self.calls)
        self.assertEqual(account.status(self.root)["heldMicros"], 10)

    def test_replaced_preflight_under_lock_cannot_spend(self):
        path = self.waiting()
        dispatch = mr.run_bound

        def race(*args, **kwargs):
            mr.atomic_json(path, dict(json.loads(path.read_bytes()), waitingReason="changed"))
            return dispatch(*args, **kwargs)

        with patch.object(mr, "run_bound", side_effect=race):
            self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
        self.assertFalse(self.calls)
        self.assertEqual(account.status(self.root)["heldMicros"], 10)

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


class Renewal(unittest.TestCase):
    def setUp(self):
        from test_handoff_exchange import Exchange
        x = self.exchange = Exchange()
        self.addCleanup(x.doCleanups)
        configure = account.configure

        def extra(root, policy, **kwargs):
            self.policy = policy
            policy["scopeLimits"]["requests"].append(dict(scope="a"*64, capMicros=20))
            return configure(root, policy, **kwargs)

        with patch.object(account, "configure", side_effect=extra):
            x.setup_exchange()
        self.invoke = x.invoke
        x.enroll()
        for i in range(2):
            hold, reason = account.reserve(x.target, dict(sourceId="agent", model="writer"), dict(funding="free"),
                                           "prior"+str(i), "b"*64, "a"*64)
            self.assertIsNone(reason)
            self.assertEqual(hold["reservedMicros"], 10)
        self.assertEqual(self.invoke("request"), dict(state="resource_waiting"))
        self.assertFalse(x.session.calls)
        self.receipt = x.target / "resource-receipts" / (x.key + ".json")
        self.original = handoff_target.private(self.receipt)

    def renew(self, cap=30):
        x = self.exchange
        account.configure(x.target, dict(self.policy, capMicros=cap), expected_revision=1)
        for action in ("offer", "permit"):
            with self.assertRaises(PermissionError):
                self.invoke("request")
            mr.atomic_json(x.path(action), self.invoke(action)["approval"])
        self.assertFalse(x.session.calls)

    def test_raise_total_and_reapprove_resumes_same_unsent_prompt_once(self):
        self.renew()
        x = self.exchange
        self.assertEqual(self.invoke("status"), dict(state="resource_waiting"))
        self.assertFalse(x.session.calls)
        for _ in range(2):
            self.assertEqual(self.invoke("request")["state"], "target_review_required")
        saved = handoff_target.private(self.receipt)
        self.assertEqual(saved["fingerprint"], self.original["fingerprint"])
        self.assertEqual(saved["budget"]["revision"], 2)
        self.assertEqual(len(x.session.calls), 1)
        self.assertEqual(account.status(x.target)["heldMicros"], 30)

    def test_revision_without_increase_does_not_renew(self):
        self.renew(20)
        account.settle(self.exchange.target, "prior0", 0, "c"*64)
        with self.assertRaises(PermissionError):
            self.invoke("request")
        self.assertFalse(self.exchange.session.calls)

    def test_change_of_route_and_topup_cannot_replace_original_request(self):
        c = self.exchange.session
        mr.atomic_json(c.routes, dict(agent=dict(c.route, url="http://127.0.0.1:9999/new")))
        self.renew()
        with self.assertRaises(PermissionError):
            self.invoke("request")
        self.assertFalse(c.calls)

    def test_changed_preflight_or_existing_hold_cannot_be_renewed(self):
        x = self.exchange
        self.renew()
        with patch.object(mr, "run_bound", side_effect=AssertionError("invoked")):
            for change in (dict(fingerprint="other"), dict(state="in_flight")):
                mr.atomic_json(self.receipt, dict(self.original, **change))
                self.assertEqual(self.invoke("request"), dict(state="reconciliation_required"))
            mr.atomic_json(self.receipt, self.original)
            invocation, scope = handoff_target.scope(x.session.grant)
            _, reason = account.reserve(x.target, dict(sourceId="agent", model="writer"), dict(funding="free"),
                                        invocation, self.original["fingerprint"], scope)
            self.assertIsNone(reason)
            self.assertEqual(self.invoke("request"), dict(state="reconciliation_required"))
        self.assertFalse(x.session.calls)

    def test_topup_cannot_replace_source_claim_or_published_exchange(self):
        x = self.exchange
        self.renew()
        checkpoint = x.session.control / (x.key + ".json")
        original = handoff_target.private(checkpoint)
        mr.atomic_json(checkpoint, dict(original, session="another"))
        with self.assertRaisesRegex(PermissionError, "source claim changed"):
            self.invoke("request")
        mr.atomic_json(checkpoint, original)
        mr.atomic_json(x.path("released"), dict(receipt="unresolved"))
        with self.assertRaisesRegex(PermissionError, "requires reconciliation"):
            self.invoke("request")
        self.assertFalse(x.session.calls)
