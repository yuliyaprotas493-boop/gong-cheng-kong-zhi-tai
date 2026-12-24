"""Negative controls using local paid-call fixtures and simulated clients."""
import unittest

import accepted_cost as cost
import test_accepted_cost as fixture


class CostBoundaries(unittest.TestCase):
    setUp = fixture.AcceptedCost.setUp
    begin = fixture.AcceptedCost.begin
    intake = fixture.AcceptedCost.intake
    api = fixture.AcceptedCost.api
    prompts = fixture.AcceptedCost.prompts
    factory = fixture.AcceptedCost.factory
    finish = fixture.AcceptedCost.finish
    command = fixture.AcceptedCost.command
    accept = fixture.AcceptedCost.accept

    def test_same_reviewer_with_distinct_invocations(self):
        self.finish()
        store = cost.ChannelTasks(self.db)
        goal = store.get_task(self.goal)["goalContract"]
        contract = goal["contract"]
        step = contract["steps"][0]
        run = store._data["tasks"][goal["stepIds"][step["key"]]]["textExecution"]
        marker = run["autoReview"]
        self.assertNotEqual(marker["invocation"], run["invocation"])
        args = self.db, self.root, contract
        _, _, ids = cost._active_calls(*args)
        self.assertTrue(cost.receipts_match(*args, ids))
        original = marker["reviewer"]
        for reviewer, seat in [(step["seat"], step["seat"]), (step["seat"], original), (original, original)]:
            with self.subTest(reviewer=reviewer):
                marker["reviewer"], run["seat"] = reviewer, seat
                store.save()
                with self.assertRaisesRegex(ValueError, "self review"):
                    cost._active_calls(*args)
                self.assertFalse(cost.receipts_match(*args, ids))

    def test_paid_review_without_a_ledger_reference_is_unknown(self):
        self.finish()
        self.accept()
        fixture.settle(self.root)
        before = cost.report(self.path, "CNY")
        self.assertTrue(before["completeAccounting"])
        store = cost.ChannelTasks(self.db)
        goal = store.get_task(self.goal)["goalContract"]
        child = next(iter(goal["stepIds"].values()))
        marker = store._data["tasks"][child]["textExecution"].pop("autoReview")
        store.save()
        after = cost.report(self.path, "CNY")
        self.assertFalse(after["completeAccounting"])
        self.assertEqual(after["unknownInvocations"], 1)
        self.assertEqual(after["unknownCharges"], 1)
        self.assertEqual(after["unverifiedReceipts"], 0)
        self.assertEqual(after["settledMicros"], before["settledMicros"])
        self.assertIsNone(after["costPerAcceptedMicros"])
        self.assertNotIn(marker["invocation"], str(after))

    def test_two_unlinked_paid_reviews_are_both_counted(self):
        self.finish()
        fixture.settle(self.root)
        store = cost.ChannelTasks(self.db)
        children = store.get_task(self.goal)["goalContract"]["stepIds"]
        self.assertEqual(len(children), 2)
        for child in children.values():
            store._task_ref(child)["textExecution"].pop("autoReview")
        store.save()
        report = cost.report(self.path, "CNY")
        self.assertEqual(report["unknownCharges"], 2)
        self.assertEqual(report["unknownInvocations"], 2)
        self.assertEqual(report["unverifiedReceipts"], 0)
        self.assertEqual(report["settledMicros"], "15")
        self.assertFalse(report["completeAccounting"])
