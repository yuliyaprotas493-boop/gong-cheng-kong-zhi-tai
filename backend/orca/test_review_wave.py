"""End-to-end review worker tests using real grants, quotas and temporary ledgers."""
import json
import os
import threading
import unittest
from unittest.mock import patch

import elastic_schedule as scheduler
import goal_runner as runner
import model_resources as mr
import pool_capacity
import resource_config as cfg
import spend_account
import test_elastic_schedule as elastic
import test_goal_review as suite
from channel_tasks import ChannelTasks
from test_model_resources import binding, policy


class ReviewWave(unittest.TestCase):
    create = elastic.Elastic.create
    tick = elastic.Elastic.tick
    task = elastic.Elastic.task
    factory = suite.GoalReviewTests.factory
    prompts = suite.GoalReviewTests.prompts

    def setUp(self):
        elastic.Elastic.setUp(self)
        self.contract["maxDispatches"] = 4
        self.contract["steps"] = [dict(self.contract["steps"][0], key=f"s{i}", instruction=f"task {i}")
                                  for i in range(4)]
        self.create()
        sources, _, _, revision = cfg.snapshot(self.root, mr)
        sources["sources"].append(policy("cx", "codex", "review", "cx-model"))
        revision = cfg.change(self.root, mr, revision, sources=sources)
        reviewer = binding("cx", "codex", "cx-model")
        revision = cfg.change(self.root, mr, revision, seat="menxia.1", bindings=[reviewer])
        cfg.change(self.root, mr, revision, agent_pool=dict(maxConcurrent=4, bindings=[*self.routes, reviewer]))
        self.verdict = json.dumps(dict(decision="approve", evidence="checked original", conditions=[]))
        self.behaviors = {}
        self.policy = dict(elastic.LIMITS, perSeat=4, poolSlots={"pool": 4, "review": 4})
        first = self.tick(elastic=self.policy)
        self.assertEqual(first["dispatchCount"], 4)
        self.assertEqual([s["state"] for s in first["steps"]], ["review_required"] * 4)

    def advance(self):
        return self.tick(elastic=self.policy, auto_review=True)

    def test_parallel_review_one_publication_for_delivery_and_no_root_acceptance(self):
        self.assertEqual(self.tick(elastic=self.policy)["actions"], [])
        barrier = threading.Barrier(4, timeout=5)
        self.hook = lambda s, m: barrier.wait() if s == "cx" and m == "session/prompt" else None
        report = self.advance()
        self.assertEqual([s["state"] for s in report["steps"]], ["ready_finalize"] * 4, report["actions"])
        self.assertEqual(len({payload["originalTask"]["instruction"] for s, payload in self.prompts() if s == "cx"}), 4)
        for key in self.ids:
            run = self.task(key)["textExecution"]
            self.assertNotEqual(run["review"]["reviewer"], run["seat"])
            rec = json.loads((self.root/"resource-receipts"/(run["autoReview"]["invocation"]+".json")).read_text())
            self.assertTrue(rec["departmentWorker"].startswith("worker-"))
            self.assertFalse(run["review"]["modelEvidence"]["familyVerified"])
        writes = []
        original = ChannelTasks.save

        def count(store):
            if store.path:
                writes.append(store.path)
            return original(store)

        with patch.object(ChannelTasks, "save", count):
            report = self.advance()
        self.assertEqual(writes, [self.db])
        self.assertEqual(report["phase"], "waiting_user_acceptance")
        self.assertEqual(report["dispatchCount"], 4)
        self.assertEqual(self.advance()["actions"], [])
        self.assertEqual(len(self.prompts()), 8)

    def test_shared_budget_covers_review_and_limits_claims(self):
        prices = {"unit":"CNY", "capMicros":20, "routes":[
            {"sourceId":"cx", "model":"cx-model", "funding":"free", "reserveMicros":10}]}
        spend_account.configure(self.root, prices, expected_revision=0)
        report = self.advance()
        self.assertEqual(len(report["actions"]), 2, report["actions"])
        self.assertEqual(sum("autoReview" in self.task(k)["textExecution"] for k in self.ids), 2)
        self.assertEqual(spend_account.status(self.root)["heldMicros"], 20)
        self.assertEqual(len(self.prompts()), 6)
        self.assertEqual(report["dispatchCount"], 4)
        mixed = self.advance()
        self.assertEqual(len(self.prompts()), 6)
        self.assertEqual([a["action"] for a in mixed["actions"]],
                         ["ready_finalize", "ready_finalize", "auto_review", "auto_review"])
        self.assertTrue(all(a["reason"] == "budget_exhausted" for a in mixed["actions"][2:]))
        self.assertEqual(sum("autoReview" in self.task(k)["textExecution"] for k in self.ids), 2)

    def test_held_review_pool_never_creates_markers(self):
        with pool_capacity.acquire(self.root / "resource-pools" / "review.json"):
            report = self.advance()
        self.assertTrue(all(a.get("claimIssued") is False for a in report["actions"]))
        self.assertFalse(any("autoReview" in self.task(k)["textExecution"] for k in self.ids))
        self.assertEqual(len(self.prompts()), 4)
        self.advance()
        self.assertEqual(len(self.prompts()), 8)

    def test_less_memory_reduces_review_concurrency(self):
        with patch.object(scheduler, "available_mib", return_value=2048):
            self.assertEqual(len(self.advance()["actions"]), 2)
        self.assertEqual(len(self.prompts()), 6)

    def test_invalid_allocation_does_not_trigger_serial_fallback(self):
        with patch.object(scheduler, "solve", side_effect=ValueError("bad assignment")):
            report = self.advance()
        self.assertEqual([a["state"] for a in report["actions"]], ["requires_recheck"] * 4)
        self.assertEqual(len(self.prompts()), 4)

    def test_default_pool_and_disabled_batch_remain_serial(self):
        del self.policy["poolSlots"]["review"]
        with patch("elastic_followups._worker", side_effect=AssertionError("unexpected worker")):
            self.advance()
        self.assertEqual(len(self.prompts()), 8)
        with patch.dict(os.environ, CONSOLE_WAVE_LEDGER="0"):
            self.assertEqual(self.advance()["phase"], "waiting_user_acceptance")
        self.assertEqual(len(self.prompts()), 8)

    def test_original_author_evidence_changed_while_reviewing(self):
        task = self.task("s0")
        path = self.root / "resource-receipts" / (task["textExecution"]["invocation"] + ".json")
        barrier = threading.Barrier(4, timeout=5)
        def hook(source, method):
            if method != "session/prompt":
                return
            if barrier.wait() == 0:
                data = json.loads(path.read_text())
                data["attempts"][-1]["model"] = "changed"
                path.write_text(json.dumps(data))
            barrier.wait()
        self.hook = hook
        self.advance()
        self.assertNotIn("review", self.task("s0")["textExecution"])
        self.assertTrue(all(self.task(k)["textExecution"]["status"] == "review_recorded"
                            for k in self.ids if k != "s0"))

    def test_reviewer_identity_is_bound_through_delivery(self):
        self.advance()
        store = ChannelTasks(self.db)
        run = store._data["tasks"][self.ids["s0"]]["textExecution"]
        run["review"]["reviewer"] = run["seat"]
        store.save()
        report = self.advance()
        self.assertEqual([s["state"] for s in report["steps"]], ["ready_finalize"] + ["accepted"]*3)
        self.assertEqual(len(self.prompts()), 8)

    def test_resource_change_during_verification_cannot_publish_delivery(self):
        import goal_review
        self.advance()
        original = goal_review.verify_model_review
        def replace(*args):
            result = original(*args)
            path = self.root / "model-sources.json"
            temp = self.root / "sources.new"
            temp.write_bytes(path.read_bytes())
            temp.replace(path)
            return result
        with patch.object(goal_review, "verify_model_review", replace):
            report = self.advance()
        self.assertEqual([s["state"] for s in report["steps"]], ["ready_finalize"]*4)
        self.assertEqual(len(self.prompts()), 8)

    def test_review_receipt_replaced_before_delivery_cannot_invalidate_siblings(self):
        self.advance()
        marker = self.task("s0")["textExecution"]["autoReview"]
        path = self.root / "resource-receipts" / (marker["invocation"] + ".json")
        row = json.loads(path.read_text())
        row["dispatchGeneration"] = "0"*64
        path.write_text(json.dumps(row))
        report = self.advance()
        self.assertEqual([s["state"] for s in report["steps"]], ["ready_finalize"] + ["accepted"]*3)
        self.assertEqual(report["actions"][0]["state"], "requires_recheck")
        self.assertEqual(len(self.prompts()), 8)

    def test_review_result_interrupted_before_commit_recovers_without_resend(self):
        with patch.object(ChannelTasks, "record_text_review", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.advance()
        self.assertEqual(len(self.prompts()), 8)
        self.assertEqual([s["state"] for s in self.advance()["steps"]], ["ready_finalize"]*4)
        self.assertEqual(self.advance()["phase"], "waiting_user_acceptance")
        self.assertEqual(len(self.prompts()), 8)
        with mr.agent_capacity(self.root, "next", 1) as acquired:
            self.assertTrue(acquired)

    def test_owner_cancels_root_during_parallel_review(self):
        stop = threading.Barrier(4, action=lambda: ChannelTasks(self.db).cancel(self.id), timeout=5)
        self.hook = lambda s, m: stop.wait() if m == "session/prompt" else None
        self.advance()
        for key in self.ids:
            task = self.task(key)
            self.assertEqual(task["state"], "cancelled")
            self.assertNotIn("review", task["textExecution"])
        self.assertEqual(runner.status(self.db, self.id)["phase"], "cancelled")
        self.advance()
        self.assertEqual(len(self.prompts()), 8)


if __name__ == "__main__":
    unittest.main()
