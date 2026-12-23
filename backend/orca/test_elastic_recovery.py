"""Exercise elastic receipt recovery with a real ledger and simulated ACP."""
import unittest
from unittest.mock import patch

import elastic_schedule as es
import model_resources as mr
import test_elastic_schedule as fixture
from channel_tasks import ChannelTasks


class ElasticRecovery(unittest.TestCase):
    setUp = fixture.Elastic.setUp
    setup_pool = fixture.Elastic.setup_pool
    factory = fixture.Elastic.factory
    create = fixture.Elastic.create
    tick = fixture.Elastic.tick
    prompts = fixture.Elastic.prompts
    task = fixture.Elastic.task

    def test_interrupted_receipt_releases_capacity_and_recovers_once(self):
        self.contract["maxDispatches"] = 1
        self.setup_pool(1)
        limits = dict(fixture.LIMITS, perSeat=1)
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.tick(elastic=limits)

        claim = self.task("s0")["textExecution"]
        self.assertEqual(claim["status"], "claimed")
        self.assertEqual(len(self.prompts()), 1)

        # Another goal can take both slots immediately. Recovery needs neither.
        with es.reserve(self.root, mr, "bing.1", "pool", limits) as reason:
            self.assertIsNone(reason)
            with mr.agent_capacity(self.root, "next", 1) as acquired:
                self.assertTrue(acquired)
                report = self.tick(elastic=limits)

        self.assertEqual([a["action"] for a in report["actions"]], ["ready_recover"])
        self.assertEqual(report["dispatchCount"], 1)
        recovered = self.task("s0")["textExecution"]
        self.assertEqual(recovered["invocation"], claim["invocation"])
        self.assertEqual(recovered["status"], "review_required")
        self.assertEqual(self.tick(elastic=limits)["actions"], [])
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(len(self.prompts()), 1)
