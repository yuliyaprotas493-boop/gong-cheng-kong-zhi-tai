"""Read-only, redacted projection of the existing enrolled goal ledger.

判定单源 Rust（加速Rust24，工部施工待刑部独立审）：
delivery_recorded 交付记账判定唯一来源 console-core
goal-projection-check --stdin
（backend/core-rust/src/goal_projection.rs）。本模块只
提取布尔事实并保 oracle 访问/短路顺序（短路后字段标
None）：task/goal/proof/evidence 原文、id/digest/
invocation、路径、密钥不入 stdin，env 仅 PATH。原判定
留 delivery_recorded_python 作 oracle/回滚
（GOAL_PROJECTION_RUST_CHECK=0 纯 Python 降级非等价
明标，只许限时应急）；二进制缺失/超时/畸形/假 verdict
全事实 expected 严格比对拒绝时 fail-closed 返回 False
（绝不误报已交付记账），记 LAST_RUST_ERROR，不造绿。
read_projection 配置/账本 IO、授权摘要、phase/state
集合成员、投影组装与异常分类留 Python 明标未迁。
"""
import json
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent

STATES = frozenset({'ready', 'ready_finalize', 'ready_recover', 'accepted', 'review_required',
    'review_rejected', 'requires_recheck', 'reconciliation_required', 'approval_or_ancestor', 'resource_backoff',
    'goal_expired', 'goal_dispatch_limit', 'goal_not_active', 'goal_or_dependency_unverified',
    'failed', 'paused', 'cancelled'})
PHASES = frozenset({'ready', 'waiting', 'blocked', 'deadline_reached', 'waiting_user_acceptance',
    'user_accepted', 'completed', 'cancelled', 'failed', 'paused'})


def delivery_recorded_python(task, goal):
    proof = task.get('engineeringDelivery')
    run = task.get('textExecution') or {}
    if not isinstance(proof, dict) or not isinstance(proof.get('evidence'), dict):
        return False
    evidence = proof['evidence']
    return (proof.get('schema') == 'console-engineering-delivery/v1'
            and proof.get('outputDigest') == run.get('outputDigest')
            and isinstance(run.get('outputDigest'), str)
            and evidence.get('taskId') == task['id'] and evidence.get('goalId') == task['root']
            and evidence.get('taskRevision') == task['revision'] and evidence.get('planDigest') == goal['digest']
            and evidence.get('invocation') == run.get('invocation')
            and proof.get('patchApplyVerified') is True and proof.get('projectTestsVerified') is False
            and proof.get('published') is False)



# ---- Rust 单判定薄壳（delivery_recorded）----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5

_CHECKS = ("schemaMismatch", "outputDigestMismatch", "outputDigestNotStr",
           "taskIdMismatch", "goalIdMismatch", "taskRevisionMismatch",
           "planDigestMismatch", "invocationMismatch", "patchApplyNotTrue",
           "projectTestsNotFalse", "publishedNotFalse")


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("GOAL_PROJECTION_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义独立复算。"""
    if not case["proofIsDict"]:
        return _canon({"recorded": False, "failedCheck": "proofNotDict"})
    if not case["evidenceIsDict"]:
        return _canon({"recorded": False, "failedCheck": "evidenceNotDict"})
    failed = next((name for name in _CHECKS if case[name]), None)
    return _canon({"recorded": failed is None, "failedCheck": failed})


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
            [str(binp), "goal-projection-check", "--stdin"],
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


def _delivery_case(task, goal):
    """只提取事实，保 oracle 访问/短路顺序；原文不入 case。

    oracle 顺序：proof=task.get、run=task.get or {}、proof
    非 dict or evidence 非 dict 短路、evidence=proof['evidence']、
    and 链逐项（task['id'] 等访问异常在原短路点原样抛出）。
    """
    proof = task.get('engineeringDelivery')
    run = task.get('textExecution') or {}
    case = {"kind": "delivery", "proofIsDict": isinstance(proof, dict),
            "evidenceIsDict": None}
    for name in _CHECKS:
        case[name] = None
    if not case["proofIsDict"]:
        return case
    case["evidenceIsDict"] = isinstance(proof.get('evidence'), dict)
    if not case["evidenceIsDict"]:
        return case
    evidence = proof['evidence']

    def put(name, mismatch):
        case[name] = bool(mismatch)
        return case[name]

    if put("schemaMismatch", proof.get('schema') != 'console-engineering-delivery/v1'):
        return case
    if put("outputDigestMismatch", proof.get('outputDigest') != run.get('outputDigest')):
        return case
    if put("outputDigestNotStr", not isinstance(run.get('outputDigest'), str)):
        return case
    if put("taskIdMismatch", evidence.get('taskId') != task['id']):
        return case
    if put("goalIdMismatch", evidence.get('goalId') != task['root']):
        return case
    if put("taskRevisionMismatch", evidence.get('taskRevision') != task['revision']):
        return case
    if put("planDigestMismatch", evidence.get('planDigest') != goal['digest']):
        return case
    if put("invocationMismatch", evidence.get('invocation') != run.get('invocation')):
        return case
    if put("patchApplyNotTrue", proof.get('patchApplyVerified') is not True):
        return case
    if put("projectTestsNotFalse", proof.get('projectTestsVerified') is not False):
        return case
    put("publishedNotFalse", proof.get('published') is not False)
    return case


def delivery_recorded(task, goal):
    """判定唯一来源 Rust goal-projection-check；Rust 不可用
    fail-closed 返回 False（绝不误报已交付记账），记
    LAST_RUST_ERROR。事实提取异常（KeyError 等）按 oracle
    短路点原样抛出。"""
    if _rust_disabled():
        return delivery_recorded_python(task, goal)
    global LAST_RUST_ERROR
    case = _delivery_case(task, goal)
    try:
        verdict = _judge(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False
    return verdict["recorded"]

def read_projection(config_path=None):
    path = config_path if config_path is not None else os.environ.get('CONSOLE_GOAL_AUTORUN_CONFIG')
    def empty(state):
        return {'state': state, 'goals': []}
    if not path:
        return empty('unconfigured')
    if not Path(path).is_absolute():
        return empty('invalid')
    try:
        import goal_wakeup as gw
        import goal_runner as gr
        from channel_tasks import ChannelTasks
        config = gw.read_config(path)
        if not Path(config['db']).is_file():
            return empty('missing')
        store = ChannelTasks(config['db'])
        goals = []
        for enrollment in config['goals']:
            loaded = gr.load_goal(store, enrollment['id'])
            root, goal, children = loaded
            if gw.authorization_digest(config['db'], root) != enrollment['authorizationDigest']:
                goals.append({'id': root['id'], 'phase': 'authorization_changed', 'steps': [], 'dispatchCount': None, 'maxDispatches': None})
                continue
            status = gr.snapshot_status(store, root['id'], loaded)
            phase = status['phase']
            if phase not in PHASES:
                raise ValueError('unknown goal phase')
            by_id = {t['id']: t for t in children}
            steps = []
            for entry in status['steps']:
                task = by_id[entry['id']]
                state = entry['state']
                if state not in STATES:
                    raise ValueError('unknown step state')
                steps.append({'id': task['id'], 'key': task['goalStep']['key'], 'seat': task['owner'],
                              'state': state, 'deliveryRecorded': state == 'accepted' and delivery_recorded(task, goal)})
            goals.append({'id': root['id'], 'phase': phase, 'steps': steps,
                          'dispatchCount': status['dispatchCount'], 'maxDispatches': status['maxDispatches']})
        return {'state': 'loaded', 'goals': goals}
    except FileNotFoundError:
        return empty('missing')
    except Exception:
        # Do not leak private paths, prompts, errors, authorization or receipts.
        return empty('invalid')
