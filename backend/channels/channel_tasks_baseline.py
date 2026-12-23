"""Detached inputs needed by _record_committed_changes, never a read cache."""
from copy import deepcopy


def _clone(value):
    # JSON scalars are immutable. Copy mutable descendants, even if their
    # containing task did not get a revision bump (direct nested edits).
    if type(value) is dict:
        return {k: _clone(v) for k, v in value.items()}
    if type(value) is list:
        return [_clone(v) for v in value]
    if value is None or type(value) in (str, int, bool, float):
        return value
    return deepcopy(value)


def _same(a, b):
    # Ordinary equality ignores dict order and treats 1, True and 1.0
    # alike. Only share a detached row if its JSON representation is exact.
    # Cloning retains immutable leaves and keys, so identity is sufficient.
    if a is b:
        return True
    if type(a) is dict and type(b) is dict:
        if len(a) != len(b):
            return False
        for (k, v), (key, value) in zip(a.items(), b.items()):
            if k is not key or (v is not value and not _same(v, value)):
                return False
        return True
    if type(a) is list and type(b) is list:
        if len(a) != len(b):
            return False
        for x, y in zip(a, b):
            if x is not y and not _same(x, y):
                return False
        return True
    return False


def event_baseline(data, previous):
    # The event producer compares task values, but only reads the old
    # attention state. No event reads old channels, counters or event pages.
    old = previous.get("tasks", {})
    tasks = {}
    for key, task in data["tasks"].items():
        prior = old.get(key)
        tasks[key] = prior if prior is not None and _same(prior, task) else _clone(task)
    return {"tasks": tasks,
            "attention": {key: {"state": _clone(item.get("state"))}
                          for key, item in data["attention"].items()}}
