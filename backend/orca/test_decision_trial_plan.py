"""Real local registration and comparison interfaces, temporary host and synthetic people only."""
from dataclasses import replace
import json
import shutil
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import decision_evaluate as cli
import decision_trial_plan as plans
import test_decision_evaluate as source


class Design(unittest.TestCase):
    def setUp(self):
        self.case = source.Evaluation("test_private_replay_requires_live_project_and_redacts_answers")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.reg = self.case.root / "private-trial.json"

    def collect(self, *, families=None, minimum=5):
        c = self.case
        families = [f"f{i}" for i in range(4, 10)] if families is None else families
        normal = c.begin
        def begin():
            normal()
            if c.spec["family"] == "f3":
                db, row = cli._grant(c.path, c.goal)
                self.scope = cli.decision_host._scope(row["delegation"])
                self.registration = plans.register(self.reg, c.path, db, self.scope, c.start+11,
                                                   c.start+31, families, minimum)
        c.begin = begin
        c.collect()

    def assess(self, pin=None, **opts):
        c = self.case
        return cli.evaluate(c.path, c.goal, c.start+11, c.start+31, plan_file=self.reg,
                            plan_pin=pin or self.registration["manifest"], **opts)

    def test_plan_precedes_new_choices_and_is_only_offline(self):
        self.collect()
        r = self.assess()
        self.assertEqual(r["selected"], "candidate")
        self.assertFalse(r["review"]["active"])
        self.assertEqual((r["review"]["preregistered"],r["review"]["matchedDesign"],
                          r["review"]["independentAnswers"],r["review"]["pairedFamilies"]),
                         (True,True,6,6))
        self.assertEqual(self.reg.stat().st_mode & 0o777, 0o600)
        legacy = cli.evaluate(self.case.path, self.case.goal, self.case.start+11, self.case.start+31)
        self.assertEqual((legacy["review"]["studyDesign"],legacy["selected"]),("retrospective","candidate"))
        for name in ("f4","f7","复用缓存","干净重建","request1"):
            self.assertNotIn(name if len(name)>2 else '"'+name+'"', self.reg.read_text()+json.dumps(r["review"],ensure_ascii=False))
        c = self.case
        command = [sys.executable, "-B", str(Path(cli.__file__)), "--config", str(c.path),
                   "--goal", c.goal, "--cutoff", str(c.start+11), "--end", str(c.start+31),
                   "--plan", str(self.reg), "--plan-pin", self.registration["manifest"]]
        cold = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(cold.returncode, 0, cold.stderr)
        self.assertEqual(json.loads(cold.stdout), r)
        self.assertEqual(self.assess(rollback=True)["selected"], "recent")

    def test_no_silent_family_removal_or_late_window_change(self):
        self.collect(families=["f4","f5","f6","f7","f8","absent"],minimum=6)
        r = self.assess()
        self.assertFalse(r["gate"]["admit"])
        self.assertIsNone(r["selected"])
        self.assertIsNone(r["review"]["paired"])
        self.assertEqual((r["review"]["missing"],r["review"]["unexpected"],r["review"]["pairedFamilies"]), (1,1,5))
        self.assertIsNone(r["metrics"]["candidate"]["accuracy"])
        self.assertIsNone(r["risk"]["recent"]["ordinary"]["brier"])
        for expected in ("unobserved-planned-family","unplanned-family","below-registered-minimum"):
            self.assertIn(expected,r["gate"]["reasons"])
        c = self.case
        with self.assertRaises(ValueError):
            cli.evaluate(c.path,c.goal,c.start+12,c.start+31,plan_pin=self.registration["manifest"],plan_file=self.reg)
        pin=self.registration["manifest"]
        with self.assertRaises(ValueError):
            plans.read(self.reg,pin,c.path,c.db,replace(self.scope,generation=self.scope.generation+1),c.start+11,c.start+31)
        with patch.object(cli.decision_learning,"_versions",return_value=("changed",)):
            with self.assertRaises(ValueError):
                self.assess()
        with patch.object(plans, "_method_id", return_value="different-installation"):
            with self.assertRaises(ValueError):
                self.assess()
        with self.assertRaises(ValueError):
            self.assess("different")
        with patch.object(time,"time",return_value=c.start+8):
            with self.assertRaisesRegex(ValueError, "holdout already started"):
                plans.register(c.root/"late-plan",c.path,c.db,self.scope,c.start+11,c.start+31,
                               [f"f{i}" for i in range(4,10)],5)
            self.assertFalse((c.root/"late-plan").exists())
            with self.assertRaisesRegex(ValueError, "invalid observation window"):
                self.assess()
        raw=json.loads(self.reg.read_text())
        raw["minimum"]=5
        self.reg.write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            self.assess()

    def test_pinned_method_covers_nested_score_and_sample_helpers_not_docs(self):
        root = Path(plans.__file__).resolve().parents[2]
        alternate = self.case.root / "alternate-method"
        for name in plans._METHOD_FILES:
            destination = alternate / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, destination)
        real = plans._method_id(root)
        self.assertEqual(real, plans._method_id(alternate))
        (alternate / "readme.md").write_text("ordinary notes, not the scoring method")
        self.assertEqual(real, plans._method_id(alternate))
        for name, old, new in (("decision_learning", "z = 1.96", "z = 1.30"),
                               ("decision_samples", "return delivery(db, scope, rows, choices, missing, bindings, now)",
                                "return choices, missing")):
            p = alternate / "backend" / "orca" / (name + ".py")
            data = p.read_text()
            self.assertEqual(data.count(old), 1)
            p.write_text(data.replace(old, new))
            self.assertNotEqual(plans._method_id(alternate), real)
            p.write_text(data)
            self.assertEqual(plans._method_id(alternate), real)

    def test_cli_real_clock_future_or_past_and_no_overwrite(self):
        c=self.case
        c.collect()
        families=c.root/"families.json"
        plans.company_field.save(families,["a","b","c","d","e"])
        cmd=[sys.executable,"-B",str(Path(cli.__file__)),"--config",str(c.path),"--goal",c.goal,
             "--preregister",str(self.reg),"--families",str(families),"--minimum-families","5"]
        now=int(time.time())
        def run(start,end):
            return subprocess.run([*cmd,"--cutoff",str(start),"--end",str(end)],capture_output=True,text=True,timeout=30)
        self.assertEqual(run(now-20,now-5).returncode,2)
        self.assertFalse(self.reg.exists())
        result=run(now+180,now+360)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(json.loads(result.stdout)["manifest"])
        before=self.reg.read_bytes()
        self.assertEqual(run(now+200,now+400).returncode,2)
        self.assertEqual(self.reg.read_bytes(),before)


if __name__ == "__main__":
    unittest.main()
