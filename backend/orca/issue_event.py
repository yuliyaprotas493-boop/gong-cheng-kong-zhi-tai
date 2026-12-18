"""Verify raw webhook bytes supplied by an existing trusted host receiver."""
import hashlib
import hmac
import json
import math
import os
import re
import time
from datetime import datetime


def linear_update_changes_content(event):
    if not isinstance(event, dict) or not isinstance(event.get("updatedFrom"), dict):
        return False
    previous = event["updatedFrom"]
    current = event.get("data")
    if not isinstance(current, dict):
        return False
    return any(key in previous and previous[key] != current.get(key)
               for key in ("title", "description"))


def linear_issue_status_change(event):
    """Return a validated Linear workflow transition, or None for other edits."""
    if not isinstance(event, dict):
        return None
    previous = event.get("updatedFrom")
    if not isinstance(previous, dict) or "stateId" not in previous:
        return None
    old_id = previous["stateId"]
    data = event.get("data")
    state = data.get("state") if isinstance(data, dict) else None
    token = r"[A-Za-z0-9._:-]{1,128}"
    state_type = state.get("type") if isinstance(state, dict) else None
    if (old_id is not None and (not isinstance(old_id, str) or not re.fullmatch(token, old_id))
            or not isinstance(state, dict)
            or not isinstance(state.get("id"), str) or not re.fullmatch(token, state["id"])
            or not isinstance(state.get("name"), str) or not state["name"].strip()
            or len(state["name"]) > 128 or "\x00" in state["name"]
            or state_type is not None and (not isinstance(state_type, str)
                                           or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", state_type))):
        raise ValueError("invalid Linear issue workflow state")
    if old_id == state["id"]:
        return None
    return {"previousId": old_id, "id": state["id"], "name": state["name"], "type": state_type}


def linear_comment_author_allowed(policy, event):
    if (policy.get("acceptIssueComments") is not True or not isinstance(event, dict)
            or event.get("type") != "Comment" or event.get("action") != "create"):
        return False
    data = event.get("data")
    user_id = data.get("userId") if isinstance(data, dict) else None
    allowed = policy.get("issueCommenterIds", [])
    return (isinstance(user_id, str) and isinstance(allowed, list)
            and any(isinstance(item, str) and item.casefold() == user_id.casefold() for item in allowed))


def github_issue_update_changes(event):
    if not isinstance(event, dict) or event.get("action") != "edited":
        return []
    issue = event.get("issue")
    changes = event.get("changes")
    if (not isinstance(issue, dict) or "pull_request" in issue
            or not isinstance(changes, dict) or not changes
            or set(changes) - {"title", "body"}):
        raise ValueError("invalid GitHub issue-update fields")
    changed = []
    for field in ("title", "body"):
        if field not in changes:
            continue
        delta = changes[field]
        current = issue.get(field)
        if not isinstance(delta, dict) or "from" not in delta:
            raise ValueError("invalid prior GitHub issue text")
        previous = delta["from"]
        if field == "title":
            if (not isinstance(previous, str) or not previous.strip() or len(previous) > 256
                    or "\x00" in previous or previous == current):
                raise ValueError("invalid prior GitHub issue title")
        elif (previous is not None and (not isinstance(previous, str) or "\x00" in previous)
              or current is not None and (not isinstance(current, str) or "\x00" in current)
              or previous == current):
            raise ValueError("invalid prior GitHub issue body")
        changed.append(field)
    if not changed:
        raise ValueError("GitHub issue update did not change title or body")
    return changed


def github_pull_request_feedback_time(policy, event, *, now=None):
    """Return the signed feedback timestamp if it is timezone-aware and still fresh."""
    feedback = event.get("review") if isinstance(event, dict) else None
    if feedback is None and isinstance(event, dict):
        feedback = event.get("comment")
    timestamp_key = "submitted_at" if isinstance(event, dict) and "review" in event else "created_at"
    timestamp = feedback.get(timestamp_key) if isinstance(feedback, dict) else None
    if not isinstance(timestamp, str):
        raise ValueError("pull-request feedback timestamp required")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required for pull-request feedback timestamp")
        event_at = parsed.timestamp()
    except (OverflowError, OSError, TypeError, ValueError) as exc:
        raise ValueError("invalid pull-request feedback timestamp") from exc
    current = time.time() if now is None else now
    ttl = policy.get("proposalTtlSeconds", 3600)
    if type(ttl) is not int or not 60 <= ttl <= 604800:
        raise ValueError("invalid pull-request feedback TTL")
    if event_at > current + 300:
        raise ValueError("pull-request feedback timestamp is in the future")
    if min(event_at, current) + ttl <= current:
        raise ValueError("pull-request feedback has expired")
    return event_at


def github_event_freshness(policy, event_at, *, now=None, event_kind="GitHub event",
                           expired_message=None):
    """Reject GitHub proposal events outside their signed timestamp-based TTL."""
    current = time.time() if now is None else now
    ttl = policy.get("proposalTtlSeconds", 3600)
    if (type(current) not in (int, float) or type(ttl) is not int or not 60 <= ttl <= 604800):
        raise ValueError("invalid " + event_kind + " TTL or receipt time")
    try:
        finite_current = math.isfinite(current)
    except OverflowError:
        finite_current = False
    if not finite_current or current < 0:
        raise ValueError("invalid " + event_kind + " TTL or receipt time")
    if event_at > current + 300:
        raise ValueError(event_kind + " timestamp is in the future")
    if min(event_at, current) + ttl <= current:
        raise ValueError(expired_message or event_kind + " has expired")
    return event_at


def github_issue_update_time(policy, event, *, now=None):
    """Return the signed issue-edit time only while its proposal TTL is fresh."""
    issue = event.get("issue") if isinstance(event, dict) else None
    timestamp = issue.get("updated_at") if isinstance(issue, dict) else None
    if not isinstance(timestamp, str):
        raise ValueError("GitHub issue-update timestamp required")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
        event_at = parsed.timestamp()
    except (OverflowError, OSError, TypeError, ValueError) as exc:
        raise ValueError("invalid GitHub issue-update timestamp") from exc
    return github_event_freshness(policy, event_at, now=now, event_kind="GitHub issue-update",
                                  expired_message="GitHub issue update has expired")


def github_issue_opened_time(policy, event, *, now=None):
    """Return the signed Issue creation time only while its proposal TTL is fresh."""
    issue = event.get("issue") if isinstance(event, dict) else None
    timestamp = issue.get("created_at") if isinstance(issue, dict) else None
    if not isinstance(timestamp, str):
        raise ValueError("GitHub issue creation timestamp required")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
        event_at = parsed.timestamp()
    except (OverflowError, OSError, TypeError, ValueError) as exc:
        raise ValueError("invalid GitHub issue creation timestamp") from exc
    return github_event_freshness(policy, event_at, now=now, event_kind="GitHub issue",
                                  expired_message="GitHub issue has expired")


def verify(policy, raw, *, secret=None, signature=None, event_name=None, now=None,
           check_timestamp=True, allow_ignored=False):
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
        accept_checks = policy.get("acceptFailedCheckRuns") is True
        accept_feedback = policy.get("acceptDeliveryFeedback") is True
        accept_issue_updates = policy.get("acceptIssueUpdates", False)
        accept_issue_comments = policy.get("acceptIssueComments") is True
        if ("acceptIssueUpdates" in policy and type(accept_issue_updates) is not bool
                or accept_issue_updates and (policy.get("eventKind") != "issue"
                or policy.get("acceptNewIssues") is not True or "eventObjectId" in policy
                or "deliveryCommit" in policy)):
            raise ValueError("invalid issue-update policy")
        if ("acceptIssueComments" in policy and type(policy["acceptIssueComments"]) is not bool
                or accept_issue_comments and (policy.get("eventKind") != "issue"
                or policy.get("acceptNewIssues") is not True or "eventObjectId" in policy
                or "deliveryCommit" in policy)):
            raise ValueError("invalid issue-comment policy")
        commenter_ids = policy.get("issueCommenterIds")
        if accept_issue_comments:
            if (not isinstance(commenter_ids, list) or not commenter_ids
                    or any(type(value) is not int or value < 1 for value in commenter_ids)
                    or len(set(commenter_ids)) != len(commenter_ids)):
                raise ValueError("invalid issue-comment author allowlist")
        elif "issueCommenterIds" in policy:
            raise ValueError("issue-comment author allowlist requires opt-in")
        if accept_checks and (policy.get("eventKind") != "check_run"
                              or "eventObjectId" in policy or "deliveryCommit" not in policy):
            raise ValueError("invalid failed-check policy")
        if accept_feedback and (policy.get("eventKind") != "pull_request_feedback"
                                or "eventObjectId" in policy or "deliveryCommit" not in policy):
            raise ValueError("invalid delivery-feedback policy")
        if accept_feedback and event_name is None:
            raise ValueError("GitHub feedback event name required")
        if event_name is not None:
            if accept_feedback:
                if event_name not in ("pull_request_review", "pull_request_review_comment"):
                    raise ValueError
            elif not ((policy.get("eventKind") == "issue" and event_name == "issues")
                      or (accept_issue_comments and event_name == "issue_comment")
                      or (policy.get("eventKind") == "check_run" and event_name == "check_run")):
                raise ValueError
        if event["repository"]["full_name"] != policy["repository"]:
            raise ValueError
        if event_name == "issue_comment":
            if not accept_issue_comments:
                raise ValueError("issue comments are not enabled")
            if event.get("action") != "created":
                if allow_ignored:
                    return raw.decode("utf-8")
                raise ValueError("only created issue comments are accepted")
            issue = event.get("issue")
            comment = event.get("comment")
            if not isinstance(issue, dict) or not isinstance(comment, dict):
                raise ValueError("invalid issue-comment event")
            if "pull_request" in issue:
                if allow_ignored:
                    return raw.decode("utf-8")
                raise ValueError("pull-request issue comments are not accepted")
            author_id = comment.get("user", {}).get("id") if isinstance(comment.get("user"), dict) else None
            if (type(issue.get("id")) is not int or issue["id"] < 1
                    or type(issue.get("number")) is not int or issue["number"] < 1
                    or not isinstance(issue.get("title"), str) or not issue["title"].strip()
                    or len(issue["title"]) > 256 or "\x00" in issue["title"]
                    or type(comment.get("id")) is not int or comment["id"] < 1
                    or not isinstance(comment.get("body"), str) or not comment["body"].strip()
                    or "\x00" in comment["body"] or type(author_id) is not int or author_id < 1
                    or not isinstance(comment.get("created_at"), str)):
                raise ValueError("invalid issue-comment object")
            try:
                created = datetime.fromisoformat(comment["created_at"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("invalid issue-comment timestamp") from exc
            if created.tzinfo is None:
                raise ValueError("timezone required for issue-comment timestamp")
            try:
                created_at = created.timestamp()
            except (OverflowError, OSError, TypeError, ValueError) as exc:
                raise ValueError("invalid issue-comment timestamp") from exc
            current = time.time() if now is None else now
            if created_at > current + 300:
                raise ValueError("issue-comment timestamp is in the future")
            if author_id not in commenter_ids:
                if allow_ignored:
                    return raw.decode("utf-8")
                raise ValueError("issue-comment author is not allowed")
            github_event_freshness(policy, created_at, now=current,
                                   event_kind="GitHub issue-comment",
                                   expired_message="GitHub issue-comment has expired")
            return raw.decode("utf-8")
        kinds = [k for k in ("comment", "review", "check_run") if k in event]
        if len(kinds) > 1:
            raise ValueError
        if accept_feedback:
            if not kinds or kinds[0] not in ("review", "comment"):
                raise ValueError
        elif (kinds or ["issue"])[0] != policy["eventKind"]:
            raise ValueError
        expected_kind = ("review" if event_name == "pull_request_review" else
                         "comment" if event_name == "pull_request_review_comment" else None)
        if expected_kind is not None and kinds[0] != expected_kind:
            raise ValueError
        if "review" in event or "comment" in event:
            obj = event.get("comment") or event.get("review")
            if (event["action"] not in ("submitted", "created")
                    or not isinstance(obj.get("body"), str) or not obj["body"].strip()):
                raise ValueError
            if accept_feedback:
                expected_action = "submitted" if "review" in event else "created"
                timestamp_key = "submitted_at" if "review" in event else "created_at"
                if (event["action"] != expected_action or type(obj.get("id")) is not int or obj["id"] < 1
                        or type(obj.get("user", {}).get("id")) is not int or obj["user"]["id"] < 1
                        or not isinstance(obj.get(timestamp_key), str)):
                    raise ValueError("invalid pull-request feedback object")
                if "review" in event and obj.get("state") != "changes_requested":
                    raise ValueError("only changes-requested reviews are accepted")
                github_pull_request_feedback_time(policy, event, now=now)
        elif "check_run" in event:
            obj = event["check_run"]
            if (event["action"] != "completed" or obj["conclusion"] != "failure"
                    or type(obj.get("id")) is not int or obj["id"] < 1
                    or type(obj.get("app", {}).get("id")) is not int
                    or obj["app"]["id"] < 1):
                raise ValueError
            if ("name" in obj and not isinstance(obj["name"], str)
                    or "output" in obj and obj["output"] is not None and not isinstance(obj["output"], dict)):
                raise ValueError("invalid check-run fields")
            output = obj.get("output") or {}
            if any(key in output and output[key] is not None and not isinstance(output[key], str)
                   for key in ("title", "summary")):
                raise ValueError("invalid check-run output")
            if accept_checks:
                completed = obj.get("completed_at")
                if not isinstance(completed, str):
                    raise ValueError("check-run completion time required")
                try:
                    parsed = datetime.fromisoformat(completed.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise ValueError("invalid check-run completion time") from exc
                if parsed.tzinfo is None:
                    raise ValueError("timezone required for check-run completion time")
                try:
                    completed_at = parsed.timestamp()
                except (OverflowError, OSError, TypeError, ValueError) as exc:
                    raise ValueError("invalid check-run completion time") from exc
                github_event_freshness(policy, completed_at, now=now,
                                       event_kind="GitHub check-run",
                                       expired_message="GitHub check run has expired")
        else:
            obj = event["issue"]
            if policy.get("acceptNewIssues") is True:
                if (policy["eventKind"] != "issue" or "eventObjectId" in policy or "deliveryCommit" in policy
                        or type(obj.get("id")) is not int or obj["id"] < 1
                        or type(obj.get("number")) is not int or obj["number"] < 1
                        or not isinstance(obj.get("title"), str) or not obj["title"].strip()
                        or len(obj["title"]) > 256 or obj.get("body") is not None and not isinstance(obj["body"], str)):
                    raise ValueError("invalid issue trigger policy or object")
                action = event.get("action")
                if action == "opened":
                    github_issue_opened_time(policy, event, now=now)
                elif action == "edited":
                    if not accept_issue_updates:
                        if allow_ignored:
                            return raw.decode("utf-8")
                        raise ValueError("issue updates are not enabled")
                    if (type(obj.get("id")) is not int or obj["id"] < 1
                            or type(obj.get("number")) is not int or obj["number"] < 1
                            or not isinstance(obj.get("title"), str) or not obj["title"].strip()
                            or len(obj["title"]) > 256 or "\x00" in obj["title"]
                            or obj.get("body") is not None and not isinstance(obj["body"], str)
                            or isinstance(obj.get("body"), str) and "\x00" in obj["body"]):
                        raise ValueError("invalid edited GitHub issue")
                    github_issue_update_changes(event)
                    current = time.time() if now is None else now
                    github_issue_update_time(policy, event, now=current)
                elif action in ("closed", "reopened"):
                    expected_state = "closed" if action == "closed" else "open"
                    updated_at = obj.get("updated_at")
                    if ("pull_request" in obj or obj.get("state") != expected_state
                            or not isinstance(updated_at, str)):
                        raise ValueError("invalid issue status event")
                    try:
                        parsed = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
                    except ValueError as exc:
                        raise ValueError("invalid issue status timestamp") from exc
                    current = time.time() if now is None else now
                    if parsed.tzinfo is None:
                        raise ValueError("invalid issue status timestamp")
                    github_event_freshness(policy, parsed.timestamp(), now=current,
                                          event_kind="GitHub issue status event")
                else:
                    raise ValueError("unsupported issue action")
            elif event.get("action") != "opened":
                raise ValueError
        if "deliveryCommit" in policy:
            expected = policy["deliveryCommit"]
            if not re.fullmatch(r"[0-9a-f]{40}", expected):
                raise ValueError("invalid delivery commit")
            if "check_run" in event:
                if (type(policy.get("checkAppId")) is not int or policy["checkAppId"] < 1
                        or obj.get("head_sha") != expected or obj["app"]["id"] != policy["checkAppId"]):
                    raise ValueError("check does not match delivery")
            elif "pull_request" in event and ("review" in event or "comment" in event):
                pr = event["pull_request"]
                user_id = obj.get("user", {}).get("id")
                if (type(pr.get("number")) is not int or pr["number"] != policy["pullNumber"]
                        or pr.get("head", {}).get("sha") != expected or obj.get("commit_id") != expected
                        or type(user_id) is not int or user_id not in policy["reviewerIds"]):
                    raise ValueError("review does not match delivery")
                if "comment" in event and (obj.get("path") not in policy["allowedPaths"]
                        or type(obj.get("line")) is not int or obj["line"] < 1
                        or obj.get("side") != "RIGHT"):
                    raise ValueError("invalid line comment")
            else:
                raise ValueError("delivery feedback required")
    elif source == "linear":
        if (not isinstance(event, dict) or type(event.get("webhookTimestamp")) is not int
                or event.get("organizationId") != policy.get("organization")):
            raise ValueError
        accept_updates = policy.get("acceptIssueUpdates", False)
        accept_status_updates = policy.get("acceptIssueStatusUpdates", False)
        accept_comments = policy.get("acceptIssueComments", False)
        if ("acceptIssueUpdates" in policy and type(accept_updates) is not bool
                or "acceptIssueStatusUpdates" in policy and type(accept_status_updates) is not bool
                or "acceptIssueComments" in policy and type(accept_comments) is not bool):
            raise ValueError("invalid Linear Issue event policy")
        if (accept_updates is True or accept_status_updates is True or accept_comments is True) and (
                policy.get("eventKind") != "issue" or policy.get("acceptNewIssues") is not True
                or "eventObjectId" in policy or "deliveryCommit" in policy):
            raise ValueError("invalid Linear Issue event policy")
        commenter_ids = policy.get("issueCommenterIds")
        uuid_pattern = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
        if accept_comments is True:
            if (not isinstance(commenter_ids, list) or not 1 <= len(commenter_ids) <= 500
                    or any(not isinstance(value, str) or not re.fullmatch(uuid_pattern, value)
                           for value in commenter_ids)
                    or len({value.casefold() for value in commenter_ids}) != len(commenter_ids)):
                raise ValueError("invalid Linear issue-comment author allowlist")
        elif "issueCommenterIds" in policy:
            raise ValueError("Linear issue-comment author allowlist requires opt-in")
        is_create = event.get("type") == "Issue" and event.get("action") == "create"
        issue_update = event.get("type") == "Issue" and event.get("action") == "update"
        status_change = linear_issue_status_change(event) if issue_update and accept_status_updates else None
        content_change = linear_update_changes_content(event) if issue_update and accept_updates else False
        is_update = issue_update and (content_change or status_change is not None)
        is_comment = (event.get("type") == "Comment" and event.get("action") == "create"
                      and accept_comments is True)
        if not (is_create or is_update or is_comment):
            if not allow_ignored:
                raise ValueError
            return raw.decode("utf-8")
        current = time.time() if now is None else now
        if check_timestamp and abs(event["webhookTimestamp"] / 1000 - current) > 60:
            raise ValueError("stale Linear webhook")
        obj = event.get("data")
        if not isinstance(obj, dict):
            raise ValueError("invalid Linear event data")
        if is_comment:
            if (not isinstance(obj.get("id"), str) or not re.fullmatch(uuid_pattern, obj["id"])
                    or not isinstance(obj.get("issueId"), str) or not re.fullmatch(uuid_pattern, obj["issueId"])
                    or not isinstance(obj.get("body"), str) or not obj["body"].strip()
                    or "\x00" in obj["body"]):
                raise ValueError("invalid Linear issue comment")
            user_id = obj.get("userId")
            if (not isinstance(user_id, str) or not re.fullmatch(uuid_pattern, user_id)
                    or not linear_comment_author_allowed(policy, event)):
                if allow_ignored:
                    return raw.decode("utf-8")
                raise ValueError("Linear issue-comment author is not allowed")
            if policy.get("eventKind") != "issue" or "eventObjectId" in policy or "deliveryCommit" in policy:
                raise ValueError("invalid Linear issue-comment policy")
        elif is_update:
            updated_from = event.get("updatedFrom")
            if not isinstance(updated_from, dict):
                raise ValueError("invalid Linear issue-update fields")
            if content_change:
                for field in ("title", "description"):
                    if field in updated_from and (updated_from[field] is not None
                            and (not isinstance(updated_from[field], str) or "\x00" in updated_from[field])):
                        raise ValueError("invalid prior Linear issue text")
            if accept_status_updates is True and "stateId" in updated_from and status_change is None:
                if allow_ignored:
                    return raw.decode("utf-8")
                raise ValueError("Linear issue workflow state did not change")
        if is_update or is_create and policy.get("acceptNewIssues") is True:
            if policy.get("eventKind") != "issue" or "eventObjectId" in policy or "deliveryCommit" in policy:
                raise ValueError("invalid Linear issue trigger policy")
            if (not isinstance(obj.get("id"), str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", obj["id"])
                    or not isinstance(obj.get("title"), str) or not obj["title"].strip()
                    or len(obj["title"]) > 256 or "\x00" in obj["title"]
                    or obj.get("description") is not None and not isinstance(obj["description"], str)
                    or isinstance(obj.get("description"), str) and "\x00" in obj["description"]):
                raise ValueError("invalid Linear issue trigger policy or object")
            identifier = obj.get("identifier")
            if (identifier is not None and (not isinstance(identifier, str)
                    or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", identifier))):
                raise ValueError("invalid Linear issue identifier")
    else:
        raise ValueError
    dynamic_issues = policy.get("acceptNewIssues") is True and source in ("github", "linear")
    dynamic_linear_comment = source == "linear" and is_comment
    if not (dynamic_issues or dynamic_linear_comment or source == "github" and (policy.get("acceptFailedCheckRuns") is True
                                                        or policy.get("acceptDeliveryFeedback") is True)):
        if str(obj["id"]) != policy["eventObjectId"]:
            raise ValueError
    return raw.decode("utf-8")
