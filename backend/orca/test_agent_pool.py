import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import model_resources as mr
import resource_config as cfg
from test_model_resources import policy, binding, Fake


class AgentPoolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sources = {"version": 1, "sources": [policy("oc", "opencode", "pool", "oc/model"), policy("cx", "codex", "pool2", "cx-model")]}
        self.routes = [binding("oc", "opencode", "oc/model"), binding("cx", "codex", "cx-model")]
        self.rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=self.sources)
        self.index = cfg.snapshot(self.root, mr)[2]
        self.clients = []

    def factory(self, source, cwd):
        c = Fake(source, {"preflight": {"code": 429}} if source["id"] == "oc" else {})
        self.clients.append(c)
        return c

    def run_agent(self, invocation="job", agent="worker-a", task="task-1", limit=2, seat="muse.1", action="delegate"):
        return mr.run_bound(self.root, self.index, self.routes, invocation, "original", seat=seat, action=action,
                            temporary={"agent": agent, "task": task}, capacity=limit, factory=self.factory)

    def test_pool_configuration_does_not_expand_roster(self):
        self.assertEqual(cfg.snapshot(self.root, mr)[1]["agentPool"], {"maxConcurrent": 0, "bindings": []})
        pool = {"maxConcurrent": 20, "bindings": self.routes}
        self.rev = cfg.change(self.root, mr, self.rev, agent_pool=pool)
        reg = cfg.snapshot(self.root, mr)[1]
        self.assertEqual(reg["agentPool"], pool)
        self.assertEqual(len(reg["seats"]), 14)
        self.assertEqual(cfg.status(self.root, mr)["agentPool"]["maxConcurrent"], 20)
        with self.assertRaises(ValueError):
            cfg.change(self.root, mr, self.rev, sources={"version": 1, "sources": []})

    def test_invalid_pool_rejected(self):
        for pool in [{"maxConcurrent": 51, "bindings": []}, {"maxConcurrent": True, "bindings": []},
                     {"maxConcurrent": 2, "bindings": [{**self.routes[0], "maxEffort": "invalid"}]}]:
            with self.assertRaises(ValueError):
                cfg.change(self.root, mr, self.rev, agent_pool=pool)
        self.assertEqual(cfg.snapshot(self.root, mr)[3], self.rev)

    def test_temporary_call_uses_same_fallback_and_receipt(self):
        r = self.run_agent()
        self.assertEqual(r["state"], "completed")
        self.assertEqual(r["temporary"], {"agent": "worker-a", "task": "task-1"})
        self.assertEqual([a["sourceId"] for a in r["attempts"]], ["oc", "cx"])
        self.assertEqual(self.run_agent(limit=0), r)
        self.assertEqual(len(self.clients), 2)
        with self.assertRaises(ValueError):
            self.run_agent(task="another-task")

    def test_capacity_and_duplicate_agent_guard(self):
        with mr.agent_capacity(self.root, "worker-a", 2) as first:
            self.assertTrue(first)
            self.assertEqual(self.run_agent()["waitingReason"], "agent_capacity")
            with mr.agent_capacity(self.root, "worker-b", 2) as second:
                self.assertTrue(second)
                self.assertEqual(self.run_agent("other", "worker-c")["waitingReason"], "agent_capacity")
                self.assertEqual(self.clients, [])
        self.assertEqual(self.run_agent()["state"], "completed")

    def test_lowered_capacity_counts_slots_above_new_limit(self):
        with mr.agent_capacity(self.root, "a", 2):
            with mr.agent_capacity(self.root, "b", 2):
                with mr.agent_capacity(self.root, "c", 1) as allowed:
                    self.assertFalse(allowed)

    def test_invalid_delegation_never_launches(self):
        for seat, action, agent in [("bing.1", "research", "ok"), ("muse.1", "delegate", "../bad")]:
            with self.assertRaises(ValueError):
                self.run_agent(agent=agent, seat=seat, action=action)
        self.assertEqual(self.clients, [])

    def test_bad_pool_state_does_not_block_other_source(self):
        path = self.root / "resource-pools/pool.json"
        path.parent.mkdir()
        path.write_text("not json")
        r = self.run_agent()
        self.assertEqual(r["state"], "completed")
        self.assertEqual([a["sourceId"] for a in r["attempts"]], ["cx"])

    def test_cli_disabled_pool_waits_without_model(self):
        input_file = self.root / "input.txt"
        input_file.write_text("original")
        p = subprocess.run([sys.executable, mr.__file__, "--data-dir", str(self.root), "run-agent-text",
                            "--seat", "muse.1", "--agent", "a", "--task", "t", "--invocation", "one", "--input", str(input_file)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(json.loads(p.stdout)["state"], "resource_waiting")
        r = json.loads((self.root / "resource-receipts/one.json").read_text())
        self.assertEqual(r["waitingReason"], "agent_capacity")
        self.assertEqual(r["attempts"], [])


if __name__ == "__main__":
    unittest.main()
