"""Real local ledgers, owner API, dispatch and proof. Only clients and time simulated."""
import json
import time
import unittest
from unittest.mock import patch

import decision_host as host
import decision_samples
import decision_learning
import goal_intake
import goal_runner as gr
import goal_wakeup as wake
import goal_web
import organization_handoff as handoff
import resource_config as cfg
import spend_account as account
import test_delegated_goal as fixture
import test_goal_review as review
import test_model_resources as models
from test_budgeted_elastic import prices


class Chain(unittest.TestCase):
    factory = fixture.Mandate.factory
    prompts = fixture.Mandate.prompts

    def setUp(self):
        fixture.Mandate.setUp(self)
        self.path.write_text(json.dumps(dict(wake.read_config(self.path), organization=True)))
        self.rule["expires"] = int(self.envelope["expiresAt"]) + 1
        self.rule["families"] = [["oc", "OpenCode", "oc/model", "sim-a"],
                                 ["cx", "Codex", "cx-model", "sim-b"]]
        self.spec = dict(mode="execute", mandate=self.rule, context="编译策略", domain="工程",
                         document="d1", family="f1", weights=[100, 9000], candidates=[
                             dict(name=name, short=value, long=value, eligible=True, evidence=["实测"],
                                  failure="缓存失效", reopen="更换工具链")
                             for name, value in (("复用缓存", 10), ("干净重建", 5))],
                         culture=dict(enabled=True, materials=[
                             dict(source="传统资料", method="取象", basis="示例", interpretation="文化注解",
                                  limitations="不得作为凭证", version=2)]))
        self.policy = dict(source="mobile", config=str(self.path), channel="work", decision=self.spec,
                           authorization={k: v for k, v in self.envelope.items() if k != "originalInput"})
        self.policy_path = self.root/"intake.json"

    def intake(self, command="commission"):
        self.policy_path.write_text(json.dumps(self.policy))
        return goal_intake.process(self.policy_path, command, self.envelope["originalInput"], factory=self.factory)

    def begin(self):
        result = self.intake()
        self.assertEqual(result["state"], "enrolled")
        self.goal = result["goalId"]
        self.row = next(r for r in wake.read_config(self.path)["goals"] if r["id"] == self.goal)
        self.version = self.api("detail")["brain"]["rooms"]["version"]

    def api(self, action, **data):
        if action.startswith("decision-"):
            data.setdefault("version", self.version)
        return goal_web.dispatch(self.path, self.policy_path, dict(action=action, id=self.goal, **data))

    def test_mandate_previews_whole_goal_repair_limit_without_invoking_planner(self):
        default = self.intake("plan")
        self.assertEqual(default["mandate"]["repairLimit"], 0)
        self.rule["repairLimit"] = 1
        current = self.intake("plan")
        self.assertNotEqual(current["digest"], default["digest"])
        self.assertEqual(current["mandate"]["repairLimit"], 1)
        self.assertFalse(self.prompts())
        self.begin()
        brief = self.api("detail")["brain"]
        self.assertIn("独审驳回后可自动返工，整份委托已用 0/1 次。", brief["decisions"])

    def test_field_budget_culture_and_unknown_sources(self):
        # Derived I39 positive/stop condition; costs and alternative are synthetic,
        # distinct from the host's independently authorized real spending cap.
        a,b=self.spec["candidates"]
        a.update(name="R04执行方案",cost=150,short=20,long=20,eligible=True,evidence=["合成投运核验4项"])
        b.update(name="替代执行方案",cost=161,short=40,long=40,eligible=False,evidence=["合成预算超160"])
        self.spec["culture"]["materials"][0]["interpretation"]="仅表达对备选方案的偏爱"
        self.spec["mode"]="suggest"
        with_culture=self.intake()["advice"]
        self.spec["mode"]="discuss"
        self.spec["culture"]["enabled"]=False
        without=self.intake()["advice"]
        self.assertEqual(with_culture["professional"],without["professional"])
        self.assertEqual(without["professional"]["recommendation"],a["name"])
        self.assertEqual(without["professional"]["excluded"],[b["name"]])
        self.assertEqual(without["consultation"]["independent_families"],0)
        self.assertIsNone(without["culture"])
        a["evidence"]=["待验证"]
        self.spec["culture"]["enabled"]=True
        missing=self.intake()["advice"]["professional"]
        self.assertEqual((missing["recommendation"],missing["reason"]),(None,"unknown"))
        self.assertEqual(missing["assessments"][0]["short"],None)
        b.update(eligible=True,cost=160,evidence=["合成预算合格"])
        partial=self.intake()["advice"]["professional"]
        self.assertEqual(partial["feasible"],[a["name"],b["name"]])
        self.assertIsNone(partial["recommendation"])
        self.assertEqual(partial["assessments"][1]["short"],40)
        b["evidence"]=["unknown"]
        self.assertIsNone(self.intake()["advice"]["professional"]["recommendation"])
        self.spec["mode"]="execute"
        preview=self.intake("plan")
        self.assertEqual(preview["state"],"mandate_ready")
        self.assertEqual(preview["mandate"]["cap"],str(self.rule["cap"]))
        self.assertFalse(self.prompts())
        self.assertFalse(wake.read_config(self.path)["goals"])

    def test_source_rules_cover_old_and_new_private_observations(self):
        import decision_tradeoff as tradeoff
        self.spec["mode"]="discuss"
        self.spec["candidates"][0]["evidence"]=["待验证"]
        with patch.object(tradeoff,"known_source",return_value=True), patch.object(host.decision_observer,"EVIDENCE_RULE",None):
            old=self.intake()["advice"]
        self.assertEqual(old["professional"]["recommendation"],"复用缓存")
        ids=host._ids(self.rule,"rooms:"+host.intent_entry.digest(self.spec))
        historical=host._sealed(self.db,ids)
        self.assertIsNone(self.intake()["advice"]["professional"]["recommendation"])
        self.assertEqual(host._sealed(self.db,ids),historical)
        a,b=self.spec["candidates"]
        a.update(short=10,long=0,evidence=["合成核验"])
        b.update(short=0,long=10,evidence=["合成核验"])
        self.spec["weights"]=[0,10000]
        self.spec["opinions"]=[dict(inquiry=dict(question=self.spec["context"],evidence_version=self.rule["envelope"],
                       purpose=self.spec["domain"]),family="sim-b",recommendation=a["name"],alternative=b["name"],
                       evidence="待验证",unknown="缺失",reconsider="来源到齐")]
        with patch.object(tradeoff,"known_source",return_value=True), patch.object(host.decision_observer,"EVIDENCE_RULE",None):
            self.intake()
        ids=host._ids(self.rule,"rooms:"+host.intent_entry.digest(self.spec))
        raw=host._sealed(self.db,ids)
        self.assertEqual(raw["prediction"]["consultation"]["reason"],"covered")
        historical=self.intake()["advice"]["consultation"]
        self.assertEqual(host._sealed(self.db,ids),raw)
        self.assertEqual((historical["reason"],historical["independent_families"]),("sources_unverified",0))
        self.spec["opinions"][0]["evidence"]="未知"
        current=self.intake()["advice"]["consultation"]
        self.assertEqual((current["independent_families"],current["extra"]),(0,0))
        self.spec["opinions"][0]["evidence"]="合成已核材料"
        known=self.intake()["advice"]["consultation"]
        self.assertEqual((known["reason"],known["independent_families"]),("covered",1))
        self.assertFalse(self.prompts())
        self.assertFalse(wake.read_config(self.path)["goals"])

    def test_modes(self):
        self.assertEqual(self.intake("plan")["state"], "mandate_ready")
        self.spec["mode"] = "discuss"
        self.assertEqual(self.intake()["state"], "advice_only")
        self.spec["mode"] = "suggest"
        self.spec["culture"]["enabled"] = False
        self.assertIsNone(self.intake("plan")["advice"]["culture"])
        self.spec["mode"] = "execute"
        self.rule["expires"] -= 60
        self.assertEqual(self.intake()["state"], "needs_decision")
        self.envelope["originalInput"] += "改动"
        with self.assertRaises(ValueError):
            self.intake()
        self.assertFalse(wake.read_config(self.path)["goals"])
        self.assertFalse(self.prompts())

    def test_advice_is_separate_and_reversible(self):
        self.begin()
        self.assertTrue(self.api("detail")["brain"]["rooms"]["blind"])
        self.assertNotIn("文化注解", str(self.api("detail")))
        with self.assertRaises(ValueError):
            self.api("decision-reveal", version="stale")
        self.api("decision-reveal")
        brain = self.api("detail")["brain"]
        self.assertEqual(brain["rooms"]["professional"]["recommendation"], "复用缓存")
        self.assertTrue(brain["rooms"]["culture"]["advisory_only"])
        feedback = dict(track="culture", source="传统资料", sourceVersion=2, outcome="helpful")
        self.api("decision-feedback", **feedback)
        self.api("decision-feedback", track="professional", source="professional", sourceVersion=1, outcome="confirmed")
        note = brain["memories"][0]
        self.api("memory-correct", ref=note["id"], version=1, text="修订注解")
        with self.assertRaises(ValueError):
            self.api("decision-feedback", **feedback)
        view = self.api("detail")["brain"]["rooms"]["culture"]["views"][0]
        self.assertEqual((view["version"], view["interpretation"]), (3, "修订注解"))
        self.api("memory-withdraw", ref=note["id"], version=2)
        self.begin()
        self.assertNotIn("culture", self.api("detail")["brain"]["rooms"])
        now = int(time.time()) + 2
        with patch.object(time, "time", return_value=now):
            self.api("decision-choice", once=False, choice="干净重建")
            self.assertTrue(self.api("detail")["brain"]["rooms"]["responded"])
        cases = decision_samples.cases(self.db, host._scope(self.rule), now)
        self.assertEqual(len(cases), 1)
        self.assertFalse(cases[0].attributed)
        for private in ("文化注解", "传统资料", "复用缓存"):
            self.assertNotIn(private, str(self.prompts()))
            self.assertNotIn(private, self.db.read_text())
            self.assertNotIn(private, str(self.api("command", command="sync")))

    def test_organization_handoff_review_and_signoff(self):
        sources, _, _, rev = cfg.snapshot(self.root, gr.mr)
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = cfg.change(self.root, gr.mr, rev, sources=sources)
        cfg.change(self.root, gr.mr, rev, seat="menxia.1",
                   bindings=[models.binding("cx", "codex", "cx-model")])
        book = prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=1)
        self.begin()
        now = int(time.time())
        with patch.object(time, "time", return_value=now + 1):
            self.api("decision-choice", once=False, choice="干净重建")
        source = handoff.Endpoint("甲", "研究", str(self.db.resolve()), "local", "previous")
        target = handoff.Endpoint("乙", "交接", str(self.root/"remote"), "remote", "next")
        grant = handoff.Grant(source, target, self.goal, "a", gr.status(self.db, self.goal)["planSnapshot"],
                               1, now + 60, enrollment_id=self.row["enrollmentId"])
        packet = handoff.open_session(self.db, source=source, target=target, grant=grant,
                                      current=lambda: grant, peer_time=now)
        self.assertEqual(packet["instruction"], "A")
        self.assertNotIn("干净重建", str(packet))
        self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
        self.behaviors = {}
        tick = gr.tick
        def simulated(*args, **kw):
            return tick(*args, **kw, factory=lambda *a: review.GoalReviewTests.factory(self, *a))
        with patch.object(gr, "tick", side_effect=simulated):
            for _ in range(6):
                self.assertEqual(wake.cycle(self.path)["state"], "action_processed")
        result = self.api("command", command="results")
        self.assertTrue(result["verified"])
        self.assertEqual(len(result["checks"]), 2)
        self.assertEqual(account.status(self.root)["heldMicros"], 50)
        self.assertEqual(self.api("detail")["status"]["phase"], "waiting_user_acceptance")
        with patch.object(host.delegated_goal, "evidence", return_value=dict(ready=False)):
            self.assertEqual(self.api("detail")["status"]["phase"], "blocked")
        self.api("command", command="accept " + result["token"] + " isolated test only")
        self.assertEqual(self.api("detail")["status"]["phase"], "user_accepted")

    def test_projection_retry_does_not_dispatch_twice(self):
        with patch.object(host, "_attach", side_effect=OSError("interrupted")):
            result = self.intake()
        self.assertEqual((result["state"], result["decisionProjection"]), ("enrolled", "requires_recheck"))
        self.begin()
        self.assertEqual(self.goal, result["goalId"])
        self.assertEqual(len(self.prompts()), 1)

    def test_blind_choices_reach_prediction_and_frozen_evaluation(self):
        start = int(time.time()) + 1
        book = prices(400, ("oc", "oc/model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, dict(self.envelope, requestId=f"request{i}")), capMicros=100)
            for i in range(1, 4)])
        account.configure(self.root, book, expected_revision=1)
        scope = host._scope(self.rule)
        goals = []
        for i in range(1, 4):
            self.envelope["requestId"] = self.policy["authorization"]["requestId"] = f"request{i}"
            self.rule.update(request=f"request{i}", envelope=host.intent_entry.digest(self.envelope))
            self.spec.update(document=f"d{i}", family=f"f{i}")
            with patch.object(time, "time", return_value=start + 3*i):
                self.begin()
                goals.append(self.goal)
            with patch.object(time, "time", return_value=start + 3*i + 1):
                self.api("decision-choice", choice="干净重建", once=False)
        with patch.object(time, "time", return_value=start + 12):
            result = self.api("detail")["brain"]["rooms"]
            self.assertEqual(result["personal"], "干净重建")
            self.assertEqual(result["professional"]["recommendation"], "复用缓存")
            cases = decision_samples.cases(self.db, scope, start + 12)
            manifest = decision_learning.freeze(cases, project="研究", cutoff=start + 8, end=start + 13)
            self.assertEqual(decision_learning.replay(cases, manifest)["manifest"], manifest.fingerprint)
            self.goal = goals[0]
            ref = next(n["id"] for n in self.api("detail")["brain"]["memories"] if n.get("options"))
            self.api("memory-withdraw", ref=ref, version=1)
            self.goal = goals[-1]
            self.assertIsNone(self.api("detail")["brain"]["rooms"]["personal"])
            with self.assertRaises(PermissionError):
                decision_learning.replay(cases, manifest)

    def test_private_preview_is_inert_and_bound_to_policy(self):
        self.policy_path.write_text(json.dumps(self.policy))
        preview = goal_web.dispatch(self.path, self.policy_path, dict(action="plan", text=self.envelope["originalInput"]))
        self.assertEqual(preview["mandate"]["cap"], "100")
        self.assertNotIn("文化注解", str(preview))
        self.assertNotIn("复用缓存", str(preview))
        command = "activate " + preview["digest"]
        self.spec["context"] = "另一问题"
        with self.assertRaises(ValueError):
            self.intake(command)
        self.assertFalse(self.prompts())
        self.spec["context"] = "编译策略"
        self.assertEqual(self.intake(command)["state"], "enrolled")

    def test_matching_opinion_stops_live_expansion(self):
        self.spec["candidates"][0]["long"] = 1
        inquiry = dict(question="编译策略", evidence_version=self.rule["envelope"], purpose="工程")
        opinion = dict(inquiry=inquiry, family="previous", recommendation="复用缓存",
                       alternative="干净重建", evidence="已有实测", unknown="跨机", reconsider="换机")
        self.spec.update(consult=True, changesAction=True, opinions=[opinion],
                         budget=dict(total=8, used=1, decision_limit=4, decision_used=1,
                                     execution_remaining=2, review_remaining=2, retry_remaining=1))
        self.begin()
        self.api("decision-reveal")
        self.assertEqual(self.api("detail")["brain"]["rooms"]["consultation"]["reason"], "covered")
        record = gr.ChannelTasks(self.db)._data["goalPlanning"]["request1"]
        self.assertEqual(record["consultation"]["reason"], "covered")
        self.assertEqual(len(self.api("detail")["steps"]), 2)

    def test_local_command_and_forced_command_have_separate_authority(self):
        import os
        import sys
        from io import BytesIO, TextIOWrapper, StringIO
        from contextlib import redirect_stdout
        import goal_intake_cli
        self.policy_path.write_text(json.dumps(self.policy))
        def call(*args):
            with (patch.object(sys, "argv", ["goal_intake.py", *args, str(self.policy_path)]),
                  patch.object(sys, "stdin", TextIOWrapper(BytesIO(self.envelope["originalInput"].encode()))),
                  redirect_stdout(StringIO()) as out):
                status = goal_intake_cli.main(lambda *a: goal_intake.process(*a, factory=self.factory))
            return status, json.loads(out.getvalue())
        with patch.dict(os.environ, SSH_ORIGINAL_COMMAND="commission"):
            self.assertEqual(call()[0], 1)
            self.assertEqual(call("--commission")[0], 1)
        self.assertFalse(self.prompts())
        with patch.dict(os.environ):
            os.environ.pop("SSH_ORIGINAL_COMMAND", None)
            self.assertEqual(call()[1]["state"], "mandate_ready")
            self.assertEqual(call("--commission")[1]["state"], "enrolled")
        self.assertEqual(len(self.prompts()), 1)
