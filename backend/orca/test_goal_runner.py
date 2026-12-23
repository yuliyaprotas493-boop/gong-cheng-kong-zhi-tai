import copy
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import goal_runner as gr
import model_resources as mr
import resource_config as cfg
import task_text as tt
from channel_tasks import ChannelTasks, BlockedError, RevisionConflictError, ValidationError
from task_state_machine import TaskStateMachine, ChannelTaskBridge
from test_model_resources import Fake, policy, binding


class GoalRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "channel-tasks.json"
        store = ChannelTasks(self.db)
        store.create_channel("research", "muse.1", instructions="current brief", members=["bing.1", "li_ritual.1"], channel_id="work")
        self.contract = {"requestId": "root-1", "authorizationRef": "test-user-message", "originalInput": "  用户原话\n保留换行  ",
                         "objective": "完成研究与交付说明", "boundaries": "只读文本；不部署", "acceptance": "逐项核对报告",
                         "expiresAt": time.time()+3600, "maxDispatches": 8, "retryDelaySec": 30,
                         "steps": [{"key": "a", "seat": "bing.1", "action": "research", "instruction": "研究 A", "effort": "min", "dependsOn": []},
                                   {"key": "b", "seat": "li_ritual.1", "action": "document", "instruction": "根据 A 写说明", "effort": "min", "dependsOn": ["a"]}]}
        sources = {"version":1, "sources":[policy("oc", "opencode", "pool", "oc/model")]}
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=sources)
        self.routes = [binding("oc", "opencode", "oc/model")]
        rev = cfg.change(self.root, mr, rev, seat="bing.1", bindings=self.routes)
        cfg.change(self.root, mr, rev, seat="li_ritual.1", bindings=self.routes)
        self.clients = []
        self.behavior = {}
        self.hook = None

    def create(self):
        row = ChannelTasks(self.db).create_goal("work", self.contract)
        self.id = row["id"]
        self.ids = row["goalContract"]["stepIds"]
        return row

    def factory(self, source, cwd):
        client = Fake(source, self.behavior)
        self.clients.append(client)
        original = client.call
        def call(method, params, timeout):
            if self.hook:
                self.hook(method, params)
            return original(method, params, timeout)
        client.call = call
        return client

    def prompts(self):
        return [json.loads(p["prompt"][0]["text"]) for c in self.clients for m,p in c.calls if m == "session/prompt"]

    def task(self, key):
        return ChannelTasks(self.db).get_task(self.ids[key])

    def tick(self, **kwargs):
        return gr.tick(self.db, self.root, self.id, factory=self.factory, **kwargs)

    def approve(self, key):
        row = self.task(key)
        return tt.review_task(self.db, self.root, row["id"], reviewer="menxia.1", output_digest=row["textExecution"]["outputDigest"],
                              approved=True, evidence="offline test attestation", expected_revision=row["revision"])

    def test_goal_dag_and_explicit_user_acceptance(self):
        root = self.create()
        self.assertEqual(root["goalContract"]["contract"]["originalInput"], self.contract["originalInput"])
        self.assertEqual(self.tick()["actions"][0]["taskId"], self.ids["a"])
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(self.prompts()[0]["goal"]["originalInput"], self.contract["originalInput"])
        self.assertEqual(self.prompts()[0]["goal"]["boundaries"], self.contract["boundaries"])
        self.assertEqual(self.tick()["actions"], [])
        with self.assertRaises(BlockedError):
            ChannelTasks(self.db).accept_goal(self.id, expected_revision=gr.status(self.db,self.id)["revision"], evidence="premature")
        self.approve("a")
        self.tick()
        self.assertEqual(self.task("a")["state"], "completed")
        self.assertEqual(len(self.prompts()), 2)
        self.assertEqual(self.prompts()[1]["goal"]["dependencies"], [{"taskId":self.ids["a"], "instruction":"研究 A", "output":"reply"}])
        self.approve("b")
        self.assertEqual(self.tick()["phase"], "waiting_user_acceptance")
        current = gr.status(self.db,self.id)
        self.assertEqual(current["dispatchCount"], 2)
        with patch.object(time, "time", return_value=current["expiresAt"]):
            self.assertEqual(gr.status(self.db, self.id)["phase"], "deadline_reached")
            with self.assertRaises(BlockedError):
                ChannelTasks(self.db).accept_goal(self.id, expected_revision=current["revision"], evidence="too late")
        self.assertNotEqual(ChannelTasks(self.db).get_task(self.id)["state"], "completed")
        ChannelTasks(self.db).accept_goal(self.id, expected_revision=current["revision"], evidence="explicit user acceptance test")
        self.assertEqual(gr.status(self.db,self.id)["phase"], "user_accepted")
        with patch.object(time, "time", return_value=current["expiresAt"]):
            self.assertEqual(gr.status(self.db, self.id)["phase"], "user_accepted")
        self.assertEqual(self.tick()["actions"], [])

    def test_invalid_plan_does_not_write_tasks(self):
        for change in (lambda c:c["steps"][0].update(dependsOn=["b"]), lambda c:c["steps"][1].update(dependsOn=["missing"]),
                       lambda c:c["steps"][0].update(action="deploy"), lambda c:c.update(maxDispatches=True),
                       lambda c:c.update(expiresAt=time.time()-1), lambda c:c["steps"][0].update(seat="gong.1",action="research")):
            contract = copy.deepcopy(self.contract)
            change(contract)
            with self.assertRaises((ValueError, ValidationError)):
                ChannelTasks(self.db).create_goal("work",contract)
            self.assertEqual(ChannelTasks(self.db).list_tasks(), [])

    def test_request_replay_and_conflicting_contract(self):
        row = self.create()
        self.assertEqual(self.create(), row)
        self.assertEqual(len(ChannelTasks(self.db).list_tasks()), 3)
        self.contract["objective"] = "changed"
        with self.assertRaises(RevisionConflictError):
            self.create()

    def test_old_queue_and_direct_start_cannot_take_goal(self):
        self.create()
        store = ChannelTasks(self.db)
        for tid in (self.id, *self.ids.values()):
            with self.assertRaises(BlockedError):
                store.start(tid)
        with self.assertRaises(BlockedError):
            store.delegate(self.id, "bing.1", "not authorized")
        with self.assertRaises(BlockedError):
            store.reassign(self.id, "bing.1")
        ordinary = store.post_message("work", "@bing.1 unrelated task")
        bridge = ChannelTaskBridge(ChannelTasks(self.db), TaskStateMachine(self.root/"task-state.json"))
        self.assertEqual(bridge.claim_next("worker")["id"],ordinary["id"])
        self.assertIsNone(bridge.claim_next("worker"))

    def test_direct_run_checks_dependencies_and_route_policy(self):
        self.create()
        for key,kw in (("b",{"seat":"li_ritual.1","action":"document"}), ("a",{"seat":"bing.1","action":"research","effort":"max"}),
                       ("a",{"seat":"bing.1","action":"research","allow_subscription":True})):
            row = self.task(key)
            with self.assertRaises(BlockedError):
                tt.run_task(self.db,self.root,row["id"],expected_revision=row["revision"],factory=self.factory,**kw)
        self.assertEqual(self.clients,[])
        self.assertEqual(gr.status(self.db,self.id)["dispatchCount"],0)

    def test_blocked_step_does_not_stop_other_ready_step(self):
        self.contract["steps"][1]["dependsOn"] = []
        self.create()
        ChannelTasks(self.db).add_attention("approval","a",task_id=self.ids["a"])
        self.assertEqual([a["taskId"] for a in self.tick()["actions"]],[self.ids["b"]])
        self.assertEqual(len(self.prompts()),1)

    def test_pause_root_prevents_launch_and_can_resume(self):
        self.create()
        ChannelTasks(self.db).pause(self.id)
        self.assertEqual(self.tick()["phase"],"paused")
        self.assertEqual(self.clients,[])
        ChannelTasks(self.db).resume(self.id)
        self.assertEqual(len(self.tick()["actions"]),1)

    def test_pause_during_preflight_blocks_prompt(self):
        self.create()
        def hook(method,params):
            if method == "session/new":
                ChannelTasks(self.db).pause(self.id)
        self.hook = hook
        result = self.tick()
        self.assertEqual(result["phase"],"paused")
        self.assertEqual(self.prompts(),[])

    def test_resource_backoff_and_stable_invocation(self):
        self.create()
        self.behavior = {"preflight":{"code":429}}
        self.tick()
        run = self.task("a")["textExecution"]
        self.assertEqual(run["status"],"resource_waiting")
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.clients),1)
        self.behavior = {}
        for p in (self.root/"resource-pools").glob("*.json"):
            p.unlink()
        with patch("time.time",return_value=run["retryAfter"]+1):
            self.tick()
        self.assertEqual(self.task("a")["textExecution"]["invocation"],run["invocation"])
        self.assertEqual(len(self.prompts()),1)

    def test_dispatch_cap_and_deadline_prevent_new_calls(self):
        self.contract["maxDispatches"] = 2
        self.contract["steps"][1]["dependsOn"] = []
        self.create()
        self.behavior = {"preflight":{"code":429}}
        self.tick()
        count = gr.status(self.db,self.id)["dispatchCount"]
        self.assertEqual(count,2)
        with patch("time.time",return_value=time.time()+100):
            self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.clients),1)
        with patch("time.time",return_value=self.contract["expiresAt"]+1):
            self.assertEqual(self.tick()["phase"],"deadline_reached")
        self.assertEqual(self.prompts(),[])

    def test_changed_channel_brief_invalidates_new_work_and_acceptance(self):
        self.create()
        self.tick()
        self.approve("a")
        ChannelTasks(self.db).update_channel("work",instructions="different scope")
        result = self.tick()
        self.assertEqual(result["actions"][0]["state"],"requires_recheck")
        self.assertEqual(len(self.prompts()),1)
        with self.assertRaises((BlockedError,ValueError)):
            ChannelTasks(self.db).accept_goal(self.id,expected_revision=gr.status(self.db,self.id)["revision"],evidence="not enough")

    def test_no_automatic_replay_after_uncertain_prompt(self):
        self.create()
        self.behavior = {"raise_after_prompt":True}
        self.tick()
        self.assertEqual(self.task("a")["textExecution"]["status"],"reconciliation_required")
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.prompts()),1)

    def test_cancelled_child_does_not_count_as_acceptance(self):
        self.create()
        ChannelTasks(self.db).cancel(self.ids["a"])
        self.assertEqual(self.tick()["actions"],[])
        with self.assertRaises(BlockedError):
            ChannelTasks(self.db).accept_goal(self.id,expected_revision=gr.status(self.db,self.id)["revision"],evidence="not enough")

    def test_active_run_cancellation_check_reads_durable_branch_state(self):
        self.create()
        observed = {}
        def fake_run_bound(*args, **kwargs):
            observed["before"] = kwargs["cancel_check"]()
            self.assertTrue(kwargs["before_prompt"]())
            ChannelTasks(self.db).cancel(self.id)
            observed["after"] = kwargs["cancel_check"]()
            return {"invocation": self.task("a")["textExecution"]["invocation"],
                    "seat": "bing.1", "state": "needs_review", "attempts": []}
        with patch("task_text.mr.run_bound", side_effect=fake_run_bound):
            self.tick()
        self.assertFalse(observed["before"])
        self.assertTrue(observed["after"])
        self.assertEqual(self.task("a")["state"], "cancelled")

    def test_cli_create_status_tick_real_local_entry_no_model(self):
        for seat in ("bing.1","li_ritual.1"):
            cfg.change(self.root,mr,cfg.snapshot(self.root,mr)[3],seat=seat,bindings=[], emergency_revoke=True)
        input_file = self.root/"goal.json"
        input_file.write_text(json.dumps(self.contract))
        def cli(*args):
            p = subprocess.run([sys.executable,gr.__file__,"--db",str(self.db),"--data-dir",str(self.root),*args],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            return json.loads(p.stdout)
        row=cli("create","--channel","work","--input",str(input_file))
        row=cli("tick",row["goalId"])
        self.assertEqual(row["dispatchCount"],0)
        self.assertFalse(row["actions"][0]["claimIssued"])
        self.assertEqual(row["actions"][0]["reason"],"no_authorized_route")
        self.assertEqual(cli("status",row["goalId"])["phase"],"ready")


if __name__ == "__main__":
    unittest.main()
