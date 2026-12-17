"""Verify raw webhook bytes supplied by an existing trusted host receiver."""
import hashlib
import hmac
import json
import os
import time


def verify(policy, raw):
    source = policy["source"]
    secret = os.environ["CONSOLE_EVENT_SECRET"]
    signature = os.environ["CONSOLE_EVENT_SIGNATURE"]
    if not secret or not raw or len(raw) > 65536:
        raise ValueError
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if source == "github":
        expected = "sha256=" + expected
    if not hmac.compare_digest(expected, signature):
        raise ValueError
    event = json.loads(raw)
    if source == "github":
        if event["repository"]["full_name"] != policy["repository"]:
            raise ValueError
        kinds = [k for k in ("comment", "review", "check_run") if k in event]
        if len(kinds) > 1 or (kinds or ["issue"])[0] != policy["eventKind"]:
            raise ValueError
        if "review" in event or "comment" in event:
            obj = event.get("comment") or event.get("review")
            if event["action"] not in ("submitted", "created") or not obj["body"].strip():
                raise ValueError
        elif "check_run" in event:
            obj = event["check_run"]
            if event["action"] != "completed" or obj["conclusion"] != "failure":
                raise ValueError
        else:
            obj = event["issue"]
            if event["action"] != "opened":
                raise ValueError
    elif source == "linear":
        if (type(event["webhookTimestamp"]) is not int or event["organizationId"] != policy["organization"] or event["type"] != "Issue"
                or event["action"] != "create" or abs(event["webhookTimestamp"]/1000-time.time()) > 60):
            raise ValueError
        obj = event["data"]
    else:
        raise ValueError
    if str(obj["id"]) != policy["eventObjectId"]:
        raise ValueError
    return raw.decode("utf-8")
