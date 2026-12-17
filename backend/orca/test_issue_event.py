import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import patch

import issue_event


class SignedEvents(unittest.TestCase):
    def signed(self, policy, event, tamper=False):
        raw = json.dumps(event).encode()
        secret = os.urandom(20).hex()
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if policy["source"] == "github":
            signature = "sha256=" + signature
        with patch.dict(os.environ, CONSOLE_EVENT_SECRET=secret, CONSOLE_EVENT_SIGNATURE=signature):
            return issue_event.verify(policy, raw + (b" " if tamper else b""))

    def test_github_scope_and_integrity(self):
        policy = dict(source="github", repository="org/repo", eventKind="issue", eventObjectId="42")
        event = dict(repository=dict(full_name="org/repo"), issue=dict(id=42), action="opened")
        self.assertEqual(json.loads(self.signed(policy, event)), event)
        for change in (dict(repository="other/repo"), dict(eventKind="review"), dict(eventObjectId="41")):
            with self.assertRaises(ValueError):
                self.signed({**policy, **change}, event)
        with self.assertRaises(ValueError):
            self.signed(policy, event, True)

    def test_linear_expiry(self):
        policy = dict(source="linear", organization="team", eventObjectId="a")
        event = dict(organizationId="team", type="Issue", action="create",
                     webhookTimestamp=int(time.time()*1000), data=dict(id="a"))
        self.assertEqual(json.loads(self.signed(policy, event)), event)
        event["webhookTimestamp"] -= 90000
        with self.assertRaises(ValueError):
            self.signed(policy, event)

    def test_delivery_feedback_is_revision_scoped(self):
        commit = "a" * 40
        policy = dict(source="github", repository="org/repo", eventKind="check_run",
                      eventObjectId="42", deliveryCommit=commit, checkAppId=7)
        check = dict(id=42, conclusion="failure", head_sha=commit, app=dict(id=7))
        event = dict(repository=dict(full_name="org/repo"), check_run=check, action="completed")
        self.assertEqual(json.loads(self.signed(policy, event)), event)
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

    def test_new_issue_trigger_is_repo_scoped_and_header_checked(self):
        policy = dict(source="github", repository="org/repo", eventKind="issue", acceptNewIssues=True)
        issue = dict(id=73, number=12, title="Fix reports", body="Details")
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
