"""Read-only, redacted projection of the existing enrolled goal ledger."""
import os
from pathlib import Path

STATES = frozenset({'ready', 'ready_finalize', 'ready_recover', 'accepted', 'review_required',
    'review_rejected', 'reconciliation_required', 'approval_or_ancestor', 'resource_backoff',
    'goal_expired', 'goal_dispatch_limit', 'goal_not_active', 'goal_or_dependency_unverified',
    'failed', 'paused', 'cancelled'})
PHASES = frozenset({'ready', 'waiting', 'blocked', 'deadline_reached', 'waiting_user_acceptance',
    'user_accepted', 'completed', 'cancelled', 'failed', 'paused'})


def delivery_recorded(task, goal):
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
