"""Exercise the existing ACP subprocess transport with an offline fake agent."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import acp_client
import model_resources as mr
from test_model_resources import policy, binding

AGENT = r'''
import json,sys
from pathlib import Path
log=Path(sys.argv[1]); bad=sys.argv[2]=="bad"
model="initial"; effort="low"
def output(value): print(json.dumps(value),flush=True)
def opts():
    return [{"id":"model","category":"model","type":"select","currentValue":model,"options":[{"value":"initial"},{"value":"selected"}]},{"id":"effort","category":"thought_level","type":"select","currentValue":effort,"options":[{"value":"low"},{"value":"mid"},{"value":"high"}]}]
for line in sys.stdin:
    m=json.loads(line)
    with log.open("a") as f:f.write(json.dumps(m)+"\n")
    method=m.get("method"); p=m.get("params",{}); rid=m.get("id")
    if method=="initialize":r={"protocolVersion":1}
    elif method=="session/new":r={"sessionId":"s1","configOptions":opts()}
    elif method=="session/set_config_option":
        if p["configId"]=="model":model=p["value"]
        else:effort=p["value"]
        r={"configOptions":opts()}
    elif method=="session/prompt":
        output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"other","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"wrong-session"}}}})
        if bad:effort="low"
        output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"config_option_update","configOptions":opts()}}})
        if bad:continue
        output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"result"}}}})
        r={"stopReason":"end_turn"}
    elif method=="session/cancel":break
    else:continue
    output({"jsonrpc":"2.0","id":rid,"result":r})
'''

class TransportTests(unittest.TestCase):
    def run_transport(self,bad=False):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);agent=root/"agent.py";agent.write_text(AGENT);log=root/"wire.jsonl"
            index=mr.source_index({"version":1,"sources":[policy("oc","opencode","pool","selected")]})
            def factory(source,cwd):return acp_client.AcpClient([sys.executable,str(agent),str(log),"bad" if bad else "ok"],cwd=cwd)
            rec=mr.run_bound(root,index,[binding("oc","opencode","selected","mid","high")],"attempt","question",seat="bing.1",action="research",effort="max",factory=factory)
            calls=[json.loads(l) for l in log.read_text().splitlines()];return rec,calls

    def test_real_stdio_exact_model_effort_and_session(self):
        r,calls=self.run_transport()
        self.assertEqual(r["state"],"completed");self.assertEqual(r["output"],"result")
        self.assertEqual([c["params"]["value"] for c in calls if c.get("method")=="session/set_config_option"],["selected","high"])
        self.assertEqual([c["method"] for c in calls].count("session/prompt"),1)

    def test_real_stdio_cancels_out_of_range_effort(self):
        r,calls=self.run_transport(True)
        self.assertEqual(r["state"],"needs_review")
        self.assertEqual([c["method"] for c in calls].count("session/prompt"),1)
        self.assertTrue(any(c.get("method")=="session/cancel" and c["params"]["sessionId"]=="s1" for c in calls))

if __name__=="__main__":unittest.main()
