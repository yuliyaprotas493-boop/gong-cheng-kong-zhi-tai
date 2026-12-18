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

    def test_quality_cost_ranking_and_receipt_tampering(self):
        for route,job in ((self.a,"a-job"),(self.b,"b-job")):
            self.assertEqual(self.invoke(route,job)["state"],"completed")
        selection.assess(self.root,"prince.1",self.a,"a-job",90,3)
        selection.assess(self.root,"prince.1",self.b,"b-job",80,1)
        proposal=selection.recommend(self.root,"prince.1",70)
        self.assertEqual([r["binding"] for r in proposal["candidates"]],[self.b,self.a])
        selection.apply(self.root,"prince.1",70,proposal["revision"])
        self.assertEqual(config.snapshot(self.root,runtime)[1]["seats"]["prince.1"]["bindings"],[self.b,self.a])
        receipt=self.root/"resource-receipts"/"b-job.json"
        data=json.loads(receipt.read_text())
        data["departmentWorker"]="temporary"
        receipt.write_text(json.dumps(data))
        row=selection.recommend(self.root,"prince.1",70)["candidates"]
        self.assertEqual([r["binding"] for r in row],[self.a,self.b])
        self.assertFalse(row[-1]["eligible"])

    def test_foreign_receipt_and_expiry(self):
        self.invoke(self.a,"job")
        with self.assertRaises(ValueError):
            selection.assess(self.root,"prince.1",self.b,"job",90,1)
        selection.assess(self.root,"prince.1",self.a,"job",90,1,now=lambda:100)
        self.assertFalse(selection.recommend(self.root,"prince.1",50,now=lambda:100+31*86400)["candidates"][0]["eligible"])
        revision=config.snapshot(self.root,runtime)[3]
        with self.assertRaises(ValueError):
            selection.apply(self.root,"prince.1",50,revision)

    def test_equal_cost_prefers_better_quality(self):
        self.invoke(self.a,"a-job")
        self.invoke(self.b,"b-job")
        selection.assess(self.root,"prince.1",self.a,"a-job",80,1)
        selection.assess(self.root,"prince.1",self.b,"b-job",90,1)
        self.assertEqual(selection.recommend(self.root,"prince.1",50)["candidates"][0]["binding"],self.b)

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
