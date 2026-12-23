"""Exercise the existing ACP subprocess transport with an offline fake agent."""
import json
import select
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import acp_client
import model_resources as mr
from test_model_resources import policy, binding

AGENT = r'''
import json,sys,select
from pathlib import Path
log=Path(sys.argv[1]); mode=sys.argv[2]; bad=mode=="bad"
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
        if mode=="exit-after-prompt":
            break
        if mode=="over-limit":
            output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"result-too-long"}}}})
            output({"jsonrpc":"2.0","id":rid,"result":{"stopReason":"end_turn"}})
            continue
        if mode=="hang":
            ready,_,_=select.select([sys.stdin],[],[],2.0)
            if ready:
                cancel=json.loads(sys.stdin.readline())
                with log.open("a") as f:f.write(json.dumps(cancel)+"\n")
                if cancel.get("method")=="session/cancel":
                    # Simulate a provider that ignores the notification and
                    # still returns a late successful result.
                    output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"late-result"}}}})
                    output({"jsonrpc":"2.0","id":rid,"result":{"stopReason":"end_turn"}})
                    continue
            output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"late-result"}}}})
            output({"jsonrpc":"2.0","id":rid,"result":{"stopReason":"end_turn"}})
            continue
        output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"other","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"wrong-session"}}}})
        if bad:effort="low"
        if mode=="downgrade":effort="mid"
        output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"config_option_update","configOptions":opts()}}})
        if bad or mode=="downgrade":continue
        output({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"result"}}}})
        r={"stopReason":"end_turn"}
    elif method=="session/cancel":break
    else:continue
    output({"jsonrpc":"2.0","id":rid,"result":r})
'''

class TransportTests(unittest.TestCase):
    def run_transport(self,mode="ok",cancel_after=None):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);agent=root/"agent.py";agent.write_text(AGENT);log=root/"wire.jsonl"
            index=mr.source_index({"version":1,"sources":[policy("oc","opencode","pool","selected")]})
            def factory(source,cwd):return acp_client.AcpClient([sys.executable,str(agent),str(log),mode],cwd=cwd)
            def cancelled():
                if cancel_after is None or not log.exists():
                    return False
                target = {"prompt":"session/prompt", "config":"session/set_config_option"}[cancel_after]
                return any(json.loads(line).get("method")==target
                           for line in log.read_text().splitlines())
            rec=mr.run_bound(root,index,[binding("oc","opencode","selected","mid","high")],"attempt","question",seat="bing.1",action="research",effort="max",factory=factory,
                             cancel_check=cancelled if cancel_after is not None else None)
            calls=[json.loads(l) for l in log.read_text().splitlines()];return rec,calls

    def test_peer_exit_after_prompt_does_not_claim_response_received(self):
        receipt, calls = self.run_transport("exit-after-prompt")
        self.assertEqual([c["method"] for c in calls].count("session/prompt"), 1)
        self.assertEqual(receipt["state"], "needs_review")
        self.assertEqual(receipt["attempts"][0]["state"], "uncertain")
        self.assertEqual(receipt["recoveryReason"], "transport_response_unverified")
        self.assertNotIn("output", receipt)

    def test_real_stdio_exact_model_effort_and_session(self):
        r,calls=self.run_transport()
        self.assertEqual(r["state"],"completed");self.assertEqual(r["output"],"result")
        self.assertEqual([c["params"]["value"] for c in calls if c.get("method")=="session/set_config_option"],["selected","high"])
        self.assertEqual([c["method"] for c in calls].count("session/prompt"),1)

    def test_real_stdio_cancels_out_of_range_effort(self):
        r,calls=self.run_transport("bad")
        self.assertEqual(r["state"],"needs_review")
        self.assertEqual([c["method"] for c in calls].count("session/prompt"),1)
        self.assertTrue(any(c.get("method")=="session/cancel" and c["params"]["sessionId"]=="s1" for c in calls))

    def test_downgrade_inside_allowed_range_is_rejected(self):
        # max=high, allowed mid..high; adapter drops to mid mid-prompt.
        r,calls=self.run_transport("downgrade")
        self.assertEqual(r["state"],"needs_review")
        self.assertEqual(r["attempts"][0]["requestedEffort"],"high")
        self.assertEqual(r["attempts"][0]["observedEffort"],"mid")
        self.assertTrue(any(c.get("method")=="session/cancel" for c in calls))

    def test_stream_text_overflow_is_needs_review_not_success_or_user_cancel(self):
        with patch.object(acp_client, "MAX_ACP_RESPONSE_BYTES", 3):
            r,calls=self.run_transport("over-limit")
        self.assertEqual(r["state"],"needs_review")
        self.assertEqual(r["output"],"")
        self.assertEqual(r["attempts"][0]["state"], "uncertain")
        self.assertEqual([c["method"] for c in calls].count("session/prompt"),1)
        self.assertNotIn("cancellation",r)

    def test_live_task_cancellation_sends_bound_session_cancel_and_discards_late_output(self):
        r,calls=self.run_transport("hang",cancel_after="prompt")
        self.assertEqual(r["state"],"needs_review")
        self.assertNotIn("output",r)
        self.assertEqual(r["cancellation"],{"phase":"in_flight","protocolCancelSent":True,"providerStopVerified":False})
        self.assertEqual(r["attempts"][0]["state"],"cancel_requested")
        cancels=[c for c in calls if c.get("method")=="session/cancel"]
        self.assertEqual(len(cancels),1)
        self.assertEqual(cancels[0]["params"]["sessionId"],"s1")

    def test_cancel_after_preflight_does_not_send_prompt(self):
        r,calls=self.run_transport("ok",cancel_after="config")
        self.assertEqual(r["state"],"needs_review")
        self.assertEqual(r["cancellation"]["phase"],"before_prompt")
        self.assertFalse(r["cancellation"]["protocolCancelSent"])
        self.assertNotIn("output",r)
        self.assertFalse(any(c.get("method")=="session/prompt" for c in calls))
        self.assertFalse(any(c.get("method")=="session/cancel" for c in calls))

if __name__=="__main__":unittest.main()
