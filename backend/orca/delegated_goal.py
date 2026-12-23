"""Host-only, exact text delegations. Never accept authority from a proposal."""
import time
from pathlib import Path

import goal_planner
import goal_wakeup
import spend_account
from channel_tasks import ChannelTasks
from intent_entry import digest


def validate(rule):
    if (type(rule) is not dict or set(rule) != {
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
    if (rule["mode"] != "execute" or rule["channel"] != channel
            or rule["request"] != envelope["requestId"] or digest(envelope) != rule["envelope"]
            or str(Path(config["db"]).resolve()) != rule["ledger"]
            or str(Path(config["dataDir"]).resolve()) != rule["root"]
            or time.time() >= min(rule["expires"], envelope["expiresAt"])):
        return False
    usage = spend_account.goal_usage(config["dataDir"], config["db"], envelope)
    return bool(usage and usage.get("unit") == rule["unit"]
                and "capMicros" in usage and int(usage["capMicros"]) <= rule["cap"])


def live(config, row, root):
    if "delegation" not in row:
        return True
    rule = row["delegation"]
    goal = root["goalContract"]
    contract = goal["contract"]
    return (goal["digest"] == row["approvedPlan"] == goal_planner.gc.digest(contract)
            and all(step["action"] in rule["actions"] for step in contract["steps"])
            and permitted(config, rule, root["channel_id"],
                          {k: v for k, v in contract.items() if k != "steps"}))


def commission(path, channel, envelope, *, current, factory):
    """The host supplies a live, revocable mandate and an explicit client adapter."""
    config = goal_wakeup.read_config(path)
    rule = current()
    key = digest([rule, channel, envelope])
    blocked = dict(state="needs_decision", key=key)
    def allowed():
        return (digest([current(), channel, envelope]) == key
                and permitted(config, rule, channel, envelope))
    if not allowed():
        return blocked
    db, data = config["db"], config["dataDir"]
    store = ChannelTasks(db)
    request = envelope["requestId"]
    if goal_planner.existing_goal(store, request):
        proposal = goal_planner.proposal(data, goal_planner.read_record(store, request))
    else:
        proposal = goal_planner.plan(db, data, channel, envelope, factory=factory,
                                     delegation_guard=allowed)
    if proposal["state"] != "proposal_ready" or not allowed():
        return blocked
    contract = proposal["contract"]
    if ({k: v for k, v in contract.items() if k != "steps"} != envelope
            or any(s["action"] not in rule["actions"] for s in contract["steps"])
            or goal_wakeup.read_config(path) != config):
        return blocked
    return goal_wakeup.activate_plan(path, request, proposal["proposalDigest"], auto_review=True,
                                     delegation=rule, delegation_guard=allowed)


def evidence(config, row, root):
    from delivery_evidence import verify
    if not live(config, row, root):
        raise ValueError("delegation changed")
    return verify(config["db"], config["dataDir"], row["id"], plan_digest=row["approvedPlan"],
                  families={tuple(v[:3]): v[3] for v in row["delegation"]["families"]},
                  criteria={s["key"]: s["instruction"] for s in root["goalContract"]["contract"]["steps"]})
