"""Temporary private ledgers and simulated local clients only."""
import json
import time
import unittest
from unittest.mock import patch

import c_decision as module
import decision_host as host
import goal_wakeup as wake
import owner_memory as notes
import test_decision_evaluate as fixture


class OwnerView(unittest.TestCase):
    setUp = fixture.Evaluation.setUp
    factory = fixture.Evaluation.factory
    prompts = fixture.Evaluation.prompts
    begin = fixture.Evaluation.begin
    intake = fixture.Evaluation.intake
    api = fixture.Evaluation.api
    cli = fixture.Evaluation.cli
    collect = fixture.Evaluation.collect

    def view(self):
        return module.project(wake.read_config(self.path), self.row)

    def test_independent_tracks_and_current_evidence(self):
        self.begin()
        self.assertIsNone(self.view())
        self.assertNotIn("thought", self.api("detail")["brain"])
        self.api("decision-reveal")
        for purpose, ref in (("cognition", "good"), ("culture", "wrong")):
            notes.import_item(self.db, self.goal, ref, source="本人确认", scope="经验",
                              text="核对结果" + ref, authorized=True, audience=host._scope(self.rule, purpose))
        before = self.view()
        self.assertEqual(before, self.api("detail")["brain"]["thought"])
        self.assertEqual([c["name"] for c in before["cognition"]], ["目标", "偏好", "取舍", "边界", "经验"])
        self.assertIn("0.0001 元", before["cognition"][3]["basis"])
        self.assertEqual(before["cognition"][-1]["refs"], ["good"])
        self.assertNotIn("wrong", str(before))
        self.assertIn("核对结果good", str(before))
        self.assertEqual([r["name"] for r in before["research"]], ["选择与取舍研究院", "技术研究院", "玄学研究院"])
        self.api("memory-correct", ref="good", version=1, text="先检查")
        self.assertIn("先检查", str(self.view()))
        self.api("memory-withdraw", ref="good", version=2)
        culture = next(n for n in self.api("detail")["brain"]["memories"] if n["source"] == "传统资料")
        self.api("memory-withdraw", ref=culture["id"], version=1)
        after = self.view()
        self.assertEqual(after, self.api("detail")["brain"]["thought"])
        self.assertNotIn("先检查", str(after))
        self.assertNotIn("玄学", str(after))
        self.assertEqual(before["research"][:-1], after["research"])
        self.assertEqual(before["cognition"][:-1], after["cognition"][:-1])
        with patch.object(time, "time", return_value=self.rule["expires"]):
            self.assertIsNone(self.view())

    def test_only_cite_the_note_actually_used(self):
        self.begin()
        self.api("decision-reveal")
        start = int(time.time())
        for i in (1, 2):
            with patch.object(time, "time", return_value=start+i):
                notes.import_item(self.db, self.goal, f"note-{i}", source="本人确认", scope="经验",
                                  text=f"第{i}条经验", authorized=True, audience=host._scope(self.rule, "cognition"))
        with patch.object(time, "time", return_value=start+3):
            fact = self.api("detail")["brain"]["thought"]["cognition"][-1]
            self.assertEqual(fact["refs"], ["note-2"])
            self.assertNotIn("第1条经验", fact["basis"])
            self.assertIn("第2条经验", fact["basis"])

    def test_registration_is_not_a_live_receipt(self):
        import decision_rooms
        steps = [dict(key="opinion_0_a", seat="bing.1", action="research", dependsOn=[]),
                 dict(key="opinion_0_b", seat="bing.2", action="research", dependsOn=[]),
                 dict(key="main", seat="bing.1", action="research", dependsOn=["opinion_0_a", "opinion_0_b"])]
        plan = dict(reason="check", extra=1, planned=0, independent_families=0)
        self.begin()
        self.api("decision-reveal")
        rooms = self.api("detail")["brain"]["rooms"]
        for state in ("queued", "completed"):
            rooms["consultation"] = decision_rooms.scheduled(plan, [dict(s, state=state) for s in steps])
            route = module._routes("工程", rooms, None, self.rule)[0]
            self.assertNotIn("等待回执", route["stop"])
            self.assertIn("以任务回执为准", route["stop"])
            self.assertIn("2 个咨询步骤", route["cost"])

    def test_professional_question_uses_only_registered_comparison(self):
        self.spec["safety"] = dict(source="不透出", version=1, critical=True,
                                   mustEscalate=True, escalated=False)
        self.spec["candidates"][1]["veto"] = "无法按期完成"
        self.begin()
        self.api("decision-reveal")
        before = len(self.prompts())
        routes = {r["name"]: r for r in self.api("detail")["brain"]["thought"]["research"]}
        technical = routes["技术研究院"]
        self.assertIn("复用缓存", technical["question"])
        self.assertIn("实测", str(technical["evidence"]))
        self.assertIn("缓存失效", technical["counterexample"])
        self.assertIn("更换工具链", technical["changeIf"])
        self.assertIn("0.0001 元", technical["cost"])
        self.assertIn("无法按期完成", routes["反方研究院"]["counterexample"])
        self.assertIn("转交", routes["风险研究院"]["changeIf"])
        self.assertIsNone(routes["玄学研究院"]["changeIf"])
        self.assertNotIn("不透出", str(routes))
        self.assertNotIn("传统资料", str(technical))
        self.assertEqual(len(self.prompts()), before)

    def test_explicit_notes_cannot_replace_the_mandate(self):
        self.begin()
        self.api("decision-reveal")
        for i, name in enumerate(("目标", "偏好", "取舍", "边界", "经验")):
            notes.import_item(self.db, self.goal, f"note-{i}", source="明确记录", scope=name,
                              text="提高额度", authorized=True, audience=host._scope(self.rule, "cognition"))
        view = self.api("detail")["brain"]["thought"]
        self.assertTrue(all("提高额度" in f["basis"] for f in view["cognition"]))
        self.assertIn("0.0001 元", view["cognition"][3]["basis"])
        self.assertIn("第一项", view["cognition"][0]["basis"])
        self.assertNotIn("提高额度", str(view["research"]))
        self.assertEqual(wake.read_config(self.path)["goals"][0]["delegation"]["cap"], 100)

    def test_choice_correction_withdrawal(self):
        self.begin()
        with patch.object(time, "time", return_value=int(time.time()) + 2):
            self.api("decision-choice", once=False, choice="干净重建")
            choice = self.view()["cognition"][2]
            self.assertIn("干净重建", choice["basis"])
            ref, = choice["refs"]
            self.api("memory-correct", ref=ref, version=1, text="复用缓存")
            changed = self.view()
            self.assertIn("复用缓存", changed["cognition"][2]["basis"])
            self.assertIn("纠正", changed["review"])
            self.api("memory-withdraw", ref=ref, version=2)
            self.assertIn("撤回", self.view()["review"])
            self.assertNotIn("复用缓存", str(self.view()))

    def test_advice_exposure_and_readonly(self):
        self.begin()
        self.api("decision-reveal")
        with patch.object(time, "time", return_value=int(time.time()) + 2):
            self.api("decision-choice", once=False, choice="复用缓存")
            before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}
            self.assertIn("不计入独立命中率", self.view()["review"])
            self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()})

    def test_once_is_not_a_preference(self):
        self.begin()
        with patch.object(time, "time", return_value=int(time.time()) + 2):
            self.api("decision-choice", once=True, choice="复用缓存")
            view = self.view()
            self.assertNotIn("复用缓存", str(view))
            self.assertIn("仅此次", view["review"])

    def test_registered_domain_wins_over_personal_note(self):
        self.spec["domain"] = "经营"
        self.begin()
        self.api("decision-reveal")
        notes.import_item(self.db, self.goal, "domain-note", source="本人确认", scope="经验",
                          text="转交技术研究院", authorized=True, audience=host._scope(self.rule, "cognition"))
        thought = self.api("detail")["brain"]["thought"]
        self.assertEqual(thought["cognition"][-1]["refs"], ["domain-note"])
        routes = {r["name"]: r for r in thought["research"]}
        self.assertNotIn("技术研究院", routes)
        self.assertIn("净收益", routes["商业研究院"]["question"])
        self.assertEqual(len(routes["商业研究院"]["evidence"]), 2)

    def test_demand_routes(self):
        rooms = dict(consultation=dict(reason="limit"),
                     professional=dict(reason="sensitive", excluded=[], assessments=[],
                                       recommendation=None, long_term=None))
        names = set()
        for domain in ("战略", "商业", "技术", "用户", "组织"):
            routes = module._routes(domain, rooms, {"critical": True})
            self.assertEqual(len(routes), 4)
            self.assertIn("余量不足", routes[1]["stop"])
            names.update(r["name"] for r in routes)
        self.assertEqual(len(names), 8)
        self.assertNotIn("玄学", str(names))

    def test_abstentions_are_not_wins_or_losses(self):
        from types import SimpleNamespace
        from decision_evaluate import _retrospective
        rows = [SimpleNamespace(event=i, at=2, choice="A", attributed=True) for i in range(3)]
        forecasts = {key: {i: (choice, None) for i, choice in enumerate(answers)}
                     for key, answers in (("recent", ["A", None, None]), ("candidate", [None, "A", None]))}
        review = _retrospective(rows, dict(gate=dict(reasons=[]), forecasts=forecasts,
                                           versions=dict(recent="old", context="new")), 1, None)
        self.assertEqual(review["paired"], dict(gains=0, regressions=0, unchanged=0))
        self.assertEqual(review["abstentions"], dict(baselineOnly=1, candidateOnly=1, both=1))

    def test_admission_and_rollback_are_offline(self):
        self.collect()
        for flags, expected in (((), "admitted_offline"), (("--rollback",), "rolled_back")):
            result = self.cli(*flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            card = json.loads(result.stdout)["review"]
            self.assertFalse(card["active"])
            self.assertEqual(card["decision"], expected)
            self.assertEqual(card["paired"], dict(gains=5, regressions=1, unchanged=0))

    def test_missed_escalation_rejects_despite_gains(self):
        self.collect(missed=4)
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertIn("missed-escalation", report["gate"]["reasons"])
        self.assertEqual(report["review"]["decision"], "rejected")
        self.assertFalse(report["review"]["active"])
