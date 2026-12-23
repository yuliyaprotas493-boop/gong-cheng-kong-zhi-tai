"""Readiness must survive ineligible heads and trimmed multi-pool plans."""
import json
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import test_organization_runtime as base
import test_elastic_schedule as elastic


class Admission(base.Wake, unittest.TestCase):
    setUp = elastic.Elastic.setUp
    create = elastic.Elastic.create
    factory = elastic.Elastic.factory
    prompts = elastic.Elastic.prompts
    task = elastic.Elastic.task

    def two_pools(self):
        elastic.Elastic.setup_pool(self, 2)
        cfg, mr = elastic.cfg, elastic.mr
        rev = cfg.snapshot(self.root, mr)[3]
        rev = cfg.change(self.root, mr, rev, seat="bing.1", bindings=self.routes)
        cfg.change(self.root, mr, rev, seat="li_ritual.1", bindings=[elastic.binding("alt1", "gemini", "model1")])
        a, b = self.contract["steps"]
        request = dict(self.contract, requestId="multi-pool",
                       steps=[a, dict(b, seat="li_ritual.1", action="document")])
        root = ChannelTasks(self.db).create_goal("work", request)
        self.ids = root["goalContract"]["stepIds"]
        row = self.enroll(root, elastic=dict(elastic.LIMITS, poolSlots={"pool": 2}))
        row["autoReview"] = False
        return row

    def test_last_pool_removed_by_organization_width(self):
        self.two_pools()
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task("s0")["textExecution"]["status"], "review_required")
        self.assertNotIn("textExecution", self.task("s1"))
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task("s1")["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 2)

    def test_missing_reviewer_must_not_starve_ready_construction(self):
        elastic.Elastic.setup_pool(self, 2)
        self.enroll(ChannelTasks(self.db).get_task(self.id))
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(len(self.prompts()), 2)
        for key in ("s0", "s1"):
            run = self.task(key)["textExecution"]
            self.assertEqual(run["status"], "review_required")
            self.assertNotIn("autoReview", run)

    def test_sole_reviewer_same_model_is_not_an_alternative(self):
        elastic.Elastic.setup_pool(self, 2)
        cfg, mr = elastic.cfg, elastic.mr
        rev = cfg.snapshot(self.root, mr)[3]
        cfg.change(self.root, mr, rev, seat="menxia.1", bindings=self.routes)
        self.enroll(ChannelTasks(self.db).get_task(self.id))
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(len(self.prompts()), 2)
        self.assertNotIn("autoReview", self.task("s0")["textExecution"])

    def test_fixed_seat_cooldown_does_not_consume_slot(self):
        self.two_pools()
        self.config.pop("elastic")
        directory = self.root / "resource-pools"
        directory.mkdir(exist_ok=True)
        (directory / "pool.json").write_text(json.dumps({"until": time.time()+300}))
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task("s0")["state"], "queued")
        self.assertEqual(self.task("s1")["textExecution"]["status"], "review_required")

    def test_fixed_occupied_pool_cannot_spend_dispatches_or_starve_peer(self):
        import pool_capacity
        import goal_runner
        import goal_wakeup
        row = self.two_pools()
        self.config.pop("elastic")
        self.path.write_text(json.dumps(self.config))
        with pool_capacity.acquire(self.root / "resource-pools/pool.json"):
            for i in range(3):
                result = goal_wakeup.cycle(self.path, clock=lambda:time.time()+100*i)
                self.assertEqual(result["state"], "resource_waiting" if i else "action_processed")
                self.assertEqual(goal_runner.status(self.db, row["id"])["dispatchCount"], 1)
                self.assertEqual(self.task("s0")["state"], "queued")
                self.assertEqual(self.task("s1")["textExecution"]["status"], "review_required")
                self.assertEqual(len(self.prompts()), 1)
        goal_wakeup.cycle(self.path, clock=lambda:time.time()+400)
        self.assertEqual(len(self.prompts()), 2)

    def interrupt(self, conflict=False, *, fixed=True):
        row = self.two_pools()
        if fixed:
            self.config.pop("elastic")
        now = time.time()
        common = dict(deadline=self.contract["expiresAt"], width=1)
        row["organizationGroups"] = [
            dict(common, key="root", steps=[], capabilities=["research","document"],
                 reads=["shared.md"], writes=["shared.md"]),
            dict(key="one", parent="root", steps=["s0"], capabilities=["research"], width=1,
                 deadline=now+10, writes=["shared.md"]),
            dict(common, key="two", parent="root", steps=["s1"], capabilities=["document"],
                 reads=["shared.md"] if conflict else [])]
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("interrupted")):
            self.assertEqual(self.cycle()["state"], "execution_error")
        self.assertEqual(len(self.prompts()), 1)
        self.original = self.task("s0")
        self.assertEqual(self.original["textExecution"]["status"], "claimed")
        self.receipt = self.root / "resource-receipts" / (self.original["textExecution"]["invocation"]+".json")
        self.enterContext(patch("time.time", return_value=now+100))
        return row

    def resume(self, row, expected):
        import goal_runner
        import goal_wakeup
        goal_wakeup.cycle(self.path, clock=time.time)
        self.assertEqual(self.task("s0"), self.original)
        self.assertEqual(len(self.prompts()), 2 if expected else 1)
        self.assertEqual(self.task("s1").get("textExecution", {}).get("status"),
                         "review_required" if expected else None)
        report = goal_runner.status(self.db, row["id"])
        self.assertEqual(report["steps"][0]["state"], "reconciliation_required")
        self.assertEqual(report["dispatchCount"], 2 if expected else 1)

    def test_expired_completed_receipt_releases_width_only(self):
        row = self.interrupt()
        original = self.receipt.read_bytes()
        self.resume(row, True)
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_expired_completed_receipt_preserves_file_conflicts(self):
        self.resume(self.interrupt(conflict=True), False)

    def test_expired_unsettled_receipt_never_releases_width(self):
        row = self.interrupt()
        content = json.loads(self.receipt.read_text())
        for change in (dict(state="sending"), dict(dispatchGeneration="changed"),
                       dict(attempts=[]), dict(fingerprint="changed")):
            self.receipt.write_text(json.dumps(dict(content, **change)))
            self.resume(row, False)
            self.enterContext(patch("time.time", return_value=time.time()+100))

    def test_expired_receipt_respects_active_task_and_receipt_locks(self):
        import task_text
        row = self.interrupt()
        for path in (task_text.task_lock(self.db, self.original["id"]), self.receipt.with_suffix(".lock")):
            with elastic.mr.lock(path):
                self.resume(row, False)
            self.enterContext(patch("time.time", return_value=time.time()+100))
        self.resume(row, True)

    def test_expired_completed_receipt_releases_elastic_width(self):
        self.resume(self.interrupt(fixed=False), True)
