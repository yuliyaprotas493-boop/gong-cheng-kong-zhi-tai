"""Offline C8 counterexamples using temporary host fixtures and simulated ACP only."""
from contextlib import contextmanager
import json
import time
from unittest.mock import patch

import autonomy
from channel_tasks import ChannelTasks, BlockedError
import engineering_artifact as artifact
import goal_planner
import goal_wakeup
import spend_account
import test_autonomy
from test_budgeted_elastic import prices
from test_decision_host import Chain
from test_goal_replan import ReplanTests
from test_goal_runner import GoalRunnerTests
from test_model_resources import ResourceTests


@contextmanager
def fixture(kind):
    case = kind()
    try:
        case.setUp()
        yield case
    finally:
        if not case.doCleanups():
            raise RuntimeError("temporary case cleanup failed")


def revision(repo, base, output):
    stale = json.loads(output)
    stale["changes"][0]["beforeSha256"] = artifact.sha(b"obsolete version")
    rejected = repo.parent / "obsolete"
    with fixture(ReplanTests) as c:
        with c.assertRaisesRegex(ValueError, "preimage mismatch"):
            artifact.materialize(repo, rejected, base, json.dumps(stale), ["total.py"],
                                 {"taskId":"offline"}, lambda:True)
        c.assertFalse(rejected.exists())
        c.output = "reviewed interface"
        c.finish_a()
        accepted = c.task("a")
        c.output = json.dumps({"steps":c.replacement()})
        proposal = c.replan()
        c.assertEqual(proposal["state"], "proposal_ready")
        c.assertEqual(c.prompts()[-1]["revisionContext"]["acceptedOutputs"][0]["output"], "reviewed interface")
        args = (c.db, c.root, c.id, 1, proposal["proposalDigest"])
        before = c.db.read_bytes()
        with patch.object(time, "time", return_value=c.contract["expiresAt"]+1):
            with c.assertRaisesRegex(BlockedError, "expired"):
                goal_planner.apply_replan(*args)
        c.assertEqual(before, c.db.read_bytes())
        # Restore the real clock and apply the still-current proposal in the test host.
        result = goal_planner.apply_replan(*args)
        c.assertEqual(result["planRevision"], 2)
        c.assertEqual(c.task("a"), accepted)
        retired = ChannelTasks(c.db).get_task(c.ids["b"])
        c.assertTrue(retired["goalStep"]["retired"])
        c.assertEqual(retired["state"], "cancelled")
        receipt = c.root / "resource-receipts" / (accepted["textExecution"]["invocation"] + ".json")
        hidden = receipt.with_suffix(".offline")
        receipt.rename(hidden)
        try:
            c.tick()
            c.assertEqual(len(c.prompts()), 2)
            c.assertNotIn("textExecution", c.task("c"))
        finally:
            hidden.rename(receipt)
        c.output = "replacement"
        c.tick()
        c.assertEqual(len(c.prompts()), 3)
        c.assertEqual(c.prompts()[-1]["goal"]["dependencies"][0]["output"], "reviewed interface")
        c.assertEqual(c.task("a"), accepted)
        return dict(expiredApprovalRejected=True, staleArtifactRejected=True, missingDependencyBlocked=True,
                    acceptedStepReused=True, unstartedStepRetired=True)


def opinions():
    with fixture(Chain) as c:
        c.spec.update(domain="商业", context="本季活动", weights=[2000,8000])
        for candidate, name, short, long, risk in zip(c.spec["candidates"], ("短期促销", "客户留存"),
                                                       (90,50), (40,80), ("折扣侵蚀毛利", "回款推迟")):
            candidate.update(name=name, short=short, long=long, failure=risk,
                             evidence=["模拟经营预测"], reopen="季度复核")
        c.begin()
        c.assertNotIn("thought", c.api("detail")["brain"])
        with patch.object(time, "time", return_value=int(time.time())+3):
            choice = "短期促销"
            c.api("decision-choice", choice=choice, once=False)
            c.api("decision-reveal")
            brain = c.api("detail")["brain"]
            c.assertIn(choice, brain["thought"]["cognition"][2]["basis"])
            rooms = brain["rooms"]
            c.assertEqual(rooms["professional"]["crossover"], "1/2")
            c.assertIsNone(rooms["professional"]["recommendation"])
            c.assertTrue(rooms["culture"]["advisory_only"])
            routes = {r["name"]:r for r in brain["thought"]["research"]}
            c.assertIn("商业研究院", routes)
            c.assertIn("玄学研究院", routes)
            c.assertIn("折扣侵蚀毛利", routes["反方研究院"]["counterexample"])
            note, = [note for note in brain["memories"] if note["source"] == "传统资料"]
            c.api("memory-withdraw", ref=note["id"], version=note["version"])
            after = c.api("detail")["brain"]
            c.assertNotIn("culture", after["rooms"])
            c.assertEqual(after["rooms"]["professional"], rooms["professional"])
            c.assertEqual(len(c.prompts()), 1)
            return dict(blindChoice=choice, counterargument=True, cultureAdvisoryOnly=True, cultureWithdrawn=True)


def competition():
    with fixture(GoalRunnerTests) as c:
        roots = [ChannelTasks(c.db).create_goal("work", dict(c.contract, requestId="job"+str(i),
                 steps=c.contract["steps"][:1])) for i in range(3)]
        doc = test_autonomy.config(c, roots, maxConcurrent=1, organization=True)
        for row, project in zip(doc["goals"], "aab"):
            row.update(autoReview=False, projectId=project)
        c.path.write_text(json.dumps(doc))
        spend_account.configure(c.root, prices(20, ("oc","oc/model",10)), expected_revision=0)
        first, second, third, idle = [goal_wakeup.cycle(c.path) for _ in range(4)]
        c.assertEqual([first["state"],second["state"]], ["action_processed"]*2)
        by_id = {row["id"]:row["projectId"] for row in doc["goals"]}
        turns = [by_id[item["goalId"]] for item in (first,second)]
        c.assertEqual(turns, ["a","b"])
        c.assertEqual(third["reason"], "budget_exhausted")
        c.assertEqual(idle["state"], "idle")
        c.assertEqual(len(c.prompts()), 2)
        c.assertEqual([client.source["id"] for client in c.clients], ["oc","oc"])
        usage = {r["id"]:spend_account.goal_usage(c.root, c.db, r["goalContract"]["contract"]) for r in roots}
        held = [int(usage[r["goalId"]]["heldMicros"]) for r in (first,second)]
        status = spend_account.status(c.root)
        c.assertEqual(held, [10,10])
        c.assertEqual(usage[third["goalId"]]["state"], "empty")
        c.assertEqual((status["heldMicros"],status["spentMicros"],status["availableMicros"]), (20,0,0))
        return dict(projectTurns=turns, heldMicros=held, poolCapMicros=status["capMicros"], thirdBlocked=True)


def reroute():
    with fixture(ResourceTests) as c:
        c.behaviors["oc"] = {"preflight":{"code":429, "data":{"retryAfterSeconds":20}}}
        c.assertEqual(c.run_job()["state"], "completed")
        c.behaviors.clear()
        for now in (119,120):
            c.now = now
            c.assertEqual(c.run_job("job"+str(now))["state"], "completed")
        route = [source for source,_ in c.prompts()]
        c.assertEqual(route, ["cx","cx","oc"])
        c.behaviors["oc"] = {"raise_after_prompt":True}
        uncertain = c.run_job("unknown")
        c.assertEqual(uncertain["state"], "needs_review")
        c.assertEqual(c.run_job("unknown"), uncertain)
        count = len(c.prompts())-len(route)
        c.assertEqual(count, 1)
    with fixture(test_autonomy.Sequential) as c:
        spend_account.configure(c.root, prices(1, ("oc","oc/model",10)), expected_revision=0)
        result = autonomy.run(c.path)
        reason = result["last"][c.id]["reason"]
        c.assertEqual(reason, "budget_exhausted")
        c.assertEqual((result["cycles"],result["progress"],len(c.prompts())), (2,0,0))
        return dict(modelRoute=route, unknownPromptCount=count, noProgressCycles=result["cycles"], budgetStop=reason)
