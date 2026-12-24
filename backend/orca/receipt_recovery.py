"""Recover a claimed text invocation without launching or charging another call.

判定单源 Rust（加速Rust23，工部施工待刑部独立审）：
recover_claim 身份门短路链与回执裁决判定唯一来源
console-core receipt-recovery-check --stdin 或同一内核的 batch-stream
（backend/core-rust/src/receipt_recovery.rs）。本模块只
提取布尔事实并保 oracle 访问/短路顺序（短路后字段标
None）：task/run/receipt 原文、seat/action/scope/prompt/
摘要/invocation/fingerprint、路径、密钥不入 stdin，
env 仅 PATH。原判定留 recover_claim_python 作 oracle/
回滚（RECEIPT_RECOVERY_RUST_CHECK=0 纯 Python 降级非
等价明标，只许限时应急）；二进制缺失/超时/畸形/假
verdict 全事实 expected 严格比对拒绝时 fail-closed：
身份门抛 ValueError rust-unavailable 拒绝恢复（不读
回执），回执裁决落 fallback needs_review（绝不回
completed/resource_waiting 原回执），记 LAST_RUST_ERROR，
不造绿。prompt/fingerprint 哈希、路径组装、lock/
identifier 回调、回执 IO 与 JSON 解析、异常分类、
images fingerprint 留 Python 明标未迁。
"""
import hashlib
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if str(HERE.parent / "collector") not in sys.path:
    sys.path.insert(0, str(HERE.parent / "collector"))
import core_decisions
import spend_intent


def recover_claim_python(root, task, prompt, *, seat, action, effort, allow_subscription, scope, resources, images=(), store=None):
    """Caller holds task lock. Receipt lock also fences direct resource callers.

    A completed or uncertain receipt is only evidence, never fresh permission.
    No resource configuration read or remote process is needed.
    """
    run = task.get("textExecution") or {}
    identity = {"seat": seat, "action": action, "effort": effort,
                "allowSubscription": allow_subscription, "scope": scope,
                "inputDigest": hashlib.sha256(prompt.encode()).hexdigest()}
    if (task.get("state") != "running" or task.get("owner") != seat
            or run.get("status") != "claimed" or run.get("claimRevision") != task.get("revision")
            or any(run.get(k) != v for k, v in identity.items())
            or not resources.identifier(run.get("invocation"))):
        raise ValueError("claim identity changed; reconcile before recovering")
    invocation = run["invocation"]
    path = Path(root) / "resource-receipts" / (invocation + ".json")
    requirements = ["text", "image"] if images else ["text"]
    inputs = [seat, action, None, prompt, sorted(requirements), effort, allow_subscription]
    if images: inputs.append({"images": [image.fingerprint() for image in images]})
    fingerprint = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    fallback = {"invocation": invocation, "seat": seat, "state": "needs_review"}
    with resources.lock(path.with_suffix(".lock")):
        try:
            receipt = json.loads(path.read_text())
        except FileNotFoundError:
            return {**fallback, "state": "missing_receipt"}
        except (OSError, ValueError):
            return fallback
        if (not isinstance(receipt, dict) or receipt.get("invocation") != invocation
                or receipt.get("seat") != seat or receipt.get("fingerprint") != fingerprint):
            return fallback
        if receipt.get("state") in ("completed", "resource_waiting"):
            return spend_intent.replay(root, receipt, task=task, store=store)
        return fallback


# ---- Rust 单判定薄壳（身份门 / 回执裁决）----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5

_CLAIM_CHECKS = ("stateMismatch", "ownerMismatch", "statusMismatch",
                 "claimRevisionMismatch", "seatMismatch", "actionMismatch",
                 "effortMismatch", "allowSubscriptionMismatch", "scopeMismatch",
                 "inputDigestMismatch", "identifierMismatch")


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("RECEIPT_RECOVERY_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义独立复算。"""
    if case["kind"] == "retry":
        return _canon({"retrySafe": all(case[key] is True for key in (
            "identityMatches", "noDelivery", "attemptsKnown", "preflightOnly"))})
    if case["kind"] == "claim":
        failed = None
        for name in _CLAIM_CHECKS:
            if case[name]:
                failed = name
                break
        return _canon({"identityOk": failed is None, "failedCheck": failed})
    if not case["isDict"]:
        return _canon({"outcome": "fallback", "failedCheck": "notDict"})
    for name in ("invocationMismatch", "seatMismatch", "fingerprintMismatch"):
        if case[name]:
            return _canon({"outcome": "fallback", "failedCheck": name})
    if case["stateCompleted"] or case["stateResourceWaiting"]:
        return _canon({"outcome": "return_receipt", "failedCheck": None})
    return _canon({"outcome": "fallback", "failedCheck": "state"})


def _judge(case):
    """复用本地 Rust 判定进程，故障或矛盾结果均拒绝。"""
    global LAST_RUST_ERROR
    try:
        expected = _expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    result = core_decisions.judge(_console_core_bin(), "receipt-recovery", case,
                                  (), _RUST_TIMEOUT_SEC, _RustUnavailable)
    if result.get("status") != "ok" or not isinstance(result.get("value"), str):
        raise _RustUnavailable("malformed_result: invalid receipt recovery verdict")
    verdict = result["value"]
    if expected is None or verdict != expected:
        raise _RustUnavailable("malformed_result: verdict contradicts facts")
    LAST_RUST_ERROR = None
    return json.loads(verdict)


def _claim_case(task, run, identity, seat, resources):
    """只提取事实，保 oracle 访问/短路顺序；原文不入 case。"""
    case = {"kind": "claim"}
    for name in _CLAIM_CHECKS:
        case[name] = None

    def put(name, mismatch):
        case[name] = bool(mismatch)
        return case[name]

    if put("stateMismatch", task.get("state") != "running"):
        return case
    if put("ownerMismatch", task.get("owner") != seat):
        return case
    if put("statusMismatch", run.get("status") != "claimed"):
        return case
    if put("claimRevisionMismatch", run.get("claimRevision") != task.get("revision")):
        return case
    for key, name in (("seat", "seatMismatch"), ("action", "actionMismatch"),
                      ("effort", "effortMismatch"),
                      ("allowSubscription", "allowSubscriptionMismatch"),
                      ("scope", "scopeMismatch"),
                      ("inputDigest", "inputDigestMismatch")):
        if put(name, run.get(key) != identity[key]):
            return case
    put("identifierMismatch", not resources.identifier(run.get("invocation")))
    return case


def _receipt_case(receipt, invocation, seat, fingerprint):
    """只提取事实，保 oracle 访问/短路顺序；回执原文不入 case。"""
    case = {"kind": "receipt", "isDict": isinstance(receipt, dict),
            "invocationMismatch": None, "seatMismatch": None,
            "fingerprintMismatch": None, "stateCompleted": None,
            "stateResourceWaiting": None}
    if not case["isDict"]:
        return case
    case["invocationMismatch"] = bool(receipt.get("invocation") != invocation)
    if case["invocationMismatch"]:
        return case
    case["seatMismatch"] = bool(receipt.get("seat") != seat)
    if case["seatMismatch"]:
        return case
    case["fingerprintMismatch"] = bool(receipt.get("fingerprint") != fingerprint)
    if case["fingerprintMismatch"]:
        return case
    state = receipt.get("state")
    case["stateCompleted"] = bool(state == "completed")
    if not case["stateCompleted"]:
        case["stateResourceWaiting"] = bool(state == "resource_waiting")
    return case


def recover_claim(root, task, prompt, *, seat, action, effort, allow_subscription, scope, resources, images=(), store=None):
    """Caller holds task lock. Receipt lock also fences direct resource callers.

    A completed or uncertain receipt is only evidence, never fresh permission.
    No resource configuration read or remote process is needed.

    判定唯一来源 Rust receipt-recovery-check；Rust 不可用
    fail-closed：身份门抛 ValueError rust-unavailable 拒绝
    恢复，回执裁决落 fallback needs_review，记
    LAST_RUST_ERROR。
    """
    if _rust_disabled():
        return recover_claim_python(root, task, prompt, seat=seat, action=action,
                                    effort=effort, allow_subscription=allow_subscription,
                                    scope=scope, resources=resources, images=images, store=store)
    global LAST_RUST_ERROR
    run = task.get("textExecution") or {}
    identity = {"seat": seat, "action": action, "effort": effort,
                "allowSubscription": allow_subscription, "scope": scope,
                "inputDigest": hashlib.sha256(prompt.encode()).hexdigest()}
    try:
        verdict = _judge(_claim_case(task, run, identity, seat, resources))
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise ValueError(f"receipt_recovery_rust_unavailable: {exc}") from None
    if not verdict["identityOk"]:
        raise ValueError("claim identity changed; reconcile before recovering")
    invocation = run["invocation"]
    path = Path(root) / "resource-receipts" / (invocation + ".json")
    requirements = ["text", "image"] if images else ["text"]
    inputs = [seat, action, None, prompt, sorted(requirements), effort, allow_subscription]
    if images: inputs.append({"images": [image.fingerprint() for image in images]})
    fingerprint = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    fallback = {"invocation": invocation, "seat": seat, "state": "needs_review"}
    with resources.lock(path.with_suffix(".lock")):
        try:
            receipt = json.loads(path.read_text())
        except FileNotFoundError:
            return {**fallback, "state": "missing_receipt"}
        except (OSError, ValueError):
            return fallback
        try:
            verdict = _judge(_receipt_case(receipt, invocation, seat, fingerprint))
        except _RustUnavailable as exc:
            LAST_RUST_ERROR = str(exc)
            return fallback
        if verdict["outcome"] == "return_receipt":
            return spend_intent.replay(root, receipt, task=task, store=store)
        return fallback


_RECOVERY_GROUP_BYTES = 4 << 20


def evidence_groups(root, tasks, resources, *, review=False):
    """Keep simultaneous receipt bodies small, preserving supplied task order.

    The sizes are allocation hints only. A larger single file gets its own
    group. Every operation still reads under its receipt lock and rechecks
    both the original claim and the current grant before publication.
    """
    group, total = [], 0
    for task in tasks:
        run = task["textExecution"]
        marker = run["autoReview"] if review else run
        key = marker.get("invocation")
        if resources.identifier(key):
            try:
                size = (Path(root) / "resource-receipts" / (key + ".json")).stat().st_size
            except OSError:
                size = 0  # No allocation hint. Recovery still checks under the receipt lock.
        else:
            size = 0
        if group and size + total > _RECOVERY_GROUP_BYTES:
            yield group
            group, total = [], 0
        group.append(task)
        total += size
    if group:
        yield group


_ROUTE_FIELDS = {"protocol", "sourceId", "platform", "model", "quotaPool"}
_FAILURE_FIELDS = {"reason", "state"}
_EXTERNAL_FIELDS = {"runId", "modelVerified"}
_SESSION_FIELDS = {"sessionId", "effort", "requestedEffort", "observedEffort"}


def _unsent_attempt(row):
    if not isinstance(row, dict):
        return False
    keys = row.keys()
    failure = (row.get("state") == "preflight_failed" and isinstance(row.get("reason"), str)
               and bool(row["reason"].strip()))
    if keys == _FAILURE_FIELDS:  # Legacy receipts without route metadata.
        return failure
    protocol = row.get("protocol")
    if protocol not in ("acp", "ag-ui") or not all(
            isinstance(row.get(k), str) and row[k].strip() for k in _ROUTE_FIELDS):
        return False
    if keys == _ROUTE_FIELDS:  # Persisted before opening the adapter.
        return True
    if not failure:
        return False
    expected = _ROUTE_FIELDS | _FAILURE_FIELDS
    if keys & _EXTERNAL_FIELDS:
        if (protocol != "ag-ui" or row.get("modelVerified") is not False
                or not isinstance(row.get("runId"), str) or not row["runId"].strip()):
            return False
        expected |= _EXTERNAL_FIELDS
    if keys == expected:
        return True
    # Only a publication refusal may leave a fully prepared session.
    if (keys != expected | _SESSION_FIELDS or row["reason"] != "budget_changed"
            or not all(isinstance(row[k], str) and row[k].strip() for k in ("sessionId", "effort"))
            or row["requestedEffort"] != row["effort"]):
        return False
    if protocol == "ag-ui":
        return "runId" in row and row["observedEffort"] is None
    return row["observedEffort"] == row["effort"]


def retry_safe(receipt, invocation, seat):
    """Caller has already checked the input fingerprint under the receipt lock."""
    global LAST_RUST_ERROR
    attempts = receipt.get("attempts")
    known = isinstance(attempts, list)
    facts = dict(kind="retry",
                 identityMatches=(receipt.get("state") == "resource_waiting" and
                                  receipt.get("invocation") == invocation and receipt.get("seat") == seat),
                 noDelivery=not any(k in receipt for k in ("output", "cancellation", "recoveryReason", "budget",
                                                          "protocolCancelSent", "protocolCancelError", "providerStopVerified")),
                 attemptsKnown=known,
                 preflightOnly=known and all(_unsent_attempt(row) for row in attempts))
    if _rust_disabled():
        return json.loads(_expected_for(facts))["retrySafe"]
    try:
        return _judge(facts)["retrySafe"]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False


def read_prior(receipt_path, fingerprint, prior_guard, atomic_json):
    """Adapter holds the receipt lock throughout validation and recovery."""
    rec = json.loads(receipt_path.read_text())
    if prior_guard is not None and prior_guard(rec) is not True:
        return {"state": "receipt_changed"}
    if rec.get("fingerprint") != fingerprint:
        raise ValueError("invocation ID already used for different input")
    if rec.get("state") == "in_flight":
        rec["state"] = "needs_review"
        rec["recoveryReason"] = "previous_prompt_outcome_unknown"
        atomic_json(receipt_path, rec)
    return rec
