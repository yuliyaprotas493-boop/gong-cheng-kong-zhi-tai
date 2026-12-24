"""Local, read-only delivery cost for all requests in one channel ledger.

The operator's verified invoice settlement is the sole source of amounts.
An accepted target needs both explicit sign-off and a fresh delegated proof.
"""
import argparse
from collections import Counter
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

import mobile_goal
from channel_tasks import ChannelTasks, ChannelTaskError
from channels.goal_contract import digest
import model_resources as mr
import receipt_recovery
import spend_account as spend
import task_text
from task_snapshot import SnapshotCorrupt


_ERRORS = (ChannelTaskError, KeyError, TypeError, ValueError, StopIteration, OSError,
           AttributeError, RuntimeError, sqlite3.Error, SnapshotCorrupt)

def _cohort(config, store):
    """No cherry picking. A failed plan counts even if no goal was registered."""
    db, root = config["db"], config["dataDir"]
    data = store._data
    scopes, goals, calls, assigned = {}, {}, {}, set()
    resource = task_text.scope_of(root)

    def include(envelope):
        key = spend.scope(db, envelope)
        signature = digest(envelope)
        if scopes.setdefault(key, signature) != signature:
            raise ValueError("ambiguous request identity")
        return key

    def expect(scope, run, stage, seat, step=None):
        invocation = run["invocation"]
        if not mr.identifier(invocation) or run["scope"] != resource or invocation in calls:
            raise ValueError("conflicting invocation or account")
        calls[invocation] = (scope, stage, seat, step)

    for key, plan in data.get("goalPlanning", {}).items():
        if key != plan["envelope"]["requestId"]:
            raise ValueError("planning identity changed")
        expect(include(plan["envelope"]), plan, "plan", "muse.1")
    for task in data["tasks"].values():
        goal = task.get("goalContract")
        if goal:
            contract = goal["contract"]
            scope = include({k: v for k, v in contract.items() if k != "steps"})
            if scope in assigned or goal["digest"] != digest(contract):
                raise ValueError("duplicate or invalid goal")
            goals[task["id"]] = scope
            assigned.add(scope)
    for plan in data.get("goalReplanning", {}).values():
        scope = goals[plan["goalId"]]
        if include(plan["envelope"]) != scope:
            raise ValueError("revision identity changed")
        expect(scope, plan, "replan", "muse.1")
    for task in data["tasks"].values():
        if not task.get("goalStep"):
            continue
        scope = goals[task["root"]]
        runs = [item["execution"] for item in task.get("textAttemptHistory", [])]
        if task.get("textExecution"):
            runs.append(task["textExecution"])
        for i, run in enumerate(runs):
            stage = "repair" if i else spend.stages.step_phase(task["goalStep"]["key"])
            step = task["goalStep"]["key"]
            expect(scope, run, stage, run["seat"], step)
            if run.get("autoReview"):
                expect(scope, run["autoReview"], "review", run["autoReview"]["reviewer"], step)
    return scopes, goals, calls

def _accepted(path, config, store, goals):
    import delegated_goal
    rows = {row["id"]: row for row in config["goals"]}
    if rows.keys() - goals.keys():
        raise ValueError("enrollment outside ledger")
    accepted, withheld = 0, 0
    for goal in goals:
        task = store._data["tasks"][goal]
        if task["state"] != "completed":
            continue
        evidence = task["goalContract"].get("acceptanceEvidence")
        row = rows.get(goal)
        if row and "delegation" in row and type(evidence) is str and evidence.strip():
            try:
                bound = task["goalContract"]["delegationBinding"]
                history = task["goalContract"]["acceptanceSnapshot"]
                if bound["config"] == str(path.resolve()) and re.fullmatch(r"[0-9a-f]{64}", history):
                    proof = delegated_goal.evidence(config, row, task, readonly=True)
                    if proof["phase"] == "user_accepted" and proof["snapshot"] == history:
                        accepted += 1
                        continue
            except _ERRORS:
                pass
        withheld += 1
    return accepted, withheld

def _receipt(root, invocation):
    if not mr.identifier(invocation):
        raise ValueError("invalid invocation")
    path = root / "resource-receipts" / (invocation + ".json")
    try:
        if not path.is_symlink() and path.is_file():
            value = json.loads(path.read_text())
            if type(value) is dict and value.get("invocation") == invocation:
                return value
    except (ValueError, OSError, RecursionError):
        pass
    return {}


def _funding(receipt, charge, unit):
    """Reconstruct the historical funding route, never use today's price list."""
    try:
        if receipt.get("state") not in ("in_flight", "completed", "needs_review", "cancel_requested"):
            return None
        if (type(receipt["budget"]["reservedMicros"]) is not int
                or type(receipt["budget"]["revision"]) is not int
                or receipt["fingerprint"] != charge["fingerprint"]
                or receipt["budget"] != dict(unit=unit, revision=charge["revision"],
                                              reservedMicros=charge["reserved"])):
            return None
        attempts = [a for a in receipt["attempts"]
                    if a["state"] in ("response_received", "prompt_started", "uncertain")]
        if len(attempts) == 1:
            source, model = attempts[0]["sourceId"], attempts[0]["model"]
            for funding in ("subscription", "free"):
                if spend._route(source, model, funding) == charge["route"]:
                    return funding
    except (TypeError, ValueError, KeyError):
        pass
    return None


def _settlement_valid(charge):
    if charge["actual"] is None:
        return charge["evidence"] is None and charge["settled"] is None
    return (type(charge["actual"]) is int and charge["actual"] >= 0
            and type(charge["settled"]) is int and charge["settled"] >= 0
            and re.fullmatch(r"[0-9a-f]{64}", charge["evidence"] or "") is not None)


def _active_calls(db, root, contract, keys=None, goal_id=None):
    import goal_planner
    request = contract["requestId"]
    store = ChannelTasks.goal_proof(db, goal_id, request)
    record = goal_planner.read_record(store, request)
    task = store.get_task(store.goal_id)
    goal = task["goalContract"]
    plan = record["invocation"]
    receipt = _receipt(root, plan)
    goal_planner.plan_proof.require(record, receipt)
    if (record["channelId"] != task["channel_id"] or goal.get("planningReceiptDigest") != record["planningReceiptDigest"]
            or goal["contract"] != contract or goal["digest"] != digest(contract)
            or not goal_planner.goal_origin.known_plan(record) or not goal["delegationBinding"]
            or record["delegationBinding"] != goal["delegationBinding"]
            or record.get("deliveryConstraints", {}).get("criteria") != goal.get("deliveryCriteria")
            or record["scope"] != task_text.scope_of(root)
            or receipt["fingerprint"] != goal_planner.receipt_fingerprint(record)
            or goal_planner.parse_plan(receipt["output"], record) != contract):
        raise ValueError("delegated planning proof changed")
    calls = {plan: ("plan", None, "muse.1", "strategy", digest(receipt))}
    current = set()
    import replan_cost
    replan_cost.include(store, root, task, calls, current, _receipt)
    selected = set(goal["stepIds"]) if keys is None else keys
    if not selected <= set(goal["stepIds"]):
        raise ValueError("unknown funded steps")
    for step in contract["steps"]:
        key = step["key"]
        if key not in selected:
            continue
        child = store.get_task(goal["stepIds"][key])
        runs = [item["execution"] for item in child.get("textAttemptHistory", [])] + [child["textExecution"]]
        for i, run in enumerate(runs):
            marker = run["autoReview"]
            if marker["reviewer"] in (step["seat"], run["seat"]):
                raise ValueError("self review cannot prove independent spending")
            if (marker["status"] != "recorded" or marker["authorInvocation"] != run["invocation"]
                    or marker["invocation"] != run["review"]["modelEvidence"]["invocation"]
                    or run["invocation"] == marker["invocation"]
                    or run["invocation"] in calls or marker["invocation"] in calls):
                raise ValueError("incomplete or reused review proof")
            stage = "repair" if i else spend.stages.step_phase(key)
            calls[run["invocation"]] = stage, key, step["seat"], step["action"], run["receiptDigest"]
            calls[marker["invocation"]] = ("review", key, marker["reviewer"], marker["action"],
                                           run["review"]["modelEvidence"]["receiptDigest"])
        current.update((run["invocation"], marker["invocation"]))
    return calls, plan, current


def _detailed_scopes(db, scopes):
    # This is a read-only proof of past calls. New holds and publication
    # still use spend_stages.require_attribution over the entire history.
    detailed = {}
    if not spend.limits.detailed(db):
        return detailed
    revision = spend._balance(db)["revision"]
    for scope in scopes:
        row = db.execute("SELECT rules FROM requests WHERE scope=?", (scope,)).fetchone()
        if not row or not row["rules"]:
            continue
        rules = json.loads(row["rules"])
        since = rules.get("detailedSince", 1)
        if type(since) is not int or not 1 <= since <= revision:
            raise ValueError("invalid attribution revision")
        try:
            spend.stages.require_attribution(db, scope, rules["groups"], proof_since=since)
        except spend.BudgetError:
            raise ValueError("account attribution changed") from None
        detailed[scope] = since
    return detailed


def _attributed(charge, stage, step, detailed):
    allocation = charge.get("stage"), charge.get("step")
    since = detailed.get(charge["scope"])
    if allocation == (None, None):
        return since is None or charge["revision"] < since
    return allocation == (stage, step)


def receipts_match(db, root, contract, invocations, *, unit=None, keys=None, goal_id=None,
                   ledger_replans=False):
    """Require all current IDs. With ledger_replans=True supply only work and review
    IDs and derive all replans from the ledger. Always verify every published
    charge and receipt. A valid hold does not certify settlement.
    """
    from goal_review import actual_attempt
    try:
        if type(invocations) not in (dict, list, tuple, set) or not invocations and keys != set():
            return False
        if len(set(invocations)) != len(invocations):
            return False
        calls, plan, current = _active_calls(db, Path(root), contract, keys, goal_id)
        expected = {n for n in current if calls[n][0] != "replan"} if ledger_replans is True else current
        if set(invocations) - {plan} != expected:
            return False
        scope = spend.scope(db, contract)
        with spend._connection(root) as connection:
            balance = spend._balance(connection)
            if (not spend.reconciled(connection, balance) or not spend.limits.enabled(connection)
                    or unit is not None and balance["unit"] != unit):
                return False
            detailed = _detailed_scopes(connection, (scope,))
            for name, (stage, step, seat, action, sealed) in calls.items():
                raw = connection.execute("SELECT * FROM charges WHERE invocation=? AND scope=? AND published=1",
                                         (name, scope)).fetchone()
                if not raw:
                    return False
                charge = dict(raw)
                if (type(invocations) is dict and invocations.get(name, stage) != stage
                        or not _attributed(charge, stage, step, detailed)):
                    return False
                receipt = _receipt(Path(root), name)
                actual_attempt(receipt)
                if (receipt["seat"] != seat or receipt["action"] != action
                        or digest(receipt) != sealed or not _settlement_valid(charge)
                        or charge["revision"] > balance["revision"]
                        or not _funding(receipt, charge, balance["unit"])):
                    return False
        return True
    except _ERRORS:
        return False


def _summary(totals):
    return dict(settledCount=totals["settled"], settledMicros=str(totals["spent"]),
                pendingCount=totals["pending"], pendingReservedMicros=str(totals["reserved"]),
                inFlightCount=totals["flight"], inFlightReservedMicros=str(totals["flying"]))


def _charges(connection, root, scopes, calls, unit):
    balance = spend._balance(connection)
    if unit != balance["unit"]:
        raise ValueError("accounting unit mismatch")
    totals, phases, external = Counter(), {}, Counter()
    missing = set(calls)
    seen = set()
    detailed = _detailed_scopes(connection, scopes)
    for raw in connection.execute("SELECT * FROM charges"):
        charge = dict(raw)
        invocation, scope = charge["invocation"], charge["scope"]
        reserved, actual = charge["reserved"], charge["actual"]
        if not _settlement_valid(charge):
            raise ValueError("settlement lacks invoice evidence")
        amount = Counter(pending=1, reserved=reserved) if actual is None else Counter(settled=1, spent=actual)
        if scope not in scopes:
            external.update(amount)
            continue
        seen.add(scope)
        label = calls.get(invocation)
        if label is None:  # charges.invocation is the primary key
            totals["unknownInvocations"] += 1
            totals["unknownCharges"] += 1
        stage = charge.get("stage") or (label[1] if label else "unknown")
        if stage not in spend.stages.PHASES:
            stage = "unknown"
        if label and (scope != label[0] or not _attributed(charge, label[1], label[3], detailed)):
            raise ValueError("account attribution changed")
        missing.discard(invocation)
        receipt = _receipt(root, invocation)
        funding = _funding(receipt, charge, unit)
        if label and label[2] != receipt.get("seat"):
            funding = None
        if not funding:
            totals["unverifiedReceipts"] += 1
        elif receipt.get("state") == "in_flight" and actual is None:
            amount.update(flight=1, flying=reserved)
        if funding == "subscription" and receipt.get("state") == "completed":
            totals["subscriptionCompleted"] += 1
        elif not funding or funding == "subscription":
            totals["subscriptionUncertain"] += 1
        totals.update(amount)
        phases.setdefault(stage, Counter()).update(amount)
    combined = totals + external
    if (combined["spent"], combined["reserved"]) != (balance["spent"], balance["held"]):
        raise ValueError("account totals do not reconcile")
    for name in missing:
        receipt = _receipt(root, name)
        if receipt.get("budget") or not receipt_recovery.retry_safe(receipt, name, calls[name][2]):
            totals["missing"] += 1
    totals["withoutCharges"] = len(set(scopes) - seen)
    return totals, phases, external


def report(path, unit, *, cohort=None):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("absolute wakeup configuration required")
    config = mobile_goal.wake.read_config(path)
    root = Path(config["dataDir"]).resolve()
    db = Path(config["db"]).resolve()
    store = ChannelTasks(db)
    scopes, goals, calls = _cohort(config, store)
    if store._storage_revision is None:
        raise ValueError("missing ledger")
    # The expensive acceptance replay must not hold a SQLite read transaction.
    accepted, withheld = _accepted(path, config, store, goals)
    with spend._connection(root) as connection:
        identity = spend._balance(connection)["identity"]
        signature = digest([str(db), str(root), identity, unit, scopes])
        if cohort is not None and cohort != signature:
            raise ValueError("request cohort changed")
        totals, phases, external = _charges(connection, root, scopes, calls, unit)
        if not spend.history.matches(connection, spend._balance(connection)):
            raise ValueError("account attribution or history changed")
        if (store._store._current_revision() != store._storage_revision
                or mobile_goal.wake.read_config(path) != config or spend._identity(root) != identity):
            raise ValueError("source changed during measurement")
    complete = bool(scopes and not (totals["missing"] or totals["withoutCharges"] or
                    totals["pending"] or totals["unknownInvocations"] or totals["unknownCharges"] or
                    totals["unverifiedReceipts"] or external))
    per = str(Fraction(totals["spent"], accepted)) if accepted and totals["settled"] else None
    return dict(cohort=signature, unit=unit, requests=len(scopes), goals=len(goals),
                requestsWithoutGoal=len(scopes)-len(goals), accepted=accepted,
                completedWithoutCurrentProof=withheld, completeAccounting=complete,
                settledPartPerAcceptedMicros=per, costPerAcceptedMicros=per if complete else None,
                **_summary(totals), stages={k: _summary(v) for k, v in sorted(phases.items())},
                missingCharges=totals["missing"], requestsWithoutCharges=totals["withoutCharges"],
                unknownInvocations=totals["unknownInvocations"], unknownCharges=totals["unknownCharges"],
                unverifiedReceipts=totals["unverifiedReceipts"], outsideCohortCount=external["settled"]+external["pending"],
                completedSubscriptionCalls=totals["subscriptionCompleted"],
                uncertainSubscriptionCalls=totals["subscriptionUncertain"], tokens=None,
                basis="同账本全部规划及合同请求的已核微单位金额 ÷ 当前委托和逐项证据复验通过的用户签收目标数。"
                      "未签收、失败和返工均计入开销。比例以精确分数表示，分母为零时无值。",
                limits="结算依据为宿主核验账单后登记的金额，不代表本工具核实了付款。待核只列预留，在途是其中一部分。"
                       "范围外费用不计入。范围内未归属费用计入汇总并单列笔数，核账不全不报完整单价。订阅按完成回执计数，token 未知。")


def main():
    parser = argparse.ArgumentParser(description="按同一批请求核算有效交付成本，只读本机账本。")
    parser.add_argument("--config", required=True, help="唤醒配置绝对路径")
    parser.add_argument("--unit", required=True, choices=["CNY", "USD", "CREDIT"])
    parser.add_argument("--cohort", help="复核时必须与前次报告的请求集合摘要一致")
    args = parser.parse_args()
    if "SSH_ORIGINAL_COMMAND" in os.environ:
        print("仅允许在可信本机运行。", file=sys.stderr)
        return 2
    try:
        value = report(args.config, args.unit, cohort=args.cohort)
    except _ERRORS:
        print("无法核算，请核对账本、单位、请求集合和证据一致性。", file=sys.stderr)
        return 2
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
