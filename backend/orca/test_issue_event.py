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
