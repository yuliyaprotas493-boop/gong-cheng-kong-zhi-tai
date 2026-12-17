"""One authorized host operation: materialize, verify and record a delivery.

No candidate code execution or publication. The channel ledger remains the task
authority; the delivery directory contains only reproducible evidence.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile

import engineering_artifact as ea
import engineering_patch as ep


def write_report(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


def build(repo, destination, base, output, allowed, evidence, guard, *, workspace=None):
    files = ea.parse(output, base, allowed)
    repo = Path(ea.git(Path(repo).resolve(), 'rev-parse', '--show-toplevel').decode().strip()).resolve()
    common = Path(ea.git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()).resolve()
    destination = Path(destination)
    if not destination.is_absolute() or destination.name in ('', '.', '..'):
        raise ValueError('absolute delivery destination required')
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.is_relative_to(repo) or destination.is_relative_to(common):
        raise ValueError('delivery must be outside source repository')
    if guard() is not True:
        raise ValueError('authorization changed')
    # Rebuild in a fresh directory even for retries. Never trust an old report
    # as proof of verification, or delete a pre-existing destination.
    with tempfile.TemporaryDirectory(prefix='.delivery-', dir=destination.parent) as tmp:
        scratch = Path(tmp)
        ea.materialize(repo, scratch / 'candidate', base, output, allowed, evidence, guard)
        verified = ep.verify_patch(repo, scratch / 'candidate', scratch / 'patch', base, output, allowed, evidence, guard)
        if workspace is not None or os.getenv("CONSOLE_VERIFY_WORKTREE") == "1":
            from isolated_workspace import verify
            patch = ep.read_regular(scratch / "patch/candidate.patch", 4 * ea.MAX_TOTAL)
            if ea.sha(patch) != verified["patchSha256"]:
                raise ValueError("patch changed")
            verify(repo, base, files, patch, guard, workspace)
        identity = {k: v for k, v in evidence.items() if k != 'rootRevision'}
        report = {'schema': 'console-engineering-delivery/v1', 'baseCommit': base,
                  'outputDigest': ea.sha(output.encode()), 'patchSha256': verified['patchSha256'],
                  'filesVerified': len(files), 'evidence': identity, 'patchApplyVerified': True,
                  'projectTestsVerified': False, 'published': False}
        report['deliveryId'] = ea.sha(json.dumps(report, ensure_ascii=False, sort_keys=True).encode())
        write_report(scratch / 'delivery.json', report)
        if guard() is not True:
            raise ValueError('authorization changed before delivery')
        if destination.exists() or destination.is_symlink():
            if not destination.is_dir() or destination.is_symlink():
                raise ValueError('invalid existing delivery')
            if set(p.name for p in destination.iterdir()) != {'candidate', 'patch', 'delivery.json'}:
                raise ValueError('incomplete or unexpected existing delivery')
            ep.verify_files(destination / 'candidate', files, output, base, evidence)
            patch_dir = destination / 'patch'
            if patch_dir.is_symlink() or set(p.name for p in patch_dir.iterdir()) != {'candidate.patch', 'verification.json'}:
                raise ValueError('invalid existing patch directory')
            if ep.read_regular(patch_dir / 'candidate.patch', 4 * ea.MAX_TOTAL) != (scratch / 'patch/candidate.patch').read_bytes():
                raise ValueError('existing patch changed')
            old = json.loads(ep.read_regular(patch_dir / 'verification.json', ea.MAX_TOTAL), object_pairs_hook=ea.unique)
            for value in (old, verified):
                value['evidence'] = {k: v for k, v in value['evidence'].items() if k != 'rootRevision'}
            if old != verified or json.loads(ep.read_regular(destination / 'delivery.json', ea.MAX_TOTAL), object_pairs_hook=ea.unique) != report:
                raise ValueError('existing delivery evidence changed')
            return report
        destination.mkdir(mode=0o700, exist_ok=False)
        try:
            for name in ('candidate', 'patch', 'delivery.json'):
                os.replace(scratch / name, destination / name)
            if guard() is not True:
                raise ValueError('authorization changed while delivering')
        except BaseException:
            shutil.rmtree(destination)
            raise
        return report


def record(db, task_id, revision, report, guard):
    from channel_tasks import ChannelTasks, RevisionConflictError
    for attempt in range(3):
        if guard() is not True:
            raise ValueError('authorization changed before ledger record')
        store = ChannelTasks(db)
        task = store._task_ref(task_id)
        store._check_text_revision(task, revision)
        store._require_unblocked_ancestry(task)
        if task['state'] != 'completed' or task.get('textExecution', {}).get('outputDigest') != report['outputDigest']:
            raise ValueError('reviewed task changed')
        root = store._task_ref(task['root'])
        if root['revision'] != report.get('_rootRevision') or root.get('goalContract', {}).get('digest') != report['evidence']['planDigest']:
            raise ValueError('goal changed before ledger record')
        proof = {k: v for k, v in report.items() if k != '_rootRevision'}
        prior = task.get('engineeringDelivery')
        if prior is not None:
            if prior != proof:
                raise ValueError('another delivery already recorded')
            return proof
        task['engineeringDelivery'] = proof
        # Keep accepted task revision stable: this is evidence, not a new
        # execution or acceptance decision. CAS still changes storage revision.
        try:
            store.save()
            return proof
        except RevisionConflictError:
            if attempt == 2:
                raise


def deliver(db, data_dir, task_id, revision, digest, repo, destination, base, allowed, *, authorization_guard=None):
    def operation(repo, destination, base, output, allowed, evidence, guard):
        def authorized():
            return (authorization_guard is None or authorization_guard(evidence) is True) and guard() is True
        import bot_continuity
        import model_resources as mr
        from channel_tasks import ChannelTasks
        seat = ChannelTasks(db).get_task(task_id)["owner"]
        if seat not in mr.org.SEATS:
            raise ValueError("unknown delivery seat")
        workspace = bot_continuity.workspace(data_dir, seat)
        report = build(repo, destination, base, output, allowed, evidence, authorized, workspace=workspace)
        proof = record(db, task_id, revision, {**report, '_rootRevision': evidence['rootRevision']}, authorized)
        return {**proof, 'ledgerRecorded': True}
    return ea.from_task(db, data_dir, task_id, revision, digest, repo, destination, base, allowed, materializer=operation)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('db', 'data-dir', 'task-id', 'output-digest', 'repo', 'destination', 'base'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--revision', required=True, type=int)
    p.add_argument('--allow', required=True, action='append')
    a = p.parse_args()
    print(json.dumps(deliver(a.db, a.data_dir, a.task_id, a.revision, a.output_digest,
                             a.repo, a.destination, a.base, a.allow), ensure_ascii=False))


if __name__ == '__main__':
    main()
