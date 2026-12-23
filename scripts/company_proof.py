"""Verify the complete offline report independently of the scenario runner."""
import json
import math
import re

_PROOFS = {
    "create_app": {"goal_runner", "engineeringDelivery", "Git worktree", "Python CLI"},
    "refactor": {"Git preimage", "plan revision", "dependency receipt", "goal_runner", "engineeringDelivery", "Git worktree", "Python CLI"},
    "business": {"decision_tradeoff.compare", "decision rooms", "culture withdrawal"},
    "isolation": {"owner_memory", "ScopedMemory", "Rust project order", "SQLite reservations"},
    "recovery": {"quota routing", "budget stop", "socketpair disconnect", "SIGKILL", "SQLite outbox", "local ACK"},
}


_SIMULATED = {
    "create_app": {"model output", "review approval"},
    "refactor": {"model output", "review approval", "authorization expiry clock"},
    "business": {"scores", "budget veto", "owner choice", "model output", "culture material"},
    "isolation": {"personal preferences", "model output", "free route quotes"},
    "recovery": {"lease clock", "local recipient", "provider quota and response", "free route quotes"},
}


def _require(predicate, reason):
    if not predicate:
        raise ValueError(reason)


def _unique(fields):
    row = dict(fields)
    _require(len(row) == len(fields), "duplicated evidence key")
    return row


def _same(row, **expected):
    """Python's numeric equality treats True, 1 and 1.0 as equal."""
    actual = {key: row.get(key) for key in expected}
    _require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
             "company evidence mismatch: " + ", ".join(expected))


def verify(log):
    report = json.loads(log, object_pairs_hook=_unique)
    _require(isinstance(report, dict), "missing report")
    _same(report, schema="company-scenarios/v1", offline=True, ok=True)
    cases = report.get("scenarios")
    _require(isinstance(cases, dict) and cases.keys() == _PROOFS.keys(), "incomplete company scenarios")
    for name, required in _PROOFS.items():
        case = cases[name]
        _require(isinstance(case, dict) and case.get("ok") is True, "failed scenario")
        elapsed = case.get("elapsedMs")
        _require(type(elapsed) in (int, float) and 0 <= elapsed < math.inf, "invalid measurement")
        for key in ("measured", "simulated"):
            items = case.get(key)
            _require(isinstance(items, list) and items and all(isinstance(x, str) and x.strip() for x in items),
                     "missing evidence source")
        _require(required.issubset(case["measured"]), "missing measured operation")
        _require(_SIMULATED[name].issubset(case["simulated"]), "missing simulated input")
    for name, count in (("create_app", 0), ("refactor", 4)):
        row = cases[name]
        _same(row, phase="waiting_user_acceptance", published=False, baseCases=count,
              candidateCases=4, outputs=["0", "15", "0", "-7"])
    for field in ("deliveryId", "patchSha256"):
        values = [cases[key].get(field) for key in ("create_app", "refactor")]
        _require(all(isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v) for v in values)
                 and len(set(values)) == 2, "missing or reused engineering evidence")
    _same(cases["business"], choice="客户留存", crossover="1/2", uncertain="sensitive", excluded=["超预算投放"])
    _same(cases["isolation"], projects=2, deniedCrossReads=2, revocationIsolated=True)
    _same(cases["recovery"], replayed=False, uncertain="dead", delivered="delivered",
          reclaimed=dict(reclaimed=2, to_dead=1, to_failed=1))
    _same(cases["refactor"], expiredApprovalRejected=True, staleArtifactRejected=True,
          missingDependencyBlocked=True, acceptedStepReused=True, unstartedStepRetired=True)
    _same(cases["business"], blindChoice="短期促销", counterargument=True,
          cultureAdvisoryOnly=True, cultureWithdrawn=True)
    _same(cases["isolation"], projectTurns=["a", "b"], heldMicros=[10, 10],
          poolCapMicros=20, thirdBlocked=True)
    _same(cases["recovery"], modelRoute=["cx", "cx", "oc"], unknownPromptCount=1,
          noProgressCycles=2, budgetStop="budget_exhausted")
    return report
