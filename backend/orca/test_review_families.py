"""Delegation routes use actual receipts in fixed, fallback and elastic execution."""
from functools import partial
import json
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import goal_runner as runner
import goal_wakeup as wake
import model_resources as mr
import resource_config as cfg
import spend_account as account
import test_delegated_goal as fixture
from test_budgeted_elastic import prices
from test_elastic_schedule import LIMITS
import test_goal_review as review
from test_model_resources import binding, policy


class Routes(unittest.TestCase):
    setUp = fixture.Mandate.setUp
    factory = fixture.Mandate.factory
    commission = fixture.Mandate.commission

    def start(self, *, author="A", fallback="B", elastic=False, alternate=False, platform="Gemini CLI"):
        sources, _, _, rev = cfg.snapshot(self.root, mr)
        sources["sources"].extend([policy("first", "codex", "r1", "first-model"),
                                   policy("alt", "gemini", "r2", "second")])
        rev = cfg.change(self.root, mr, rev, sources=sources)
        first = binding("first", "codex", "first-model")
        alt = binding("alt", "gemini", "second")
        oc = binding("oc", "opencode", "oc/model")
        rev = cfg.change(self.root, mr, rev, seat="menxia.1", bindings=[first, alt])
        if alternate:
            rev = cfg.change(self.root, mr, rev, seat="bing.1", bindings=[oc, first])
        config = dict(wake.read_config(self.path), organization=True)
        if elastic:
            self.steps[1]["dependsOn"] = []
            self.output = json.dumps(dict(steps=self.steps))
            cfg.change(self.root, mr, rev, agent_pool=dict(maxConcurrent=2, bindings=[oc, first, alt]))
            config.update(stepParallelism=2, elastic=dict(LIMITS, poolSlots={"pool":2, "r1":2, "r2":2}))
        self.path.write_text(json.dumps(config))
        self.rule["families"] = [["oc", "OpenCode", "oc/model", author],
                                 ["first", "Codex", "first-model", " a "],
                                 ["alt", platform, "second", fallback]]
        book = prices(200, ("oc", "oc/model", 2), ("first", "first-model", 1), ("alt", "second", 5))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=1)
        self.goal = self.commission()["goalId"]
        self.ids = ChannelTasks(self.db).get_task(self.goal)["goalContract"]["stepIds"]
        self.clients = []
        self.behaviors = {"oc":{"lie_model":True}} if alternate else {}
        self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
        factory = partial(review.GoalReviewTests.factory, self)
        self.enterContext(patch.object(runner, "tick", partial(runner.tick, factory=factory)))
        self.advance()

    def advance(self):
        config = wake.read_config(self.path)
        return wake.advance_goal(config, config["goals"][0], config_path=self.path)

    def prompts(self):
        return [c.source["id"] for c in self.clients for m,p in c.calls if m == "session/prompt"]

    def run_for(self, key="a"):
        return ChannelTasks(self.db).get_task(self.ids[key])["textExecution"]

    def test_first_correlated_uses_eligible_backup(self):
        self.start()
        before = account.status(self.root)["heldMicros"]
        self.advance()
        self.assertEqual(self.prompts(), ["oc", "alt"])
        self.assertEqual(account.status(self.root)["heldMicros"], before + 5)
        self.assertTrue(self.run_for()["review"]["modelEvidence"]["familyVerified"])

    def test_actual_fallback_author_not_configured_primary(self):
        self.start(author="B", alternate=True)
        self.advance()
        self.assertEqual(self.prompts(), ["first", "alt"])
        self.assertEqual(self.run_for()["review"]["modelEvidence"]["authorModel"]["sourceId"], "first")

    def test_parallel_pricing_excludes_cheaper_correlated_route(self):
        self.start(elastic=True)
        before = account.status(self.root)["heldMicros"]
        self.advance()
        self.assertEqual(self.prompts(), ["oc", "oc", "alt", "alt"])
        self.assertEqual(account.status(self.root)["heldMicros"], before + 10)
        for key in self.ids:
            marker = self.run_for(key)["autoReview"]
            rec = self.root / "resource-receipts" / (marker["invocation"]+".json")
            self.assertIn("departmentWorker", json.loads(rec.read_text()))

    def wait_only(self):
        before = account.status(self.root)["heldMicros"]
        self.advance()
        self.advance()
        self.assertEqual(self.prompts(), ["oc"])
        self.assertEqual(account.status(self.root)["heldMicros"], before)
        self.assertNotIn("autoReview", self.run_for())

    def test_unknown_author_waits(self):
        self.start(author="unknown")
        self.wait_only()

    def test_unknown_or_related_reviewers_wait(self):
        self.start(fallback=" UNVERIFIED ")
        self.wait_only()

    def test_platform_alias_does_not_grant_review(self):
        self.start(platform="Gemini")
        self.wait_only()

    def test_changed_author_attestation_never_reaches_reviewer(self):
        self.start()
        path = self.root / "resource-receipts" / (self.run_for()["invocation"] + ".json")
        receipt = json.loads(path.read_text())
        receipt["attempts"][-1]["sourceId"] = "forged"
        path.write_text(json.dumps(receipt))
        self.wait_only()

    def test_changed_persisted_review_rejected_before_writing(self):
        self.start()
        original = mr.run_bound

        def swap(*args, **kwargs):
            rec = original(*args, **kwargs)
            path = self.root / "resource-receipts" / (rec["invocation"] + ".json")
            path.write_text(json.dumps(dict(rec, output="another verdict")))
            return rec

        with patch.object(mr, "run_bound", side_effect=swap):
            self.advance()
        # A changed persisted reply is ambiguous, unlike an intact malformed
        # reply. In particular it must never enable a manual fallback.
        self.assertEqual(self.run_for()["autoReview"]["status"], "reconciliation_required")
        self.assertNotIn("fallbackDigest", self.run_for()["autoReview"])
        self.assertNotIn("review", self.run_for())
        before = account.status(self.root)
        self.advance()
        self.assertNotIn("review", self.run_for())
        self.assertEqual(account.status(self.root), before)
        self.assertEqual(self.prompts(), ["oc", "alt"])

    def test_recovery_verifies_without_second_hold(self):
        self.start()
        with patch.object(ChannelTasks, "record_text_review", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                self.advance()
        self.assertEqual(self.run_for()["autoReview"]["status"], "claimed")
        before = account.status(self.root)["heldMicros"]
        self.advance()
        self.assertTrue(self.run_for()["review"]["modelEvidence"]["familyVerified"])
        self.assertEqual(self.prompts(), ["oc", "alt"])
        self.assertEqual(account.status(self.root)["heldMicros"], before)

    def test_commit_rechecks_even_if_selector_supplies_correlated_binding(self):
        self.start()
        # Simulate a stale scheduler or a claim made by a pre-filter release.
        with patch("review_families.allowed", return_value=True):
            self.advance()
        self.assertEqual(self.prompts(), ["oc", "first"])
        self.assertEqual(self.run_for()["autoReview"]["status"], "invalid_review")
        self.assertNotIn("review", self.run_for())


class ReviewBudget(unittest.TestCase):
    def check_author(self, *, elastic=False, grouped=False):
        from test_real_councils import Councils
        c = Councils()
        c.setUp()
        self.addCleanup(c.doCleanups)
        groups = [dict(key="tight", steps=["a"], capMicros=8),
                  dict(key="second", steps=["b"], capMicros=10)] if grouped else None
        c.configure(family="sim-b", fallback="sim-a", third_price=3 if grouped else 200, groups=groups)
        _, registry, _, revision = cfg.snapshot(c.root, mr)
        authors = [registry["seats"][s]["bindings"][0] for s in ("bing.2", "bing.1")]
        reviewers = [binding("cx", "codex", "cx-model"), binding("third", "codex", "third-model")]
        revision = cfg.change(c.root, mr, revision, seat="bing.1", bindings=authors)
        revision = cfg.change(c.root, mr, revision, seat="menxia.1", bindings=reviewers)
        if elastic:
            cfg.change(c.root, mr, revision, agent_pool=dict(maxConcurrent=2, bindings=authors))
            c.path.write_text(json.dumps(dict(wake.read_config(c.path), elastic=LIMITS, stepParallelism=2)))
        c.begin()
        c.wake_to_delivery()
        with account._connection(c.root) as db:
            calls = [tuple(row) for row in db.execute(
                "SELECT stage,reserved FROM charges WHERE step='a' ORDER BY rowid")]
        # Two initial route proofs cost four. Exact group headroom then admits
        # the second author's 2+2 pair only, even though the first author fits.
        self.assertEqual(calls, [("construction", 2)]*3 + [("review", 2)])

    def test_unaffordable_first_review(self):
        self.check_author()

    def test_group_only_fits_second_author_and_review(self):
        self.check_author(grouped=True)

    def test_elastic_first_review_over_budget(self):
        self.check_author(elastic=True)
