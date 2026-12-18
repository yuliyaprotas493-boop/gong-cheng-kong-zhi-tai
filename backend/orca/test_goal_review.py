import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import goal_runner as gr
import goal_review as review
import model_resources as mr
import resource_config as cfg
import task_text as tt
from channel_tasks import ChannelTasks, BlockedError
from test_model_resources import Fake, policy, binding


class GoalReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "tasks.json"
        store = ChannelTasks(self.db)
        store.create_channel("work", "muse.1", instructions="brief", members=["bing.1"], channel_id="work")
        self.contract = {"requestId":"r", "authorizationRef":"auth", "originalInput":"原始需求", "objective":"research", "boundaries":"read-only text", "acceptance":"reviewed",
                         "expiresAt":time.time()+3600, "maxDispatches":4, "retryDelaySec":30, "steps":[
                             {"key":"a", "seat":"bing.1", "action":"research", "instruction":"A", "effort":"min", "dependsOn":[]},
                             {"key":"b", "seat":"bing.1", "action":"research", "instruction":"B", "effort":"min", "dependsOn":["a"]}]}
        row = store.create_goal("work", self.contract)
        self.id, self.ids = row["id"], row["goalContract"]["stepIds"]
        sources = {"version":1, "sources":[policy("oc","opencode","pool-a","oc/model"), policy("cx","codex","pool-b","cx-model"), policy("gem","gemini","pool-c","gem-model")]}
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=sources)
        rev = cfg.change(self.root, mr, rev, seat="bing.1", bindings=[binding("oc","opencode","oc/model")])
        cfg.change(self.root, mr, rev, seat="menxia.1", bindings=[binding("cx","codex","cx-model"), binding("gem","gemini","gem-model")])
        self.verdict = json.dumps({"decision":"approve", "evidence":"Artifact answers A in the supplied text scope.", "conditions":[]})
        self.behaviors = {}
        self.clients = []
        self.hook = None

    def factory(self, source, cwd):
        client = Fake(source, self.behaviors.get(source["id"]))
        self.clients.append(client)
        original = client.call
        def call(method, params, timeout):
            if self.hook:
                self.hook(source["id"], method)
            reply = original(method, params, timeout)
            if method == "session/prompt" and source["id"] != "oc":
                client.text_parts = [self.verdict]
            return reply
        client.call = call
        return client

    def task(self, key="a"):
        return ChannelTasks(self.db).get_task(self.ids[key])

    def tick(self, auto_review=True):
        return gr.tick(self.db, self.root, self.id, limit=1, factory=self.factory, auto_review=auto_review)

    def prompts(self):
        return [(c.source["id"], json.loads(p["prompt"][0]["text"])) for c in self.clients for m,p in c.calls if m == "session/prompt"]

    def auto(self):
        return review.review_step(self.db, self.root, self.ids["a"], expected_revision=self.task()["revision"], factory=self.factory)

    def test_automatic_review_full_dependency_loop_and_user_acceptance(self):
        self.tick()
        self.assertEqual(self.task()["textExecution"]["status"], "review_required")
        self.assertEqual(self.tick(auto_review=False)["actions"], [])
        self.assertEqual([s for s,_ in self.prompts()], ["oc"])
        self.tick()
        run = self.task()["textExecution"]
        self.assertEqual(run["status"], "review_recorded")
        self.assertEqual(run["review"]["reviewer"], "menxia.1")
        self.assertEqual(run["review"]["modelEvidence"]["actualModel"]["model"], "cx-model")
        self.assertFalse(run["review"]["modelEvidence"]["familyVerified"])
        self.assertEqual(self.prompts()[-1][1]["artifact"]["output"], "reply")
        self.assertEqual(self.prompts()[-1][1]["originalTask"]["goal"]["originalInput"], "原始需求")
        self.tick(); self.tick(); self.tick(); self.tick()
        self.assertEqual(gr.status(self.db,self.id)["phase"], "waiting_user_acceptance")
        self.assertEqual([s for s,_ in self.prompts()], ["oc","cx","oc","cx"])
        self.assertEqual(gr.status(self.db,self.id)["dispatchCount"],2)
        self.assertNotEqual(ChannelTasks(self.db).get_task(self.id)["state"], "completed")

    def test_parallel_results_are_independently_reviewed_before_dependent_summary(self):
        store = ChannelTasks(self.db)
        store.update_channel("work", add_members=["bing.2"])
        revision = cfg.snapshot(self.root, mr)[3]
        cfg.change(self.root, mr, revision, seat="bing.2",
                   bindings=[binding("cx", "codex", "cx-model")])
        contract = {
            **self.contract,
            "requestId": "parallel-reviewed-summary",
            "maxDispatches": 3,
            "steps": [
                {"key": "a", "seat": "bing.1", "action": "research", "instruction": "Research aspect A", "effort": "min", "dependsOn": []},
                {"key": "b", "seat": "bing.2", "action": "research", "instruction": "Research aspect B", "effort": "min", "dependsOn": []},
                {"key": "summary", "seat": "bing.1", "action": "research", "instruction": "Synthesize approved evidence", "effort": "min", "dependsOn": ["a", "b"]},
            ],
        }
        root = store.create_goal("work", contract)
        self.id, self.ids = root["id"], root["goalContract"]["stepIds"]

        def sweep():
            return gr.tick(self.db, self.root, self.id, limit=2, parallelism=2,
                           factory=self.factory, auto_review=True)

        def summary_prompts():
            return [payload for _, payload in self.prompts()
                    if payload.get("instruction") == "Synthesize approved evidence"]

        first = sweep()
        self.assertEqual({action["taskId"] for action in first["actions"]},
                         {self.ids["a"], self.ids["b"]})
        for key in ("a", "b"):
            self.assertEqual(self.task(key)["textExecution"]["status"], "review_required")
        self.assertEqual(self.task("summary")["state"], "queued")
        self.assertEqual(summary_prompts(), [])

        reviewed = sweep()
        self.assertEqual({action["action"] for action in reviewed["actions"]}, {"auto_review"})
        for key in ("a", "b"):
            run = self.task(key)["textExecution"]
            self.assertEqual(run["status"], "review_recorded")
            self.assertTrue(run["review"]["approved"])
            self.assertNotEqual(run["review"]["reviewer"], run["seat"])
            self.assertNotEqual(run["review"]["modelEvidence"]["actualModel"]["model"],
                                run["review"]["modelEvidence"]["authorModel"]["model"])
        self.assertEqual(self.task("summary")["state"], "queued")
        self.assertEqual(summary_prompts(), [])

        finalized = sweep()
        self.assertEqual({action["action"] for action in finalized["actions"]}, {"ready_finalize"})
        self.assertEqual({item["state"] for item in gr.status(self.db, self.id)["steps"][:2]}, {"accepted"})
        self.assertEqual(self.task("summary")["state"], "queued")
        self.assertEqual(summary_prompts(), [])

        summary = sweep()
        self.assertEqual(len(summary["actions"]), 1)
        self.assertEqual(self.task("summary")["textExecution"]["status"], "review_required")
        payload, = summary_prompts()
        dependencies = payload["goal"]["dependencies"]
        self.assertEqual([item["instruction"] for item in dependencies],
                         ["Research aspect A", "Research aspect B"])
        self.assertEqual([item["output"] for item in dependencies],
                         [self.task("a")["result"], self.task("b")["result"]])

        sweep()
        self.assertTrue(self.task("summary")["textExecution"]["review"]["approved"])
        completed = sweep()
        self.assertEqual(completed["phase"], "waiting_user_acceptance")
        self.assertNotEqual(ChannelTasks(self.db).get_task(self.id)["state"], "completed")

    def test_conditional_review_is_not_approval(self):
        self.tick()
        self.verdict = json.dumps({"decision":"conditional", "evidence":"missing evidence", "conditions":["supply proof"]})
        self.tick()
        task = self.task()
        self.assertEqual(task["state"], "paused")
        self.assertFalse(task["textExecution"]["review"]["approved"])
        self.assertEqual(task["textExecution"]["review"]["modelEvidence"]["conditions"], ["supply proof"])
        self.assertEqual(self.tick()["actions"], [])
        self.assertEqual([s for s,_ in self.prompts()], ["oc","cx"])

    def menxia_status(self):
        row = next(r for r in cfg.status(self.root, mr)["duties"] if r["seat"] == "menxia.1")
        return [item["state"] for item in row["duties"]]

    def test_rejection_is_not_success(self):
        self.tick()
        self.verdict = json.dumps({"decision":"reject", "evidence":"incorrect", "conditions":[]})
        self.tick()
        self.assertEqual(self.task()["textExecution"]["status"],"review_rejected")
        self.assertEqual(self.menxia_status(), ["recent_receipt", "recent_receipt"])
        self.assertEqual(self.task("b")["state"], "queued")

    def test_owner_detail_exposes_current_approved_review_receipt(self):
        self.tick(); self.tick()
        import goal_web
        import goal_wakeup
        root = ChannelTasks(self.db).get_task(self.id)
        config = self.root / "owner.json"
        row = {"id": self.id, "authorizationDigest": goal_wakeup.authorization_digest(self.db, root),
               "autoReview": True, "repairLimit": 0}
        config.write_text(json.dumps({"version": 1, "db": str(self.db), "dataDir": str(self.root), "goals": [row]}))
        detail = goal_web.dispatch(config, None, {"action": "detail", "id": self.id})
        step = next(item for item in detail["steps"] if item["key"] == "a")
        receipt = self.task()["textExecution"]["review"]
        self.assertEqual(step["reviewReceipt"], {
            "reviewer": "menxia.1", "approved": True, "decision": "approve", "method": "model",
            "evidence": receipt["evidence"], "evidenceTruncated": False,
            "conditions": [], "conditionsTruncated": False,
            "outputDigest": receipt["outputDigest"]})

    def test_owner_detail_exposes_conditional_review_conditions(self):
        self.tick()
        self.verdict = json.dumps({"decision":"conditional", "evidence":"proof is missing", "conditions":["supply proof"]})
        self.tick()
        import goal_web
        import goal_wakeup
        root = ChannelTasks(self.db).get_task(self.id)
        config = self.root / "owner.json"
        row = {"id": self.id, "authorizationDigest": goal_wakeup.authorization_digest(self.db, root),
               "autoReview": True, "repairLimit": 0}
        config.write_text(json.dumps({"version": 1, "db": str(self.db), "dataDir": str(self.root), "goals": [row]}))
        detail = goal_web.dispatch(config, None, {"action": "detail", "id": self.id})
        step = next(item for item in detail["steps"] if item["key"] == "a")
        self.assertEqual(step["reviewReceipt"]["decision"], "conditional")
        self.assertFalse(step["reviewReceipt"]["approved"])
        self.assertEqual(step["reviewReceipt"]["evidence"], "proof is missing")
        self.assertEqual(step["reviewReceipt"]["conditions"], ["supply proof"])

    def test_operator_review_receipt_is_distinguished_from_model_review(self):
        self.tick(auto_review=False)
        task = self.task()
        tt.review_task(self.db, self.root, task["id"], reviewer="menxia.1",
                       output_digest=task["textExecution"]["outputDigest"], approved=True,
                       evidence="Operator checked the required evidence.", expected_revision=task["revision"])
        import goal_web
        view = goal_web.review_receipt_view(self.task()["textExecution"])
        self.assertEqual(view["method"], "operator")
        self.assertEqual(view["reviewer"], "menxia.1")
        self.assertEqual(view["evidence"], "Operator checked the required evidence.")

    def test_owner_console_can_request_manual_repair_without_dispatching(self):
        self.tick(auto_review=False)
        task = self.task()
        digest = task["textExecution"]["outputDigest"]
        tt.review_task(self.db, self.root, task["id"], reviewer="menxia.1", output_digest=digest,
                       approved=False, evidence="provide missing proof", expected_revision=task["revision"])
        rejected = self.task()
        import goal_web
        import goal_wakeup
        root = ChannelTasks(self.db).get_task(self.id)
        row = {"id": self.id, "authorizationDigest": goal_wakeup.authorization_digest(self.db, root),
               "autoReview": False, "repairLimit": 1}
        config = self.root / "owner.json"
        config.write_text(json.dumps({"version": 1, "db": str(self.db), "dataDir": str(self.root), "goals": [row]}))
        detail = goal_web.dispatch(config, None, {"action": "detail", "id": self.id})
        step = next(item for item in detail["steps"] if item["key"] == "a")
        self.assertTrue(step["manualRepairEligible"])
        self.assertEqual(step["manualRepairRevision"], rejected["revision"])

        result = goal_web.dispatch(config, None, {"action": "request_repair", "id": self.id, "step": "a",
            "revision": step["manualRepairRevision"], "digest": digest})
        self.assertEqual(result["state"], "queued")
        self.assertEqual(result["repairCount"], 1)
        self.assertEqual([source for source, _ in self.prompts()], ["oc"])
        queued_detail = goal_web.dispatch(config, None, {"action": "detail", "id": self.id})
        queued_step = next(item for item in queued_detail["steps"] if item["key"] == "a")
        self.assertTrue(queued_step["manualRepairPending"])
        self.assertEqual(goal_wakeup.inspect_goal({"db": str(self.db)}, row, store=ChannelTasks(self.db)), "waiting")
        with patch.object(goal_wakeup, "advance_goal", return_value={"actions": []}) as advance:
            goal_web.dispatch(config, None, {"action": "advance", "id": self.id,
                "revision": queued_detail["status"]["revision"], "plan": queued_detail["planRevision"]})
        self.assertIs(advance.call_args.kwargs["manual_repair_dispatch"], True)

    def test_review_receipt_projection_is_bounded_and_rejects_stale_digest(self):
        import goal_web
        execution = {"outputDigest": "a" * 64, "review": {
            "reviewer": "menxia.1", "approved": False, "evidence": "x" * 5000,
            "outputDigest": "a" * 64, "modelEvidence": {
                "decision": "conditional", "conditions": ["condition"] * 25}}}
        view = goal_web.review_receipt_view(execution)
        self.assertEqual(len(view["evidence"]), 4000)
        self.assertTrue(view["evidenceTruncated"])
        self.assertEqual(len(view["conditions"]), 20)
        self.assertTrue(view["conditionsTruncated"])
        execution["review"]["reviewer"] = []
        with self.assertRaises(ValueError):
            goal_web.review_receipt_view(execution)
        execution["review"]["reviewer"] = "menxia.1"
        execution["outputDigest"] = "b" * 64
        with self.assertRaises(ValueError):
            goal_web.review_receipt_view(execution)

    def test_invalid_review_never_replays_and_manual_review_still_available(self):
        self.tick()
        self.verdict = '{"decision":"approve","decision":"reject","evidence":"x","conditions":[]}'
        self.tick()
        self.assertEqual(self.task()["textExecution"]["autoReview"]["status"],"invalid_review")
        self.assertEqual(self.menxia_status(), ["unverified", "unverified"])
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.prompts()),2)
        task = self.task()
        tt.review_task(self.db,self.root,task["id"],reviewer="menxia.1",output_digest=task["textExecution"]["outputDigest"],approved=True,evidence="operator test",expected_revision=task["revision"])
        self.assertNotIn("modelEvidence",self.task()["textExecution"]["review"])
        self.tick()
        self.assertEqual(self.task()["state"],"completed")

    def test_same_model_refused_and_no_automatic_review_call(self):
        self.tick()
        cfg.change(self.root,mr,cfg.snapshot(self.root,mr)[3],seat="menxia.1",bindings=[binding("oc","opencode","oc/model")])
        self.assertEqual(self.auto(),{"state":"review_unconfigured","attempted":False})
        self.assertEqual(len(self.prompts()),1)
        self.assertNotIn("autoReview",self.task()["textExecution"])

    def test_missing_menxia_does_not_delegate_to_other_department(self):
        self.tick()
        rev = cfg.change(self.root,mr,cfg.snapshot(self.root,mr)[3],seat="menxia.1",bindings=[], emergency_revoke=True)
        cfg.change(self.root,mr,rev,seat="xing.1",bindings=[binding("gem","gemini","gem-model")])
        self.assertEqual(self.auto(),{"state":"review_unconfigured","attempted":False})
        self.assertEqual([s for s,_ in self.prompts()],["oc"])

    def test_review_resource_fallback_and_backoff(self):
        self.tick()
        self.behaviors = {"cx":{"preflight":{"code":429}},"gem":{"preflight":{"code":429}}}
        self.tick()
        marker=self.task()["textExecution"]["autoReview"]
        self.assertEqual(marker["status"],"resource_waiting")
        self.assertEqual(self.tick()["actions"],[])
        self.behaviors={"cx":{"preflight":{"code":429}}}
        for p in (self.root/"resource-pools").glob("*.json"):
            p.unlink()
        with patch("time.time",return_value=marker["retryAfter"]+1):
            self.tick()
        self.assertEqual(self.task()["textExecution"]["autoReview"]["invocation"],marker["invocation"])
        self.assertEqual(self.task()["textExecution"]["review"]["modelEvidence"]["actualModel"]["model"],"gem-model")
        self.assertEqual([s for s,_ in self.prompts()],["oc","gem"])

    def test_unknown_review_outcome_not_replayed(self):
        self.tick()
        self.behaviors={"cx":{"raise_after_prompt":True}}
        self.tick()
        self.assertEqual(self.task()["textExecution"]["autoReview"]["status"],"reconciliation_required")
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual([s for s,_ in self.prompts()],["oc","cx"])

    def test_completed_review_receipt_reused_after_crash(self):
        self.tick()
        with patch.object(ChannelTasks,"record_text_review",side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.auto()
        self.assertEqual(self.task()["textExecution"]["autoReview"]["status"],"claimed")
        self.assertEqual(self.auto()["state"],"review_recorded")
        self.assertEqual([s for s,_ in self.prompts()],["oc","cx"])

    def test_missing_prior_review_receipt_not_permission_to_replay(self):
        self.tick()
        with patch.object(ChannelTasks,"record_text_review",side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.auto()
        marker=self.task()["textExecution"]["autoReview"]
        (self.root/"resource-receipts"/(marker["invocation"]+".json")).unlink()
        self.assertEqual(self.auto()["state"],"reconciliation_required")
        self.assertEqual([s for s,_ in self.prompts()],["oc","cx"])

    def test_pause_before_review_prompt_blocks_transmission(self):
        self.tick()
        def hook(source, method):
            if source == "cx" and method == "session/new":
                ChannelTasks(self.db).pause(self.id)
        self.hook = hook
        self.assertEqual(self.auto()["state"],"stale_receipt")
        self.assertEqual([s for s,_ in self.prompts()],["oc"])
        self.assertNotIn("review",self.task()["textExecution"])

    def test_pause_during_review_does_not_apply_late_approval(self):
        self.tick()
        def hook(source, method):
            if source == "cx" and method == "session/prompt":
                ChannelTasks(self.db).pause(self.id)
        self.hook=hook
        self.assertEqual(self.auto()["state"],"stale_receipt")
        self.assertNotIn("review",self.task()["textExecution"])
        self.assertEqual(gr.status(self.db,self.id)["phase"],"paused")
        self.assertEqual([s for s,_ in self.prompts()],["oc","cx"])

    def test_deadline_blocks_new_review(self):
        self.tick()
        with patch("time.time",return_value=self.contract["expiresAt"]+1):
            self.assertEqual(self.tick()["actions"],[])
            with self.assertRaises(BlockedError):
                self.auto()
        self.assertEqual([s for s,_ in self.prompts()],["oc"])

    def test_approval_with_conditions_and_invalid_decisions_rejected(self):
        for row in ({"decision":"approve","evidence":"x","conditions":["unmet"]},
                    {"decision":"conditional","evidence":"x","conditions":[]},
                    {"decision":"pass","evidence":"x","conditions":[]},
                    {"decision":"approve","evidence":"","conditions":[]}):
            with self.assertRaises(ValueError):
                review.decision(json.dumps(row))


if __name__ == "__main__":
    unittest.main()
