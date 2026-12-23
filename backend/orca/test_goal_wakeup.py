import fcntl
import json
import os
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import goal_wakeup as gw


class WakeupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'goal-autorun.json'
        self.config = {'version': 1, 'db': str(self.root/'tasks.json'), 'dataDir': str(self.root/'data'),
                       'goals': [dict(id=i, authorizationDigest='a'*64, autoReview=False, repairLimit=0) for i in ('a','b')]}
        self.write()
        self.now = 1000
        self.calls = []

    def write(self):
        self.path.write_text(json.dumps(self.config))

    def advance(self, config, row):
        self.calls.append(row['id'])
        return {'actions': [{'state':'waiting'}]}

    def cycle(self, inspect=lambda *_:'ready', advance=None):
        return gw.cycle(self.path, inspect=inspect, advance=advance or self.advance, clock=lambda:self.now)

    def test_inspection_memory_pressure_is_visible_and_retries_without_claim(self):
        self.config["goals"] = self.config["goals"][:1]
        self.write()
        def unavailable(*_):
            raise MemoryError
        result = self.cycle(inspect=unavailable)
        self.assertEqual(result, {"state": "resource_waiting", "goalId": "a",
                                  "reason": "memory_pressure", "retryAt": self.now + 1})
        self.assertEqual(self.cycle()["state"], "idle")
        self.assertEqual(self.calls, [])
        self.now += 2
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.calls, ["a"])

    def test_memory_failure_at_recheck_differs_from_uncertain_execution(self):
        self.config["goals"] = self.config["goals"][:1]
        self.write()
        checks = iter(["ready", None])
        def inspect(*_):
            if next(checks) is None:
                raise MemoryError
            return "ready"
        result = self.cycle(inspect=inspect)
        self.assertEqual((result["state"], result["reason"]), ("resource_waiting", "memory_pressure"))
        self.assertEqual(self.calls, [])
        def interrupted(*_):
            raise MemoryError
        self.now += 2
        self.assertEqual(self.cycle(advance=interrupted)["state"], "execution_error")

    def test_delegation_cannot_be_relabelled_as_engineering_delivery(self):
        import test_delegated_goal
        host = test_delegated_goal.Mandate()
        self.addCleanup(host.doCleanups)
        host.setUp()
        host.commission()
        config = gw.read_config(host.path)
        row = config["goals"][0]
        row.pop("delegation")
        row["engineering"] = dict(taskId="task", planDigest=row.pop("approvedPlan"), baseCommit="c"*40,
                                  repo=str(host.root), destination=str(host.root / "out"), allowedPaths=["a.py"])
        host.path.write_text(json.dumps(config))
        with patch("goal_engineering.pending_tasks") as pending:
            result = gw.advance_goal(config, row, config_path=host.path)
            pending.assert_not_called()
            self.assertEqual(result["actions"][0]["state"], "requires_recheck")

    def test_project_rotation_from_host_config_in_normal_cycle(self):
        self.config["organization"] = True
        goals = self.config["goals"]
        goals.append(dict(goals[0], id="c", projectId="other", acceptedCostMicros=50))
        for row in goals[:2]:
            row.update(projectId="shared")
        self.write()
        self.assertEqual([self.cycle()["goalId"] for _ in range(4)], ["a", "c", "b", "c"])

    def test_malformed_organization_policy_refused(self):
        for field, value in (("organization", 1), ("acceptedCostMicros", -1), ("projectId", "")):
            obj = self.config if field == "organization" else self.config["goals"][0]
            obj[field] = value
            self.write()
            with self.assertRaises(ValueError):
                self.cycle()
            del obj[field]
        self.assertFalse(self.calls)

    def test_fairness_survives_new_cycles(self):
        self.assertEqual(self.cycle()['goalId'],'a')
        self.now += 30
        self.assertEqual(self.cycle()['goalId'],'b')
        self.now += 30
        self.assertEqual(self.cycle()['goalId'],'a')
        self.assertEqual(self.calls,['a','b','a'])

    def test_paused_and_unenrolled_never_dispatched(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        self.assertEqual(self.cycle(inspect=lambda *_:'paused')['state'],'idle')
        self.assertEqual(self.calls,[])

    def test_waiting_head_does_not_block_other(self):
        self.assertEqual(self.cycle(inspect=lambda c,r:'waiting' if r['id']=='a' else 'ready')['goalId'],'b')
        self.assertEqual(self.calls,['b'])

    def test_backoff_durable(self):
        def broken(*_): raise RuntimeError('private detail')
        self.assertEqual(self.cycle(advance=broken)['state'],'execution_error')
        self.now += 1
        self.assertEqual(self.cycle()['goalId'],'b')
        self.assertEqual(self.calls,['b'])

    def test_config_change_during_inspection(self):
        def inspect(*_):
            self.config['goals']=[]
            self.write()
            return 'ready'
        self.assertEqual(self.cycle(inspect=inspect)['state'],'configuration_changed')
        self.assertEqual(self.calls,[])

    def test_invalid_policy_never_dispatches(self):
        self.config['goals'][0]['repairLimit']=4
        self.write()
        with self.assertRaises(ValueError): self.cycle()
        self.assertEqual(self.calls,[])

    def test_attachment_configuration_is_bound_to_private_artifact_root(self):
        outside = self.root / 'report.pdf'
        self.config['goals'][0]['attachments'] = {'report.pdf': {
            'step': 'a', 'path': str(outside), 'sha256': 'b' * 64,
            'outputDigest': 'c' * 64}}
        self.write()
        with self.assertRaisesRegex(ValueError, 'trusted artifact root'):
            gw.read_config(self.path)

        import seat_files
        inside = seat_files.artifact_root(self.config['dataDir']) / 'report.pdf'
        self.config['goals'][0]['attachments']['report.pdf']['path'] = str(inside)
        self.write()
        self.assertEqual(gw.read_config(self.path), self.config)

    def test_manual_repair_limit_is_valid_when_auto_review_is_off(self):
        self.config['goals'][0]['repairLimit']=1
        self.write()
        self.assertEqual(gw.read_config(self.path)['goals'][0]['repairLimit'], 1)

    def test_busy_worker_fenced_by_os_lock(self):
        with open(str(self.path)+'.worker.lock','a+') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assertEqual(self.cycle(),{'state':'busy'})
        self.assertEqual(self.calls,[])

    def test_corrupt_state_not_replaced(self):
        state=Path(str(self.path)+'.state.json')
        state.write_text('broken')
        with self.assertRaises(Exception): self.cycle()
        self.assertEqual(state.read_text(),'broken')
        self.assertEqual(self.calls,[])

    def test_digest_tracks_authorization_not_plan_steps(self):
        root={'id':'a','channel_id':'c','goalContract':{'version':1,'contract':{'objective':'original','steps':[1]}}}
        a=gw.authorization_digest(self.config['db'],root)
        root['goalContract']['contract']['steps']=[2]
        self.assertEqual(gw.authorization_digest(self.config['db'],root),a)
        root['goalContract']['contract']['objective']='other'
        self.assertNotEqual(gw.authorization_digest(self.config['db'],root),a)

    def test_watchdog_default_disabled_and_running_child_not_duplicated(self):
        with patch.object(gw,'_child',None), patch.dict(os.environ,{},clear=True), patch.object(gw.subprocess,'Popen') as popen:
            self.assertEqual(gw.wake_from_watchdog(),'disabled')
            popen.assert_not_called()
            os.environ['CONSOLE_GOAL_AUTORUN_CONFIG']=str(self.path)
            popen.return_value.poll.return_value=None
            self.assertEqual(gw.wake_from_watchdog(),'worker_spawned')
            self.assertEqual(gw.wake_from_watchdog(),'worker_running')
            popen.assert_called_once()

    def test_real_child_process_obeys_parent_lock(self):
        with open(str(self.path)+'.worker.lock','a+') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            child=subprocess.run([sys.executable,gw.__file__,'cycle',str(self.path)],capture_output=True,text=True,timeout=5)
            self.assertEqual(child.returncode,0,child.stderr)
            self.assertEqual(json.loads(child.stdout),{'state':'busy'})

    def test_real_child_process_empty_allowlist(self):
        self.config['goals']=[]
        self.write()
        child=subprocess.run([sys.executable,gw.__file__,'cycle',str(self.path)],capture_output=True,text=True,timeout=5)
        self.assertEqual(child.returncode,0,child.stderr)
        self.assertEqual(json.loads(child.stdout),{'state':'idle'})

    def test_idle_without_change_does_not_write_again(self):
        self.cycle(inspect=lambda *_:'waiting')
        p=Path(str(self.path)+'.state.json')
        old=p.stat().st_mtime_ns
        self.now += 1
        self.cycle(inspect=lambda *_:self.fail('backoff not respected'))
        self.assertEqual(p.stat().st_mtime_ns,old)


if __name__ == '__main__': unittest.main()
