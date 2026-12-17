"""Verify raw webhook bytes supplied by an existing trusted host receiver."""
import hashlib
import hmac
import json
import os
import re
import time


def verify(policy, raw, *, secret=None, signature=None, event_name=None):
    source = policy["source"]
    secret = os.environ.get("CONSOLE_EVENT_SECRET", "") if secret is None else secret
    signature = os.environ.get("CONSOLE_EVENT_SIGNATURE", "") if signature is None else signature
    if not secret or not raw or len(raw) > 65536:
        raise ValueError
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if source == "github":
        expected = "sha256=" + expected
    if not hmac.compare_digest(expected, signature):
        raise ValueError
    event = json.loads(raw)
    if source == "github":
        if event_name is not None and (policy.get("eventKind") != "issue" or event_name != "issues"):
            raise ValueError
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
            if policy.get("acceptNewIssues") is True:
                if (policy["eventKind"] != "issue" or "eventObjectId" in policy or "deliveryCommit" in policy
                        or type(obj.get("id")) is not int or obj["id"] < 1
                        or type(obj.get("number")) is not int or obj["number"] < 1
                        or not isinstance(obj.get("title"), str) or not obj["title"].strip()
                        or len(obj["title"]) > 256 or obj.get("body") is not None and not isinstance(obj["body"], str)):
                    raise ValueError("invalid issue trigger policy or object")
        if "deliveryCommit" in policy:
            expected = policy["deliveryCommit"]
            if not re.fullmatch(r"[0-9a-f]{40}", expected):
                raise ValueError("invalid delivery commit")
            if "check_run" in event:
                if obj["head_sha"] != expected or obj["app"]["id"] != policy["checkAppId"]:
                    raise ValueError("check does not match delivery")
            elif "pull_request" in event and ("review" in event or "comment" in event):
                pr = event["pull_request"]
                if (pr["number"] != policy["pullNumber"] or pr["head"]["sha"] != expected
                        or obj.get("commit_id") != expected or obj["user"]["id"] not in policy["reviewerIds"]):
                    raise ValueError("review does not match delivery")
                if "comment" in event and (obj["path"] not in policy["allowedPaths"]
                        or type(obj.get("line")) is not int or obj["line"] < 1 or obj["side"] != "RIGHT"):
                    raise ValueError("invalid line comment")
            else:
                raise ValueError("delivery feedback required")
    elif source == "linear":
        if (type(event["webhookTimestamp"]) is not int or event["organizationId"] != policy["organization"] or event["type"] != "Issue"
                or event["action"] != "create" or abs(event["webhookTimestamp"]/1000-time.time()) > 60):
            raise ValueError
        obj = event["data"]
    else:
        raise ValueError
    if not (source == "github" and policy.get("acceptNewIssues") is True):
        if str(obj["id"]) != policy["eventObjectId"]:
            raise ValueError
    return raw.decode("utf-8")
