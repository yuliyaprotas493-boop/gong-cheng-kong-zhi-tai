"""Opt-in delivery of explicitly authorized, independently reviewed engineering steps.

The existing goal ledger and engineering_delivery remain authoritative. No model
calls, candidate code execution, publishing or implied user acceptance.
"""
import hashlib
import json
import re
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


def _record_matches(policy, spec, task, root_id):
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
