import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import github_issue_queue as queue


class GitHubIssueQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "inbox"
        self.policy = {"source": "github", "eventKind": "issue", "acceptNewIssues": True,
                       "repository": "org/repo"}
        self.secret = "s" * 48
        queue.initialize(self.root)

    def signed(self, issue_id, number=None, title="Private issue title"):
        event = {"repository": {"full_name": "org/repo"}, "action": "opened",
                 "issue": {"id": issue_id, "number": number or issue_id,
                           "title": title, "body": "Private issue body"}}
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        return raw, signature

    def test_processing_recovery_and_redacted_success_receipt(self):
        raw, signature = self.signed(73, 12)
        self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues"), "queued")
        record = next((self.root / "pending").glob("*.json"))
        interrupted = self.root / "processing" / record.name
        record.replace(interrupted)
        received = []

        def process(policy, command, text, **kwargs):
            received.append((policy, command, text, kwargs))
            return {"state": "proposal_ready"}

        self.assertTrue(queue.process_one(self.root, self.policy, self.secret, process=process, now=100))
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][1], "plan")
        self.assertEqual(received[0][3]["event_name"], "issues")
        receipts = list((self.root / "processed").glob("*.json"))
        self.assertEqual(len(receipts), 1)
        receipt = receipts[0].read_text()
        self.assertNotIn("Private issue", receipt)
        self.assertEqual(json.loads(receipt)["status"], "processed")
        self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues"), "duplicate")
        changed, changed_signature = self.signed(73, 12, "Changed content")
        with self.assertRaises(ValueError):
            queue.enqueue(self.root, self.policy, changed, changed_signature, self.secret, "issues")

    def test_background_worker_consumes_queue_and_stops(self):
        raw, signature = self.signed(74)
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        called = threading.Event()
        stopped = threading.Event()

        def process(*args, **kwargs):
            called.set()
            return {"state": "proposal_ready"}

        with patch.object(queue.goal_intake, "process", side_effect=process):
            worker = threading.Thread(target=queue.serve,
                                      args=(self.root, self.policy, self.secret, stopped), daemon=True)
            worker.start()
            self.assertTrue(called.wait(3))
            stopped.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(list((self.root / "processed").glob("*.json"))), 1)

    def test_recovery_cleans_processing_after_final_receipt_was_written(self):
        raw, signature = self.signed(78)
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        pending = next((self.root / "pending").glob("*.json"))
        payload = json.loads(pending.read_text())
        active = self.root / "processing" / pending.name
        pending.replace(active)
        receipt = self.root / "processed" / pending.name
        receipt.write_text(json.dumps({"version": 1, "digest": payload["digest"], "status": "processed"}))
        receipt.chmod(0o600)
        called = []
        self.assertFalse(queue.process_one(self.root, self.policy, self.secret,
                                           process=lambda *args, **kwargs: called.append(True)))
        self.assertEqual(called, [])
        self.assertFalse(active.exists())

    def test_transient_failures_retry_then_exhaust_without_retaining_receipt_body(self):
        raw, signature = self.signed(75)
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        with patch.object(queue, "RETRY_DELAYS", (1, 1)):
            for current, expected_attempt in ((10, 1), (11, 2)):
                self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                    process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=current))
                record = next((self.root / "pending").glob("*.json"))
                payload = json.loads(record.read_text())
                self.assertEqual(payload["attempts"], expected_attempt)
                self.assertGreaterEqual(payload["nextAttemptAt"], current + 1)
            self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=12))
        failed = next((self.root / "failed").glob("*.json"))
        receipt = failed.read_text()
        self.assertNotIn("Private issue", receipt)
        self.assertEqual(json.loads(receipt)["status"], "failed")
        self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues"), "queued")
        self.assertEqual(len(list((self.root / "pending").glob("*.json"))), 1)

    def test_pending_queue_limit(self):
        first, first_signature = self.signed(76)
        second, second_signature = self.signed(77)
        with patch.object(queue, "MAX_PENDING", 1):
            self.assertEqual(queue.enqueue(self.root, self.policy, first, first_signature,
                                           self.secret, "issues"), "queued")
            with self.assertRaises(OverflowError):
                queue.enqueue(self.root, self.policy, second, second_signature,
                              self.secret, "issues")
        self.assertEqual(len(list((self.root / "pending").glob("*.json"))), 1)

    def test_failed_redelivery_respects_pending_queue_limit(self):
        failed, failed_signature = self.signed(79)
        queued, queued_signature = self.signed(80)
        queue.enqueue(self.root, self.policy, failed, failed_signature, self.secret, "issues")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=10))
        queue.enqueue(self.root, self.policy, queued, queued_signature, self.secret, "issues")
        with patch.object(queue, "MAX_PENDING", 1):
            with self.assertRaises(OverflowError):
                queue.enqueue(self.root, self.policy, failed, failed_signature, self.secret, "issues")


if __name__ == "__main__":
    unittest.main()
