"""只读清点。只读取明确指定的本机 JSON 文件，不调用调度器或访问材料私库。"""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import time

_ACTIONS = {
    "manual": "普通目标无来源歧义，仍按现行授权流程核对。",
    "fixed": "核对当前固定合同和所有者。",
    "fixed_materials": "用原授权请求在可信宿主重建资料索引，先核查撤回记录。",
    "legacy_plan_ambiguous": "隔离原请求。核对原委托、主体和代次，不能凭唤醒记录补挂。",
    "legacy_fixed_unproven": "旧固定合同无法证明资料范围。保持隔离，重新确认资料授权。",
    "delegated_bound": "登记字段一致。由原宿主复查实时授权、资料和额度。",
    "delegated_paused": "保持暂停，核对原委托状态。",
    "delegated_unchecked": "未提供唤醒文件。使用原登记文件补查绑定。",
    "delegated_unenrolled": "缺少原委托登记。停止推进，核对原授权。",
    "delegated_changed": "委托与登记不符。不得改挂，核对主体、期限、版本和授权范围。",
    "delegated_materials_unproven": "无法证明原委托的资料租约。禁止以现有文件补签授权。",
    "acceptance_unproven": "保留历史签收记录。缺少可核对的签收快照，禁止替代签收或补写。",
    "acceptance_recorded": "保留签收历史，另由所有者入口复核证据。",
    "ranking_receipt_review": "旧回执可能包含排序提示。保留原登记整行及原资源版本核对，禁止自动重发。",
    "legacy_dispatch_review": "旧派发没有落盘组约束。须核对原资源和派发代次，无法证明原授权时保持隔离。",
    "unfinished_receipt": "先核对在途调用和原回执，不重放结果不明的调用。",
    "planning_receipt_unproven": "缺少原规划回执摘要，已禁止继续派发和补签。请核清已有费用后用新请求重新授权。",
    "planning_only": "只有规划记录。先核对原规划回执，禁止重复规划。",
    "orphan_enrollment": "登记未关联到本账本目标。核对登记，不自动创建目标。",
    "expired": "授权已到期。停止新增调用，保留原始证据。",
    "inconsistent": "记录不完整或互相矛盾。保持隔离，从可信来源核对。",
}
_CHECK = set(_ACTIONS) - {"manual", "fixed", "delegated_bound", "acceptance_recorded"}
_INVALID = "无法安全清点，请核对绝对路径、文件格式和账本归属。"
_HEX = re.compile("[0-9a-f]{64}")


def _digest(value, *, ascii_only=False):
    data = json.dumps(value, sort_keys=True, ensure_ascii=ascii_only, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def fingerprint(db, key, kind="goal"):
    """本机用目标 ID、规划 requestId 或未关联登记 ID 复算，不在报告中列出原键。"""
    return _digest(["goal-origin-v1", str(db), kind, key])


def _invalid(*_):
    raise ValueError(_INVALID)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _invalid()
        result[key] = value
    return result


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _read(path, stamps):
    if not path.is_absolute() or not stat.S_ISREG(path.lstat().st_mode):
        _invalid()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            _invalid()
        stamps[path] = _stamp(info)
        return json.load(stream, object_pairs_hook=_unique, parse_constant=_invalid)


def _hex(value):
    return type(value) is str and bool(_HEX.fullmatch(value))


def _enrollments(db, wake, config):
    if wake is None:
        return {}
    if (type(config) is not dict or type(config.get("version")) is not int or config["version"] != 1
            or config.get("db") != str(db) or type(config.get("goals")) is not list):
        _invalid()
    rows = {}
    for row in config["goals"]:
        if type(row["id"]) is not str or not row["id"] or row["id"] in rows:
            _invalid()
        rows[row["id"]] = row
    return rows


def _delegation(db, wake, config, row, root, goal, now, reasons):
    contract = goal["contract"]
    binding = goal["delegationBinding"]
    rule = (row or {}).get("delegation") or {}
    if contract.get("contextFiles"):
        lease = rule.get("materialLease") or {}
        if not isinstance(lease, dict) or not all(_hex(lease.get(k)) for k in ("token", "digest")):
            reasons.append("delegated_materials_unproven")
    if not isinstance(binding, dict) or not _hex(binding.get("digest")):
        return "inconsistent"
    if wake is None:
        return "delegated_unchecked"
    if not rule:
        return "delegated_unenrolled"
    if rule.get("mode") == "pause":
        return "delegated_paused"
    envelope = {k: v for k, v in contract.items() if k != "steps"}
    auth = _digest([str(db), root["id"], root["channel_id"], goal["version"], envelope])
    if type(rule.get("expires")) is int and rule["expires"] <= now:
        reasons.append("expired")
    if (binding.get("config") != str(wake) or binding["digest"] != _digest(rule, ascii_only=True)
            or any(not rule.get(k) or rule.get(k) != binding.get(k) for k in ("subject", "project", "generation"))
            or rule.get("ledger") != str(db) or rule.get("root") != config["dataDir"]
            or rule.get("channel") != root["channel_id"] or rule.get("request") != contract["requestId"]
            or rule.get("envelope") != _digest(envelope, ascii_only=True) or rule.get("mode") != "execute"
            or row.get("approvedPlan") != goal["digest"] or row.get("authorizationDigest") != auth
            or row.get("autoReview") is not True or type(rule.get("expires")) is not int):
        return "delegated_changed"
    return "delegated_bound"


def _inspect(db, wake, config, row, root, tasks, plan, now):
    reasons = []
    goal = root["goalContract"]
    contract = goal["contract"]
    delegated, fixed = "delegationBinding" in goal, "intentOwner" in goal
    legacy = "originKind" not in goal
    kind = "delegated" if delegated else "fixed" if fixed else "manual"
    if (goal["digest"] != _digest(contract) or goal.get("originKind", kind) != kind
            or delegated and fixed or "intentMaterials" in goal and not fixed
            or plan is not None and goal.get("delegationBinding") != plan.get("delegationBinding")):
        reasons.append("inconsistent")
    if delegated:
        reasons.append(_delegation(db, wake, config, row, root, goal, now, reasons))
        if not _hex(goal.get("planningReceiptDigest")) or (plan or {}).get("planningReceiptDigest") != goal["planningReceiptDigest"]:
            reasons.append("planning_receipt_unproven")
    elif fixed:
        if not legacy:
            generation = goal.get("intentGeneration")
            if (type(generation) is not int or generation < 1 or goal.get("intentChannel") != root["channel_id"]
                    or goal.get("intentBinding") != _digest([str(db), root["channel_id"], goal["digest"],
                                                            goal["intentOwner"], generation, goal.get("intentMaterials")])):
                reasons.append("inconsistent")
        if "intentMaterials" in goal:
            reasons.append("fixed_materials")
        else:
            reasons.append("legacy_fixed_unproven" if legacy else "fixed")
    elif legacy and plan is not None:
        reasons.append("legacy_plan_ambiguous")
    elif not reasons:
        reasons.append("manual")
    if not delegated and row and "delegation" in row:
        reasons.append("delegated_paused" if row["delegation"].get("mode") == "pause" else "delegated_changed")
        if contract.get("contextFiles"):
            reasons.append("delegated_materials_unproven")
    if root.get("state") == "completed" or "acceptanceEvidence" in goal:
        unproven = (not goal.get("acceptanceEvidence") or root.get("state") != "completed"
                    or (delegated or "legacy_plan_ambiguous" in reasons)
                    and not all(_hex(goal.get(k)) for k in ("acceptancePlanSnapshot", "acceptanceSnapshot")))
        reasons.append("acceptance_unproven" if unproven else "acceptance_recorded")
    if contract["expiresAt"] <= now:
        reasons.append("expired")
    for tid in goal["stepIds"].values():
        child = tasks.get(tid)
        if not child or child.get("root") != root["id"]:
            reasons.append("inconsistent")
            continue
        run = child.get("textExecution") or {}
        if (legacy and "organizationPolicy" not in goal and root.get("state") != "completed"
                and (run or child.get("textAttemptHistory"))):
            reasons.append("legacy_dispatch_review")
        marker = run.get("autoReview") or {}
        pending = ("claimed", "reconciliation_required")
        if run.get("status") in pending or marker.get("status") in pending:
            reasons.append("unfinished_receipt")
        if (legacy and (run.get("status") in (*pending, "review_recorded", "review_required") or marker.get("status") in pending)
                and (run.get("dispatchGeneration") or marker.get("dispatchGeneration"))
                and (wake is None or not row or "acceptedCostMicros" in row)):
            reasons.append("ranking_receipt_review")
    return reasons


def inventory(db, wake=None, *, now=None):
    """Static inventory, never an authorization or proof of successful delivery."""
    try:
        now = time.time() if now is None else now
        if type(now) not in (float, int) or not math.isfinite(now):
            _invalid()
        stamps, items, counts = {}, [], Counter()
        db = Path(db)
        data = _read(db, stamps)
        if (type(data.get("schema_version")) is not int or data["schema_version"] != 1
                or not all(type(data.get(k)) is dict for k in ("tasks", "counters", "channels", "attention"))):
            _invalid()
        wake = None if wake is None else Path(wake)
        config = _read(wake, stamps) if wake else None
        rows = _enrollments(db, wake, config)
        plans = data.get("goalPlanning", {})
        tasks = data["tasks"]
        seen = set()

        def add(kind, key, reasons):
            reasons = sorted(set(reasons))
            counts.update(reasons)
            items.append(dict(kind=kind, fingerprint=fingerprint(db, key, kind), reasons=reasons,
                              actions=[_ACTIONS[k] for k in reasons], needsReview=bool(_CHECK.intersection(reasons))))

        for key, root in tasks.items():
            if type(root) is not dict:
                _invalid()
            if "goalContract" not in root:
                continue
            request = root["goalContract"]["contract"]["requestId"]
            if key != root["id"] or request in seen:
                _invalid()
            seen.add(request)
            add("goal", key, _inspect(db, wake, config, rows.pop(key, None), root, tasks, plans.get(request), now))
        for key, plan in plans.items():
            if key not in seen:
                reasons = ["planning_only"]
                if "delegationBinding" not in plan and "originKind" not in plan:
                    reasons.append("legacy_plan_ambiguous")
                add("plan", key, reasons)
        for key in rows:
            add("enrollment", key, ["orphan_enrollment"])
        if any(_stamp(path.lstat()) != stamp for path, stamp in stamps.items()):
            _invalid()
        return {"staticOnly": True, "summary": {"total": len(items), "byReason": dict(counts),
                "needsReview": sum(item["needsReview"] for item in items)}, "items": items}
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError, OverflowError):
        raise ValueError(_INVALID) from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "请使用 --db 指定本机绝对路径，按需提供 --wake。\n")


def main():
    parser = _Parser(prog="goal_origin_review", description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--wake")
    args = parser.parse_args()
    try:
        print(json.dumps(inventory(args.db, args.wake), ensure_ascii=False, sort_keys=True))
    except ValueError:
        print(_INVALID, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
