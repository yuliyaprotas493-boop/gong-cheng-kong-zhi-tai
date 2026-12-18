import json
import unittest
from pathlib import Path
import tempfile

import model_resources as runtime
import resource_config as config
import seat_selection as selection
from test_model_resources import policy, binding, Fake


class SeatSelection(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.sources={"version":1,"sources":[policy("a","opencode","one","a"),
                                                policy("b","gemini","two","b")]}
        self.a=binding("a","opencode","a")
        self.b=binding("b","gemini","b")
        revision=config.snapshot(self.root,runtime)[3]
        revision=config.change(self.root,runtime,revision,sources=self.sources)
        config.change(self.root,runtime,revision,seat="prince.1",bindings=[self.a,self.b])
        _,_,self.index,_=config.snapshot(self.root,runtime)

    def invoke(self, route, job):
        return runtime.run_bound(self.root,self.index,[route],job,"role task",seat="prince.1",
                                 action="triage",factory=lambda s,c:Fake(s))

    def test_foreign_receipt_rejected(self):
        self.invoke(self.a,"job")
        with self.assertRaises(ValueError):
            selection.assess(self.root,"prince.1",self.b,"job",90,1)

    def test_probe_respects_config_and_records_real_seat(self):
        sources=[]
        def factory(source,cwd):
            sources.append(source["id"])
            client = Fake(source)
            call = client.call
            def ready(method, params, timeout):
                reply = call(method, params, timeout)
                if method == "session/prompt":
                    client.text_parts = ["READY"]
                return reply
            client.call = ready
            return client
        result=selection.probe(self.root,"prince.1",1,factory=factory)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(sources,["b"])
        rec=json.loads((self.root/"resource-receipts"/(result["invocation"]+".json")).read_text())
        self.assertEqual(rec["seat"],"prince.1")
        self.assertEqual(rec["action"],"communicate")
        self.assertEqual(rec["purpose"], "route_probe")
        self.assertFalse((self.root / "bot-duty" / "prince.1").exists())
        with self.assertRaises(ValueError):
            selection.probe(self.root,"prince.1",5,factory=factory)

    def test_failed_probe_demotes_only_same_seat_and_does_not_change_bindings(self):
        result = selection.probe(self.root, "prince.1", 0, factory=lambda s,c: Fake(s))
        self.assertEqual(result["state"], "needs_review")
        rec = runtime.run_bound(self.root, self.index, [self.a, self.b], "real-task",
                                "triage", seat="prince.1", action="triage", factory=lambda s,c: Fake(s))
        self.assertEqual(rec["attempts"][0]["sourceId"], "b")
        self.assertEqual(config.snapshot(self.root, runtime)[1]["seats"]["prince.1"]["bindings"],
                         [self.a, self.b])
        import time
        for seat, when in [("hu.1", time.time()), ("prince.1", time.time()+301)]:
            ordered = runtime.continuity.prefer_healthy(self.root, seat, [self.a,self.b],
                                                       self.index, lambda: when)
            self.assertEqual(ordered, [self.a,self.b])

    def test_discover_only_authorized_bound_models_without_prompt(self):
        import muse_duties
        clients = []
        def factory(source, cwd):
            client = Fake(source)
            clients.append(client)
            return client
        sources = self.sources
        sources["sources"][1]["funding"] = "metered"
        config.change(self.root, runtime, config.snapshot(self.root,runtime)[3], sources=sources)
        snapshot = config.snapshot(self.root, runtime)
        self.assertEqual(muse_duties.discover_bound(self.root, snapshot, False, factory), {("a","a")})
        self.assertEqual(len(clients), 1)
        self.assertNotIn("session/prompt", [method for method, _ in clients[0].calls])
        doc = json.loads((self.root / "model-resources-live.json").read_text())
        self.assertEqual([m["id"] for m in doc["sources"][0]["models"]], ["a"])
        self.assertFalse(doc["promptVerified"])
        self.assertTrue(config.status(self.root,runtime)["catalogFresh"])
        config.change(self.root, runtime, snapshot[3], seat="hu.1", bindings=[self.a])
        self.assertFalse(config.status(self.root,runtime)["catalogFresh"])
        with self.assertRaises(ValueError):
            muse_duties.discover_bound(self.root, snapshot, False, factory)
