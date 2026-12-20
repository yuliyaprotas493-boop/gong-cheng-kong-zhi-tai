"""Opt-in delivery of explicitly authorized, independently reviewed engineering steps.

The existing goal ledger and engineering_delivery remain authoritative. No model
calls, candidate code execution, publishing or implied user acceptance.

判定单源 Rust（加速Rust27，工部施工待刑部独立审）：
_record_matches 判定链唯一来源 console-core
engineering-record-check --stdin kind record
（backend/core-rust/src/engineering_record.rs）。本模块
只提取布尔事实并保 oracle 访问/短路顺序（短路后字段标
None）：policy/spec/task/proof/evidence 原文、id/
digest/invocation、路径、密钥不入 stdin，env 仅 PATH；
identity 摘要留 Python 计算只送等值布尔。原判定留
_record_matches_python 作 oracle/回滚
（ENGINEERING_RECORD_RUST_CHECK=0 纯 Python 降级非
等价明标，只许限时应急）；二进制缺失/超时/畸形/假
verdict 全事实 expected 严格比对拒绝时 fail-closed
返回 False（绝不放行不匹配交付记录），记
LAST_RUST_ERROR，不造绿。patchSha hex 不匹配时 oracle
回 HEX.fullmatch 的 None，verdict outcome=none 三态区
分；等值步原始返回值（假值/真值非 bool）由薄壳本地保
留回传不入 stdin。delivery_specs/validate（路径/
allowlist 原文）、pending_tasks/pending/advance（IO/
授权/交付执行）留 Python 明标未迁。
"""
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

HEX = re.compile(r'[0-9a-f]{64}')


def delivery_specs(policy):
    """Normalize the legacy one-task policy and the bounded multi-task policy."""
    if isinstance(policy, dict) and 'deliveries' in policy:
        return policy['deliveries']
    if isinstance(policy, dict):
        return [{key: policy[key] for key in ('taskId', 'destination', 'allowedPaths') if key in policy}]
    return []


def validate(policy):
    legacy = {'taskId', 'planDigest', 'baseCommit', 'repo', 'destination', 'allowedPaths'}
    multi = {'planDigest', 'baseCommit', 'repo', 'deliveries'}
    if not isinstance(policy, dict) or set(policy) not in (legacy, multi):
        raise ValueError('invalid engineering delivery policy')
    specs = delivery_specs(policy)
    if 'deliveries' in policy and (not isinstance(specs, list) or not 2 <= len(specs) <= 4):
        raise ValueError('two to four explicit engineering deliveries required')
    for key, pattern in (('planDigest', r'[0-9a-f]{64}'), ('baseCommit', r'(?:[0-9a-f]{40}|[0-9a-f]{64})')):
        if not isinstance(policy[key], str) or not re.fullmatch(pattern, policy[key]):
            raise ValueError('exact plan and Git base required')
    if not isinstance(policy['repo'], str) or not Path(policy['repo']).is_absolute():
        raise ValueError('absolute engineering repository required')
    from engineering_artifact import safe_path

    task_ids, destinations, paths = set(), set(), set()
    for spec in specs:
        if not isinstance(spec, dict) or set(spec) != {'taskId', 'destination', 'allowedPaths'}:
            raise ValueError('each delivery requires one task, destination and allowlist')
        if not isinstance(spec['taskId'], str) or not spec['taskId'].strip() or spec['taskId'] in task_ids:
            raise ValueError('distinct explicit task IDs required')
        task_ids.add(spec['taskId'])
        destination = spec['destination']
        if not isinstance(destination, str) or not Path(destination).is_absolute():
            raise ValueError('absolute delivery destinations required')
        canonical = Path(destination).resolve(strict=False)
        if any(canonical == old or canonical in old.parents or old in canonical.parents for old in destinations):
            raise ValueError('delivery destinations must be distinct and non-overlapping')
        destinations.add(canonical)
        allowlist = spec['allowedPaths']
        if (not isinstance(allowlist, list) or not 1 <= len(allowlist) <= 32
                or any(not isinstance(path, str) or not path for path in allowlist)
                or len(set(allowlist)) != len(allowlist)):
            raise ValueError('explicit unique file allowlist required')
        for value in allowlist:
            path = safe_path(value)
            if any(path == old or path.startswith(old + '/') or old.startswith(path + '/') for old in paths):
                raise ValueError('delivery path allowlists must not overlap')
            paths.add(path)
    if len(paths) > 128:
        raise ValueError('combined delivery allowlist is too large')


def _record_matches_python(policy, spec, task, root_id):
    proof = task.get('engineeringDelivery')
    if proof is None:
        return False
    evidence = proof.get('evidence') if isinstance(proof, dict) else None
    identity = {key: value for key, value in proof.items() if key != 'deliveryId'} if isinstance(proof, dict) else {}
    delivery_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return (isinstance(evidence, dict)
            and proof.get('schema') == 'console-engineering-delivery/v1'
            and isinstance(proof.get('deliveryId'), str) and proof['deliveryId'] == delivery_id
            and isinstance(proof.get('patchSha256'), str) and HEX.fullmatch(proof['patchSha256'])
            and type(proof.get('filesVerified')) is int and 1 <= proof['filesVerified'] <= 32
            and proof.get('baseCommit') == policy['baseCommit']
            and proof.get('patchApplyVerified') is True
            and proof.get('projectTestsVerified') is False
            and proof.get('published') is False
            and proof.get('outputDigest') == (task.get('textExecution') or {}).get('outputDigest')
            and evidence.get('goalId') == root_id and evidence.get('taskId') == spec['taskId']
            and evidence.get('taskRevision') == task.get('revision')
            and evidence.get('invocation') == (task.get('textExecution') or {}).get('invocation')
            and evidence.get('planDigest') == policy['planDigest'])

# ---- Rust 单判定薄壳（_record_matches）----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5
_HERE = Path(__file__).resolve().parent
_STAGES = (("evidenceIsDict", "evidenceNotDict"),
           ("schemaEq", "schemaMismatch"),
           ("deliveryIdIsStr", "deliveryIdNotStr"),
           ("deliveryIdEq", "deliveryIdMismatch"),
           ("patchShaIsStr", "patchShaNotStr"),
           ("patchShaHex", "patchShaHexInvalid"),
           ("filesVerifiedTypeInt", "filesVerifiedNotInt"),
           ("filesVerifiedRange", "filesVerifiedOutOfRange"),
           ("baseCommitEq", "baseCommitMismatch"),
           ("patchApplyVerifiedTrue", "patchApplyNotVerified"),
           ("projectTestsVerifiedFalse", "projectTestsNotFalse"),
           ("publishedFalse", "publishedNotFalse"),
           ("outputDigestEq", "outputDigestMismatch"),
           ("evidenceGoalIdEq", "evidenceGoalIdMismatch"),
           ("evidenceTaskIdEq", "evidenceTaskIdMismatch"),
           ("evidenceTaskRevisionEq", "evidenceTaskRevisionMismatch"),
           ("evidenceInvocationEq", "evidenceInvocationMismatch"),
           ("evidencePlanDigestEq", "evidencePlanDigestMismatch"))


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get(
        "ENGINEERING_RECORD_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return _HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    if not case["proofPresent"]:
        return _canon({"matches": False, "outcome": "false",
                       "failedCheck": "proofAbsent"})
    failed = None
    for name, fail in _STAGES:
        if not case[name]:
            failed = fail
            break
    if failed is None:
        return _canon({"matches": True, "outcome": "true",
                       "failedCheck": None})
    outcome = "none" if failed == "patchShaHexInvalid" else "false"
    return _canon({"matches": False, "outcome": outcome,
                   "failedCheck": failed})


def _judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛 _RustUnavailable。"""
    global LAST_RUST_ERROR
    try:
        expected = _expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "engineering-record-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _RustUnavailable("malformed_result: verdict contradicts facts")
    LAST_RUST_ERROR = None
    return json.loads(verdict)


def _record_case(policy, spec, task, root_id):
    """只提取布尔事实 + 本地原始返回值，保 oracle 顺序。

    oracle 顺序：task.get proof→None 即否（不算摘要）→
    proof dict 时取 evidence/identity 并算 delivery_id
    摘要（异常原样抛）→and 链逐项 get/下标/等值，首个
    不成立即停、后续事实标 None 且不再访问。等值步原始
    返回值本地保留（oracle and 链回该值本身，含
    fullmatch 的 None 与非 bool 真/假值），不入 case；
    原文不入 case。
    """
    case = {"kind": "record", "proofPresent": None}
    for name, _fail in _STAGES:
        case[name] = None
    proof = task.get('engineeringDelivery')
    if proof is None:
        case["proofPresent"] = False
        return case, False
    case["proofPresent"] = True
    evidence = proof.get('evidence') if isinstance(proof, dict) else None
    identity = {key: value for key, value in proof.items() if key != 'deliveryId'} if isinstance(proof, dict) else {}
    delivery_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    case["evidenceIsDict"] = isinstance(evidence, dict)
    if not case["evidenceIsDict"]:
        return case, False
    raw = proof.get('schema') == 'console-engineering-delivery/v1'
    case["schemaEq"] = bool(raw)
    if not case["schemaEq"]:
        return case, raw
    case["deliveryIdIsStr"] = isinstance(proof.get('deliveryId'), str)
    if not case["deliveryIdIsStr"]:
        return case, False
    raw = proof['deliveryId'] == delivery_id
    case["deliveryIdEq"] = bool(raw)
    if not case["deliveryIdEq"]:
        return case, raw
    case["patchShaIsStr"] = isinstance(proof.get('patchSha256'), str)
    if not case["patchShaIsStr"]:
        return case, False
    raw = HEX.fullmatch(proof['patchSha256'])
    case["patchShaHex"] = bool(raw)
    if not case["patchShaHex"]:
        return case, raw
    case["filesVerifiedTypeInt"] = type(proof.get('filesVerified')) is int
    if not case["filesVerifiedTypeInt"]:
        return case, False
    case["filesVerifiedRange"] = bool(1 <= proof['filesVerified'] <= 32)
    if not case["filesVerifiedRange"]:
        return case, False
    raw = proof.get('baseCommit') == policy['baseCommit']
    case["baseCommitEq"] = bool(raw)
    if not case["baseCommitEq"]:
        return case, raw
    case["patchApplyVerifiedTrue"] = proof.get('patchApplyVerified') is True
    if not case["patchApplyVerifiedTrue"]:
        return case, False
    case["projectTestsVerifiedFalse"] = proof.get('projectTestsVerified') is False
    if not case["projectTestsVerifiedFalse"]:
        return case, False
    case["publishedFalse"] = proof.get('published') is False
    if not case["publishedFalse"]:
        return case, False
    raw = proof.get('outputDigest') == (task.get('textExecution') or {}).get('outputDigest')
    case["outputDigestEq"] = bool(raw)
    if not case["outputDigestEq"]:
        return case, raw
    raw = evidence.get('goalId') == root_id
    case["evidenceGoalIdEq"] = bool(raw)
    if not case["evidenceGoalIdEq"]:
        return case, raw
    raw = evidence.get('taskId') == spec['taskId']
    case["evidenceTaskIdEq"] = bool(raw)
    if not case["evidenceTaskIdEq"]:
        return case, raw
    raw = evidence.get('taskRevision') == task.get('revision')
    case["evidenceTaskRevisionEq"] = bool(raw)
    if not case["evidenceTaskRevisionEq"]:
        return case, raw
    raw = evidence.get('invocation') == (task.get('textExecution') or {}).get('invocation')
    case["evidenceInvocationEq"] = bool(raw)
    if not case["evidenceInvocationEq"]:
        return case, raw
    raw = evidence.get('planDigest') == policy['planDigest']
    case["evidencePlanDigestEq"] = bool(raw)
    return case, raw


def _record_matches(policy, spec, task, root_id):
    """判定唯一来源 Rust engineering-record-check kind
    record；Rust 不可用 fail-closed 返回 False，记
    LAST_RUST_ERROR。事实提取/摘要异常按 oracle 短路点
    原样抛出；原始返回值与 oracle 同形（含 None）。"""
    if _rust_disabled():
        return _record_matches_python(policy, spec, task, root_id)
    global LAST_RUST_ERROR
    case, raw = _record_case(policy, spec, task, root_id)
    try:
        _judge(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False
    return raw


def pending_tasks(store, root, goal, children, policy, step_state, *, now=None):
    """Read-only bounded candidate selection; no filesystem writes or model requests."""
    if policy is None:
        return []
    if (root['state'] not in ('queued', 'waiting') or goal['digest'] != policy['planDigest']
            or goal['contract']['expiresAt'] <= (time.time() if now is None else now)):
        return []
    by_id = {task['id']: task for task in children}
    ready = []
    for spec in delivery_specs(policy):
        task = by_id.get(spec['taskId'])
        if task is None:
            continue
        if task['root'] != root['id']:
            raise ValueError('engineering delivery task is not part of this goal')
        if task.get('engineeringDelivery') is not None:
            if not _record_matches(policy, spec, task, root['id']):
                raise ValueError('existing delivery does not match current policy and reviewed task')
            continue
        if step_state(store, task) != 'accepted':
            continue
        store._require_unblocked_ancestry(task)
        digest = (task.get('textExecution') or {}).get('outputDigest')
        if isinstance(digest, str) and HEX.fullmatch(digest):
            ready.append((spec, task))
    return ready


def pending(store, root, goal, children, policy, step_state, *, now=None):
    """Backward-compatible first-ready-task helper used by older callers/tests."""
    tasks = pending_tasks(store, root, goal, children, policy, step_state, now=now)
    return tasks[0][1] if tasks else None


def advance(config, row, config_path, read_config, authorization_digest):
    """Return None when no delivery is ready; never infer new authority."""
    policy = row.get('engineering')
    if policy is None:
        return None
    import goal_runner as gr
    from channel_tasks import ChannelTasks
    from engineering_delivery import deliver

    def blocked():
        return {'actions': [{'action': 'engineering_delivery', 'state': 'requires_recheck'}]}

    def guard():
        from goal_wakeup import enrollment_matches
        return enrollment_matches(read_config(config_path), config, row)

    if not guard():
        return blocked()
    store = ChannelTasks(config['db'])
    root, goal, children = gr.load_goal(store, row['id'])
    if authorization_digest(config['db'], root) != row['authorizationDigest']:
        return blocked()
    if goal['digest'] != policy['planDigest']:
        return None
    ready = pending_tasks(store, root, goal, children, policy, gr.step_state)
    if not ready:
        return None
    if not guard():
        return blocked()

    actions = []
    for spec, task in ready:
        fresh_root = gr.load_goal(ChannelTasks(config['db']), row['id'])[0]
        if not guard() or authorization_digest(config['db'], fresh_root) != row['authorizationDigest']:
            actions.append({'taskId': task['id'], 'action': 'engineering_delivery', 'state': 'requires_recheck'})
            break

        def delivery_guard(evidence, spec=spec, task=task):
            return (evidence.get('goalId') == row['id'] and evidence.get('planDigest') == policy['planDigest']
                    and evidence.get('taskId') == task['id'] == spec['taskId'] and guard())

        def deliver_one():
            return deliver(config['db'], config['dataDir'], task['id'], task['revision'],
                           task['textExecution']['outputDigest'], policy['repo'], spec['destination'],
                           policy['baseCommit'], spec['allowedPaths'], authorization_guard=delivery_guard)

        if 'deliveries' not in policy:
            result = deliver_one()
            state = 'delivery_recorded' if result.get('ledgerRecorded') is True and result.get('patchApplyVerified') is True else 'requires_recheck'
        else:
            try:
                result = deliver_one()
                state = 'delivery_recorded' if result.get('ledgerRecorded') is True and result.get('patchApplyVerified') is True else 'requires_recheck'
            except Exception:
                state = 'requires_recheck'
        actions.append({'taskId': task['id'], 'action': 'engineering_delivery', 'state': state})
    return {'actions': actions}
