"""Trusted local operator configuration for the existing resource runtime.

No network, credential handling, authentication service or second task ledger.
All cooperating config readers/writers share organization.json's existing lock.
A revision fences concurrent edits; it does not revoke already-started calls.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import organization as org
import bot_continuity as continuity


def revision(sources, registry):
    raw = json.dumps([sources, registry], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def read_locked(root, runtime):
    source_path, org_path = root / "model-sources.json", root / "organization.json"
    sources = json.loads(source_path.read_text()) if source_path.exists() else {"version": 1, "sources": []}
    registry = org.reconcile(json.loads(org_path.read_text()) if org_path.exists() else {"version": 1, "seats": {}})
    index = runtime.source_index(sources)
    registry["agentPool"] = pool_config(registry.get("agentPool", {"maxConcurrent": 0, "bindings": []}))
    return sources, registry, index


def snapshot(root, runtime):
    root = Path(root)
    with runtime.lock(root / ".organization.lock"):
        sources, registry, index = read_locked(root, runtime)
        return sources, registry, index, revision(sources, registry)


def binding_problem(binding, index):
    source = index.get(binding["sourceId"])
    if not source or source["platform"] != binding["platform"]:
        return "source_missing_or_changed"
    model = source["models"].get(binding["model"])
    if model is None:
        return "model_not_authorized"
    order = model["effortOrder"]
    lo, hi = binding["minEffort"], binding["maxEffort"]
    if lo not in order or hi not in order or order.index(lo) > order.index(hi):
        return "invalid_effort_bounds"
    return None


def validate_routes(bindings, index):
    for binding in org.validate_bindings(bindings):
        problem = binding_problem(binding, index)
        if problem:
            raise ValueError(problem)
    return bindings


def pool_config(raw):
    if (not isinstance(raw, dict) or set(raw) != {"maxConcurrent", "bindings"}
            or type(raw["maxConcurrent"]) is not int or not 0 <= raw["maxConcurrent"] <= 50):
        raise ValueError("invalid agent pool configuration")
    org.validate_bindings(raw["bindings"])
    return raw


def change(root, runtime, expected, *, seat=None, bindings=None, sources=None, agent_pool=None, emergency_revoke=False):
    """Compare-and-swap a single authoritative file, preserving other fields."""
    root = Path(root)
    if sum(v is not None for v in (sources, bindings, agent_pool)) != 1:
        raise ValueError("choose one configuration change")
    org.load_or_initialize(root)
    with runtime.lock(root / ".organization.lock"):
        old_sources, registry, index = read_locked(root, runtime)
        if revision(old_sources, registry) != expected:
            raise ValueError("configuration_conflict: reload and retry")
        if emergency_revoke and bindings != []:
            raise ValueError("emergency revocation only accepts empty bindings")
        checked_at = time.time()
        before = continuity.coverage(root, runtime, registry, index, lambda: checked_at)
        if sources is not None:
            index = runtime.source_index(sources)
            # Never silently unbind seats when a source or model is removed.
            for record in registry["seats"].values():
                validate_routes(record["bindings"], index)
            validate_routes(registry["agentPool"]["bindings"], index)
            continuity.protect(before, continuity.coverage(root, runtime, registry, index, lambda: checked_at))
            runtime.atomic_json(root / "model-sources.json", sources)
        elif agent_pool is not None:
            pool = pool_config(agent_pool)
            validate_routes(pool["bindings"], index)
            registry["agentPool"] = pool
            runtime.atomic_json(root / "organization.json", registry)
            sources = old_sources
        else:
            if seat not in org.SEATS:
                raise ValueError("unknown seat")
            registry["seats"][seat]["bindings"] = validate_routes(bindings, index)
            registry = org.reconcile(registry)
            if not emergency_revoke:
                continuity.protect(before, continuity.coverage(root, runtime, registry, index, lambda: checked_at))
            runtime.atomic_json(root / "organization.json", registry)
            sources = old_sources
        return revision(sources, registry)


def status(root, runtime, *, now=time.time, configuration=None):
    """Read local evidence only. A configured or cooled-down source is not online."""
    root = Path(root)
    sources, registry, index, rev = configuration if configuration is not None else snapshot(root, runtime)
    try:
        discovery = json.loads((root / "model-resources-live.json").read_text())
        if not isinstance(discovery, dict):
            discovery = {}
    except (OSError, ValueError):
        discovery = {}
    source_rev = revision(sources, {})
    checked = discovery.get("generatedAt")
    observed = (discovery.get("schema") == "console-model-resources/v1" and
                discovery.get("sourceRevision") == source_rev and
                (discovery.get("scope") != "bound" or discovery.get("bindingRevision") == rev) and
                type(checked) in (int, float) and 0 <= now() - checked <= 900)
    discovered = {row.get("sourceId"): row for row in discovery.get("sources", [])
                  if isinstance(row, dict) and isinstance(row.get("sourceId"), str)} if observed and isinstance(discovery.get("sources"), list) else {}
    pools = {}
    for source in index.values():
        pool = source["quotaPool"]
        if pool in pools:
            continue
        path = root / "resource-pools" / (pool + ".json")
        try:
            cooling = json.loads(path.read_text())
            until = cooling["until"]
            if type(until) not in (int, float) or not 0 <= until < float("inf"):
                raise ValueError("invalid cooldown")
            pools[pool] = {"status": "cooling" if until > now() else "unverified", "until": until}
        except FileNotFoundError:
            pools[pool] = {"status": "unverified", "until": None}
        except (OSError, ValueError, KeyError, TypeError):
            pools[pool] = {"status": "unknown", "until": None}
    def route_states(bindings):
        routes = []
        for binding in bindings:
            source = index.get(binding["sourceId"])
            problem = binding_problem(binding, index)
            state = problem or "unverified"
            if not problem:
                cooling = pools[source["quotaPool"]]["status"]
                if cooling in ("cooling", "unknown"):
                    state = cooling
                elif source["funding"] == "metered":
                    state = "metered_disabled"
                else:
                    row = discovered.get(source["id"], {})
                    models = row.get("models")
                    if isinstance(models, list) and any(isinstance(m, dict) and m.get("id") == binding["model"] and m.get("effortOrderVerified") is True for m in models):
                        state = "configuration_read"
            routes.append({"platform": binding["platform"], "model": binding["model"],
                           "minEffort": binding["minEffort"], "maxEffort": binding["maxEffort"], "status": state})
        return routes
    seats = [{"id": sid, "role": record["role"], "displayName": record["displayName"],
              "routes": route_states(record["bindings"])} for sid, record in registry["seats"].items()]
    pool = registry["agentPool"]
    return {"schema": "console-resource-status/v1", "generatedAt": now(), "revision": rev,
            "duties": continuity.duty_status(root, runtime, registry, index, now),
            "coverage": continuity.coverage(root, runtime, registry, index, now), "seatCount": len(seats), "sourceCount": len(index), "poolCount": len(pools),
            "coolingPoolCount": sum(p["status"] == "cooling" for p in pools.values()),
            "catalogFresh": bool(observed), "billingVerified": False, "promptVerified": False, "seats": seats,
            "agentPool": {"maxConcurrent": pool["maxConcurrent"], "routes": route_states(pool["bindings"])}}
