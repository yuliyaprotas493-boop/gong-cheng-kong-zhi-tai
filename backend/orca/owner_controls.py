"""Owner-only personal record management. Never grants task access."""
from pathlib import Path

import delegated_goal
import mobile_goal as mobile
import owner_memory
from channels import goal_contract, goal_origin
from task_snapshot import JsonSnapshot


def _access(path, config, row):
    current = mobile.wake.read_config(path)
    if not mobile.wake.enrollment_matches(current, config, row):
        raise ValueError("enrollment changed")
    goal = row["id"]
    if "delegation" not in row:
        mobile._access(path, goal, row["authorizationDigest"], readonly=True)
        return None
    # An owner can suspend execution without losing control of their data.
    # Only the mode may differ from the enrolled grant.
    rule = dict(row["delegation"], mode="execute")
    db = current["db"]
    store = mobile.ChannelTasks.goal_view(db, goal)
    root, data, _ = mobile.runner.load_goal(store, goal)
    contract = data["contract"]
    if (not goal_origin.recognized(db, data) or not row.get("enrollmentId")
            or data.get("delegationBinding") != delegated_goal.binding(rule, path)
            or rule["ledger"] != str(Path(db).resolve()) or rule["root"] != str(Path(config["dataDir"]).resolve())
            or row["authorizationDigest"] != mobile.wake.authorization_digest(db, root)
            or not (data["digest"] == row["approvedPlan"] == goal_contract.digest(contract))
            or not delegated_goal.matches_plan(rule, contract)):
        raise ValueError("owner binding changed")
    from decision_host import _binding
    return _binding(db, dict(row, delegation=rule))


def _items(path, config, row):
    record = _access(path, config, row)
    items = owner_memory.list_items(config["db"], row["id"])
    if record:
        from decision_culture import filter_notes
        # This separate, deliberately small view never reveals cultural
        # advice. Viewing it therefore cannot alter blind attribution.
        return filter_notes(items, record, (), allow_withdraw=True)
    return items


def manage(path, config, row, body):
    action = body["action"]
    correct = action == "memory-correct"
    fields = {"action", "id"} if action == "memory-list" else {"action", "id", "ref", "version"}
    if (body["id"] != row["id"] or action not in ("memory-list", "memory-withdraw", "memory-correct")
            or set(body) != fields | ({"text"} if correct else set())
            or correct and type(body["text"]) is not str):
        raise ValueError("invalid memory change")
    with mobile.runner.mr.lock(JsonSnapshot(path).lock_path):
        if action == "memory-list":
            return dict(memoryOnly=True, memories=_items(path, config, row))
        record = _access(path, config, row)
        if record and correct:
            from decision_culture import _registered, views
            from decision_host import _advice
            import json
            if body["ref"] in {v["ref"] for v in json.loads(record["materials"])}:
                # Data ownership survives expiry. Reusing a cultural source
                # for a new interpretation still needs live consultation access.
                if not _registered(path, config, row):
                    raise ValueError("cultural source not visible")
                _, _, _, visible = _advice(config["db"], row, record)
                materials = views(config["db"], row, record, config_path=str(Path(path).resolve()))
                if not visible or body["ref"] not in {v["ref"] for v in materials}:
                    raise ValueError("cultural source not visible")
        owner_memory.change(config["db"], row["id"], body["ref"], body["version"], body.get("text"))
    return {"updated": True}
