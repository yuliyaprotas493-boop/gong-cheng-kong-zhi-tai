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
            return Fake(source)
        result=selection.probe(self.root,"prince.1",1,factory=factory)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(sources,["b"])
        rec=json.loads((self.root/"resource-receipts"/(result["invocation"]+".json")).read_text())
        self.assertEqual(rec["seat"],"prince.1")
        self.assertEqual(rec["action"],"communicate")
        with self.assertRaises(ValueError):
            selection.probe(self.root,"prince.1",5,factory=factory)
