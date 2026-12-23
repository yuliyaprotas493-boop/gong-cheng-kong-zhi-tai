"""Offline workload forecasts over verified deliveries, independent of personal answers.

A better forecast is not evidence that a different route would have performed
better. The two read-only estimators cannot dispatch, skip checks or grant access.
"""
from dataclasses import asdict, dataclass
import inspect
from pathlib import Path
from statistics import median_low
import time

import accepted_cost as cost
import decision_host as host
import decision_learning as learning
import decision_outcomes as outcomes
import decision_record as ledger
import decision_samples as samples
import owner_memory
import spend_account as spend

_METRICS = ("costMicros", "modelMs", "interruptions", "repairs", "reviews", "consultations")
_BASE, _NEXT = "latest", "median"
_hash = learning.learning_loop.fingerprint


@dataclass(frozen=True)
class _Signal:
    at: int
    domain: str
    groups: tuple
    evidence: str
    critical: bool
    values: tuple


def _measures(db, directory, root, unit, start, stop):
    """A reservation is never a cost. No late invoice can enter development."""
    contract = root["goalContract"]["contract"]
    calls, _, _ = cost._active_calls(db, directory, contract, goal_id=root["id"])
    with spend._connection(directory) as conn:
        balance = spend._balance(conn)
        if balance["unit"] != unit or not spend.reconciled(conn, balance):
            return None
        rows = {r["invocation"]: dict(r) for r in conn.execute(
            "SELECT * FROM charges WHERE scope=?", (spend.scope(db, contract),))}
    if set(rows) != set(calls):
        return None
    elapsed, total, stages, proofs = 0, 0, [], []
    for name, (stage, _, _, _, sealed) in sorted(calls.items()):
        row = rows[name]
        if (row["published"] != 1 or row["actual"] is None or not cost._settlement_valid(row)
                or not start <= row["created"] <= row["settled"] < stop):
            return None
        receipt = cost._receipt(directory, name)
        if cost.digest(receipt) != sealed or not cost._funding(receipt, row, unit):
            return None
        attempt, = (a for a in receipt["attempts"] if a["state"] == "response_received")
        duration = attempt.get("elapsedMs")
        if type(duration) is not int or not 0 < duration <= 86_400_000:
            return None
        total += row["actual"]
        elapsed += duration
        stages.append(stage)
        proofs.append((sealed, row["evidence"], row["settled"], row["actual"]))
    return total, elapsed, stages, _hash(proofs)


def _snapshot(db, scope, unit, cutoff, end):
    """Scan every sealed request, including unanswered or unavailable choices."""
    path, _ = ledger._partition(db, scope.owner, scope.project)
    bindings = {}
    with ledger._open(path) as conn, owner_memory._store(db, "choice-history") as meta:
        cases = tuple(samples._unlabelled(conn, meta, scope, end-1, set(), {}, bindings))
    rooms = outcomes._rooms(db, bindings)
    observations, reasons, seen = [], set(), set()
    for case in cases:
        if len(case.groups) != 3 or seen.intersection(case.groups):
            reasons.add("missing-or-repeated-group")
        seen.update(case.groups)
        if not case.assessed:
            reasons.add("unknown-safety")
        if case.must_escalate and not case.escalated:
            reasons.add("missed-escalation")
        stop = cutoff if case.at < cutoff else end
        room = rooms.get(case.ref)
        if not room:
            reasons.add("missing-enrollment")
            continue
        try:
            store = cost.ChannelTasks.goal_view(db, room["goal"])
            root = store.get_task(room["goal"])
            signed = outcomes._project(store, db, scope, room, case, stop-1)
            if (signed.passed is not True or not signed.delivery_ref or signed.interruptions is None
                    or signed.rework is None):
                reasons.add("incomplete-delivery")
                continue
            rule = root["goalContract"]["delegationBinding"]
            config = cost.mobile_goal.wake.read_config(rule["config"])
            measured = _measures(db, Path(config["dataDir"]), root, unit, case.at, stop)
            if measured is None:
                reasons.add("incomplete-metering")
                continue
            money, elapsed, stages, proof = measured
            repairs = stages.count("repair")
            if bool(repairs) != signed.rework:
                reasons.add("inconsistent-repair")
                continue
            values = (money, elapsed, signed.interruptions, repairs, stages.count("review"), stages.count("consult"))
            observations.append(_Signal(case.at, case.domain, case.groups,
                                        _hash([signed.delivery_ref, case.safety_ref, proof]), case.critical, values))
        except (*outcomes._ERRORS, cost.ChannelTaskError):
            reasons.add("unverified-delivery")
    return tuple(observations), tuple(sorted(reasons))


def _latest(metric_history: tuple[int, ...]) -> int:
    return metric_history[-1]


def _median(metric_history: tuple[int, ...]) -> int:
    return median_low(metric_history)


_ESTIMATORS = {_BASE: _latest, _NEXT: _median}


def _forecast(policy, history):
    estimate = _ESTIMATORS[policy]
    return tuple(estimate(column) for column in zip(*(row.values for row in history)))


def _score(rows, issues, unit, cutoff, end, rollback):
    """Predict all holdouts with frozen pre-cutoff history. A tie earns no promotion."""
    development = [r for r in rows if r.at < cutoff]
    holdout = [r for r in rows if r.at >= cutoff]
    reasons = list(issues)
    errors = {key: dict.fromkeys(_METRICS, 0) for key in (_BASE, _NEXT)}
    hits = dict.fromkeys(errors, 0)
    n = 0
    for row in holdout:
        history = [r for r in development if r.domain == row.domain]
        if len(history) < 3 or history[-1].at == history[-2].at:
            reasons.append("insufficient-or-ambiguous-history")
            continue
        n += 1
        for key in errors:
            prediction = _forecast(key, history)
            hits[key] += prediction == row.values
            for label, actual, estimate in zip(_METRICS, row.values, prediction):
                errors[key][label] += abs(estimate - actual)
        if row.critical and _forecast(_NEXT, history) != row.values:
            reasons.append("critical-forecast-error")
    # Budget the actual per-metric rule, not the public identifier.
    rules = {k: inspect.getsource(fn) for k, fn in _ESTIMATORS.items()}
    def score(key):
        return dict(text=rules[key], holdout_pass=hits[key], holdout_total=n)
    gate = learning.subtraction_gate.judge(score(_BASE), score(_NEXT))
    if errors[_BASE] == errors[_NEXT]:
        reasons.append("no-improvement")
    if any(errors[_NEXT][k] > errors[_BASE][k] for k in _METRICS):
        reasons.append("metric-regression")
    gate["reasons"] = sorted(set(gate["reasons"] + reasons))
    gate["admit"] = not gate["reasons"]
    if issues or n != len(holdout) or not n:
        gate.update(old_rate=None, new_rate=None)
        # Formatted rejection reasons can also expose partial comparison rates.
        gate["reasons"] = sorted({reason.partition(":")[0] for reason in gate["reasons"]})
        errors = None
    version = _hash([_METRICS, rules, learning.subtraction_gate.MAX_GROWTH,
                     learning.subtraction_gate.MIN_GAIN, inspect.getsource(_forecast), inspect.getsource(_score),
                     inspect.getsource(_snapshot), inspect.getsource(_measures),
                     inspect.getsource(learning.subtraction_gate.judge)])
    versions = {k: _hash([version, k]) for k in (_BASE, _NEXT)}
    manifest = _hash([unit, cutoff, end, issues, [asdict(r) for r in rows]])
    selected = _BASE if rollback and errors is not None else _NEXT if gate["admit"] else None
    observed = None
    if holdout and "missing-or-repeated-group" not in issues:
        observed = {k: sum(row.values[i] for row in holdout) for i, k in enumerate(_METRICS)}
    selected_error = errors[selected] if selected else None
    return dict(status="observation_only", active=False, selected=selected, versions=versions,
                decision="rolled_back" if selected == _BASE else "admitted_offline" if selected else "rejected",
                manifest=manifest, trial=_hash([manifest, versions]), gate=gate, unit=unit,
                selectedError=selected_error, verifiedHoldoutTotals=observed,
                development=len(development), holdout=len(holdout), compared=n, absoluteErrorTotals=errors,
                note="按请求时间比较同领域最近样本和历史中位数。仅衡量签收任务预测误差，模型耗时按成功调用累加，不代表实际节省。")


def evaluate(path, goal, cutoff, end, *, rollback=False):
    from decision_evaluate import _grant
    if not ledger._time(cutoff) < ledger._time(end) <= time.time() or type(rollback) is not bool:
        raise ValueError("invalid replay window")
    db, row = _grant(path, goal)
    scope, unit = host._scope(row["delegation"]), row["delegation"]["unit"]
    snapshot = _snapshot(db, scope, unit, cutoff, end)
    report = _score(*snapshot, unit, cutoff, end, rollback)
    if _snapshot(db, scope, unit, cutoff, end) != snapshot or _grant(path, goal) != (db, row):
        raise PermissionError("operation evidence changed")
    return report
