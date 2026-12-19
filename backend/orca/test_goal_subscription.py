"""End-to-end goal routing policy: actual ledger + protocol substitute only."""
import datetime
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import goal_planner as gp
import goal_runner as gr
import goal_wakeup as gw
import model_resources as mr
import resource_config as cfg
import task_text as tt
from channel_tasks import ChannelTasks, BlockedError
from test_model_resources import Fake, policy, binding
import test_goal_planner as fixture


def mapped(source, adapter, pool, model, provider, funding="subscription"):
    return {**policy(source, adapter, pool, model, funding), "quotaProvider": provider}


class SubscriptionGoal(unittest.TestCase):
    setUp = fixture.GoalPlannerTests.setUp

    def setup_routes(self):
        sources = [
            mapped("planner", "opencode", "planner-pool", "go/model", "opencode-go"),
            mapped("free", "gemini", "free-pool", "free-model", "kimi", "free"),
            mapped("worker", "mcode", "worker-pool", "minimax/MiniMax-M1", "minimax"),
            mapped("reviewer", "qoder-cn", "review-pool", "review-model", "qoder-cn"),
        ]
        rev = cfg.snapshot(self.root,mr)[3]
        for seat in ("muse.1","bing.1","li_ritual.1"):
            rev = cfg.change(self.root,mr,rev,seat=seat,bindings=[], emergency_revoke=True)
        rev = cfg.change(self.root, mr, rev, sources={"version":1,"sources":sources})
        for seat, routes in (
            ("muse.1",[binding("planner","opencode","go/model")]),
            ("bing.1",[binding("free","gemini","free-model"),binding("worker","mcode","minimax/MiniMax-M1")]),
            ("li_ritual.1",[binding("worker","mcode","minimax/MiniMax-M1")]),
            ("menxia.1",[binding("reviewer","qoder-cn","review-model")]),
        ):
            rev = cfg.change(self.root,mr,rev,seat=seat,bindings=routes)
        self.write_quota()

    def write_quota(self, *, worker_remaining=80):
        mr.atomic_json(self.root/"quota-live.json", {"fetched_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "providers":[
                {"provider":"opencode-go","ok":True,"lanes":[{"window":"weekly","used_pct":10}]},
                {"provider":"kimi","ok":True,"lanes":[{"window":"limit_7d","used_ratio":1.0}]},
                {"provider":"minimax","ok":True,"lanes":[{"model":"minimax/MiniMax-M1","remain_week_pct":worker_remaining,"remain_5h_pct":worker_remaining}]},
                {"provider":"qoder-cn","ok":True,"lanes":[{"window":"credits","total":100,"used":10,"remaining":90}]},
            ]})

    def factory2(self, source, cwd):
        client=Fake(source)
        self.clients.append(client)
        original=client.call
        def call(method, params, timeout):
            reply=original(method,params,timeout)
            if method=="session/prompt":
                if source["id"]=="planner":
                    client.text_parts=[json.dumps({"steps":self.steps})]
                elif source["id"]=="reviewer":
                    client.text_parts=[json.dumps({"decision":"approve","evidence":"synthetic exact artifact review","conditions":[]})]
                else:
                    client.text_parts=["actual test reply"]
            return reply
        client.call=call
        return client

    def sent(self):
        return [c.source["id"] for c in self.clients for method,_ in c.calls if method=="session/prompt"]

    def test_free_default_never_enables_subscription_planner(self):
        self.setup_routes()
        r=gp.plan(self.db,self.root,"work",self.envelope,factory=self.factory2)
        self.assertEqual(r["reason"],"planner_unconfigured")
        self.assertEqual(self.sent(),[])

    def test_opt_in_plan_fallback_review_and_dependency_continue(self):
        self.setup_routes()
        self.envelope["allowSubscription"]=True
        proposed=gp.plan(self.db,self.root,"work",self.envelope,factory=self.factory2)
        self.assertEqual(proposed["state"],"proposal_ready")
        report=gp.apply(self.db,self.root,self.envelope["requestId"],proposed["proposalDigest"])
        gid=report["goalId"]
        root=ChannelTasks(self.db).get_task(gid)
        self.assertTrue(root["goalContract"]["contract"]["allowSubscription"])
        self.assertEqual(self.sent(),["planner"])
        # Same goal, same task ledger, same identity; no model for depleted primary.
        for _ in range(8):
            report=gr.tick(self.db,self.root,gid,factory=self.factory2,auto_review=True)
            if report["phase"]=="waiting_user_acceptance":
                break
        self.assertEqual(report["phase"],"waiting_user_acceptance")
        self.assertEqual(self.sent(),["planner","worker","reviewer","worker","reviewer"])
        self.assertEqual(report["dispatchCount"],2)
        self.assertNotEqual(ChannelTasks(self.db).get_task(gid)["state"],"completed")

    def test_exhausted_quota_does_not_consume_goal_dispatch_and_refresh_resumes(self):
        self.setup_routes()
        self.envelope["allowSubscription"]=True
        prop=gp.plan(self.db,self.root,"work",self.envelope,factory=self.factory2)
        result=gp.apply(self.db,self.root,self.envelope["requestId"],prop["proposalDigest"])
        gid=result["goalId"]
        self.write_quota(worker_remaining=0)
        report=gr.tick(self.db,self.root,gid,factory=self.factory2)
        self.assertEqual(report["actions"][0]["state"],"resource_waiting")
        self.assertFalse(report["actions"][0]["claimIssued"])
        self.assertEqual(report["dispatchCount"],0)
        self.assertEqual(self.sent(),["planner"])
        self.write_quota(worker_remaining=80)
        self.assertEqual(gr.tick(self.db,self.root,gid,factory=self.factory2)["dispatchCount"],1)
        self.assertEqual(self.sent(),["planner","worker"])

    def test_watchdog_revisits_same_goal_after_quota_refresh(self):
        from unittest.mock import patch
        self.setup_routes()
        self.envelope["allowSubscription"]=True
        prop=gp.plan(self.db,self.root,"work",self.envelope,factory=self.factory2)
        path=self.root/"autorun.json"
        path.write_text(json.dumps({"version":1,"db":str(self.db),"dataDir":str(self.root),"goals":[]}))
        activation=gw.activate_plan(path,self.envelope["requestId"],prop["proposalDigest"],auto_review=True)
        gid=activation["goalId"]
        self.assertEqual(activation["state"],"enrolled")
        self.write_quota(worker_remaining=0)
        tick=gr.tick
        with patch.object(gr,"tick",side_effect=lambda *a,**kw:tick(*a,**kw,factory=self.factory2)):
            self.assertEqual(gw.cycle(path)["state"],"resource_waiting")
            self.assertEqual(gw.cycle(path)["state"],"idle")
            self.assertEqual(gr.status(self.db,gid)["dispatchCount"],0)
            self.assertEqual(self.sent(),["planner"])
            self.write_quota(worker_remaining=80)
            self.assertEqual(gw.cycle(path)["state"],"action_processed")
            self.assertEqual(gr.status(self.db,gid)["dispatchCount"],1)
            self.assertEqual(self.sent(),["planner","worker"])

    def test_mapping_and_metered_never_granted_by_goal_flag(self):
        raw, registry, index, rev = cfg.snapshot(self.root,mr)
        for funding in ("metered","subscription"):
            source=policy("blocked","codex","blocked","m",funding)
            mr_index=mr.source_index({"version":1,"sources":[source]})
            self.assertFalse(mr.goal_funding_allowed(mr_index["blocked"], True))
        # Models cannot inject a funding field into a proposal.
        record={"envelope":self.envelope,"eligible":{"bing.1":["research"]}}
        with self.assertRaises(ValueError):
            gp.parse_plan(json.dumps({"steps":self.steps,"allowSubscription":True}),record)
        with self.assertRaises(ValueError):
            gp.validate_request({**self.envelope,"allowSubscription":"yes"})

    def test_mcode_illegal_model_prefix_rejected(self):
        # ADAPTER_MODEL_PREFIX 强校验：mcode 只许 minimax/MiniMax- 前缀、
        # agy 只许 gemini- 前缀，非法前缀在 source 注册期即 ValueError 拒，
        # 不进路由。纯前缀/空后缀/前导尾随及内部空白同样拒（startswith
        # 单独会放行 "minimax/MiniMax-"、"minimax/MiniMax-M1 " 等无真模型名）。
        bad_models = [
            ("mcode", "model-m"),
            ("mcode", "minimax/"),
            ("mcode", "minimax/MiniMax-"),
            ("mcode", "minimax/MiniMax- "),
            ("mcode", "minimax/MiniMax-M1 "),
            ("mcode", " minimax/MiniMax-M1"),
            ("mcode", "minimax/MiniMax-M 1"),
            ("mcode", "minimax/MiniMax-M1\t"),
            ("agy", "gemini-"),
            ("agy", "gemini- "),
            ("agy", "gemini-3.5-flash-lite "),
            ("agy", " gemini-3.5-flash-lite"),
            ("agy", "gemini-3.5 flash-lite"),
            ("agy", "claude-sonnet"),
        ]
        for adapter, model in bad_models:
            with self.subTest(adapter=adapter, model=model):
                bad = policy("bad", adapter, "bad-pool", model)
                with self.assertRaises(ValueError):
                    mr.source_index({"version": 1, "sources": [bad]})
        # 合法模型不误拒（硬化不改变既有通过行为）。
        for adapter, model in [("mcode", "minimax/MiniMax-M1"),
                               ("mcode", "minimax/MiniMax-M2.1"),
                               ("agy", "gemini-3.5-flash-lite"),
                               ("agy", "gemini-4-neon")]:
            with self.subTest(adapter=adapter, model=model):
                index = mr.source_index({"version": 1, "sources": [
                    policy("ok", adapter, "ok-pool", model)]})
                self.assertIn(model, index["ok"]["models"])

    def test_explicit_goal_flag_cannot_be_bypassed_by_direct_task_call(self):
        self.setup_routes()
        self.envelope["allowSubscription"]=True
        rec=gp.plan(self.db,self.root,"work",self.envelope,factory=self.factory2)
        report=gp.apply(self.db,self.root,self.envelope["requestId"],rec["proposalDigest"])
        gid=report["goalId"]
        tid=ChannelTasks(self.db).get_task(gid)["goalContract"]["stepIds"]["a"]
        task=ChannelTasks(self.db).get_task(tid)
        with self.assertRaises(BlockedError):
            tt.run_task(self.db,self.root,tid,seat="bing.1",action="research",effort="min",
                        expected_revision=task["revision"],allow_subscription=False,factory=self.factory2)
        self.assertEqual(self.sent(),["planner"])


class MixedFallback(unittest.TestCase):
    setUp = fixture.GoalPlannerTests.setUp

    def test_mapped_quota_failure_falls_back_to_unmapped_free(self):
        sources = [mapped("sub", "mcode", "s-pool", "minimax/MiniMax-M2", "minimax"),
                   policy("free", "gemini", "f-pool", "free-model")]
        rev = cfg.snapshot(self.root,mr)[3]
        for seat in ("muse.1","bing.1","li_ritual.1"):
            rev = cfg.change(self.root,mr,rev,seat=seat,bindings=[],emergency_revoke=True)
        rev = cfg.change(self.root,mr,rev,sources={"version":1,"sources":sources})
        routes = [binding("sub","mcode","minimax/MiniMax-M2"),binding("free","gemini","free-model")]
        cfg.change(self.root,mr,rev,seat="bing.1",bindings=routes)
        _, registry, index, _ = cfg.snapshot(self.root,mr)
        self.assertIsNone(mr.goal_quota_wait(self.root,index,routes,True))
        sent=[]
        def factory(source, cwd):
            sent.append(source["id"])
            return Fake(source)
        result=mr.run_bound(self.root,index,routes,"mixed-free","task",seat="bing.1",
                            action="research",allow_subscription=True,factory=factory)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(sent,["free"])
        self.assertEqual(result["attempts"][-1]["sourceId"],"free")

    def test_mixed_routes_never_retry_after_prompt_uncertainty(self):
        sources = [mapped("primary", "mcode", "s-pool", "minimax/MiniMax-M2", "minimax", "free"),
                   policy("backup", "gemini", "f-pool", "free-model")]
        index = mr.source_index({"version":1,"sources":sources})
        routes = [binding("primary","mcode","minimax/MiniMax-M2"),binding("backup","gemini","free-model")]
        mr.atomic_json(self.root/"quota-live.json", {"fetched_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "providers":[{"id":"minimax","models":[{"id":"minimax/MiniMax-M2","remainingPercent":80}]}]})
        # Bypass quota reader only to isolate the post-send crash fence.
        from unittest.mock import patch
        sent=[]
        def factory(source,cwd):
            sent.append(source["id"])
            return Fake(source, {"raise_after_prompt":True})
        with patch.object(mr.qe,"route_evidence",return_value={"status":"quota_ok"}):
            result=mr.run_bound(self.root,index,routes,"mixed-uncertain","task",seat="bing.1",
                                action="research",factory=factory)
        self.assertEqual(result["state"],"needs_review")
        self.assertEqual(sent,["primary"])
