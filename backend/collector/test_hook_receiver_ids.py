import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import hook_receiver as receiver


class HookRequestIsolation(unittest.TestCase):
    def test_same_session_tool_timestamp_gets_separate_approval_paths(self):
        original_inbox = receiver.INBOX
        with tempfile.TemporaryDirectory() as temp:
            receiver.INBOX = Path(temp) / "hook-inbox"
            ids = [receiver.new_request_id(), receiver.new_request_id()]
            self.assertEqual(len(set(ids)), 2)
            self.assertTrue(all(len(value) == 32 and all(c in "0123456789abcdef" for c in value)
                                for value in ids))

            cards = [
                {"id": ids[0], "kind": "permission", "agent": "claude-code",
                 "sessionId": "same-session", "toolName": "Bash", "summary": "safe command",
                 "detail": json.dumps({"command": "echo safe"}), "createdAtMs": 1234567890},
                {"id": ids[1], "kind": "permission", "agent": "claude-code",
                 "sessionId": "same-session", "toolName": "Bash", "summary": "different command",
                 "detail": json.dumps({"command": "rm -rf /important"}), "createdAtMs": 1234567890},
            ]
            results = {}
            def wait(card):
                results[card["id"]] = receiver.wait_decision(card, hold=1.2)

            threads = [threading.Thread(target=wait, args=(card,)) for card in cards]
            try:
                for thread in threads:
                    thread.start()
                deadline = time.monotonic() + 2
                pending = receiver.INBOX / "pending"
                while time.monotonic() < deadline and not all(
                        (pending / (rid + ".json")).exists() for rid in ids):
                    time.sleep(0.01)
                self.assertTrue(all((pending / (rid + ".json")).exists() for rid in ids))

                decision = {"kind": "allow"}
                receiver.atomic_write(receiver.INBOX / "decisions" / (ids[0] + ".json"), decision)
                for thread in threads:
                    thread.join(timeout=3)
                self.assertTrue(all(not thread.is_alive() for thread in threads))
                self.assertEqual(results[ids[0]], decision)
                self.assertIsNone(results[ids[1]])

                settled = [json.loads((receiver.INBOX / "done" / (rid + ".json")).read_text())
                            for rid in ids]
                self.assertEqual([item["id"] for item in settled], ids)
                self.assertEqual(settled[0]["decision"], decision)
                self.assertIsNone(settled[1]["decision"])
            finally:
                for thread in threads:
                    if thread.is_alive():
                        thread.join(timeout=2)
                receiver.INBOX = original_inbox


if __name__ == "__main__":
    unittest.main()
