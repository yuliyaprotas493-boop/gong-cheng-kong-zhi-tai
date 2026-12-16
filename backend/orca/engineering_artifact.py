"""Materialize reviewed text changes as real files, outside the source repository.

Trusted local host only. No model calls, checkout, shell, deployment or acceptance.
The manifest is written last; an incomplete directory is never a valid artifact.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import time

MAX_FILE = 1024 * 1024
MAX_TOTAL = 4 * MAX_FILE
HEX = re.compile(r'[0-9a-f]{64}\Z')
COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
PART = re.compile(r'[A-Za-z0-9_.-]+\Z')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_path(value):
    if (not isinstance(value, str) or len(value) > 512 or not value
            or any(not PART.fullmatch(p) or p.lower() in ('.', '..', '.git')
                   for p in value.split('/'))):
        raise ValueError('unsafe relative path')
    return value


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate manifest key')
        result[key] = value
    return result


def parse(output, base, allowed):
    if not isinstance(base, str) or not COMMIT.fullmatch(base):
        raise ValueError('exact Git commit required')
    if not isinstance(output, str) or len(output.encode()) > MAX_TOTAL * 2:
        raise ValueError('artifact output too large')
    allowed = {safe_path(p) for p in allowed}
    value = json.loads(output, object_pairs_hook=unique)
    if not isinstance(value, dict) or set(value) != {'baseCommit', 'changes'} or value['baseCommit'] != base:
        raise ValueError('artifact base mismatch')
    changes = value['changes']
    if not isinstance(changes, list) or not 1 <= len(changes) <= 32:
        raise ValueError('expected 1–32 changes')
    files, total = {}, 0
    for row in changes:
        if not isinstance(row, dict) or set(row) != {'path', 'beforeSha256', 'content'}:
            raise ValueError('invalid change')
        path = safe_path(row['path'])
        before = row['beforeSha256']
        if path not in allowed or path in files or (before is not None and (not isinstance(before, str) or not HEX.fullmatch(before))):
            raise ValueError('unapproved path or invalid preimage')
        if not isinstance(row['content'], str) or '\0' in row['content']:
            raise ValueError('only UTF-8 text supported')
        content = row['content'].encode()
        total += len(content)
        if len(content) > MAX_FILE or total > MAX_TOTAL:
            raise ValueError('artifact content too large')
        files[path] = (before, content)
    for path in files:
        if any(str(parent) in files for parent in PurePosixPath(path).parents):
            raise ValueError('file and directory collision')
    return files


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')
    return subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(repo), *args],
                          env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15).stdout


def entry(repo, base, path):
    raw = git(repo, 'ls-tree', '-z', base, '--', path)
    if not raw:
        return None
    if raw.count(b'\0') != 1:
        raise ValueError('ambiguous Git entry')
    info, name = raw[:-1].split(b'\t', 1)
    mode, kind, oid = info.decode('ascii').split()
    if name.decode() != path:
        raise ValueError('Git path mismatch')
    return mode, kind, oid


def preimage(repo, base, path):
    for parent in PurePosixPath(path).parents:
        if str(parent) != '.':
            found = entry(repo, base, str(parent))
            if found and found[:2] != ('040000', 'tree'):
                raise ValueError('non-directory ancestor in base')
    found = entry(repo, base, path)
    if found is None:
        return None
    mode, kind, oid = found
    if (mode, kind) != ('100644', 'blob'):
        raise ValueError('only regular non-executable files supported')
    if int(git(repo, 'cat-file', '-s', oid)) > MAX_FILE:
        raise ValueError('preimage too large')
    data = git(repo, 'cat-file', 'blob', oid)
    if len(data) > MAX_FILE or b'\0' in data:
        raise ValueError('binary preimage unsupported')
    data.decode('utf-8')
    return sha(data)


def materialize(repo, destination, base, output, allowed, evidence, guard):
    files = parse(output, base, allowed)
    repo = Path(git(Path(repo).resolve(), 'rev-parse', '--show-toplevel').decode().strip()).resolve()
    common = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()).resolve()
    destination = Path(destination)
    if not destination.is_absolute() or destination.name in ('', '.', '..'):
        raise ValueError('explicit absolute destination required')
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.is_relative_to(repo) or destination.is_relative_to(common):
        raise ValueError('artifact destination must be outside source repository')
    if git(repo, 'cat-file', '-t', base).strip() != b'commit':
        raise ValueError('base is not a commit')
    for path, (before, content) in files.items():
        if preimage(repo, base, path) != before or before == sha(content):
            raise ValueError('preimage mismatch or no change: ' + path)
    if guard() is not True:
        raise ValueError('authorization changed before writing')
    destination.mkdir(mode=0o700, exist_ok=False)
    try:
        tree = destination / 'files'
        rows = []
        for path, (before, content) in files.items():
            target = tree / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            rows.append({'path': path, 'beforeSha256': before, 'afterSha256': sha(content), 'size': len(content)})
        if guard() is not True:
            raise ValueError('authorization changed while writing')
        manifest = {'schema': 'console-engineering-artifact/v1', 'baseCommit': base,
                    'outputDigest': sha(output.encode()), 'evidence': evidence, 'files': rows,
                    'state': 'candidate_materialized', 'testsVerified': False, 'published': False}
        tmp = destination / '.manifest.tmp'
        with tmp.open('x', encoding='utf-8') as stream:
            json.dump(manifest, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, destination / 'manifest.json')
        return manifest
    except BaseException:
        shutil.rmtree(destination)
        raise


def from_task(db, data_dir, task_id, revision, digest, repo, destination, base, allowed, *, materializer=materialize):
    import model_resources as mr
    import task_text as tt
    import goal_runner as gr
    from channel_tasks import ChannelTasks
    initial = ChannelTasks(db).get_task(task_id)
    root_id = initial['root']
    if root_id == task_id:
        raise ValueError('root goal is not an artifact-producing step')
    with mr.lock(tt.task_lock(db, root_id)), mr.lock(tt.task_lock(db, task_id)):
        def check():
            store = ChannelTasks(db)
            task = store.get_task(task_id)
            root, goal, children = gr.load_goal(store, root_id)
            if (task['root'] != root_id or task_id not in {t['id'] for t in children}
                    or type(revision) is not int or task['revision'] != revision
                    or root['state'] not in ('queued', 'waiting') or goal['contract']['expiresAt'] <= time.time()
                    or gr.step_state(store, task) != 'accepted'):
                raise ValueError('current accepted task and active goal required')
            store._require_unblocked_ancestry(task)
            output = tt.read_output(data_dir, task)
            if output != task['result'] or sha(output.encode()) != digest:
                raise ValueError('exact reviewed output required')
            return output, {'goalId': root_id, 'taskId': task_id, 'taskRevision': revision,
                            'rootRevision': root['revision'], 'planDigest': goal['digest'], 'invocation': task['textExecution']['invocation']}
        output, evidence = check()
        return materializer(repo, destination, base, output, allowed, evidence, lambda: check() == (output, evidence))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('db', 'data-dir', 'task-id', 'output-digest', 'repo', 'destination', 'base'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--revision', required=True, type=int)
    p.add_argument('--allow', required=True, action='append')
    a = p.parse_args()
    result = from_task(a.db, a.data_dir, a.task_id, a.revision, a.output_digest,
                       a.repo, a.destination, a.base, a.allow)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
