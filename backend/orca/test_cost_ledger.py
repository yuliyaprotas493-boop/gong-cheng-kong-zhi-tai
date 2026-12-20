"""累计源费用不得当新增相加: $1 -> $2 合计应为 $2 不是 $3。"""
import json, tempfile, unittest
from pathlib import Path
import cost_ledger as cl

def write_sessions(base, total, cost):
    (base/"sessions-live.json").write_text(json.dumps({"sessions":[
        {"agent":"a","sessionId":"s1","model":"m",
         "tokens":{"input":total,"output":0,"total":total,"costUsd":cost}}]}))

class CumulativeCostTests(unittest.TestCase):
    def test_collect_delta_and_summary(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d); write_sessions(base,100,1.0); cl.collect(base)
            write_sessions(base,200,2.0); cl.collect(base)
            rows,_=cl.read_ledger(base/"cost-ledger.jsonl")
            self.assertEqual([r["sourceCostUsd"] for r in rows],[1.0,1.0])
            self.assertEqual([r["sourceCostCumulativeUsd"] for r in rows],[1.0,2.0])
            self.assertEqual(cl.summary(base/"cost-ledger.jsonl")["amount"]["sourceCostUsdRecordedPartial"],2.0)
            agg=cl.aggregate(base/"cost-ledger.jsonl")
            self.assertEqual(agg["totals"]["recordedSourceCostUsdPartial"],2.0)
    def test_legacy_cumulative_rows_not_double_counted(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"cost-ledger.jsonl"
            rows=[{"countInTotals":True,"agent":"a","sessionId":"s1","source":"sessions-live.json",
                   "who":"a","model":"m","kind":k,"tokens":{"total":100},"sourceCostUsd":c}
                  for k,c in (("initial-snapshot",1.0),("delta",2.0))]
            p.write_text("\n".join(json.dumps(r) for r in rows))
            self.assertEqual(cl.summary(p)["amount"]["sourceCostUsdRecordedPartial"],2.0)
            self.assertEqual(cl.aggregate(p)["totals"]["recordedSourceCostUsdPartial"],2.0)
if __name__=="__main__":unittest.main()
