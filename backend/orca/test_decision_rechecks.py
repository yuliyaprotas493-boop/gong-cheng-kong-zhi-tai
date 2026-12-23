"""Local owner projection, policy rotation and frozen replay regressions."""
import json
import unittest
from unittest.mock import patch

import decision_record
import owner_memory
import test_decision_host as host
import test_decision_projection as projection


class SuggestionAccess(unittest.TestCase):
    def setUp(self):
        c = self.chain = host.Chain()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.begin()
        c.api("decision-reveal")
        self.note, = c.api("detail")["brain"]["memories"]
        c.api("memory-correct", ref=self.note["id"], version=1, text="私有更正")

    def advice(self, mode):
        self.chain.spec["mode"] = mode
        return self.chain.intake("plan")["advice"]["culture"]

    def test_generation_change_never_imports_private_revision(self):
        c = self.chain
        for mode in ("suggest", "discuss"):
            view, = self.advice(mode)["views"]
            self.assertEqual((view["interpretation"], view["version"]), ("私有更正", 3))
        c.rule["generation"] += 1
        for mode in ("suggest", "discuss"):
            self.assertIsNone(self.advice(mode))
        c.rule["generation"] -= 1
        c.api("memory-withdraw", ref=self.note["id"], version=2)
        self.assertIsNone(self.advice("suggest"))

    def test_reusing_request_for_another_mandate_cannot_transfer_correction(self):
        import intent_entry
        c = self.chain
        c.envelope["originalInput"] += "其他任务"
        c.rule["envelope"] = intent_entry.digest(c.envelope)
        self.assertIsNone(self.advice("discuss"))

    def test_disabled_source_cannot_be_reopened_from_another_policy(self):
        c = self.chain
        c.spec["culture"]["enabled"] = False
        c.policy_path.write_text(json.dumps(c.policy))
        self.assertNotIn("culture", c.api("detail")["brain"]["rooms"])
        c.policy_path = c.root / "other-policy.json"
        c.spec["culture"]["enabled"] = True
        self.assertIsNone(self.advice("suggest"))

    def test_removed_enrollment_hides_correction_in_both_modes(self):
        c = self.chain
        config = json.loads(c.path.read_text())
        c.path.write_text(json.dumps(dict(config, goals=[])))
        for mode in ("suggest", "discuss"):
            self.assertIsNone(self.advice(mode))

    def test_old_config_copy_cannot_restore_a_removed_enrollment(self):
        c = self.chain
        backup = c.root / "old-config.json"
        backup.write_bytes(c.path.read_bytes())
        config = json.loads(c.path.read_text())
        c.path.write_text(json.dumps(dict(config, goals=[])))
        c.policy["config"] = str(backup)
        for mode in ("suggest", "discuss"):
            self.assertIsNone(self.advice(mode))

    def test_invalid_authority_or_plan_cannot_release_correction(self):
        c = self.chain
        original = c.path.read_text()
        for field in ("authorizationDigest", "approvedPlan"):
            with self.subTest(field=field):
                config = json.loads(original)
                config["goals"][0][field] = "a" * 64
                c.path.write_text(json.dumps(config))
                self.assertIsNone(self.advice("suggest"))
                c.path.write_text(original)
                self.assertEqual(self.advice("discuss")["views"][0]["interpretation"], "私有更正")


class Replay(unittest.TestCase):
    setUp = projection.Projection.setUp
    observe = projection.Projection.observe
    save = projection.Projection.save
    pending = projection.Projection.pending
    trial = projection.Projection.trial

    def test_restoring_an_old_preference_cannot_backdate_a_win(self):
        first = self.pending(1)
        for i in range(2, 5):
            self.save(self.observe(i, 10*i, safety=projection.SAFE), "B", 10*i+1)
        self.save(first, "A", 45)
        for i in range(5, 11):
            self.save(self.observe(i, 10*i, safety=projection.SAFE), "B", 10*i+1)
        report = self.trial(50, 105)
        self.assertEqual(list(report["forecasts"]["recent"].values()), [("B", None)] * 6)
        self.assertEqual((report["gate"]["old_rate"], report["gate"]["new_rate"]), (1, 1))
        self.assertFalse(report["gate"]["admit"])
        self.assertIn("no-improvement", report["gate"]["reasons"])

    def test_incomplete_comparison_does_not_publish_rates_in_reasons(self):
        for i, choice in enumerate("AABBBBBBB", 1):
            d = self.observe(i, 10*i, safety=projection.SAFE)
            self.save(d, choice, 10*i+1)
        complete = self.trial(40, 96)["gate"]
        self.assertEqual((complete["old_rate"], complete["new_rate"]), (1, 0))
        ref = decision_record._digest("choice", d["key"])
        with patch("owner_memory.time.time", return_value=95):
            owner_memory.change(self.db, "goal", ref, 1, "A")
        gate = self.trial(40, 96)["gate"]
        self.assertFalse(gate["admit"])
        self.assertEqual((gate["old_rate"], gate["new_rate"]), (None, None))
        self.assertIn("incomplete-cohort", gate["reasons"])
        self.assertNotRegex(str(gate["reasons"]), r"\d+\.\d+")
