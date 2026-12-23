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


def recognized(db, goal):
    delegated = "delegationBinding" in goal
    fixed = "intentOwner" in goal
    if delegated and fixed or "intentMaterials" in goal and not fixed:
        return False
    if "originKind" in goal:
        return goal["originKind"] == ("delegated" if delegated else "fixed" if fixed else "manual")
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


def require(db, goal):
    if not recognized(db, goal):
        raise BlockedError("legacy goal origin requires explicit review")
