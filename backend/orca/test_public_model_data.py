import json
import time
import unittest
from pathlib import Path

import public_model_data as public
import seat_selection as selection
import model_resources as runtime
import resource_config as config
import test_seat_selection as fixture
from test_model_resources import Fake


class PublicEvidence(unittest.TestCase):
    setUp=fixture.SeatSelection.setUp
    invoke=fixture.SeatSelection.invoke

    def refresh(self):
        benchmark=b"model,reasoning,coding,research,data_analysis,long_agentic\na,90,70,50,80,60\nb,80,90,60,70,50\n"
        prices=json.dumps({"data":[{"id":"a","pricing":{"prompt":"0.000001","completion":"0.000002"}}]}).encode()
        return public.refresh(self.root,fetch=lambda url:benchmark if url==public.BENCH_URL else prices)

    def test_public_provenance_and_actual_seat_receipt(self):
        self.refresh()
        proposal=selection.recommend(self.root,"prince.1",70)
        self.assertFalse(any(row["eligible"] for row in proposal["candidates"]))
        self.invoke(self.a,"a-job")
        proposal=selection.recommend(self.root,"prince.1",70)
        a,b=proposal["candidates"]
        self.assertTrue(a["eligible"])
        self.assertEqual(a["quality"],90)
        self.assertEqual(a["price"],{"inputUSD":"1.000000","outputUSD":"2.000000"})
        self.assertEqual(a["provenance"]["benchmark"],public.BENCH_URL)
        self.assertFalse(b["eligible"])
        with self.assertRaises(ValueError):
            selection.apply(self.root,"prince.1",70,proposal["revision"],"stale")
        selection.apply(self.root,"prince.1",70,proposal["revision"],proposal["evidenceRevision"])

    def test_bad_refresh_never_overwrites_and_stale_is_unknown(self):
        self.refresh()
        snapshot=(self.root/"public-model-data.json").read_bytes()
        with self.assertRaises(ValueError):
            public.refresh(self.root,fetch=lambda _:b"{}")
        self.assertEqual((self.root/"public-model-data.json").read_bytes(),snapshot)
        self.invoke(self.a,"a-job")
        self.assertFalse(selection.recommend(self.root,"prince.1",70,now=lambda:time.time()+8*86400)["candidates"][0]["eligible"])

    def test_no_fuzzy_model_match_or_arbitrary_price(self):
        self.refresh()
        data=json.loads((self.root/"public-model-data.json").read_text())
        _,_,index,_=config.snapshot(self.root,runtime)
        self.assertIsNone(public.candidate(data,"prince.1",dict(self.a,model="a-preview"),index["a"]))
        self.assertIsNone(public.candidate(data,"prince.1",self.b,index["b"])["price"])
