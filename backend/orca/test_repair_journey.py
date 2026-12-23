"""Offline delegated planning to owner acceptance and held-out measurement."""
import json
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import decision_evaluate as cli
import decision_host as host
import test_accepted_cost as costs
import test_decision_outcomes as fixture
from test_owner_evidence import cfg, gr, wake, review, models, account, prices


class Journey(unittest.TestCase):
    setUp = fixture.Outcomes.setUp
    begin = fixture.Outcomes.begin
    intake = fixture.Outcomes.intake
    api = fixture.Outcomes.api
    prompts = fixture.Outcomes.prompts
    factory = fixture.Outcomes.factory
    command = fixture.Outcomes.command
    choice = fixture.Outcomes.choice
    cases = fixture.Outcomes.cases

    def prepare(self):
        self.cutoff = int(time.time())
        with patch.object(time, "time", return_value=self.cutoff-7):
            self.begin()
        with patch.object(time, "time", return_value=self.cutoff-5):
            self.choice()
        ChannelTasks(self.db).pause(self.goal)
        self.envelope["maxDispatches"] = self.policy["authorization"]["maxDispatches"] = 9
        sources, _, _, rev = cfg.snapshot(self.root, gr.mr)
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = cfg.change(self.root, gr.mr, rev, sources=sources)
        cfg.change(self.root, gr.mr, rev, seat="menxia.1", bindings=[models.binding("cx", "codex", "cx-model")])
        book = prices(500, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, dict(self.envelope, requestId=f"request{i}")), capMicros=100)
            for i in (2, 3, 4)])
        account.configure(self.root, book, expected_revision=1)
        self.behaviors = {}

    def enroll(self, i):
        self.envelope["requestId"] = self.policy["authorization"]["requestId"] = f"request{i}"
        self.rule.update(request=f"request{i}", envelope=host.intent_entry.digest(self.envelope))
        self.spec.update(document=f"d{i}", family=f"f{i}")
        self.begin()

    def run_steps(self, cycles, *, reject=False):
        tick = gr.tick

        def factory(source, cwd):
            client = review.GoalReviewTests.factory(self, source, cwd)
            send = client.call

            def call(method, params, timeout):
                result = send(method, params, timeout)
                if method == "session/prompt" and source["id"] == "oc":
                    prompt = json.loads(params["prompt"][0]["text"])
                    if "repair" in prompt:
                        client.text_parts = ["已补充客户验收编号ABC123"]
                return result
            client.call = call
            return client

        def simulated(*args, **kwargs):
            return tick(*args, **kwargs, factory=factory)

        with patch.object(gr, "tick", side_effect=simulated):
            for i in range(cycles):
                verdict = "reject" if reject and i == 1 else "approve"
                self.verdict = json.dumps(dict(decision=verdict, evidence="checked", conditions=[]))
                self.assertEqual(wake.cycle(self.path)["state"], "action_processed", f"cycle {i+1}")

    def sign(self, count):
        store = ChannelTasks(self.db)
        for _ in range(count):
            question = store.add_attention("question", "private question", self.goal)
            store.answer_question(question["id"], "private answer")
        result = self.command("results")
        self.assertTrue(result["verified"])
        self.command("accept " + result["token"] + " isolated evidence")
        self.assertEqual(self.command("status")["phase"], "user_accepted")

    def report(self):
        with patch.object(time, "time", return_value=int(time.time())+3):
            return cli.evaluate(self.path, self.goal, self.cutoff, int(time.time()))

    def test_signed_goals_independent_of_personal_answer(self):
        self.prepare()
        for i in (2, 3, 4):
            self.enroll(i)
            if i == 2:
                ref = self.choice()
                first = self.goal
            if i == 3:
                self.api("decision-choice", choice="复用缓存", once=True)
            self.run_steps(6)
            self.sign(i-1)
        report = self.report()
        metrics = report["metrics"]["candidate"]
        self.assertEqual((metrics["attributed"], metrics["once"], metrics["unanswered"]), (1, 1, 1))
        self.assertEqual((metrics["passed"], metrics["interruptions_per_pass"], metrics["rework_rate"]), (3, 2, 0))
        for private in ("private question", "private answer", "复用缓存", ref):
            self.assertNotIn(private, str(report))
        self.goal = first
        self.api("memory-withdraw", ref=ref, version=1)
        after = self.report()
        metrics = after["metrics"]["candidate"]
        self.assertEqual((metrics["attributed"], metrics["unavailable"], metrics["passed"]), (0, 1, 3))
        self.assertEqual(metrics["interruptions_per_pass"], 2)
        self.assertIsNone(metrics["accuracy"])
        self.assertIsNone(after["selected"])
        self.assertIn("incomplete-cohort", after["gate"]["reasons"])
        self.assertEqual(len(self.cases(int(time.time())+3)), 1)

    def test_missing_required_text_blocks_dependency_even_after_approval(self):
        self.prepare()
        self.rule["repairLimit"] = 1
        self.rule["criteria"][0]["contains"] = "客户要求的验收编号ABC123"
        self.enroll(2)
        self.run_steps(3)
        construction, review_prompt = self.prompts()[-2:]
        self.assertEqual(construction["goal"]["requiredOutputText"], ["客户要求的验收编号ABC123"])
        self.assertEqual(review_prompt["originalTask"]["goal"]["requiredOutputText"],
                         construction["goal"]["requiredOutputText"])
        store = ChannelTasks(self.db)
        steps = store.get_task(self.goal)["goalContract"]["stepIds"]
        self.assertTrue(store.get_task(steps["a"])["textExecution"]["review"]["approved"])
        before = len(self.prompts())
        self.assertEqual(wake.cycle(self.path)["state"], "idle")
        self.assertEqual(len(self.prompts()), before)
        self.assertNotIn("textExecution", ChannelTasks(self.db).get_task(steps["b"]))
        self.assertEqual(self.command("status")["phase"], "blocked")
        self.assertFalse(self.command("results")["canAccept"])

    def test_all_answers_withdrawn_keep_only_verified_delivery(self):
        self.prepare()
        training = self.goal
        note = next(n for n in self.api("memory-list")["memories"] if n.get("options"))
        self.rule["repairLimit"] = 1
        self.rule["criteria"][0]["contains"] = "客户验收编号ABC123"
        self.enroll(2)
        active, ref = self.goal, self.choice()
        self.run_steps(9, reject=True)
        self.sign(1)
        self.goal = training
        self.api("memory-withdraw", ref=note["id"], version=1)
        self.goal = active
        report = self.report()
        self.assertIsNone(report["selected"])
        self.assertFalse(report["gate"]["admit"])
        for metrics in report["metrics"].values():
            self.assertEqual((metrics["passed"], metrics["attributed"]), (1, 1))
            self.assertIsNone(metrics["accuracy"])
        self.api("memory-correct", ref=ref, version=1, text="复用缓存")
        self.assertEqual(self.report()["metrics"]["candidate"]["corrected"], 1)
        self.api("memory-withdraw", ref=ref, version=2)
        self.assertFalse(self.cases(int(time.time())+3))
        report = self.report()
        self.assertIsNone(report["selected"])
        self.assertFalse(report["gate"]["admit"])
        for metrics in report["metrics"].values():
            self.assertEqual((metrics["passed"], metrics["interruptions_per_pass"], metrics["rework_rate"]), (1, 1, 1))
            self.assertEqual((metrics["attributed"], metrics["unavailable"]), (0, 1))
            self.assertIsNone(metrics["accuracy"])

    def test_no_delegated_repair_by_default(self):
        self.prepare()
        self.enroll(2)
        self.assertEqual(self.row["repairLimit"], 0)
        self.run_steps(2, reject=True)
        before = len(self.prompts())
        self.assertNotEqual(wake.cycle(self.path)["state"], "action_processed")
        self.assertEqual(len(self.prompts()), before)
        self.assertFalse(self.command("results")["verified"])

    def test_authorized_repair_to_signoff_cost_and_holdout(self):
        self.prepare()
        self.rule["repairLimit"] = 1
        self.rule["criteria"][0]["contains"] = "客户验收编号ABC123"
        self.enroll(2)
        self.assertEqual(self.row["repairLimit"], 1)
        self.choice()
        self.run_steps(9, reject=True)
        store = ChannelTasks(self.db)
        step = store.get_task(self.goal)["goalContract"]["stepIds"]["a"]
        task = store.get_task(step)
        old, = task["textAttemptHistory"]
        self.assertIs(old["execution"]["review"]["approved"], False)
        self.assertIs(task["textExecution"]["review"]["approved"], True)
        self.assertNotEqual(old["execution"]["invocation"], task["textExecution"]["invocation"])
        self.assertNotEqual(old["execution"]["outputDigest"], task["textExecution"]["outputDigest"])
        self.assertNotIn("ABC123", old["output"])
        self.assertIn("客户验收编号ABC123", task["result"])
        self.assertEqual(self.prompts()[-3]["artifact"]["output"], task["result"])
        costs.settle(self.root)
        self.sign(1)
        cost = costs.cost.report(self.path, "CNY")
        self.assertEqual((cost["accepted"], cost["settledCount"], cost["costPerAcceptedMicros"]), (1, 8, "24"))
        self.assertEqual(cost["stages"]["repair"]["settledCount"], 1)
        self.assertEqual(cost["stages"]["review"]["settledCount"], 3)
        summary = self.report()["metrics"]["candidate"]
        self.assertEqual((summary["passed"], summary["rework_rate"], summary["interruptions_per_pass"]), (1, 1, 1))
        # The current successful attempt alone cannot prove a repaired delivery.
        batch = self.cases(int(time.time())+3)
        prior = old["execution"]["autoReview"]["invocation"]
        receipt = self.root / "resource-receipts" / (prior + ".json")
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="changed")))
        with self.assertRaises(PermissionError):
            batch.assert_current()
        self.assertEqual(costs.cost.report(self.path, "CNY")["accepted"], 0)
        changed = self.report()["metrics"]["candidate"]
        self.assertEqual(changed["passed"], 0)
        self.assertIsNone(changed["rework_rate"])
