"""Opt-in delivery of one explicitly authorized, reviewed engineering step.

The existing goal ledger and engineering_delivery remain authoritative. No
model calls, candidate code execution, publishing or implied user acceptance.
"""
import re
import time
from pathlib import Path


def validate(policy):
    if not isinstance(policy, dict) or set(policy) != {'taskId', 'planDigest', 'baseCommit', 'repo', 'destination', 'allowedPaths'}:
        raise ValueError('invalid engineering delivery policy')
    if not isinstance(policy['taskId'], str) or not policy['taskId'].strip():
        raise ValueError('explicit task ID required')
    for key, pattern in (('planDigest', r'[0-9a-f]{64}'), ('baseCommit', r'(?:[0-9a-f]{40}|[0-9a-f]{64})')):
        if not isinstance(policy[key], str) or not re.fullmatch(pattern, policy[key]):
            raise ValueError('exact plan and Git base required')
    for key in ('repo', 'destination'):
        if not isinstance(policy[key], str) or not Path(policy[key]).is_absolute():
            raise ValueError('absolute engineering paths required')
    paths = policy['allowedPaths']
    if not isinstance(paths, list) or not 1 <= len(paths) <= 32 or any(not isinstance(p, str) or not p for p in paths) or len(set(paths)) != len(paths):
        raise ValueError('explicit unique file allowlist required')
    from engineering_artifact import safe_path
    for path in paths:
        safe_path(path)


def pending(store, root, goal, children, policy, step_state, *, now=None):
    """Read-only candidate selection; no filesystem writes or model requests."""
    if policy is None:
        return None
    if (root['state'] not in ('queued', 'waiting') or goal['digest'] != policy['planDigest']
            or goal['contract']['expiresAt'] <= (time.time() if now is None else now)):
        return None
    task = next((t for t in children if t['id'] == policy['taskId']), None)
    if (task is None or task['root'] != root['id'] or task.get('engineeringDelivery') is not None
            or step_state(store, task) != 'accepted'):
        return None
    store._require_unblocked_ancestry(task)
    digest = (task.get('textExecution') or {}).get('outputDigest')
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        return None
    return task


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
    task = pending(store, root, goal, children, policy, gr.step_state)
    if task is None:
        return None
    if not guard():
        return blocked()
    def delivery_guard(evidence):
        return (evidence.get('goalId') == row['id'] and evidence.get('planDigest') == policy['planDigest']
                and evidence.get('taskId') == task['id'] and guard())

    result = deliver(config['db'], config['dataDir'], task['id'], task['revision'], task['textExecution']['outputDigest'],
                     policy['repo'], policy['destination'], policy['baseCommit'], policy['allowedPaths'],
                     authorization_guard=delivery_guard)
    state = 'delivery_recorded' if result.get('ledgerRecorded') is True and result.get('patchApplyVerified') is True else 'requires_recheck'
    return {'actions': [{'taskId': task['id'], 'action': 'engineering_delivery', 'state': state}]}
