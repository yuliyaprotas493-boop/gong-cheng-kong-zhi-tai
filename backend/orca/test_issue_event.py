import hashlib
import hmac
import json
import os
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import issue_event


class SignedEvents(unittest.TestCase):
    def signed(self, policy, event, tamper=False, event_name=None, allow_ignored=False):
        raw = json.dumps(event).encode()
        secret = os.urandom(20).hex()
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if policy["source"] == "github":
            signature = "sha256=" + signature
        with patch.dict(os.environ, CONSOLE_EVENT_SECRET=secret, CONSOLE_EVENT_SIGNATURE=signature):
            return issue_event.verify(policy, raw + (b" " if tamper else b""), event_name=event_name,
                                      allow_ignored=allow_ignored)

    def test_github_scope_and_integrity(self):
        policy = dict(source="github", repository="org/repo", eventKind="issue", eventObjectId="42")
        event = dict(repository=dict(full_name="org/repo"), issue=dict(id=42), action="opened")
        self.assertEqual(json.loads(self.signed(policy, event)), event)
        for change in (dict(repository="other/repo"), dict(eventKind="review"), dict(eventObjectId="41")):
            with self.assertRaises(ValueError):
                self.signed({**policy, **change}, event)
        with self.assertRaises(ValueError):
            self.signed(policy, event, True)

    def test_github_issue_close_and_reopen_are_scoped_status_events(self):
        policy = dict(source="github", repository="org/repo", eventKind="issue", acceptNewIssues=True)
        updated_at = datetime.now(timezone.utc).isoformat()
        issue = dict(id=42, number=17, title="Fix reports", body="Keep output readable.",
                     state="closed", updated_at=updated_at)
        event = dict(repository=dict(full_name="org/repo"), action="closed", issue=issue)
        self.assertEqual(json.loads(self.signed(policy, event)), event)

        reopened = dict(event, action="reopened", issue=dict(issue, state="open"))
        self.assertEqual(json.loads(self.signed(policy, reopened)), reopened)
        future = dict(event, issue=dict(issue, updated_at="2099-01-01T00:00:00+00:00"))
        for bad_event in (
                dict(event, action="edited"),
                dict(event, issue=dict(issue, state="open")),
                dict(reopened, issue=dict(issue, state="closed")),
                dict(event, issue=dict(issue, updated_at="not-a-time")),
                dict(event, issue=dict(issue, updated_at="2026-12-18T03:53:07")),
                dict(event, issue=dict(issue, pull_request={"url": "https://example.invalid"})),
                dict(event, repository=dict(full_name="other/repo")), future):
            with self.assertRaises(ValueError):
                self.signed(policy, bad_event)

    def test_github_issue_status_ttl_is_enforced_at_ingress(self):
        now = 1_800_000_000
        policy = dict(source="github", repository="org/repo", eventKind="issue",
                      acceptNewIssues=True, proposalTtlSeconds=60)
        secret = "github-issue-status-ttl-secret"

        def verify(action, event_at):
            state = "closed" if action == "closed" else "open"
            event = dict(repository=dict(full_name="org/repo"), action=action,
                         issue=dict(id=42, number=17, title="Fix reports", body="Details", state=state,
                                    updated_at=datetime.fromtimestamp(event_at, timezone.utc).isoformat()))
            raw = json.dumps(event, separators=(",", ":")).encode()
            signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return issue_event.verify(policy, raw, secret=secret, signature=signature,
                                      event_name="issues", now=now)

        for action in ("closed", "reopened"):
            self.assertEqual(json.loads(verify(action, now - 59))["action"], action)
            self.assertEqual(json.loads(verify(action, now + 300))["action"], action)
            for timestamp in (now - 60, now - 600, now + 301):
                with self.assertRaises(ValueError):
                    verify(action, timestamp)

    def test_github_issue_updates_require_opt_in_and_real_title_or_body_changes(self):
        policy = dict(source="github", repository="org/repo", eventKind="issue", acceptNewIssues=True)
        issue = dict(id=42, number=17, title="Improve reports", body="New details.",
                     updated_at=datetime.now(timezone.utc).isoformat())
        event = dict(repository=dict(full_name="org/repo"), action="edited", issue=issue,
                     changes={"title": {"from": "Fix reports"},
                              "body": {"from": "Old details."}})
        raw = json.dumps(event).encode()
        with self.assertRaises(ValueError):
            self.signed(policy, event, event_name="issues")
        self.assertEqual(self.signed(policy, event, event_name="issues", allow_ignored=True), raw.decode())
        enabled = dict(policy, acceptIssueUpdates=True)
        self.assertEqual(json.loads(self.signed(enabled, event, event_name="issues")), event)

        for changed in (
                dict(event, issue=dict(issue, pull_request={"url": "https://example.invalid"})),
                dict(event, changes={"title": {"from": "Improve reports"}}),
                dict(event, changes={"body": {"from": "New details."}}),
                dict(event, changes={"assignees": {"from": []}}),
                dict(event, issue=dict(issue, updated_at="not-a-time")),
                dict(event, issue=dict(issue, updated_at="2026-12-18T03:53:07")),
                dict(event, changes={"body": {"from": "bad\x00text"}})):
            with self.assertRaises(ValueError):
                self.signed(enabled, changed, event_name="issues")
        with self.assertRaises(ValueError):
            self.signed(dict(enabled, acceptIssueUpdates=1), event, event_name="issues")
        with self.assertRaises(ValueError):
            self.signed(dict(enabled, eventKind="check_run"), event, event_name="issues")

    def test_github_issue_update_ttl_is_enforced_at_ingress(self):
        now = 1_800_000_000
        policy = dict(source="github", repository="org/repo", eventKind="issue",
                      acceptNewIssues=True, acceptIssueUpdates=True, proposalTtlSeconds=60)
        secret = "github-issue-update-ttl-secret"

        def verify(updated_at):
            event = dict(repository=dict(full_name="org/repo"), action="edited",
                         issue=dict(id=42, number=17, title="Improve reports", body="New details.",
                                    updated_at=datetime.fromtimestamp(updated_at, timezone.utc).isoformat()),
                         changes={"title": {"from": "Fix reports"}})
            raw = json.dumps(event, separators=(",", ":")).encode()
            signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return issue_event.verify(policy, raw, secret=secret, signature=signature,
                                      event_name="issues", now=now)

        self.assertEqual(json.loads(verify(now - 59))["issue"]["title"], "Improve reports")
        for timestamp in (now - 60, now - 600, now + 301):
            with self.assertRaises(ValueError):
                verify(timestamp)

    def test_github_issue_opened_ttl_is_enforced_at_ingress(self):
        now = 1_800_000_000
        policy = dict(source="github", repository="org/repo", eventKind="issue",
                      acceptNewIssues=True, proposalTtlSeconds=60)
        secret = "github-issue-opened-ttl-secret"

        def verify(created_at):
            issue = dict(id=42, number=17, title="Fix reports", body="Details")
            if created_at is not None:
                issue["created_at"] = created_at
            event = dict(repository=dict(full_name="org/repo"), action="opened",
                         issue=issue)
            raw = json.dumps(event, separators=(",", ":")).encode()
            signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return issue_event.verify(policy, raw, secret=secret, signature=signature,
                                      event_name="issues", now=now)

        fresh = datetime.fromtimestamp(now - 59, timezone.utc).isoformat()
        self.assertEqual(json.loads(verify(fresh))["action"], "opened")
        for timestamp in (
                datetime.fromtimestamp(now - 60, timezone.utc).isoformat(),
                datetime.fromtimestamp(now - 600, timezone.utc).isoformat(),
                datetime.fromtimestamp(now + 301, timezone.utc).isoformat(),
                "2027-01-15T08:00:00", "not-a-time", None):
            with self.assertRaises(ValueError):
                verify(timestamp)

    def test_github_issue_comment_ttl_is_enforced_at_ingress(self):
        now = 1_800_000_000
        policy = dict(source="github", repository="org/repo", eventKind="issue",
                      acceptNewIssues=True, acceptIssueComments=True, issueCommenterIds=[19],
                      proposalTtlSeconds=60)
        secret = "github-issue-comment-ttl-secret"

        def verify(created_at, author_id=19, allow_ignored=False):
            event = dict(repository=dict(full_name="org/repo"), action="created",
                         issue=dict(id=42, number=17, title="Fix reports"),
                         comment=dict(id=83, body="Please clarify the report.", user=dict(id=author_id),
                                      created_at=datetime.fromtimestamp(created_at, timezone.utc).isoformat()))
            raw = json.dumps(event, separators=(",", ":")).encode()
            signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            result = issue_event.verify(policy, raw, secret=secret, signature=signature,
                                        event_name="issue_comment", now=now, allow_ignored=allow_ignored)
            return result, event

        fresh, _ = verify(now - 59)
        self.assertIn("Please clarify the report.", fresh)
        for timestamp in (now - 60, now - 901, now + 301):
            with self.assertRaises(ValueError):
                verify(timestamp)
        ignored, event = verify(now - 901, author_id=88, allow_ignored=True)
        self.assertEqual(json.loads(ignored), event)

    def test_linear_expiry(self):
        policy = dict(source="linear", organization="team", eventObjectId="a")
        event = dict(organizationId="team", type="Issue", action="create",
                     webhookTimestamp=int(time.time()*1000), data=dict(id="a"))
        self.assertEqual(json.loads(self.signed(policy, event)), event)
        event["webhookTimestamp"] -= 90000
        with self.assertRaises(ValueError):
            self.signed(policy, event)

    def test_linear_new_issue_scope_integrity_and_received_time(self):
        now = 1_800_000_000.0
        policy = dict(source="linear", organization="dc844923-f9a4-40a3-825c-dea7747e57d6",
                      eventKind="issue", acceptNewIssues=True)
        event = dict(organizationId=policy["organization"], type="Issue", action="create",
                     webhookTimestamp=int(now * 1000),
                     data=dict(id="2174add1-f7c8-44e3-bbf3-2d60b5ea8bc9", identifier="TEAM-17",
                               title="Fix reports", description="Keep output readable."))
        secret = "linear-webhook-secret"
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(json.loads(issue_event.verify(policy, raw, secret=secret,
                         signature=signature, now=now)), event)
        with self.assertRaises(ValueError):
            issue_event.verify(policy, raw, secret=secret, signature="0" * 64, now=now)
        for change in (
                dict(organizationId="other"), dict(type="Comment"), dict(action="update"),
                dict(webhookTimestamp=int((now - 61) * 1000)),
                dict(data=dict(event["data"], title="")),
                dict(data=dict(event["data"], identifier="TEAM/17")),
                dict(data=dict(event["data"], description=17))):
            bad_event = dict(event, **change)
            bad_raw = json.dumps(bad_event, separators=(",", ":")).encode()
            bad_signature = hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, bad_raw, secret=secret, signature=bad_signature, now=now)
        self.assertEqual(issue_event.verify(policy, raw, secret=secret, signature=signature,
                         now=now + 61, check_timestamp=False), raw.decode())
        ignored = dict(event, type="Comment", action="update")
        ignored_raw = json.dumps(ignored, separators=(",", ":")).encode()
        ignored_signature = hmac.new(secret.encode(), ignored_raw, hashlib.sha256).hexdigest()
        self.assertEqual(issue_event.verify(policy, ignored_raw, secret=secret,
                         signature=ignored_signature, allow_ignored=True), ignored_raw.decode())

    def test_linear_issue_updates_require_opt_in_and_content_changes(self):
        now = 1_800_000_000.0
        policy = dict(source="linear", organization="dc844923-f9a4-40a3-825c-dea7747e57d6",
                      eventKind="issue", acceptNewIssues=True)
        event = dict(organizationId=policy["organization"], type="Issue", action="update",
                     webhookTimestamp=int(now * 1000),
                     updatedFrom=dict(title="Fix reports", description="Old description"),
                     data=dict(id="2174add1-f7c8-44e3-bbf3-2d60b5ea8bc9", identifier="TEAM-17",
                               title="Improve reports", description="New description"))
        secret = "linear-update-secret"

        def signed(value):
            raw = json.dumps(value, separators=(",", ":")).encode()
            signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return raw, signature

        raw, signature = signed(event)
        with self.assertRaises(ValueError):
            issue_event.verify(policy, raw, secret=secret, signature=signature, now=now)
        self.assertEqual(issue_event.verify(policy, raw, secret=secret, signature=signature,
                         now=now, allow_ignored=True), raw.decode())
        enabled = dict(policy, acceptIssueUpdates=True)
        self.assertEqual(json.loads(issue_event.verify(enabled, raw, secret=secret,
                         signature=signature, now=now)), event)

        metadata_only = dict(event, updatedFrom={"stateId": None})
        metadata_raw, metadata_signature = signed(metadata_only)
        with self.assertRaises(ValueError):
            issue_event.verify(enabled, metadata_raw, secret=secret,
                               signature=metadata_signature, now=now)
        self.assertEqual(issue_event.verify(enabled, metadata_raw, secret=secret,
                         signature=metadata_signature, now=now, allow_ignored=True),
                         metadata_raw.decode())

        malformed_previous = dict(event, updatedFrom={"description": 17})
        bad_raw, bad_signature = signed(malformed_previous)
        with self.assertRaises(ValueError):
            issue_event.verify(enabled, bad_raw, secret=secret,
                               signature=bad_signature, now=now)

    def test_linear_issue_status_updates_require_opt_in_and_state_change(self):
        now = 1_800_000_000.0
        policy = dict(source="linear", organization="dc844923-f9a4-40a3-825c-dea7747e57d6",
                      eventKind="issue", acceptNewIssues=True)
        event = dict(organizationId=policy["organization"], type="Issue", action="update",
                     webhookTimestamp=int(now * 1000), updatedFrom={"stateId": "s-review"},
                     data=dict(id="2174add1-f7c8-44e3-bbf3-2d60b5ea8bc9", identifier="TEAM-17",
                               title="Fix reports", description="Keep output readable.",
                               state={"id": "s-done", "name": "Done", "type": "completed"}))
        secret = "linear-status-secret"

        def signed(value):
            raw = json.dumps(value, separators=(",", ":")).encode()
            signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return raw, signature

        raw, signature = signed(event)
        with self.assertRaises(ValueError):
            issue_event.verify(policy, raw, secret=secret, signature=signature, now=now)
        self.assertEqual(issue_event.verify(policy, raw, secret=secret, signature=signature,
                         now=now, allow_ignored=True), raw.decode())

        enabled = dict(policy, acceptIssueStatusUpdates=True)
        self.assertEqual(json.loads(issue_event.verify(enabled, raw, secret=secret,
                         signature=signature, now=now)), event)
        for unchanged in (dict(event, updatedFrom={"stateId": "s-done"}),
                          dict(event, updatedFrom={"priority": 2})):
            unchanged_raw, unchanged_signature = signed(unchanged)
            self.assertEqual(issue_event.verify(enabled, unchanged_raw, secret=secret,
                             signature=unchanged_signature, now=now, allow_ignored=True),
                             unchanged_raw.decode())

        invalid_policy = dict(enabled, acceptIssueStatusUpdates=1)
        with self.assertRaises(ValueError):
            issue_event.verify(invalid_policy, raw, secret=secret, signature=signature, now=now)
        for invalid in (dict(event, updatedFrom={"stateId": 17}),
                        dict(event, data=dict(event["data"], state={"id": "s-done", "name": ""})),
                        dict(event, data=dict(event["data"], state={"id": "bad id", "name": "Done"}))):
            invalid_raw, invalid_signature = signed(invalid)
            with self.assertRaises(ValueError):
                issue_event.verify(enabled, invalid_raw, secret=secret,
                                   signature=invalid_signature, now=now)

    def test_linear_issue_comments_require_opt_in_and_allowlisted_author(self):
        now = 1_800_000_000.0
        organization = "dc844923-f9a4-40a3-825c-dea7747e57d6"
        author_id = "aacdca22-6266-4c0a-ab3c-8fa70a26765c"
        policy = dict(source="linear", organization=organization,
                      eventKind="issue", acceptNewIssues=True)
        event = dict(organizationId=organization, type="Comment", action="create",
                     webhookTimestamp=int(now * 1000),
                     data=dict(id="77217de3-fb52-4dad-bb9a-b356beb93de8",
                               issueId="539068e2-ae88-4d09-bd75-22eb4a59612f",
                               body="Please clarify the report output.", userId=author_id))
        secret = "linear-comment-secret"

        def signed(value):
            raw = json.dumps(value, separators=(",", ":")).encode()
            signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return raw, signature

        raw, signature = signed(event)
        with self.assertRaises(ValueError):
            issue_event.verify(policy, raw, secret=secret, signature=signature, now=now)
        self.assertEqual(issue_event.verify(policy, raw, secret=secret, signature=signature,
                         now=now, allow_ignored=True), raw.decode())
        enabled = dict(policy, acceptIssueComments=True, issueCommenterIds=[author_id])
        self.assertEqual(json.loads(issue_event.verify(enabled, raw, secret=secret,
                         signature=signature, now=now)), event)
        self.assertTrue(issue_event.linear_comment_author_allowed(enabled, event))
        for invalid_policy in (
                dict(enabled, issueCommenterIds=[]),
                dict(enabled, issueCommenterIds=[author_id, author_id.upper()]),
                dict(enabled, issueCommenterIds=[19]),
                dict(enabled, issueCommenterIds=["not-a-uuid"]),
                dict(enabled, eventObjectId=event["data"]["id"])):
            with self.assertRaises(ValueError):
                issue_event.verify(invalid_policy, raw, secret=secret, signature=signature, now=now)

        unlisted = dict(event, data=dict(event["data"], userId="b5ea5f1f-8adc-4f52-b4bd-ab4e84cf51ba"))
        unlisted_raw, unlisted_signature = signed(unlisted)
        with self.assertRaises(ValueError):
            issue_event.verify(enabled, unlisted_raw, secret=secret,
                               signature=unlisted_signature, now=now)
        self.assertEqual(issue_event.verify(enabled, unlisted_raw, secret=secret,
                         signature=unlisted_signature, now=now, allow_ignored=True),
                         unlisted_raw.decode())
        self.assertFalse(issue_event.linear_comment_author_allowed(enabled, unlisted))

        for invalid in (
                dict(event, action="update"),
                dict(event, data=dict(event["data"], id="bad-id")),
                dict(event, data=dict(event["data"], issueId="bad-id")),
                dict(event, data=dict(event["data"], body="")),
                dict(event, data=dict(event["data"], body="bad\x00text")),
                dict(event, data=dict(event["data"], userId=None))):
            bad_raw, bad_signature = signed(invalid)
            with self.assertRaises(ValueError):
                issue_event.verify(enabled, bad_raw, secret=secret,
                                   signature=bad_signature, now=now)

    def test_delivery_feedback_is_revision_scoped(self):
        commit = "a" * 40
        policy = dict(source="github", repository="org/repo", eventKind="check_run",
                      eventObjectId="42", deliveryCommit=commit, checkAppId=7)
        check = dict(id=42, conclusion="failure", head_sha=commit, app=dict(id=7))
        event = dict(repository=dict(full_name="org/repo"), check_run=check, action="completed")
        self.assertEqual(json.loads(self.signed(policy, event)), event)
        self.assertEqual(json.loads(self.signed(policy, event, event_name="check_run")), event)
        for delta in (dict(head_sha="b"*40), dict(app=dict(id=8)), dict(conclusion="success")):
            with self.assertRaises(ValueError):
                self.signed(policy, dict(event, check_run=dict(check, **delta)))
        policy.update(eventKind="comment", pullNumber=3, reviewerIds=[19], allowedPaths=["a.txt"])
        comment = dict(id=42, body="revise", user=dict(id=19), commit_id=commit,
                       path="a.txt", line=4, side="RIGHT")
        event = dict(repository=dict(full_name="org/repo"), comment=comment, action="created",
                     pull_request=dict(number=3, head=dict(sha=commit)))
        self.assertEqual(json.loads(self.signed(policy, event)), event)
        for delta in (dict(commit_id="b"*40), dict(user=dict(id=20)), dict(path="other"), dict(line=None)):
            with self.assertRaises(ValueError):
                self.signed(policy, dict(event, comment=dict(comment, **delta)))

    def test_failed_check_run_policy_pins_delivery_and_accepts_per_run_ids(self):
        commit = "c" * 40
        now = 1_800_000_000
        policy = dict(source="github", repository="org/repo", eventKind="check_run",
                      acceptFailedCheckRuns=True, deliveryCommit=commit, checkAppId=7)
        check = dict(id=91, conclusion="failure", head_sha=commit, app=dict(id=7),
                     name="unit tests", completed_at=datetime.fromtimestamp(now - 1, timezone.utc).isoformat(),
                     output=dict(title="Failed", summary="See test output."))
        event = dict(repository=dict(full_name="org/repo"), check_run=check, action="completed")
        raw = json.dumps(event).encode()
        secret = "check-run-secret"
        signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(json.loads(issue_event.verify(policy, raw, secret=secret,
                         signature=signature, event_name="check_run", now=now)), event)
        for completed_at in (now - 3600, now + 301):
            stale = dict(event, check_run=dict(check, completed_at=
                         datetime.fromtimestamp(completed_at, timezone.utc).isoformat()))
            stale_raw = json.dumps(stale).encode()
            stale_signature = "sha256=" + hmac.new(secret.encode(), stale_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, stale_raw, secret=secret, signature=stale_signature,
                                   event_name="check_run", now=now)
        for changed in (
                dict(repository=dict(full_name="other/repo")),
                dict(check_run=dict(check, head_sha="d" * 40)),
                dict(check_run=dict(check, app=dict(id=8))),
                dict(check_run=dict(check, conclusion="success")),
                dict(check_run=dict(check, id=True)),
                dict(action="requested")):
            bad_raw = json.dumps(dict(event, **changed)).encode()
            bad_signature = "sha256=" + hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, bad_raw, secret=secret,
                                   signature=bad_signature, event_name="check_run", now=now)
        with self.assertRaises(ValueError):
            issue_event.verify(dict(policy, eventObjectId="91"), raw, secret=secret,
                               signature=signature, event_name="check_run", now=now)
        with self.assertRaises(ValueError):
            issue_event.verify(policy, raw, secret=secret, signature=signature, event_name="issues", now=now)

    def test_delivery_pull_request_feedback_is_event_and_revision_scoped(self):
        commit = "e" * 40
        now = 1_800_000_000.0
        policy = dict(source="github", repository="org/repo", eventKind="pull_request_feedback",
                      acceptDeliveryFeedback=True, deliveryCommit=commit, pullNumber=3, proposalTtlSeconds=900,
                      reviewerIds=[19], allowedPaths=["src/app.py"])
        review = dict(id=61, state="changes_requested", body="Please fix the parsing edge case.",
                      commit_id=commit, submitted_at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
                      user=dict(id=19))
        event = dict(repository=dict(full_name="org/repo"), action="submitted", review=review,
                     pull_request=dict(number=3, head=dict(sha=commit)))
        raw = json.dumps(event).encode()
        secret = "review-webhook-secret"
        signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(json.loads(issue_event.verify(policy, raw, secret=secret, signature=signature,
                         event_name="pull_request_review", now=now)), event)
        for changed in (
                dict(repository=dict(full_name="other/repo")),
                dict(pull_request=dict(number=4, head=dict(sha=commit))),
                dict(pull_request=dict(number=3, head=dict(sha="f" * 40))),
                dict(review=dict(review, commit_id="f" * 40)),
                dict(review=dict(review, user=dict(id=20))),
                dict(review=dict(review, state="approved")),
                dict(action="edited")):
            bad = dict(event, **changed)
            bad_raw = json.dumps(bad).encode()
            bad_signature = "sha256=" + hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, bad_raw, secret=secret, signature=bad_signature,
                                   event_name="pull_request_review", now=now)
        with self.assertRaises(ValueError):
            issue_event.verify(policy, raw, secret=secret, signature=signature, event_name="issues", now=now)

        for delta, should_accept in ((-899, True), (-900, False), (300, True), (301, False)):
            timed = dict(event, review=dict(review, submitted_at=datetime.fromtimestamp(
                now + delta, timezone.utc).isoformat()))
            timed_raw = json.dumps(timed).encode()
            timed_sig = "sha256=" + hmac.new(secret.encode(), timed_raw, hashlib.sha256).hexdigest()
            if should_accept:
                self.assertEqual(json.loads(issue_event.verify(policy, timed_raw, secret=secret,
                                 signature=timed_sig, event_name="pull_request_review", now=now)), timed)
            else:
                with self.assertRaises(ValueError):
                    issue_event.verify(policy, timed_raw, secret=secret, signature=timed_sig,
                                       event_name="pull_request_review", now=now)
        for timestamp in ("not-a-date", datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None).isoformat()):
            timed = dict(event, review=dict(review, submitted_at=timestamp))
            timed_raw = json.dumps(timed).encode()
            timed_sig = "sha256=" + hmac.new(secret.encode(), timed_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, timed_raw, secret=secret, signature=timed_sig,
                                   event_name="pull_request_review", now=now)

        comment = dict(id=62, body="This branch needs a guard.", user=dict(id=19), commit_id=commit,
                      path="src/app.py", line=4, side="RIGHT",
                      created_at=datetime.fromtimestamp(now, timezone.utc).isoformat())
        inline = dict(repository=dict(full_name="org/repo"), action="created", comment=comment,
                      pull_request=dict(number=3, head=dict(sha=commit)))
        inline_raw = json.dumps(inline).encode()
        inline_sig = "sha256=" + hmac.new(secret.encode(), inline_raw, hashlib.sha256).hexdigest()
        self.assertEqual(json.loads(issue_event.verify(policy, inline_raw, secret=secret,
                         signature=inline_sig, event_name="pull_request_review_comment", now=now)), inline)
        for delta in (dict(path="other.py"), dict(line=None), dict(side="LEFT"),
                      dict(commit_id="f" * 40), dict(user=dict(id=20))):
            bad = dict(inline, comment=dict(comment, **delta))
            bad_raw = json.dumps(bad).encode()
            bad_sig = "sha256=" + hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, bad_raw, secret=secret, signature=bad_sig,
                                   event_name="pull_request_review_comment", now=now)

    def test_new_issue_trigger_is_repo_scoped_and_header_checked(self):
        policy = dict(source="github", repository="org/repo", eventKind="issue", acceptNewIssues=True)
        issue = dict(id=73, number=12, title="Fix reports", body="Details",
                     created_at=datetime.now(timezone.utc).isoformat())
        event = dict(repository=dict(full_name="org/repo"), issue=issue, action="opened")
        raw = json.dumps(event).encode()
        secret = "test-webhook-secret"
        signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(json.loads(issue_event.verify(policy, raw, secret=secret,
                         signature=signature, event_name="issues")), event)
        for bad_policy, bad_name, bad_event in (
                (dict(policy, repository="other/repo"), "issues", event),
                (policy, "issue_comment", event),
                (policy, "issues", dict(event, action="edited")),
                (policy, "issues", dict(event, issue=dict(issue, id=True)))):
            bad_raw = json.dumps(bad_event).encode()
            bad_signature = "sha256=" + hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            issue_event.verify(bad_policy, bad_raw, secret=secret,
                               signature=bad_signature, event_name=bad_name)

    def test_github_issue_comments_require_opt_in_and_allowlisted_issue_author(self):
        now = 1_800_000_000.0
        policy = dict(source="github", repository="org/repo", eventKind="issue",
                      acceptNewIssues=True, acceptIssueComments=True, issueCommenterIds=[19, 27])
        issue = dict(id=73, number=12, title="Fix reports", body="Keep output readable.")
        comment = dict(id=81, body="Please improve the report table.", user=dict(id=19),
                       created_at="2027-01-15T08:00:00Z")
        event = dict(repository=dict(full_name="org/repo"), action="created", issue=issue, comment=comment)
        raw = json.dumps(event).encode()
        secret = "issue-comment-webhook-secret"
        signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertEqual(json.loads(issue_event.verify(policy, raw, secret=secret,
                         signature=signature, event_name="issue_comment", now=now)), event)

        for changed_policy in (
                dict(policy, acceptIssueComments=False),
                dict(policy, issueCommenterIds=[]),
                dict(policy, issueCommenterIds=[19, 19]),
                dict(policy, issueCommenterIds=[True]),
                dict(policy, issueCommenterIds=[0]),
                dict(policy, eventObjectId="73")):
            with self.assertRaises(ValueError):
                issue_event.verify(changed_policy, raw, secret=secret, signature=signature,
                                   event_name="issue_comment", now=now)

        for changed in (
                dict(event, action="edited"),
                dict(event, issue=dict(issue, pull_request=dict(url="https://api.github.com/repos/org/repo/pulls/12"))),
                dict(event, issue=dict(issue, title="bad\x00title")),
                dict(event, comment=dict(comment, user=dict(id=88))),
                dict(event, comment=dict(comment, created_at="2027-01-15T08:06:00Z")),
                dict(event, comment=dict(comment, created_at="2027-01-15T08:00:00")),
                dict(event, comment=dict(comment, id=True))):
            bad_raw = json.dumps(changed).encode()
            bad_signature = "sha256=" + hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
            with self.assertRaises(ValueError):
                issue_event.verify(policy, bad_raw, secret=secret, signature=bad_signature,
                                   event_name="issue_comment", now=now)

        for ignored in (dict(event, action="edited"),
                        dict(event, issue=dict(issue, pull_request={}), comment=dict(comment, user=dict(id=88))),
                        dict(event, comment=dict(comment, user=dict(id=88)))):
            ignored_raw = json.dumps(ignored).encode()
            ignored_signature = "sha256=" + hmac.new(secret.encode(), ignored_raw, hashlib.sha256).hexdigest()
            self.assertEqual(issue_event.verify(policy, ignored_raw, secret=secret,
                             signature=ignored_signature, event_name="issue_comment", now=now,
                             allow_ignored=True), ignored_raw.decode())
