import json
import time
import unittest

import delegated_goal as host
import goal_wakeup as wake
import spend_account as account
import test_goal_planner as fixture
from test_budgeted_elastic import prices
from channel_tasks import ChannelTasks, BlockedError


class Mandate(unittest.TestCase):
    factory = fixture.GoalPlannerTests.factory
    prompts = fixture.GoalPlannerTests.prompts

    def setUp(self):
        fixture.GoalPlannerTests.setUp(self)
        self.path = self.root/"wake.json"
        self.path.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.root), goals=[])))
        self.envelope["acceptance"] = "第一项\n第二项"
        self.rule = dict(criteria=[dict(criterion="第一项", step="a", contains="reply"),
                                   dict(criterion="第二项", step="b", contains="reply")],
                         subject="甲", project="研究", ledger=str(self.db), root=str(self.root),
                         channel="work", request="request1", generation=1, risk="text-only",
                         envelope=host.digest(self.envelope), actions=["research", "document"],
                         unit="CNY", cap=100, expires=int(time.time())+600, mode="execute", families=[])
        book = prices(200, ("oc", "oc/model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=0)

    def commission(self):
        return host.commission(self.path, "work", self.envelope, current=lambda: self.rule,
                               factory=self.factory)

    def test_planner_can_use_mandated_keys_without_guessing(self):
        first, second = self.rule["criteria"]
        first.update(step="customer_index", contains="编号ABC123")
        second.update(step="customer_report", contains="报告XYZ456")
        original = self.factory

        def factory(*args):
            client = original(*args)
            send = client.call

            def call(method, params, timeout):
                if method == "session/prompt":
                    prompt = json.loads(params["prompt"][0]["text"])
                    constraints = prompt["deliveryConstraints"]
                    self.assertEqual(set(constraints), {"criteria", "actions"})
                    self.assertEqual(constraints["actions"], self.rule["actions"])
                    left, right = [c["step"] for c in constraints["criteria"]]
                    self.output = json.dumps(dict(steps=[
                        dict(self.steps[0], key=left),
                        dict(self.steps[1], key=right, dependsOn=[left])]))
                return send(method, params, timeout)
            client.call = call
            return client

        self.factory = factory
        result = self.commission()
        self.assertEqual(result["state"], "enrolled")
        self.assertEqual(self.commission(), result)
        self.assertEqual(len(self.prompts()), 1)
        store = ChannelTasks(self.db)
        goal = store.get_task(result["goalId"])["goalContract"]
        prompt = json.loads(store.text_input(goal["stepIds"]["customer_index"]))
        self.assertEqual(prompt["goal"]["requiredOutputText"], ["编号ABC123"])
        self.assertNotIn("报告XYZ456", str(prompt))
        record = host.goal_planner.read_record(store, self.rule["request"])
        record["deliveryConstraints"]["criteria"][0]["contains"] = "替换"
        with self.assertRaises(BlockedError):
            host.goal_planner.proposal(self.root, record)

    def test_revoked_intent_materials_block_even_live_delegation(self):
        from unittest.mock import patch
        result = self.commission()
        config = wake.read_config(self.path)
        row = config["goals"][0]
        root = ChannelTasks(self.db).get_task(result["goalId"])
        self.assertIn("delegation", row)
        self.assertTrue(host.dispatchable(config, row, root))
        # Origin checks currently reject mixed bindings. Isolate the dispatch guard.
        from intent_entry import Grant, digest, submit
        from scoped_memory import Fact, Scope, ScopedMemory
        scope = Scope("甲", "研究", "zhongshu.1", "decision", 1)
        memory = ScopedMemory()
        expires = int(time.time()) + 600
        memory.grant(scope, expires_at=expires)
        memory.put(scope, Fact("task", 1, "private", "request"))
        goal = root["goalContract"]
        contract = dict(goal["contract"], requestId="material-test", expiresAt=expires)
        grant = Grant("甲", "研究", str(self.db.resolve()), "work", digest(contract), 1, expires)
        _, fixed = submit(self.db, "work", contract, subject="甲", project="研究", mode="execute",
                          generation=1, grant=grant, materials=(memory, scope, ("task",)))
        goal["intentMaterials"] = fixed["goalContract"]["intentMaterials"]
        with patch.object(host, "live", return_value=True):
            self.assertTrue(host.dispatchable(config, row, root))
            memory.revoke(scope)
            self.assertFalse(host.dispatchable(config, row, root))

    def test_replay_and_recovery(self):
        first = self.commission()
        self.assertEqual(first["state"], "enrolled")
        self.assertEqual(first, self.commission())
        config = wake.read_config(self.path)
        row = config["goals"].pop()
        self.path.write_text(json.dumps(config))
        self.assertEqual(first, self.commission())
        self.assertEqual(len(self.prompts()), 1)
        self.assertTrue(host.live(config, row, ChannelTasks(self.db).get_task(first["goalId"])))
        config["goals"] = [row]
        row["delegation"]["mode"] = "pause"
        self.path.write_text(json.dumps(config))
        self.assertEqual(wake.inspect_goal(config, row), "authorization_changed")
        self.assertEqual(wake.advance_goal(config, row, config_path=self.path)["actions"][0]["state"], "requires_recheck")
        self.assertEqual(len(self.prompts()), 1)

    def test_pending_plan_guard_and_reenrollment_identity(self):
        from unittest.mock import patch
        import goal_runner as gr
        import goal_planner as gp
        with patch.object(wake, "activate_plan", return_value={"state": "interrupted"}):
            self.assertEqual(self.commission()["state"], "interrupted")
        store = ChannelTasks(self.db)
        record = gp.read_record(store, "request1")
        proposal = gp.proposal(self.root, record)
        with self.assertRaises(BlockedError):
            gp.apply(self.db, self.root, "request1", proposal["proposalDigest"])
        with self.assertRaises(BlockedError):
            store.create_goal("work", proposal["contract"])
        original = self.rule
        for pending in (True, False):
            for change in (dict(generation=2), dict(subject="乙"), dict(project="异项目"),
                           dict(actions=["document", "research", "strategy"])):
                self.rule = dict(original, **change)
                self.assertEqual(self.commission()["state"], "needs_decision")
            self.rule = original
            if pending:
                goal = self.commission()["goalId"]
                cfg = wake.read_config(self.path)
                row = cfg["goals"].pop()
                self.path.write_text(json.dumps(cfg))
                self.assertEqual(gr.tick(self.db, self.root, goal, factory=self.factory)
                                 ["actions"][0]["state"], "requires_recheck")
                with self.assertRaises(BlockedError):
                    gp.replan(self.db, self.root, goal, "other", factory=self.factory)
                with self.assertRaises(BlockedError):
                    wake.activate_plan(self.path, "request1", proposal["proposalDigest"])
                for key in ("delegation", "approvedPlan"):
                    del row[key]
                cfg["goals"] = [row]
                self.path.write_text(json.dumps(cfg))
                self.assertEqual(wake.inspect_goal(cfg, row), "authorization_changed")
        self.assertEqual(len(self.prompts()), 1)

    def test_text_only_refuses_images_even_with_matching_envelope(self):
        self.envelope.update(images=[dict(id="a"*32, sha256="0"*64, width=1, height=1,
                                          mimeType="image/png", bytes=10)], imageScope="b"*64)
        host.goal_planner.validate_request(self.envelope)
        self.rule["envelope"] = host.digest(self.envelope)
        self.assertEqual(self.commission()["state"], "needs_decision")
        self.assertEqual(self.clients, [])

    def test_coverage_must_match_every_original_requirement(self):
        first, second = self.rule["criteria"]
        for invalid in ([], [first], [second, first], [first, first], [first, dict(second, step="bad key")],
                        [first, dict(second, criterion="B")], [first, dict(second, contains=" ")]):
            self.rule["criteria"] = invalid
            self.assertEqual(self.commission()["state"], "needs_decision")
        self.assertEqual(self.clients, [])

    def test_consultation_is_bound_to_each_planning_request(self):
        from unittest.mock import patch
        import goal_planner as gp
        import resource_config as cfg
        import test_model_resources as models
        ChannelTasks(self.db).update_channel("work", add_members=["bing.2"])
        cfg.change(self.root, gp.mr, cfg.snapshot(self.root, gp.mr)[3], seat="bing.2",
                   bindings=[models.binding("oc", "opencode", "oc/model")])
        decision = dict(reason="covered", extra=0, independent_families=1, planned=0)
        with patch("bot_continuity.councils", return_value={"bing.1": "bing.2"}) as peers:
            result = host.commission(self.path, "work", self.envelope, current=lambda: self.rule,
                                     factory=self.factory, consultation=decision)
        goal = ChannelTasks(self.db).get_task(result["goalId"])
        self.assertEqual(set(goal["goalContract"]["stepIds"]), {"a", "b"})
        record = gp.read_record(ChannelTasks(self.db), "request1")
        self.assertEqual(record["consultation"], decision)
        peers.assert_not_called()
        record.pop("consultation")
        record["councils"] = {"bing.1": "bing.2"}
        self.assertEqual(len(gp.parse_plan(self.output, record)["steps"]), 2)
        # Old stored records retain their original prompt and expansion.
        record.pop("originKind")
        self.assertEqual(len(gp.parse_plan(self.output, record)["steps"]), 4)
        self.assertEqual(self.commission()["state"], "needs_decision")
        self.assertEqual(len(self.prompts()), 1)

    def test_fixed_grant_cannot_authorize_a_different_plan(self):
        import goal_planner as gp
        store = ChannelTasks(self.db)
        root = store.create_goal("work", dict(self.envelope, steps=self.steps), intent_owner="f"*64, intent_generation=1)
        with self.assertRaisesRegex(BlockedError, "approved plan"):
            gp.replan(self.db, self.root, root["id"], "replace", factory=self.factory)
        with self.assertRaisesRegex(BlockedError, "approved plan"):
            store.revise_goal_plan(root["id"], steps=self.steps[:1], evidence="replace",
                                   expected_snapshot=gp.gc.plan_snapshot(store, root))
        self.assertFalse(self.clients)

    def test_no_grant_no_planning(self):
        for change in (dict(mode="suggest"), dict(expires=1), dict(cap=90), dict(channel="x")):
            original = self.rule
            self.rule = dict(original, **change)
            result = self.commission()
            self.assertEqual(result["state"], "needs_decision")
            self.assertEqual(result, self.commission())
            self.rule = original
        self.assertEqual(self.clients, [])

    def test_proposal_cannot_grant_capability(self):
        self.rule["actions"] = ["research"]
        self.assertEqual(self.commission()["state"], "needs_decision")
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])
        self.assertEqual(len(self.prompts()), 1)

    def test_delegation_to_independent_evidence(self):
        from unittest.mock import patch
        import goal_runner as gr
        import test_goal_review as review
        import test_model_resources as models
        import resource_config as cfg
        import mobile_goal
        sources, _, _, rev = cfg.snapshot(self.root, gr.mr)
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = cfg.change(self.root, gr.mr, rev, sources=sources)
        cfg.change(self.root, gr.mr, rev, seat="menxia.1",
                   bindings=[models.binding("cx", "codex", "cx-model")])
        book = prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=1)
        self.rule["families"] = [["oc", "OpenCode", "oc/model", "sim-a"],
                                 ["cx", "Codex", "cx-model", "sim-b"]]
        goal = self.commission()["goalId"]
        self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
        self.behaviors = {}
        tick = gr.tick
        def simulated(*args, **kw):
            return tick(*args, **kw, factory=lambda *a: review.GoalReviewTests.factory(self, *a))
        with patch.object(gr, "tick", side_effect=simulated):
            for _ in range(6):
                self.assertEqual(wake.cycle(self.path)["state"], "action_processed")
        row = wake.read_config(self.path)["goals"][0]
        def command(text):
            return mobile_goal.execute(self.path, goal, row["authorizationDigest"], text, owner=True)
        result = command("results")
        self.assertTrue(result["verified"])
        self.assertEqual(result["checks"], [
            dict(line=1, step="a", criterion="第一项", verified=True),
            dict(line=2, step="b", criterion="第二项", verified=True)])
        self.assertEqual(gr.status(self.db, goal)["phase"], "waiting_user_acceptance")
        self.assertEqual(account.status(self.root)["heldMicros"], 50)
        store = ChannelTasks(self.db)
        root = store.get_task(goal)
        revision = root["revision"]
        def accept_local(snapshot=None):
            return store.accept_goal(goal, expected_revision=revision, evidence="owner",
                                     delegation_snapshot=snapshot)
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(gr.main(["--db", str(self.db), "accept", goal, "--expected-revision",
                                      str(revision), "--user-evidence", "bypass"]), 1)
        self.assertIn("delegated evidence snapshot required", errors.getvalue())
        for stale in (None, "a"*64):
            with self.assertRaises(BlockedError):
                accept_local(stale)
        snapshot = result["evidenceSnapshot"]
        with patch.object(time, "time", return_value=self.rule["expires"]):
            with self.assertRaises(BlockedError):
                accept_local(snapshot)
        valid = self.path.read_text()
        config = json.loads(valid)
        config["goals"][0]["delegation"]["generation"] += 1
        self.path.write_text(json.dumps(config))
        with self.assertRaises(BlockedError):
            accept_local(snapshot)
        self.path.write_text(valid)
        task = store.get_task(root["goalContract"]["stepIds"]["a"])
        receipt = self.root / "resource-receipts" / (task["textExecution"]["invocation"] + ".json")
        output = receipt.read_text()
        receipt.write_text(json.dumps(dict(json.loads(output), output="tampered")))
        with self.assertRaises(BlockedError):
            accept_local(snapshot)
        receipt.write_text(output)
        command("accept " + result["token"] + " isolated test only")
        self.assertEqual(ChannelTasks(self.db).get_task(goal)["goalContract"]["acceptanceSnapshot"], snapshot)
        self.assertEqual(gr.status(self.db, goal)["phase"], "user_accepted")
