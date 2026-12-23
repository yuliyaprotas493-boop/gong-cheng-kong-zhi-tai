"""Delegated wakeups, local fake model clients and the real account ledger."""
import json
import unittest
from unittest.mock import patch

import test_delegated_repair as fixtures
from test_owner_evidence import account, cfg, gr, models, prices


class RepairBudget(unittest.TestCase):
    def start(self, *, independent=False, organized=True, project=None, extra=False, **rules):
        case = self.case = fixtures.DelegatedRepair()
        self.addCleanup(case.doCleanups)
        case.setUp()
        if not organized:
            config = json.loads(case.path.read_text())
            config["organization"] = False
            case.path.write_text(json.dumps(config))
        if extra:
            case.rule["families"].append(["alt", gr.mr.ADAPTERS["gemini"], "alt-model", "sim-c"])
        if independent:
            case.steps[1]["dependsOn"] = []
            case.output = json.dumps({"steps": case.steps})
        configure = account.configure

        def policy(root, book, **kw):
            if extra:
                book["routes"].extend(prices(200, ("alt", "alt-model", 15))["routes"])
            self.book = book
            limits = book["scopeLimits"]
            request, = limits["requests"]
            if project:
                limits["projects"] = [project]
                request["projectId"] = project["projectId"]
            request.update(rules)
            return configure(root, book, **kw)

        with patch.object(account, "configure", side_effect=policy):
            case.enroll()
        case.reject()
        return case

    def steps(self):
        return gr.status(self.case.db, self.case.goal)["steps"]

    def blocked(self, **rules):
        case = self.start(**rules)
        self.assertFalse(self.steps()[0]["repairEligible"])
        self.assertEqual(case.cycle(), "idle")
        self.assertEqual(self.steps()[0]["repairCount"], 0)
        self.assertEqual(len(case.prompts()), 3)
        self.assertEqual(account.status(case.root)["heldMicros"], 30)

    def test_group_amount(self):
        self.blocked(groups=[dict(key="all", steps=["a", "b"], capMicros=30)])

    def test_parent_calls(self):
        self.blocked(groups=[dict(key="all", steps=[], capMicros=100, maxCalls=3),
                             dict(key="child", parent="all", steps=["a", "b"], capMicros=100)])

    def test_request_calls(self):
        self.blocked(maxCalls=4)

    def test_project_calls(self):
        self.blocked(project=dict(projectId="proj", capMicros=100, maxCalls=4))

    def test_sibling_retention(self):
        stages = {stage: dict(capMicros=60) for stage in ("plan", "construction", "repair", "review")}
        stages["learning"] = dict(capMicros=20, retainMicros=20)
        self.blocked(capMicros=60, stages=stages)

    def test_independent_step_keeps_its_turn(self):
        case = self.start(independent=True, groups=[dict(key="first", steps=["a"], capMicros=20),
                                                   dict(key="second", steps=["b"], capMicros=40)])
        for _ in range(3):
            self.assertEqual(case.cycle(), "action_processed")
        self.assertEqual([s["state"] for s in self.steps()], ["paused", "accepted"])
        self.assertEqual(len(case.prompts()), 5)

    def test_exact_fit_leaves_no_trial_holds(self):
        case = self.start(groups=[dict(key="all", steps=["a", "b"], capMicros=60, maxCalls=6)],
                          capMicros=70, maxCalls=7)
        self.assertTrue(self.steps()[0]["repairEligible"])
        for _ in range(7):
            self.assertEqual(case.cycle(), "action_processed")
        self.assertTrue(case.api("command", command="results")["canAccept"])
        self.assertEqual(len(case.prompts()), 7)
        self.assertEqual(account.status(case.root)["heldMicros"], 70)

    def test_budget_changed_after_prepare(self):
        case = self.start(groups=[dict(key="all", steps=["a", "b"], capMicros=60)])
        self.assertEqual(case.cycle(), "action_processed")
        self.book["scopeLimits"]["requests"][0]["groups"][0]["capMicros"] = 30
        account.configure(case.root, self.book, expected_revision=2)
        self.assertEqual(case.cycle(), "resource_waiting")
        self.assertEqual(len(case.prompts()), 3)
        self.assertEqual(account.status(case.root)["heldMicros"], 30)

    def check_sibling(self, organized):
        case = self.start(independent=True, organized=organized,
                          groups=[dict(key="first", steps=["a"], capMicros=40),
                                  dict(key="second", steps=["b"], capMicros=20)])
        self.assertEqual(case.cycle(), "action_processed")
        self.assertEqual(self.steps()[0]["repairCount"], 1)
        self.book["scopeLimits"]["requests"][0]["groups"][0]["capMicros"] = 30
        account.configure(case.root, self.book, expected_revision=2)
        for _ in range(3):
            self.assertEqual(case.cycle(), "action_processed")
        self.assertEqual([s["state"] for s in self.steps()], ["ready", "accepted"])
        self.assertEqual(case.cycle(), "resource_waiting")
        self.assertEqual(len(case.prompts()), 5)

    def test_prepared_repair_yields_organization_slot(self):
        self.check_sibling(True)

    def test_prepared_repair_yields_fixed_lane(self):
        self.check_sibling(False)

    def test_more_expensive_fallback_must_still_allow_review(self):
        case = self.start(extra=True, groups=[dict(key="all", steps=["a", "b"], capMicros=40)])
        self.assertTrue(self.steps()[0]["repairEligible"])
        sources, registry, _, revision = cfg.snapshot(case.root, gr.mr)
        sources["sources"].append(models.policy("alt", "gemini", "backup", "alt-model"))
        revision = cfg.change(case.root, gr.mr, revision, sources=sources)
        bindings = registry["seats"]["bing.1"]["bindings"] + [models.binding("alt", "gemini", "alt-model")]
        cfg.change(case.root, gr.mr, revision, seat="bing.1", bindings=bindings)
        self.assertFalse(self.steps()[0]["repairEligible"])
        self.book["scopeLimits"]["requests"][0]["groups"][0]["capMicros"] = 45
        account.configure(case.root, self.book, expected_revision=2)
        self.assertTrue(self.steps()[0]["repairEligible"])
        self.assertEqual(len(case.prompts()), 3)
