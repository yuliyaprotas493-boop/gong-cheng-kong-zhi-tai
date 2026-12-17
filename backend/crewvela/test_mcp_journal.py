import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/"hud"))
import agent_mcp
import queue_bridge as bridge


class MCPJournal(unittest.TestCase):
    def test_append_does_not_claim_delivery_and_uses_same_lock(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"messages.jsonl"
            with patch.object(agent_mcp,"JOURNAL",path):
                first=agent_mcp.call("send_message",{"to":"gemini","from":"u","text":"one"})
                self.assertFalse(first["delivered"])
                entered, release = threading.Event(), threading.Event()
                orig = bridge.read_queue
                def read_and_pause(p):
                    rows=orig(p)
                    entered.set()
                    release.wait(2)
                    return rows
                reply={"id":"verified","reply_to":first["id"],"ok":True,"adapter_id":"r","delivered":True}
                with patch.object(bridge,"read_queue",read_and_pause):
                    t=threading.Thread(target=bridge.commit,args=(str(path),first["id"],reply))
                    t.start()
                    self.assertTrue(entered.wait(1))
                    finished=threading.Event()
                    def append():
                        agent_mcp.call("send_message",{"to":"gemini","from":"u","text":"two"})
                        finished.set()
                    writer=threading.Thread(target=append);writer.start()
                    self.assertFalse(finished.wait(.05))
                    release.set();t.join(2);writer.join(2)
                records=agent_mcp.load()
                self.assertEqual(len(records),3)
                self.assertTrue(records[0]["delivered"])
                self.assertFalse(records[-1]["delivered"])
                self.assertEqual(records[-1]["text"],"two")
