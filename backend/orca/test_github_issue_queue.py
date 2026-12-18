import base64
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

import github_issue_queue as queue


REQUEST_ID = "a" * 64


class GitHubIssueQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "inbox"
        self.policy = {"source": "github", "eventKind": "issue", "acceptNewIssues": True,
                       "repository": "org/repo"}
        self.secret = "s" * 48
        queue.initialize(self.root)

    def signed(self, issue_id, number=None, title="Private issue title", url=None, created_at=None):
        event = {"repository": {"full_name": "org/repo"}, "action": "opened",
                 "issue": {"id": issue_id, "number": number or issue_id,
                           "title": title, "body": "Private issue body",
                           "created_at": created_at or datetime.now(timezone.utc).isoformat(),
                           "html_url": url if url is not None else
                           f"https://github.com/org/repo/issues/{number or issue_id}"}}
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        return raw, signature

    def signed_status(self, issue_id, action):
        updated_at = datetime.fromtimestamp(time.time() - 1, timezone.utc).isoformat()
        state = "closed" if action == "closed" else "open"
        event = {"repository": {"full_name": "org/repo"}, "action": action,
                 "issue": {"id": issue_id, "number": 12, "title": "Private issue title",
                           "state": state, "updated_at": updated_at,
                           "html_url": f"https://github.com/org/repo/issues/{issue_id}"}}
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        return raw, signature

    def signed_check(self, check_id=91, *, summary="Private check summary", app_id=7, completed_at=None):
        commit = "c" * 40
        event = {"repository": {"full_name": "org/repo"}, "action": "completed",
                 "check_run": {"id": check_id, "head_sha": commit, "conclusion": "failure",
                               "app": {"id": app_id}, "name": "unit tests",
                               "completed_at": (completed_at or datetime.now(timezone.utc)).isoformat(),
                               "output": {"title": "Failed", "summary": summary}}}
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
            return {"state": "proposal_ready", "requestId": REQUEST_ID}

        self.assertTrue(queue.process_one(self.root, self.policy, self.secret, process=process, now=100))
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][1], "plan")
        self.assertEqual(received[0][3]["event_name"], "issues")
        receipts = list((self.root / "processed").glob("*.json"))
        self.assertEqual(len(receipts), 1)
        receipt = receipts[0].read_text()
        self.assertNotIn("Private issue body", receipt)
        self.assertNotIn(signature, receipt)
        self.assertEqual(json.loads(receipt)["status"], "processed")
        self.assertEqual(json.loads(receipt)["proposalRequest"], REQUEST_ID)
        self.assertEqual(json.loads(receipt)["inbox"]["title"], "Private issue title")
        self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues"), "duplicate")
        changed, changed_signature = self.signed(73, 12, "Changed content")
        with self.assertRaises(ValueError):
            queue.enqueue(self.root, self.policy, changed, changed_signature, self.secret, "issues")

    def test_issue_status_events_are_deduplicated_visible_and_never_planned(self):
        seen = []
        closed, closed_signature = self.signed_status(73, "closed")
        self.assertEqual(queue.enqueue(self.root, self.policy, closed, closed_signature,
                                       self.secret, "issues"), "queued")
        self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                                          process=lambda *args, **kwargs: seen.append(args), now=time.time()))
        self.assertEqual(seen, [])
        closed_item = queue.recent(self.root, "github_issues", "github")[0]
        self.assertEqual((closed_item["kind"], closed_item["ticketStatus"]), ("issue_status", "closed"))
        self.assertEqual(closed_item["sourceIssueId"], 73)
        summary = {key: closed_item[key] for key in
                   ("kind", "title", "reference", "receivedAt", "url", "sourceIssueId", "ticketStatus")}
        self.assertTrue(queue._valid_inbox_summary(summary, "github"))
        self.assertFalse(queue._valid_inbox_summary(summary, "linear"))
        self.assertNotIn("proposalRequest", closed_item)
        self.assertEqual(queue.enqueue(self.root, self.policy, closed, closed_signature,
                                       self.secret, "issues"), "duplicate")

        reopened, reopened_signature = self.signed_status(73, "reopened")
        self.assertEqual(queue.enqueue(self.root, self.policy, reopened, reopened_signature,
                                       self.secret, "issues"), "queued")
        self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                                          process=lambda *args, **kwargs: seen.append(args), now=time.time()))
        self.assertEqual(seen, [])
        items = queue.recent(self.root, "github_issues", "github")
        self.assertEqual({item["ticketStatus"] for item in items}, {"open", "closed"})
        self.assertEqual(queue.status(self.root)["processed"], 2)

    def test_failed_check_run_queue_recovers_and_deduplicates_by_check_id(self):
        policy = {"source": "github", "eventKind": "check_run", "acceptFailedCheckRuns": True,
                  "repository": "org/repo", "deliveryCommit": "c" * 40, "checkAppId": 7}
        raw, signature = self.signed_check()
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret, "check_run"), "queued")
        pending = next((self.root / "pending").glob("*.json"))
        processing = self.root / "processing" / pending.name
        pending.replace(processing)
        seen = []

        def process(received_policy, command, text, **kwargs):
            seen.append((received_policy, command, text, kwargs))
            return {"state": "proposal_ready", "requestId": REQUEST_ID}

        self.assertTrue(queue.process_one(self.root, policy, self.secret, process=process, now=100))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1], "plan")
        self.assertEqual(seen[0][3]["event_name"], "check_run")
        receipt = next((self.root / "processed").glob("*.json"))
        self.assertNotIn("Private check summary", receipt.read_text())
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret, "check_run"), "duplicate")
        changed, changed_signature = self.signed_check(summary="Changed check summary")
        with self.assertRaises(ValueError):
            queue.enqueue(self.root, policy, changed, changed_signature, self.secret, "check_run")
        wrong_app, wrong_signature = self.signed_check(check_id=92, app_id=8)
        with self.assertRaises(ValueError):
            queue.enqueue(self.root, policy, wrong_app, wrong_signature, self.secret, "check_run")

    def test_stale_check_run_failed_redelivery_is_rejected_without_requeue(self):
        now = 1_700_000_000
        policy = {"source": "github", "eventKind": "check_run", "acceptFailedCheckRuns": True,
                  "repository": "org/repo", "deliveryCommit": "c" * 40, "checkAppId": 7,
                  "proposalTtlSeconds": 600}
        completed_at = datetime.fromtimestamp(now - 1, timezone.utc)
        raw, signature = self.signed_check(completed_at=completed_at)
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret,
                                       "check_run", now=now), "queued")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=now))
        key = queue._identity(policy, raw) + ".json"
        failed = self.root / "failed" / key
        self.assertTrue(failed.exists())

        with self.assertRaises(ValueError):
            queue.enqueue(self.root, policy, raw, signature, self.secret,
                          "check_run", now=now + 601)

        self.assertTrue(failed.exists())
        self.assertFalse((self.root / "pending" / key).exists())
        self.assertEqual(queue.status(self.root)["failed"], 1)

    def test_stale_linear_failed_redelivery_is_rejected_without_requeue(self):
        now = 1_700_000_000
        policy = {"source": "linear", "eventKind": "issue", "acceptNewIssues": True,
                  "organization": "org-1"}
        event = {"type": "Issue", "action": "create", "organizationId": "org-1",
                 "webhookTimestamp": now * 1000,
                 "data": {"id": "issue-1", "identifier": "TEAM-1",
                          "title": "Retry freshness", "description": ""}}
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret, None, now=now), "queued")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=now))
        key = queue._identity(policy, raw) + ".json"
        failed = self.root / "failed" / key
        self.assertTrue(failed.exists())

        with self.assertRaises(queue.EventRejected):
            queue.enqueue(self.root, policy, raw, signature, self.secret, None, now=now + 61)

        self.assertTrue(failed.exists())
        self.assertFalse((self.root / "pending" / key).exists())
        self.assertEqual(queue.status(self.root)["failed"], 1)
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret, None, now=now + 30), "queued")
        self.assertFalse(failed.exists())
        self.assertTrue((self.root / "pending" / key).exists())

    def test_stale_github_issue_update_failed_redelivery_is_rejected_without_requeue(self):
        now = 1_700_000_000
        policy = {"source": "github", "eventKind": "issue", "acceptNewIssues": True,
                  "acceptIssueUpdates": True, "proposalTtlSeconds": 600, "repository": "org/repo"}
        event = {"repository": {"full_name": "org/repo"}, "action": "edited",
                 "changes": {"title": {"from": "Old title"}},
                 "issue": {"id": 81, "number": 12, "title": "New title", "body": "Details",
                           "updated_at": datetime.fromtimestamp(now - 1, timezone.utc).isoformat()}}
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret,
                                       "issues", now=now), "queued")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=now))
        key = queue._identity(policy, raw) + ".json"
        failed = self.root / "failed" / key
        self.assertTrue(failed.exists())

        with self.assertRaises(ValueError):
            queue.enqueue(self.root, policy, raw, signature, self.secret,
                          "issues", now=now + 601)

        self.assertTrue(failed.exists())
        self.assertFalse((self.root / "pending" / key).exists())
        self.assertEqual(queue.status(self.root)["failed"], 1)

    def test_stale_github_issue_failed_redelivery_is_rejected_without_requeue(self):
        now = 1_700_000_000
        policy = {"source": "github", "eventKind": "issue", "acceptNewIssues": True,
                  "proposalTtlSeconds": 600, "repository": "org/repo"}
        created_at = datetime.fromtimestamp(now - 1, timezone.utc).isoformat()
        raw, signature = self.signed(82, created_at=created_at)
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret,
                                       "issues", now=now), "queued")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=now))
        key = queue._identity(policy, raw) + ".json"
        failed = self.root / "failed" / key
        self.assertTrue(failed.exists())

        with self.assertRaises(ValueError):
            queue.enqueue(self.root, policy, raw, signature, self.secret, "issues", now=now + 601)

        self.assertTrue(failed.exists())
        self.assertFalse((self.root / "pending" / key).exists())
        self.assertEqual(queue.status(self.root)["failed"], 1)

    def test_stale_github_issue_comment_failed_redelivery_is_rejected_without_requeue(self):
        now = 1_700_000_000
        policy = {"source": "github", "eventKind": "issue", "acceptNewIssues": True,
                  "acceptIssueComments": True, "issueCommenterIds": [19],
                  "proposalTtlSeconds": 600, "repository": "org/repo"}
        event = {"repository": {"full_name": "org/repo"}, "action": "created",
                 "issue": {"id": 81, "number": 12, "title": "Fix reports"},
                 "comment": {"id": 83, "body": "Please clarify the report.", "user": {"id": 19},
                             "created_at": datetime.fromtimestamp(now - 1, timezone.utc).isoformat()}}
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(queue.enqueue(self.root, policy, raw, signature, self.secret,
                                       "issue_comment", now=now), "queued")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=now))
        key = queue._identity(policy, raw) + ".json"
        failed = self.root / "failed" / key
        self.assertTrue(failed.exists())

        with self.assertRaises(ValueError):
            queue.enqueue(self.root, policy, raw, signature, self.secret,
                          "issue_comment", now=now + 601)

        self.assertTrue(failed.exists())
        self.assertFalse((self.root / "pending" / key).exists())
        self.assertEqual(queue.status(self.root)["failed"], 1)

    def test_failed_redelivery_crash_windows_reconcile_without_queue_deadlock(self):
        policy = {"source": "github", "eventKind": "check_run", "acceptFailedCheckRuns": True,
                  "repository": "org/repo", "deliveryCommit": "c" * 40, "checkAppId": 7}

        def fail_first(check_id):
            raw, signature = self.signed_check(check_id)
            self.assertEqual(queue.enqueue(self.root, policy, raw, signature,
                                           self.secret, "check_run"), "queued")
            with patch.object(queue, "RETRY_DELAYS", ()):
                self.assertTrue(queue.process_one(self.root, policy, self.secret,
                    process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("failed")), now=10))
            key = queue._identity(policy, raw) + ".json"
            self.assertTrue((self.root / "failed" / key).exists())
            return raw, signature, key

        raw, signature, key = fail_first(101)
        pending_payload = {"version": 1, "digest": hashlib.sha256(raw).hexdigest(),
                           "body": base64.b64encode(raw).decode("ascii"), "signature": signature,
                           "eventName": "check_run", "attempts": 0, "nextAttemptAt": 0}
        # Simulate a crash after durable pending creation but before unlinking failed.
        queue._atomic_json(self.root / "pending" / key, pending_payload)
        self.assertTrue(queue.process_one(self.root, policy, self.secret,
            process=lambda *args, **kwargs: {"state": "proposal_ready", "requestId": REQUEST_ID}, now=100))
        self.assertFalse((self.root / "failed" / key).exists())
        self.assertTrue((self.root / "processed" / key).exists())

        raw, signature, key = fail_first(102)
        pending_payload = {"version": 1, "digest": hashlib.sha256(raw).hexdigest(),
                           "body": base64.b64encode(raw).decode("ascii"), "signature": signature,
                           "eventName": "check_run", "attempts": 0, "nextAttemptAt": 0}
        pending = self.root / "pending" / key
        queue._atomic_json(pending, pending_payload)
        processing = self.root / "processing" / key
        pending.replace(processing)
        queue._atomic_json(self.root / "processed" / key,
                           {"version": 1, "digest": pending_payload["digest"], "status": "processed"})
        # Simulate a crash after processed receipt creation but before processing cleanup.
        self.assertFalse(queue.process_one(self.root, policy, self.secret, now=100))
        self.assertFalse((self.root / "failed" / key).exists())
        self.assertFalse(processing.exists())
        self.assertEqual(queue.status(self.root)["processed"], 2)
        self.assertEqual(queue.status(self.root)["failed"], 0)

        raw, signature, key = fail_first(103)
        conflicting = {"version": 1, "digest": "0" * 64,
                       "body": base64.b64encode(raw).decode("ascii"), "signature": signature,
                       "eventName": "check_run", "attempts": 0, "nextAttemptAt": 0}
        queue._atomic_json(self.root / "pending" / key, conflicting)
        with self.assertRaisesRegex(ValueError, "conflicting failed redelivery records"):
            queue.process_one(self.root, policy, self.secret, now=100)
        self.assertTrue((self.root / "failed" / key).exists())
        self.assertTrue((self.root / "pending" / key).exists())

    def test_background_worker_consumes_queue_and_stops(self):
        raw, signature = self.signed(74)
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        called = threading.Event()
        stopped = threading.Event()

        def process(*args, **kwargs):
            called.set()
            return {"state": "proposal_ready", "requestId": REQUEST_ID}

        with patch.object(queue.goal_intake, "process", side_effect=process):
            worker = threading.Thread(target=queue.serve,
                                      args=(self.root, self.policy, self.secret, stopped), daemon=True)
            worker.start()
            self.assertTrue(called.wait(3))
            stopped.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(list((self.root / "processed").glob("*.json"))), 1)

    def test_status_counts_states_without_reading_payloads(self):
        raw, signature = self.signed(91)
        self.assertEqual(queue.status(self.root),
                         {"pending": 0, "processing": 0, "processed": 0, "failed": 0})
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        with patch.object(queue, "_read", side_effect=AssertionError("status must not read records")):
            counts = queue.status(self.root)
        self.assertEqual(counts["pending"], 1)
        self.assertNotIn("Private issue body", json.dumps(counts))
        self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                                          process=lambda *args, **kwargs: {"state": "proposal_ready", "requestId": REQUEST_ID}, now=100))
        self.assertEqual(queue.status(self.root)["processed"], 1)

        failed, failed_signature = self.signed(92)
        queue.enqueue(self.root, self.policy, failed, failed_signature, self.secret, "issues")
        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("transient")), now=100))
        self.assertEqual(queue.status(self.root)["failed"], 1)

    def test_recent_inbox_returns_only_bounded_safe_summary_for_active_and_finished_events(self):
        raw, signature = self.signed(93, 12, title="<b>Fix reports</b>\n" + "x" * 200)
        self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature,
                                       self.secret, "issues"), "queued")
        item, = queue.recent(self.root, "github_issues", "github")
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["kind"], "issue")
        self.assertEqual(item["reference"], "#12")
        self.assertEqual(item["url"], "https://github.com/org/repo/issues/12")
        self.assertEqual(len(item["title"]), 160)
        self.assertNotIn("Private issue body", json.dumps(item))
        self.assertNotIn(signature, json.dumps(item))

        self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
            process=lambda *args, **kwargs: {"state": "proposal_ready", "requestId": REQUEST_ID}, now=124))
        finished, = queue.recent(self.root, "github_issues", "github")
        self.assertEqual(finished["status"], "processed")
        self.assertEqual(finished["title"], item["title"])
        self.assertEqual(finished["url"], item["url"])
        self.assertEqual(finished["proposalRequest"], REQUEST_ID)
        self.assertNotIn("Private issue body", (self.root / "processed" / (item["id"] + ".json")).read_text())

    def test_processed_event_requires_a_valid_proposal_request_id(self):
        raw, signature = self.signed(930, 30)
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
            process=lambda *args, **kwargs: {"state": "proposal_ready", "requestId": "not-a-digest"}, now=100))
        self.assertEqual(queue.status(self.root)["processed"], 0)
        self.assertEqual(queue.status(self.root)["failed"], 1)
        item, = queue.recent(self.root, "github_issues", "github")
        self.assertEqual(item["status"], "failed")
        self.assertNotIn("proposalRequest", item)

    def test_inbox_rejects_untrusted_or_noncanonical_source_urls(self):
        unsafe = (
            "http://github.com/org/repo/issues/12",
            "https://github.com.evil.invalid/org/repo/issues/12",
            "https://user@github.com/org/repo/issues/12",
            "https://github.com:443/org/repo/issues/12",
            "https://github.com/org/repo/issues/12?next=https://example.com",
            "https://github.com/org/repo/issues/12/extra",
            "javascript:alert(1)",
        )
        for index, url in enumerate(unsafe):
            raw, signature = self.signed(200 + index, number=12, url=url)
            self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature,
                                           self.secret, "issues"), "queued")
        rows = queue.recent(self.root, "github_issues", "github", limit=len(unsafe))
        self.assertEqual(len(rows), len(unsafe))
        self.assertTrue(all(row["url"] == "" for row in rows))

        linear_id = "2174add1-f7c8-44e3-bbf3-2d60b5ea8bc9"
        linear = json.dumps({"type": "Issue", "action": "create", "data": {
            "id": linear_id, "title": "Linear title", "identifier": "TEAM-17",
            "url": "https://linear.app/acme/issue/TEAM-17/fix-reports"}}, separators=(",", ":"))
        summary = queue._event_summary("linear", linear, "Issue", 123)
        self.assertEqual(summary["url"], "https://linear.app/acme/issue/TEAM-17/fix-reports")
        self.assertEqual(summary["sourceLinearIssueId"], linear_id)
        self.assertTrue(queue._valid_inbox_summary(summary, "linear"))
        self.assertFalse(queue._valid_inbox_summary(dict(summary, sourceLinearIssueId="not-a-uuid"), "linear"))
        self.assertFalse(queue._valid_inbox_summary(summary, "github"))
        linear_update = json.dumps({"type": "Issue", "action": "update", "data": {
            "id": linear_id, "title": "Updated title"}}, separators=(",", ":"))
        update_summary = queue._event_summary("linear", linear_update, "Issue", 124)
        self.assertEqual(update_summary["kind"], "linear_issue_update")
        self.assertEqual(update_summary["sourceLinearIssueId"], linear_id)
        self.assertTrue(queue._valid_inbox_summary(update_summary, "linear"))
        self.assertFalse(queue._valid_inbox_summary(
            dict(update_summary, sourceLinearIssueId="not-a-uuid"), "linear"))
        malicious = linear.replace("https://linear.app", "https://linear.app.evil.invalid")
        self.assertEqual(queue._event_summary("linear", malicious, "Issue", 123)["url"], "")
        self.assertEqual(queue._safe_source_url("github", "https://github.com/org/repo/pull/19"),
                         "https://github.com/org/repo/pull/19")
        self.assertEqual(queue._safe_source_url("github", "https://github.com/org/repo/runs/211"),
                         "https://github.com/org/repo/runs/211")
        self.assertEqual(queue._safe_source_url("github", "https://linear.app/acme/issue/TEAM-17"), "")
        self.assertEqual(queue._safe_source_url("linear", "https://github.com/org/repo/issues/12"), "")

    def test_recent_inbox_shows_processing_and_failed_states_without_payload(self):
        raw, signature = self.signed(94, 14, title="Needs review")
        queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        pending = next((self.root / "pending").glob("*.json"))
        active = self.root / "processing" / pending.name
        pending.replace(active)
        processing, = queue.recent(self.root, "github_issues", "github")
        self.assertEqual(processing["status"], "processing")
        active.replace(self.root / "pending" / active.name)

        with patch.object(queue, "RETRY_DELAYS", ()):
            self.assertTrue(queue.process_one(self.root, self.policy, self.secret,
                process=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("private failure")), now=126))
        failed, = queue.recent(self.root, "github_issues", "github")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["title"], "Needs review")
        self.assertNotIn("Private issue body", json.dumps(failed))
        self.assertNotIn(signature, json.dumps(failed))

    def test_recent_inbox_skips_legacy_final_receipts_without_safe_metadata(self):
        legacy = self.root / "processed" / ("f" * 64 + ".json")
        legacy.write_text(json.dumps({"version": 1, "digest": "a" * 64, "status": "processed"}))
        legacy.chmod(0o600)
        self.assertEqual(queue.recent(self.root, "github_issues", "github"), [])

    def test_recent_inbox_keeps_older_safe_summary_receipts_without_url(self):
        receipt = self.root / "processed" / ("e" * 64 + ".json")
        queue._atomic_json(receipt, {"version": 1, "digest": "a" * 64, "status": "processed",
            "inbox": {"kind": "issue", "title": "Legacy safe title", "reference": "#3",
                      "receivedAt": 12}})
        item, = queue.recent(self.root, "github_issues", "github")
        self.assertEqual(item["title"], "Legacy safe title")
        self.assertEqual(item["url"], "")
        self.assertNotIn("proposalRequest", item)

    def test_ticket_history_isolated_by_issue_id_and_exposes_only_safe_receipts(self):
        def receipt(key, kind, source_id, when, *, title="Safe title", proposal=None, extra=None):
            summary = {"kind": kind, "title": title, "reference": "#12", "receivedAt": when,
                       "url": "https://github.com/org/repo/issues/12", "sourceIssueId": source_id}
            if kind == "issue_status":
                summary["ticketStatus"] = "closed"
            if extra:
                summary.update(extra)
            value = {"version": 1, "digest": key, "status": "processed", "inbox": summary}
            if proposal:
                value["proposalRequest"] = proposal
            queue._atomic_json(self.root / "processed" / (key + ".json"), value)

        keys = {name: char * 64 for name, char in (
            ("issue", "1"), ("comment", "2"), ("update", "3"), ("status", "4"), ("other", "5"))}
        receipt(keys["issue"], "issue", 73, 10, proposal="a" * 64)
        receipt(keys["comment"], "issue_comment", 73, 13, title="Issue comment")
        receipt(keys["update"], "issue_update", 73, 12, title="Updated issue", proposal="b" * 64)
        receipt(keys["status"], "issue_status", 73, 14, extra={"ticketStatus": "closed"})
        receipt(keys["other"], "issue", 74, 11, title="Other repository issue",
                extra={"url": "https://github.com/other/repo/issues/12"})

        history = queue.ticket_history(self.root, "github_issues", "github", keys["issue"])
        self.assertEqual(history["limit"], 100)
        self.assertEqual([event["kind"] for event in history["events"]],
                         ["issue", "issue_update", "issue_comment", "issue_status"])
        self.assertEqual(history["events"][-1]["relatedProposalRequest"], "b" * 64)
        self.assertNotIn(keys["other"], json.dumps(history))
        self.assertNotIn("sourceIssueId", json.dumps(history))
        self.assertNotIn("Private issue body", json.dumps(history))
        self.assertNotIn("signature", json.dumps(history).lower())
        self.assertNotIn("queue record id", json.dumps(history).lower())

    def test_comment_summaries_keep_internal_issue_match_key_but_not_comment_body(self):
        github_body = "private GitHub comment body"
        github_event = json.dumps({"action": "created", "issue": {
            "id": 73, "number": 12, "title": "Issue title",
            "html_url": "https://github.com/org/repo/issues/12"},
            "comment": {"body": github_body}})
        github_summary = queue._event_summary("github", github_event, "issue_comment", 10)
        self.assertEqual(github_summary["sourceIssueId"], 73)
        self.assertTrue(queue._valid_inbox_summary(github_summary, "github"))
        self.assertNotIn(github_body, json.dumps(github_summary))

        issue_id = "2174add1-f7c8-44e3-bbf3-2d60b5ea8bc9"
        linear_body = "private Linear comment body"
        linear_event = json.dumps({"type": "Comment", "action": "create", "data": {
            "id": "44ae9392-24f8-4635-9d6b-ccf3be888fab", "issueId": issue_id,
            "body": linear_body}})
        linear_summary = queue._event_summary("linear", linear_event, None, 11)
        self.assertEqual(linear_summary["sourceLinearIssueId"], issue_id)
        self.assertEqual(linear_summary["reference"], "")
        self.assertTrue(queue._valid_inbox_summary(linear_summary, "linear"))
        self.assertNotIn(linear_body, json.dumps(linear_summary))

        linear_root = self.root / "linear"
        queue.initialize(linear_root)
        issue_key, comment_key = "8" * 64, "9" * 64
        queue._atomic_json(linear_root / "processed" / (issue_key + ".json"), {
            "version": 1, "digest": issue_key, "status": "processed",
            "inbox": {"kind": "linear_issue", "title": "Public issue title", "reference": "TEAM-17",
                      "receivedAt": 9, "url": "https://linear.app/acme/issue/TEAM-17",
                      "sourceLinearIssueId": issue_id}})
        queue._atomic_json(linear_root / "processed" / (comment_key + ".json"), {
            "version": 1, "digest": comment_key, "status": "processed",
            "inbox": dict(linear_summary, receivedAt=11)})
        history = queue.ticket_history(linear_root, "linear_issues", "linear", comment_key)
        self.assertEqual(history["reference"], "TEAM-17")
        self.assertTrue(all(event["reference"] == "TEAM-17" for event in history["events"]))
        self.assertNotIn(issue_id, json.dumps(history))

    def test_ticket_history_accepts_legacy_issue_receipt_and_rejects_corrupt_summary(self):
        legacy_id = "6" * 64
        legacy = self.root / "processed" / (legacy_id + ".json")
        queue._atomic_json(legacy, {"version": 1, "digest": legacy_id, "status": "processed",
            "inbox": {"kind": "issue", "title": "Legacy safe title", "reference": "#3",
                      "receivedAt": 12}})
        history = queue.ticket_history(self.root, "github_issues", "github", legacy_id)
        self.assertEqual(history["events"][0]["title"], "Legacy safe title")
        self.assertEqual(history["events"][0]["url"], "")

        corrupt_id = "7" * 64
        queue._atomic_json(self.root / "processed" / (corrupt_id + ".json"), {
            "version": 1, "digest": corrupt_id, "status": "processed",
            "inbox": {"kind": "issue", "title": "Bad", "reference": "#4", "receivedAt": 13,
                      "body": "private webhook body"}})
        with self.assertRaisesRegex(ValueError, "unavailable"):
            queue.ticket_history(self.root, "github_issues", "github", corrupt_id)
        for args in (("github_check_runs", "github", legacy_id),
                     ("github_issues", "linear", legacy_id),
                     ("github_issues", "github", "invalid")):
            with self.assertRaises(ValueError):
                queue.ticket_history(self.root, *args)

    def test_recent_inbox_rejects_wrong_source_and_caps_limit(self):
        with self.assertRaises(ValueError):
            queue.recent(self.root, "linear_issues", "github")
        with self.assertRaises(ValueError):
            queue.recent(self.root, "github_issues", "github", limit=101)

    def test_status_fails_closed_on_symlinked_record(self):
        record = self.root / "failed" / ("a" * 64 + ".json")
        record.symlink_to(self.root / ".queue.lock")
        with self.assertRaises(ValueError):
            queue.status(self.root)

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
        self.assertNotIn("Private issue body", receipt)
        self.assertEqual(json.loads(receipt)["status"], "failed")
        self.assertEqual(queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues"), "queued")
        self.assertEqual(len(list((self.root / "pending").glob("*.json"))), 1)

    def test_corrupt_pending_records_are_quarantined_without_blocking_valid_issues(self):
        for issue_id in (81, 82, 83, 84, 85, 86, 87, 88, 89, 90):
            raw, signature = self.signed(issue_id, title="Private issue " + str(issue_id))
            queue.enqueue(self.root, self.policy, raw, signature, self.secret, "issues")
        pending = sorted((self.root / "pending").glob("*.json"))
        pending[0].write_text("{not-json")
        payload = json.loads(pending[1].read_text())
        payload["nextAttemptAt"] = "not-a-time"
        pending[1].write_text(json.dumps(payload))
        payload = json.loads(pending[2].read_text())
        payload["attempts"] = -1
        pending[2].write_text(json.dumps(payload))
        payload = json.loads(pending[3].read_text())
        payload["version"] = True
        pending[3].write_text(json.dumps(payload))
        payload = json.loads(pending[4].read_text())
        payload["nextAttemptAt"] = float("nan")
        pending[4].write_text(json.dumps(payload))
        payload = json.loads(pending[5].read_text())
        payload.pop("digest")
        pending[5].write_text(json.dumps(payload))
        payload = json.loads(pending[6].read_text())
        payload["digest"] = {"private": "Private issue body"}
        pending[6].write_text(json.dumps(payload))
        payload = json.loads(pending[7].read_text())
        payload["digest"] = "Private issue title and body"
        pending[7].write_text(json.dumps(payload))
        payload = json.loads(pending[8].read_text())
        expected_digest = hashlib.sha256(base64.b64decode(payload["body"], validate=True)).hexdigest()
        payload["digest"] = "0" * 64 if expected_digest != "0" * 64 else "1" * 64
        pending[8].write_text(json.dumps(payload))
        redelivery = (base64.b64decode(payload["body"], validate=True), payload["signature"])
        processed = []

        def process(policy, command, text, **kwargs):
            processed.append(text)
            return {"state": "proposal_ready", "requestId": REQUEST_ID}

        self.assertTrue(queue.process_one(self.root, self.policy, self.secret, process=process, now=100))
        self.assertEqual(len(processed), 1)
        self.assertEqual(len(list((self.root / "processed").glob("*.json"))), 1)
        failed = list((self.root / "failed").glob("*.json"))
        self.assertEqual(len(failed), 9)
        receipts = {receipt.name: json.loads(receipt.read_text()) for receipt in failed}
        self.assertEqual(receipts[pending[8].name]["digest"], expected_digest)
        for receipt in failed:
            value = json.loads(receipt.read_text())
            self.assertEqual(set(value), {"version", "digest", "status"})
            self.assertEqual(value["status"], "failed")
            self.assertEqual(len(value["digest"]), 64)
            self.assertTrue(all(char in "0123456789abcdef" for char in value["digest"]))
            self.assertNotIn("Private issue", receipt.read_text())
        self.assertEqual(queue.enqueue(self.root, self.policy, redelivery[0], redelivery[1],
                                       self.secret, "issues"), "queued")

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
