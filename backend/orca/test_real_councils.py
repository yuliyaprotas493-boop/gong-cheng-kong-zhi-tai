"""Admitted local route receipts and delegated plans, no live providers."""
import json
import unittest
from unittest.mock import patch

import decision_rooms as rooms
import delivery_evidence
import goal_planner as planner
import goal_runner
import goal_wakeup
import model_resources as mr
import resource_config as cfg
import spend_account as account
import test_decision_host as fixture
import test_goal_review as review
from channel_tasks import BlockedError, ChannelTasks
from test_budgeted_elastic import prices
from test_model_resources import Fake, binding, policy


class Councils(unittest.TestCase):
    setUp = fixture.Chain.setUp
    begin = fixture.Chain.begin
    intake = fixture.Chain.intake
    api = fixture.Chain.api
    prompts = fixture.Chain.prompts
    factory = fixture.Chain.factory

    def configure(self, *, peer=True, fallback=None, family="independent", slots=2, groups=None,
                  limits=None, stages_override=None, project=None, review_price=2, third_price=2, fourth=False):
        self.steps[0]["instruction"] = self.spec["context"]
        self.output = json.dumps(dict(steps=self.steps))
        self.spec["candidates"][0]["long"] = 1
        self.spec.update(consult=True, changesAction=True,
                         budget=dict(total=8, used=1, decision_limit=slots, decision_used=0,
                                     execution_remaining=2, review_remaining=2, retry_remaining=1))
        alt = binding("alt", "gemini", "second")
        third = binding("third", "codex", "third-model")
        sources, _, _, rev = cfg.snapshot(self.root, mr)
        sources["sources"].extend([policy("alt", "gemini", "second-pool", "second"),
                                   policy("third", "codex", "third-pool", "third-model"),
                                   policy("cx", "codex", "review", "cx-model")])
        bindings = [alt] if fallback is None else [alt, third]
        if fourth:
            sources["sources"].append(policy("fourth", "codex", "fourth-pool", "fourth-model"))
            route = binding("fourth", "codex", "fourth-model")
            bindings.append(route)
            self.rule["families"].append([route["sourceId"], route["platform"], route["model"], "fourth"])
        rev = cfg.change(self.root, mr, rev, sources=sources)
        rev = cfg.change(self.root, mr, rev, seat="bing.2", bindings=bindings)
        cfg.change(self.root, mr, rev, seat="menxia.1", bindings=[binding("cx", "codex", "cx-model")])
        ChannelTasks(self.db).update_channel("work", add_members=["bing.2"])
        for route, name in ((alt, family), (third, fallback)):
            if name:
                self.rule["families"].append([route["sourceId"], route["platform"], route["model"], name])
        book = prices(500, ("oc", "oc/model", 2), ("alt", "second", 2), ("third", "third-model", third_price),
                      ("cx", "cx-model", review_price))
        if fourth:
            book["routes"].append(prices(500, ("fourth", "fourth-model", 4))["routes"][0])
        scope = account.scope(self.db, self.envelope)
        stages = {name: dict(capMicros=100) for name in ("plan", "consult", "construction", "review")}
        request = dict(scope=scope, capMicros=100, stages=stages)
        if stages_override:
            stages.update(stages_override)
        request.update(limits or {})
        if request["stages"] is None:
            del request["stages"]
        if groups is not None:
            request["groups"] = groups
        book["scopeLimits"] = dict(version=1, requests=[request])
        if project:
            request["projectId"] = "shared"
            book["scopeLimits"]["projects"] = [dict(project, projectId="shared")]
        account.configure(self.root, book, expected_revision=1)
        _, registry, index, _ = cfg.snapshot(self.root, mr)
        for seat in (("bing.1", "bing.2") if peer else ("bing.1",)):
            rec = mr.run_bound(self.root, index, registry["seats"][seat]["bindings"],
                               "work-" + seat.replace(".", "-"), "test", seat=seat,
                               action="research", factory=lambda source, cwd: Fake(source),
                               spend_scope=account.stages.Allocation(scope, "construction", "a"))
            self.assertEqual(rec["state"], "completed")

    def verify(self, reason, count=0, *, proposed=False):
        self.begin()
        self.api("decision-reveal")
        plan = self.api("detail")["brain"]["rooms"]["consultation"]
        store = ChannelTasks(self.db)
        record = planner.read_record(store, "request1")
        steps = store.get_task(self.goal)["goalContract"]["contract"]["steps"]
        self.assertEqual(record["consultation"]["planned"], 0)
        self.assertEqual((plan["reason"], plan["planned"]), (reason, count))
        self.assertEqual(len(steps), 2+count)
        self.assertEqual(len(rooms.opinion_pairs(steps)), count//2)
        self.assertEqual("consultationPeers" in self.prompts()[0], proposed or bool(count))
        self.assertEqual(self.intake()["goalId"], self.goal)
        self.assertEqual(len(self.prompts()), 1)
        return steps

    def test_eligible_actual_pair_and_fallback(self):
        self.configure(fallback="another")
        steps = self.verify("pending", 2)
        self.assertEqual([s["seat"] for s in steps[:2]], ["bing.1", "bing.2"])
        self.assertEqual(steps[2]["dependsOn"], ["opinion_0_a", "opinion_0_b"])
        with self.assertRaises(ValueError):
            rooms.opinion_pairs(steps[1:])
        with self.assertRaises(ValueError):
            rooms.opinion_pairs(steps[:2] + [dict(steps[2], dependsOn=[])] + steps[3:])

    def wake_to_delivery(self, *, fail_alt=False):
        def client(source, cwd):
            if source["id"] == "cx":
                self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
                self.behaviors = {}
                return review.GoalReviewTests.factory(self, source, cwd)
            return Fake(source, {"lie_model": fail_alt and source["id"] == "alt"})

        tick = goal_runner.tick
        with patch.object(goal_runner, "tick", side_effect=lambda *a, **kw: tick(*a, **kw, factory=client)):
            for _ in range(12):
                if self.api("command", command="results").get("verified"):
                    break
                self.assertEqual(goal_wakeup.cycle(self.path)["state"], "action_processed")
        self.assertTrue(self.api("command", command="results")["verified"])

    def test_actual_opinion_receipts_and_correlated_recheck(self):
        self.configure()
        self.verify("pending", 2)
        self.wake_to_delivery()
        families = {tuple(v[:3]): v[3] for v in self.rule["families"]}
        params = dict(plan_digest=self.row["approvedPlan"], criteria=self.rule["criteria"], families=families)
        result = delivery_evidence.verify(self.db, self.root, self.goal, **params)
        self.assertTrue(result["ready"])
        for key, expected in (("opinion_0_a", "sim-a"), ("opinion_0_b", "independent")):
            self.assertEqual(result["items"][key]["authorFamily"], expected)
        with account._connection(self.root) as db:
            rows = db.execute("SELECT step FROM charges WHERE stage='consult'").fetchall()
            self.assertCountEqual([r["step"] for r in rows], ["opinion_0_a", "opinion_0_b"])
        families[next(k for k in families if k[0] == "alt")] = " SIM-A "
        bad = delivery_evidence.verify(self.db, self.root, self.goal, **params)
        self.assertFalse(bad["ready"])
        self.assertEqual(bad["items"]["opinion_0_b"]["reason"], "correlated_opinions")

    def test_legacy_prompt_parses_but_cannot_replace_sealed_record(self):
        self.configure()
        steps = self.verify("pending", 2)
        record = planner.read_record(ChannelTasks(self.db), "request1")
        without_slots = dict(record)
        without_slots.pop("councilSlots")
        self.assertEqual(len(planner.parse_plan(self.output, without_slots)["steps"]), 2)
        record.pop("councilSlots")
        record.pop("originKind")
        record["consultation"] = dict(reason="pending", extra=0, planned=2, independent_families=0)
        self.assertEqual(planner.parse_plan(self.output, record)["steps"], steps)
        with self.assertRaises(BlockedError):
            planner.proposal(self.root, record)
        for reason in ("pending", "covered", "limit", "stable"):
            plan = dict(record["consultation"], reason=reason)
            self.assertEqual(rooms.scheduled(plan, steps)["planned"], 0)

    def test_second_position_uses_its_own_step_budget(self):
        self.configure(groups=[dict(key="first", capMicros=100, steps=["a", "b"]),
                               dict(key="second", capMicros=10, steps=["opinion_1_a", "opinion_1_b"])])
        # Contract order need not be dependency order.
        self.output = json.dumps({"steps": self.steps[::-1]})
        steps = self.verify("pending", 2)
        self.assertEqual(rooms.opinion_pairs(steps), [("opinion_1_a", "opinion_1_b")])

    def test_second_opinion_lacks_group_headroom(self):
        self.configure(groups=[dict(key="first", capMicros=100, steps=["a", "b", "opinion_0_a"]),
                               dict(key="denied", capMicros=0, steps=["opinion_0_b"])])
        self.verify("no_peer")

    def test_unrelated_max_step_cannot_absorb_consultation(self):
        self.configure()
        self.steps[0]["instruction"] = "整理各地门店地址"
        self.output = json.dumps(dict(steps=self.steps))
        self.verify("no_peer", proposed=True)
        self.assertNotIn(self.spec["context"], str(self.prompts()))
        self.wake_to_delivery()

    def test_only_matching_later_step_gets_the_pair(self):
        self.configure()
        self.output = json.dumps(dict(steps=[dict(self.steps[0], key="b", instruction="整理门店地址"),
                                             self.steps[0]]))
        steps = self.verify("pending", 2)
        self.assertEqual(rooms.opinion_pairs(steps), [("opinion_1_a", "opinion_1_b")])
        for step in steps[1:3]:
            self.assertIn(self.spec["context"], step["instruction"])

    def test_elastic_peer_outside_pool_does_not_block_base_delivery(self):
        from test_elastic_schedule import LIMITS
        self.configure()
        _, registry, _, rev = cfg.snapshot(self.root, mr)
        bindings = [registry["seats"][s]["bindings"][0] for s in ("bing.1", "menxia.1")]
        cfg.change(self.root, mr, rev, agent_pool=dict(maxConcurrent=2, bindings=bindings))
        self.path.write_text(json.dumps(dict(goal_wakeup.read_config(self.path), elastic=LIMITS, stepParallelism=2)))
        self.verify("no_peer")
        self.wake_to_delivery()

    def test_elastic_pool_includes_authors_with_serial_formal_review(self):
        from test_elastic_schedule import LIMITS
        self.configure()
        _, registry, _, rev = cfg.snapshot(self.root, mr)
        bindings = [registry["seats"][s]["bindings"][0] for s in ("bing.1", "bing.2")]
        cfg.change(self.root, mr, rev, agent_pool=dict(maxConcurrent=2, bindings=bindings))
        self.path.write_text(json.dumps(dict(goal_wakeup.read_config(self.path), elastic=LIMITS, stepParallelism=2)))
        self.verify("pending", 2)
        self.wake_to_delivery()

    def check_reviewable_author(self, elastic):
        self.configure(family="sim-b")
        _, registry, _, rev = cfg.snapshot(self.root, mr)
        bindings = [registry["seats"][s]["bindings"][0] for s in ("bing.2", "bing.1")]
        rev = cfg.change(self.root, mr, rev, seat="bing.1", bindings=bindings)
        if elastic:
            from test_elastic_schedule import LIMITS
            pool = dict(maxConcurrent=2, bindings=bindings + registry["seats"]["menxia.1"]["bindings"])
            cfg.change(self.root, mr, rev, agent_pool=pool)
            self.path.write_text(json.dumps(dict(goal_wakeup.read_config(self.path), elastic=LIMITS, stepParallelism=2)))
        self.verify("no_peer")
        self.wake_to_delivery()
        with account._connection(self.root) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM charges WHERE stage='review'").fetchone()[0], 2)

    def test_fixed_selects_author_with_independent_reviewer(self):
        self.check_reviewable_author(False)

    def test_elastic_selects_author_with_independent_reviewer(self):
        self.check_reviewable_author(True)

    def test_no_peer(self):
        self.configure(peer=False)
        self.verify("no_peer")

    def test_same_family_across_disjoint_pools(self):
        self.configure(family=" SIM-A ")
        self.verify("no_peer")

    def test_hidden_correlated_fallback(self):
        self.configure(fallback="sim-a")
        self.verify("no_peer")

    def test_missing_fallback_attestation(self):
        self.configure(fallback="")
        self.verify("no_peer")

    def test_bad_attestation(self):
        self.configure(family="unknown")
        self.verify("no_peer")

    def test_single_call_not_enough(self):
        self.configure(slots=1)
        self.verify("limit")

    def test_no_changed_action(self):
        self.configure()
        self.spec["changesAction"] = False
        self.verify("no_change")

    def test_unauthorized(self):
        self.configure()
        self.spec["consult"] = False
        self.verify("unauthorized")

    def test_already_covered(self):
        self.configure()
        inquiry = dict(question="编译策略", evidence_version=self.rule["envelope"], purpose="工程")
        self.spec["opinions"] = [dict(inquiry=inquiry, family="previous", recommendation="复用缓存",
                                      alternative="干净重建", evidence="已有实测", unknown="跨机", reconsider="换机")]
        self.verify("covered")

    def test_planner_min_effort_never_claims_a_pair(self):
        self.configure()
        self.output = json.dumps({"steps": [dict(step, effort="min") for step in self.steps]})
        self.begin()
        self.api("decision-reveal")
        plan = self.api("detail")["brain"]["rooms"]["consultation"]
        self.assertEqual((plan["planned"], plan["reason"]), (0, "no_peer"))

    def test_joint_consult_stage(self):
        self.configure(stages_override={"consult": dict(capMicros=2)})
        self.verify("no_peer")

    def test_joint_consult_calls(self):
        self.configure(stages_override={"consult": dict(capMicros=100, maxCalls=1)})
        self.verify("no_peer")

    def test_opinion_group_includes_both_reviews(self):
        self.configure(groups=[dict(key="base", capMicros=100, steps=["a", "b"]),
                               dict(key="pair", capMicros=4, steps=["opinion_0_a", "opinion_0_b"])])
        self.verify("no_peer")
        self.wake_to_delivery()
        with account._connection(self.root) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT stage FROM charges ORDER BY rowid")],
                             ["construction"] * 2 + ["plan"] + ["construction", "review"] * 2)

    def test_shared_ancestor_limits_both_children(self):
        self.configure(groups=[dict(key="base", capMicros=100, steps=["a", "b"]),
                               dict(key="pair", capMicros=10, maxCalls=3, steps=[]),
                               *(dict(key=k, parent="pair", capMicros=4, steps=["opinion_0_" + k])
                                 for k in ("a", "b"))])
        self.verify("no_peer")

    def test_planning_cost_reserved_before_prompt(self):
        # Two previous calls cost four. The pair and reviews cost eight.
        self.configure(limits=dict(capMicros=13))
        self.verify("no_peer")

    def test_request_must_leave_room_for_actual_base_plan(self):
        self.configure(limits=dict(capMicros=21))
        self.verify("no_peer", proposed=True)
        self.wake_to_delivery()

    def test_shared_group_must_leave_room_for_actual_base_plan(self):
        self.configure(groups=[dict(key="all", capMicros=19,
                                    steps=["a", "b", "opinion_0_a", "opinion_0_b"])])
        self.verify("no_peer", proposed=True)

    def test_project_call_limit_includes_base_plan(self):
        self.configure(project=dict(capMicros=100, maxCalls=10))
        self.verify("no_peer", proposed=True)

    def test_protected_repair_budget_is_not_spent_on_opinions(self):
        self.configure(limits=dict(capMicros=22), stages_override={"repair": dict(capMicros=2, retainMicros=2)})
        self.verify("no_peer", proposed=True)

    def test_review_calls_include_base_plan(self):
        self.configure(stages_override={"review": dict(capMicros=100, maxCalls=3)})
        self.verify("no_peer", proposed=True)

    def test_exact_full_budget_delivers(self):
        self.configure(limits=dict(capMicros=22, maxCalls=11),
                       stages_override=dict(plan=dict(capMicros=2, maxCalls=1),
                                            consult=dict(capMicros=4, maxCalls=2),
                                            review=dict(capMicros=8, maxCalls=4, retainMicros=8)),
                       groups=[dict(key="all", capMicros=20, maxCalls=10, steps=["a", "b"]),
                               dict(key="pair", parent="all", capMicros=8, maxCalls=4,
                                    steps=["opinion_0_a", "opinion_0_b"])])
        self.verify("pending", 2)
        self.wake_to_delivery()
        with account._connection(self.root) as db:
            self.assertEqual(tuple(db.execute("SELECT count(*),sum(reserved) FROM charges").fetchone()), (11, 22))

    def test_legacy_request_without_stages_or_groups(self):
        self.configure(limits=dict(stages=None, capMicros=22, maxCalls=11))
        self.verify("pending", 2)
        self.wake_to_delivery()

    def test_legacy_call_limit_still_applies(self):
        self.configure(limits=dict(stages=None, capMicros=100, maxCalls=10))
        self.verify("no_peer", proposed=True)

    def test_actual_review_price_counts_against_opinion_group(self):
        self.configure(review_price=3, groups=[
            dict(key="base", capMicros=100, steps=["a", "b"]),
            dict(key="pair", capMicros=9, steps=["opinion_0_a", "opinion_0_b"])])
        self.verify("no_peer")

    def test_peer_must_have_independent_review(self):
        self.configure(family="sim-b")
        self.verify("no_peer")

    def add_third_route(self, seat):
        _, registry, _, rev = cfg.snapshot(self.root, mr)
        third = binding("third", "codex", "third-model")
        cfg.change(self.root, mr, rev, seat=seat, bindings=registry["seats"][seat]["bindings"] + [third])
        self.rule["families"].append([third["sourceId"], third["platform"], third["model"], "other"])

    def test_author_fallback_must_have_independent_reviewer(self):
        self.configure(fallback="sim-b")
        self.verify("no_peer")
        self.wake_to_delivery(fail_alt=True)

    def test_expensive_fallback_cannot_displace_base_work(self):
        self.configure(fallback="other", third_price=10, limits=dict(capMicros=22))
        self.verify("no_peer", proposed=True)
        self.wake_to_delivery(fail_alt=True)

    def test_full_fallback_budget_delivers_after_primary_error(self):
        self.configure(fallback="other", fourth=True, third_price=10, limits=dict(capMicros=30))
        self.verify("pending", 2)
        self.wake_to_delivery(fail_alt=True)
        with account._connection(self.root) as db:
            self.assertEqual(db.execute("SELECT reserved FROM charges WHERE stage='consult' AND step='opinion_0_b'")
                             .fetchone()[0], 10)

    def test_expensive_reviewer_fallback_counts_for_every_step(self):
        self.configure(third_price=5, limits=dict(capMicros=33))
        self.add_third_route("menxia.1")
        self.verify("no_peer", proposed=True)
        self.wake_to_delivery()

    def test_expensive_planner_fallback_before_prompt(self):
        self.configure(third_price=10, limits=dict(capMicros=21))
        self.add_third_route("muse.1")
        self.verify("no_peer")
        self.wake_to_delivery()
