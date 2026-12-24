"""Temporary channel and spend ledgers. Simulated clients and invoice attestations only."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import accepted_cost as cost
import goal_planner
import goal_runner
import goal_wakeup
import intent_entry
import spend_account as spend
import test_goal_repair as repairs
import test_goal_review as reviews
import test_goal_subscription as subscriptions
import test_owner_evidence as owners
import test_real_councils as councils
from test_budgeted_elastic import prices
from test_model_resources import Fake


def settle(root, amount=3):
    for item in spend.status(root, pending=100)["pending"]:
        name = item["invocation"]
        spend.settle(root, name, amount, cost.digest(["simulated", name]))


def config(test):
    path = test.root / "wake.json"
    path.write_text(json.dumps(dict(version=1, db=str(test.db), dataDir=str(test.root), goals=[])))
    return path


class AcceptedCost(unittest.TestCase):
    setUp = owners.OwnerEvidence.setUp
    begin = owners.OwnerEvidence.begin
    intake = owners.OwnerEvidence.intake
    api = owners.OwnerEvidence.api
    prompts = owners.OwnerEvidence.prompts
    factory = owners.OwnerEvidence.factory
    finish = owners.OwnerEvidence.finish
    command = owners.OwnerEvidence.command

    def accept(self):
        self.command("accept " + self.command("results")["token"] + " simulated owner evidence")

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("accepted_cost.py")),
                               "--config", str(self.path), "--unit", "CNY", *args],
                              capture_output=True, timeout=30, text=True)

    def test_same_batch_includes_failed_plan_unsigned_work_and_replan(self):
        self.finish()
        self.accept()
        before = cost.report(self.path, "CNY")
        self.assertEqual(before["accepted"], 1)
        self.assertIsNone(before["settledPartPerAcceptedMicros"])
        book = prices(400, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        batch = [self.envelope, dict(self.envelope, requestId="failed"),
                 dict(self.envelope, requestId="unsigned")]
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=spend.scope(self.db, e), capMicros=100) for e in batch])
        spend.configure(self.root, book, expected_revision=2)
        self.output = "invalid proposal"
        failed = goal_planner.plan(self.db, self.root, "work", batch[1], factory=self.factory)
        self.assertEqual(failed["state"], "invalid_proposal")
        self.output = json.dumps(dict(steps=self.steps))
        valid = goal_planner.plan(self.db, self.root, "work", batch[2], factory=self.factory)
        goal = goal_planner.apply(self.db, self.root, "unsigned", valid["proposalDigest"])
        revision = goal_planner.replan(self.db, self.root, goal["goalId"], "revision", factory=self.factory)
        self.assertEqual(revision["state"], "proposal_ready")
        with self.assertRaises(ValueError):
            cost.report(self.path, "CNY", cohort=before["cohort"])
        with self.assertRaises(ValueError):
            cost.report(self.path, "USD")
        first = spend.status(self.root, pending=1)["pending"][0]["invocation"]
        spend.settle(self.root, first, 3, cost.digest(["simulated", first]))
        partial = cost.report(self.path, "CNY")
        self.assertEqual((partial["requests"], partial["requestsWithoutGoal"], partial["accepted"]), (3, 1, 1))
        self.assertEqual((partial["settledPartPerAcceptedMicros"], partial["pendingReservedMicros"]), ("3", "70"))
        self.assertFalse(partial["completeAccounting"])
        self.assertIsNone(partial["costPerAcceptedMicros"])
        settle(self.root)
        enrollment = goal_wakeup.read_config(self.path)
        enrollment["goals"][0]["acceptedCostMicros"] = 912345678
        self.path.write_text(json.dumps(enrollment))

        def stamps():
            return {p: p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}

        saved = stamps()
        cmd = self.cli("--cohort", partial["cohort"])
        self.assertEqual(cmd.returncode, 0, cmd.stderr)
        result = json.loads(cmd.stdout)
        self.assertEqual(stamps(), saved)
        self.assertEqual(result["costPerAcceptedMicros"], "24")
        self.assertEqual(result["pendingCount"], 0)
        self.assertIsNone(result["tokens"])
        self.assertEqual({k: v["settledCount"] for k, v in result["stages"].items()},
                         dict(plan=3, construction=2, review=2, replan=1))
        for private in ("simulated owner evidence", "request1", "原始目标", self.goal, str(self.root),
                        "912345678", first, "failed", "unsigned"):
            self.assertNotIn(private, cmd.stdout)
        bad = self.cli("--cohort", before["cohort"])
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(bad.stdout)
        self.assertNotIn(str(self.root), bad.stderr)

    def test_zero_acceptance_and_fresh_evidence_required(self):
        self.finish()
        settle(self.root)
        result = cost.report(self.path, "CNY")
        self.assertEqual((result["settledMicros"], result["accepted"]), ("15", 0))
        self.assertIsNone(result["costPerAcceptedMicros"])
        self.accept()
        self.assertEqual(cost.report(self.path, "CNY")["costPerAcceptedMicros"], "15")
        with patch("time.time", return_value=self.rule["expires"]):
            self.assertEqual(cost.report(self.path, "CNY")["accepted"], 0)
        receipt = next((self.root / "resource-receipts").glob("task-*.json"))
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="changed")))
        stale = cost.report(self.path, "CNY")
        self.assertEqual((stale["accepted"], stale["completedWithoutCurrentProof"]), (0, 1))
        self.assertIsNone(stale["costPerAcceptedMicros"])

    def test_second_signature_and_removed_enrollment(self):
        self.finish()
        self.accept()
        first_goal = self.goal
        book = prices(400, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=spend.scope(self.db, dict(self.envelope, requestId=r)), capMicros=100)
            for r in ("request1", "request2")])
        spend.configure(self.root, book, expected_revision=2)
        self.envelope["requestId"] = self.policy["authorization"]["requestId"] = "request2"
        self.rule.update(request="request2", envelope=intent_entry.digest(self.envelope))
        self.begin()
        tick = goal_runner.tick

        def simulate(*args, **kwargs):
            return tick(*args, **kwargs, factory=lambda *a: reviews.GoalReviewTests.factory(self, *a))

        with patch.object(goal_runner, "tick", side_effect=simulate):
            for _ in range(6):
                self.assertEqual(goal_wakeup.cycle(self.path)["state"], "action_processed")
        self.accept()
        first = spend.status(self.root, pending=1)["pending"][0]["invocation"]
        spend.settle(self.root, first, 2, cost.digest(["test", first]))
        settle(self.root, 1)
        result = cost.report(self.path, "CNY")
        self.assertEqual((result["accepted"], result["costPerAcceptedMicros"]), (2, "11/2"))
        enrollment = goal_wakeup.read_config(self.path)
        enrollment["goals"] = [r for r in enrollment["goals"] if r["id"] != first_goal]
        self.path.write_text(json.dumps(enrollment))
        current = cost.report(self.path, "CNY", cohort=result["cohort"])
        self.assertEqual((current["accepted"], current["requests"], current["settledMicros"]), (1, 2, "11"))

    def test_shared_account_does_not_add_other_ledger_or_assume_completeness(self):
        self.finish()
        self.accept()
        settle(self.root, 1)
        other = self.root / "second-ledger.json"
        cost.ChannelTasks(other).create_channel("work", "muse.1", instructions="test",
                                               members=["bing.1", "li_ritual.1"], channel_id="work")
        book = prices(300, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=spend.scope(path, self.envelope), capMicros=100) for path in (other, self.db)])
        spend.configure(self.root, book, expected_revision=2)
        goal_planner.plan(other, self.root, "work", self.envelope, factory=self.factory)
        settle(self.root, 7)
        result = cost.report(self.path, "CNY")
        self.assertEqual((result["settledMicros"], result["outsideCohortCount"]), ("5", 1))
        self.assertFalse(result["completeAccounting"])
        self.assertIsNone(result["costPerAcceptedMicros"])

    def test_exact_active_calls_and_planning_proof(self):
        self.finish()
        contract = cost.ChannelTasks(self.db).get_task(self.goal)["goalContract"]["contract"]
        args = self.db, self.root, contract
        pending = spend.status(self.root, pending=100)["pending"]
        authors_reviews = [r["invocation"] for r in pending if not r["invocation"].startswith("plan-")]
        self.assertEqual(len(authors_reviews), 4)
        self.assertTrue(cost.receipts_match(*args, authors_reviews, unit="CNY"))
        self.assertFalse(cost.receipts_match(*args, authors_reviews, unit="USD"))
        self.assertFalse(cost.receipts_match(*args, authors_reviews[1:]))
        self.assertFalse(cost.receipts_match(*args, authors_reviews + authors_reviews))
        settle(self.root)
        self.assertTrue(cost.receipts_match(*args, authors_reviews))
        for pattern in ("plan-*.json", "task-*.json", "review-*.json"):
            path = next((self.root / "resource-receipts").glob(pattern))
            original = path.read_bytes()
            receipt = json.loads(original)
            for changed in (dict(receipt, fingerprint="0"*64), dict(receipt, state="in_flight"),
                            dict(receipt, budget=dict(receipt["budget"], reservedMicros=11))):
                path.write_text(json.dumps(changed))
                self.assertFalse(cost.receipts_match(*args, authors_reviews))
            if pattern.startswith("plan"):
                path.write_text(json.dumps(dict(receipt, output="invalid")))
                self.assertFalse(cost.receipts_match(*args, authors_reviews))
            path.write_bytes(original)
        self.assertTrue(cost.receipts_match(*args, authors_reviews))

    def test_no_automatic_reviews_cannot_supply_evidence(self):
        self.begin()
        contract = cost.ChannelTasks(self.db).get_task(self.goal)["goalContract"]["contract"]
        plan = spend.status(self.root, pending=1)["pending"][0]["invocation"]
        self.assertFalse(cost.receipts_match(self.db, self.root, contract, [plan]))

    def test_readonly_cli_refuses_missing_account_and_forced_command(self):
        self.begin()
        with patch.dict("os.environ", {"SSH_ORIGINAL_COMMAND": "status"}):
            self.assertEqual(self.cli().returncode, 2)
        marker = self.root / spend.MARKER
        marker.rename(self.root / "unavailable-test-marker")
        result = self.cli()
        self.assertEqual(result.returncode, 2)
        self.assertFalse(result.stdout)
        self.assertFalse(marker.exists())
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(str(self.root), result.stderr)

    def test_planning_hold_mismatch_blocks_signoff_and_active_history(self):
        self.finish()
        token = self.command("results")["token"]
        path = next((self.root / "resource-receipts").glob("plan-*.json"))
        original = path.read_bytes()
        receipt = json.loads(original)
        receipt["budget"]["unit"] = "USD"
        path.write_text(json.dumps(receipt))
        self.assertFalse(self.command("results")["verified"])
        with self.assertRaises(ValueError):
            self.command("accept " + token + " cannot sign")
        path.write_bytes(original)
        self.accept()
        self.assertEqual(cost.report(self.path, "CNY")["accepted"], 1)
        path.write_text(json.dumps(receipt))
        self.assertFalse(self.command("results")["verified"])
        self.assertEqual(cost.report(self.path, "CNY")["accepted"], 0)

    def test_in_flight_is_a_subset_not_an_extra_charge(self):
        observations = []

        def capture(method):
            if method == "session/prompt":
                observations.append(cost.report(self.path, "CNY"))

        self.hook = capture
        self.begin()
        live, = observations
        self.assertEqual((live["pendingCount"], live["inFlightCount"]), (1, 1))
        self.assertEqual((live["pendingReservedMicros"], live["inFlightReservedMicros"]), ("10", "10"))
        self.assertEqual(live["settledCount"], 0)
        self.assertEqual(cost.report(self.path, "CNY")["inFlightCount"], 0)


class Repair(unittest.TestCase):
    setUp = repairs.GoalRepairTests.setUp
    tick = repairs.GoalRepairTests.tick
    factory = repairs.GoalRepairTests.factory
    task = repairs.GoalRepairTests.task
    reject = repairs.GoalRepairTests.reject

    def test_rejection_and_repair_include_both_reviews(self):
        path = config(self)
        spend.configure(self.root, prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10)),
                        expected_revision=0)
        self.reject()
        self.tick()
        self.tick()
        self.tick()
        settle(self.root)
        result = cost.report(path, "CNY")
        self.assertEqual({k: v["settledCount"] for k, v in result["stages"].items()},
                         dict(construction=1, repair=1, review=2))
        self.assertEqual(result["settledMicros"], "12")
        self.assertIsNone(result["costPerAcceptedMicros"])

    def test_budget_enabled_after_execution_is_not_free(self):
        path = config(self)
        self.tick()
        spend.configure(self.root, prices(200, ("oc", "oc/model", 10)), expected_revision=0)
        result = cost.report(path, "CNY")
        self.assertEqual((result["missingCharges"], result["requestsWithoutCharges"]), (1, 1))
        self.assertFalse(result["completeAccounting"])


class Subscription(unittest.TestCase):
    setUp = subscriptions.SubscriptionGoal.setUp
    setup_routes = subscriptions.SubscriptionGoal.setup_routes
    write_quota = subscriptions.SubscriptionGoal.write_quota
    factory2 = subscriptions.SubscriptionGoal.factory2

    def test_subscription_with_zero_settled_cost_is_activity(self):
        path = config(self)
        self.setup_routes()
        self.envelope["allowSubscription"] = True
        book = prices(200, ("planner", "go/model", 5))
        book["routes"][0]["funding"] = "subscription"
        spend.configure(self.root, book, expected_revision=0)
        goal_planner.plan(self.db, self.root, "work", self.envelope, factory=self.factory2)
        settle(self.root, 0)
        result = cost.report(path, "CNY")
        self.assertEqual((result["completedSubscriptionCalls"], result["settledMicros"]), (1, "0"))
        self.assertIsNone(result["tokens"])


class Consultation(unittest.TestCase):
    setUp = councils.Councils.setUp
    begin = councils.Councils.begin
    api = councils.Councils.api
    intake = councils.Councils.intake
    factory = councils.Councils.factory
    configure = councils.Councils.configure

    def test_consultation_cost_is_included(self):
        self.configure()
        self.begin()
        tick = goal_runner.tick

        def fake(source, cwd):
            if source["id"] == "cx":
                self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
                self.behaviors = {}
                return reviews.GoalReviewTests.factory(self, source, cwd)
            return Fake(source)

        with patch.object(goal_runner, "tick", side_effect=lambda *a, **kw: tick(*a, **kw, factory=fake)):
            for _ in range(12):
                if self.api("command", command="results")["verified"]:
                    break
                self.assertEqual(goal_wakeup.cycle(self.path)["state"], "action_processed")
        token = self.api("command", command="results")["token"]
        self.api("command", command="accept " + token + " offline acceptance")
        settle(self.root, 1)
        report = cost.report(self.path, "CNY")
        self.assertEqual(report["stages"]["consult"]["settledMicros"], "2")
        # Councils.configure seeded two paid work-bing probes without task records.
        self.assertEqual(report["settledPartPerAcceptedMicros"], "11")
        self.assertEqual((report["unknownInvocations"], report["unknownCharges"]), (2, 2))
        self.assertFalse(report["completeAccounting"])
        self.assertIsNone(report["costPerAcceptedMicros"])


class ReadOnlyMaterials(unittest.TestCase):
    def test_closed_source_blocks_both_reports_without_retiring_lease(self):
        import delegated_goal
        import test_delegated_materials
        fixture = test_delegated_materials.Materials()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.execute(6)
        goal = fixture.row["id"]
        store = cost.ChannelTasks(fixture.db)
        task = store.get_task(goal)
        proof = delegated_goal.evidence(fixture.config, fixture.row, task)
        store.accept_goal(goal, expected_revision=task["revision"], evidence="manual simulated approval",
                          delegation_snapshot=proof["snapshot"])
        self.assertEqual(cost.report(fixture.path, "CNY")["accepted"], 1)
        fixture.policy["decision"]["mode"] = "discuss"
        fixture.write()

        def contents():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in fixture.root.rglob("*") if p.is_file()}

        before = contents()
        for name, args in (("accepted_cost", ["--unit", "CNY"]),
                           ("decision_evaluate", ["--goal", goal, "--cutoff", "1", "--end", "2"])):
            proc = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name(name + ".py")),
                                   "--config", str(fixture.path), *args], text=True, capture_output=True, timeout=30)
            if name == "accepted_cost":
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["accepted"], 0)
            else:
                self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertNotIn("private material", proc.stdout + proc.stderr)
            self.assertEqual(before, contents())
        fixture.policy["decision"]["mode"] = "execute"
        fixture.write()
        self.assertEqual(cost.report(fixture.path, "CNY")["accepted"], 1)
