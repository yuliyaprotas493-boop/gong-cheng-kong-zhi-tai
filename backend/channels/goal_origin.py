"""Scope for old persisted text goals.

Before delegationBinding, planner-created manual and delegated goals had the
same shape. The wakeup file is optional and removable. Its absence cannot
prove that a legacy goal was manual. Never infer authority from a partial
task projection, receipt, user-supplied text, or the absence of a live file.
"""
from pathlib import Path

from channel_tasks_base import BlockedError


def known_plan(record):
    # First-generation bound delegations predate originKind but are explicit.
    kind = "delegated" if "delegationBinding" in record else "manual"
    return record.get("originKind", "delegated" if kind == "delegated" else None) == kind


def fixed_current(db, goal, channel=None):
    from channel_tasks_goal import fixed_binding
    from channels.goal_contract import digest
    source = goal.get("intentChannel")
    generation = goal.get("intentGeneration")
    return (db is not None and type(source) is str and bool(source)
            and (channel is None or source == channel)
            and type(generation) is int and generation > 0
            and goal["digest"] == digest(goal["contract"])
            and goal.get("intentBinding") == fixed_binding(
                db, source, goal["digest"], goal["intentOwner"], generation, goal.get("intentMaterials")))


def recognized(db, goal, *, channel=None):
    delegated = "delegationBinding" in goal
    fixed = "intentOwner" in goal
    if delegated and fixed or "intentMaterials" in goal and not fixed:
        return False
    if {"intentBinding", "intentGeneration", "intentChannel"} & goal.keys() and not fixed:
        return False
    if "originKind" in goal:
        if fixed:
            return goal["originKind"] == "fixed" and fixed_current(db, goal, channel)
        return goal["originKind"] == ("delegated" if delegated else "manual")
    if {"intentBinding", "intentGeneration", "intentChannel"} & goal.keys():
        return False
    if delegated:
        return isinstance(goal["delegationBinding"], dict) and bool(goal["delegationBinding"])
    if fixed:
        # Old fixed grants with no lease did not say whether private inputs
        # were required. They need a fresh decision before further execution.
        return "intentMaterials" in goal
    if db is None:
        return False
    # Only for unmarked legacy records. Canonical data includes goalPlanning
    # even when the active window and read-only projections omit it.
    from channel_tasks_store import ChannelTasks
    records = ChannelTasks._load(Path(db)).get("goalPlanning", {})
    return isinstance(records, dict) and goal["contract"]["requestId"] not in records


def require(db, goal, *, channel=None):
    if not recognized(db, goal, channel=channel):
        raise BlockedError("legacy goal origin requires explicit review")
