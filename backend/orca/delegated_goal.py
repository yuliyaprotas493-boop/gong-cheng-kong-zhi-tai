"""Host-only, exact text delegations. Never accept authority from a proposal."""
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import goal_planner
import goal_wakeup
import spend_account
from channel_tasks import ChannelTasks, BlockedError
from channels import goal_origin
from task_snapshot import JsonSnapshot
from delivery_evidence import mapped, verify
from intent_entry import digest


def validate(rule):
    if (type(rule) is not dict or set(rule) - {"criteria"} != {
            "subject", "project", "ledger", "root", "channel", "request", "generation",
            "envelope", "actions", "expires", "unit", "cap", "risk", "families", "mode"}
            or rule["risk"] != "text-only" or rule["mode"] not in ("suggest", "execute", "pause")
            or any(type(rule[k]) is not int or rule[k] <= 0 for k in ("generation", "cap", "expires"))
            or any(type(rule[k]) is not str or not rule[k].strip() for k in
                   ("subject", "project", "ledger", "root", "channel", "request", "envelope", "unit"))
            or type(rule["actions"]) is not list or not rule["actions"]
            or not all(type(a) is str and a for a in rule["actions"])
            or type(rule["families"]) is not list):
        raise ValueError("invalid text delegation")
    seen = set()
    for item in rule["families"]:
        if (type(item) is not list or len(item) != 4 or not all(type(s) is str and s for s in item)
                or tuple(item[:3]) in seen):
            raise ValueError("ambiguous family")
        seen.add(tuple(item[:3]))


def permitted(config, rule, channel, envelope):
    validate(rule)
    if (envelope.get("images") or "imageScope" in envelope
            or not mapped(envelope["acceptance"], rule.get("criteria"))
            or rule["mode"] != "execute" or rule["channel"] != channel
            or rule["request"] != envelope["requestId"] or digest(envelope) != rule["envelope"]
            or str(Path(config["db"]).resolve()) != rule["ledger"]
            or str(Path(config["dataDir"]).resolve()) != rule["root"]
            or time.time() >= min(rule["expires"], envelope["expiresAt"])):
        return False
    usage = spend_account.goal_usage(config["dataDir"], config["db"], envelope)
    return bool(usage and usage.get("unit") == rule["unit"]
                and "capMicros" in usage and int(usage["capMicros"]) <= rule["cap"])


def binding(rule, path):
    if rule is None:
        return None
    validate(rule)
    return dict(config=str(Path(path).resolve()), digest=digest(rule), subject=rule["subject"],
                project=rule["project"], generation=rule["generation"])


def authorize_apply(record, rule, guard, path, contract):
    identity = binding(rule, path)
    if (not goal_origin.known_plan(record) or record.get("delegationBinding") != identity or (rule is not None and
            (guard is None or guard() is not True or not matches_plan(rule, contract)
             or not permitted(goal_wakeup.read_config(path), rule, record["channelId"], record["envelope"])))):
        raise BlockedError("planning delegation missing or changed")
    return identity


def tick_allowed(db, goal, guard):
    if not goal_origin.recognized(db, goal):
        return False
    if "delegationBinding" not in goal:
        return True
    expected = JsonSnapshot(goal["delegationBinding"]["config"]).lock_path
    return getattr(guard, "enrollment_lock", None) == expected


def matches_plan(rule, contract):
    keys = {step["key"] for step in contract["steps"]}
    return (all(step["action"] in rule["actions"] for step in contract["steps"])
            and mapped(contract["acceptance"], rule.get("criteria"))
            and all(item["step"] in keys for item in rule["criteria"]))


def live(config, row, root):
    if not goal_origin.recognized(config["db"], root["goalContract"]):
        return False
    bound = root["goalContract"].get("delegationBinding")
    if "delegation" not in row or not bound:
        return "delegation" not in row and "delegationBinding" not in root["goalContract"]
    rule = row["delegation"]
    goal = root["goalContract"]
    contract = goal["contract"]
    return (binding(rule, bound["config"]) == bound and row["id"] == root["id"]
            and row["authorizationDigest"] == goal_wakeup.authorization_digest(config["db"], root)
            and goal["digest"] == row["approvedPlan"] == goal_planner.gc.digest(contract)
            and matches_plan(rule, contract)
            and permitted(config, rule, root["channel_id"],
                          {k: v for k, v in contract.items() if k != "steps"}))


def commission(path, channel, envelope, *, current, factory, consultation=None):
    """The host supplies a live, revocable mandate and an explicit client adapter."""
    config = goal_wakeup.read_config(path)
    rule = deepcopy(current())
    key = digest([rule, channel, envelope, consultation])
    blocked = dict(state="needs_decision", key=key)
    def allowed():
        return (digest([current(), channel, envelope, consultation]) == key
                and permitted(config, rule, channel, envelope))
    if rule is None or not allowed():
        return blocked
    db, data = config["db"], config["dataDir"]
    store = ChannelTasks(db)
    request = envelope["requestId"]
    identity = binding(rule, path)
    record = store._data.get("goalPlanning", {}).get(request)
    old = goal_planner.existing_goal(store, request)
    if ((record and (record.get("delegationBinding") != identity
                     or digest(record.get("consultation")) != digest(consultation)))
            or (old and (not record or old["goalContract"].get("delegationBinding") != identity))):
        return blocked
    if old:
        proposal = goal_planner.proposal(data, goal_planner.read_record(store, request))
    else:
        proposal = goal_planner.plan(db, data, channel, envelope, factory=factory,
                                     delegation_guard=allowed, binding=identity, consultation=consultation)
    if proposal["state"] != "proposal_ready" or not allowed():
        return blocked
    contract = proposal["contract"]
    if ({k: v for k, v in contract.items() if k != "steps"} != envelope
            or not matches_plan(rule, contract)
            or goal_wakeup.read_config(path) != config):
        return blocked
    return goal_wakeup.activate_plan(path, request, proposal["proposalDigest"], auto_review=True,
                                     delegation=rule, delegation_guard=allowed)


def evidence(config, row, root):
    if not live(config, row, root):
        raise ValueError("delegation changed")
    proof = verify(config["db"], config["dataDir"], row["id"], plan_digest=row["approvedPlan"],
                  families={tuple(v[:3]): v[3] for v in row["delegation"]["families"]},
                  criteria=row["delegation"]["criteria"])
    if proof["ready"]:
        proof["snapshot"] = digest([proof["snapshot"], row])
    return proof


def require_enrollment(db, root):
    path = root["goalContract"]["delegationBinding"]["config"]
    config = goal_wakeup.read_config(path)
    row = next((r for r in config["goals"] if r["id"] == root["id"]), None)
    if not row or Path(config["db"]).resolve() != Path(db).resolve() or not live(config, row, root):
        raise BlockedError("delegation revoked or changed")
    return config, row


@contextmanager
def acceptance(db, root, snapshot):
    """Recheck user-visible proof under the enrollment writer lock through ledger CAS."""
    path = root["goalContract"]["delegationBinding"]["config"]
    if type(snapshot) is not str or not snapshot:
        raise BlockedError("explicit delegated evidence snapshot required")
    with goal_planner.mr.lock(JsonSnapshot(path).lock_path):
        config, row = require_enrollment(db, root)
        proof = evidence(config, row, root)
        if (not proof["ready"] or proof["snapshot"] != snapshot
                or not live(config, row, root)):
            raise BlockedError("delegated acceptance evidence changed")
        yield
