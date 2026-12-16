"""Verify a reviewed engineering artifact by generating and applying a real Git patch.

No execution of candidate code, model calls, source checkout or publication.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

import engineering_artifact as ea


def read_regular(path, limit):
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > limit:
        raise ValueError('invalid candidate file')
    return path.read_bytes()


def verify_files(candidate, files, output, base, evidence):
    candidate = Path(candidate)
    if not stat.S_ISDIR(candidate.lstat().st_mode):
        raise ValueError('candidate directory required')
    manifest = json.loads(read_regular(candidate / 'manifest.json', ea.MAX_TOTAL).decode(), object_pairs_hook=ea.unique)
    expected = [{'path': path, 'beforeSha256': before, 'afterSha256': ea.sha(content), 'size': len(content)}
                for path, (before, content) in files.items()]
    if (manifest.get('schema') != 'console-engineering-artifact/v1' or manifest.get('baseCommit') != base
            or manifest.get('outputDigest') != ea.sha(output.encode()) or manifest.get('files') != expected
            or manifest.get('state') != 'candidate_materialized' or manifest.get('published') is not False):
        raise ValueError('candidate manifest differs from reviewed result')
    old = manifest.get('evidence')
    if not isinstance(old, dict) or {k: v for k, v in old.items() if k != 'rootRevision'} != {k: v for k, v in evidence.items() if k != 'rootRevision'}:
        raise ValueError('candidate task evidence changed')
    expected_paths = {'manifest.json', *('files/' + p for p in files)}
    actual = set()
    for folder, dirs, names in os.walk(candidate, followlinks=False):
        for name in dirs:
            if not stat.S_ISDIR((Path(folder) / name).lstat().st_mode):
                raise ValueError('symlink directory in candidate')
        for name in names:
            path = Path(folder) / name
            actual.add(path.relative_to(candidate).as_posix())
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('non-regular candidate file')
    if actual != expected_paths:
        raise ValueError('candidate file set differs')
    for path, (_, content) in files.items():
        if read_regular(candidate / 'files' / path, ea.MAX_FILE) != content:
            raise ValueError('candidate content differs: ' + path)


def scratch_git(cwd, *args, allowed=(0,), data=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
               GIT_CEILING_DIRECTORIES=str(Path(cwd).parent))
    result = subprocess.run(['git', '--no-pager', '-c', 'core.autocrlf=false', *args], cwd=cwd, env=env,
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    if result.returncode not in allowed:
        raise ValueError('Git patch operation failed: ' + args[0])
    return result.stdout


def write_file(root, path, data):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        stream.write(data)


def verify_patch(repo, candidate, destination, base, output, allowed, evidence, guard):
    files = ea.parse(output, base, allowed)
    repo = Path(ea.git(Path(repo).resolve(), 'rev-parse', '--show-toplevel').decode().strip()).resolve()
    common = Path(ea.git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()).resolve()
    candidate = Path(candidate).absolute()
    verify_files(candidate, files, output, base, evidence)
    destination = Path(destination)
    if not destination.is_absolute() or destination.name in ('', '.', '..'):
        raise ValueError('explicit absolute verification destination required')
    destination = destination.parent.resolve(strict=True) / destination.name
    if any(destination.is_relative_to(p) for p in (repo, common, candidate.resolve())):
        raise ValueError('verification must be outside source and candidate directories')
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if ea.git(repo, 'cat-file', '-t', base).strip() != b'commit':
        raise ValueError('base is not a commit')
    if guard() is not True:
        raise ValueError('authorization changed')
    with tempfile.TemporaryDirectory(prefix='console-patch-') as tmp:
        scratch = Path(tmp)
        before_dir, after_dir = scratch / 'before', scratch / 'after'
        before_dir.mkdir(); after_dir.mkdir()
        for path, (before, content) in files.items():
            if ea.preimage(repo, base, path) != before or before == ea.sha(content):
                raise ValueError('base preimage mismatch or no change')
            if before is not None:
                oid = ea.entry(repo, base, path)[2]
                original = ea.git(repo, 'cat-file', 'blob', oid)
                if ea.sha(original) != before:
                    raise ValueError('base preimage changed')
                write_file(before_dir, path, original)
            write_file(after_dir, path, content)
        patch = scratch_git(scratch, 'diff', '--no-index', '--no-ext-diff', '--no-textconv', '--binary', '--', 'before', 'after', allowed=(1,))
        if not patch or len(patch) > 4 * ea.MAX_TOTAL:
            raise ValueError('invalid patch size')
        scratch_git(before_dir, 'apply', '--check', '-p2', '-', data=patch)
        scratch_git(before_dir, 'apply', '-p2', '-', data=patch)
        actual = {p.relative_to(before_dir).as_posix() for p in before_dir.rglob('*') if p.is_file()}
        if actual != set(files) or any(read_regular(before_dir / path, ea.MAX_FILE) != content for path, (_, content) in files.items()):
            raise ValueError('applied patch differs from reviewed output')
    if guard() is not True:
        raise ValueError('authorization changed before verification commit')
    verify_files(candidate, files, output, base, evidence)
    destination.mkdir(mode=0o700, exist_ok=False)
    try:
        with (destination / 'candidate.patch').open('xb') as stream:
            stream.write(patch); stream.flush(); os.fsync(stream.fileno())
        report = {'schema': 'console-engineering-patch/v1', 'baseCommit': base, 'outputDigest': ea.sha(output.encode()),
                  'patchSha256': ea.sha(patch), 'stripComponents': 2, 'filesVerified': len(files), 'evidence': evidence,
                  'patchApplyVerified': True, 'projectTestsVerified': False, 'published': False}
        if guard() is not True:
            raise ValueError('authorization changed while writing verification')
        with (destination / 'verification.json').open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, sort_keys=True)
            stream.flush(); os.fsync(stream.fileno())
        return report
    except BaseException:
        shutil.rmtree(destination)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('db', 'data-dir', 'task-id', 'output-digest', 'repo', 'candidate', 'destination', 'base'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--revision', required=True, type=int)
    p.add_argument('--allow', required=True, action='append')
    a = p.parse_args()
    def materializer(repo, destination, base, output, allowed, evidence, guard):
        return verify_patch(repo, a.candidate, destination, base, output, allowed, evidence, guard)
    print(json.dumps(ea.from_task(a.db, a.data_dir, a.task_id, a.revision, a.output_digest,
                                  a.repo, a.destination, a.base, a.allow, materializer=materializer), ensure_ascii=False))


if __name__ == '__main__':
    main()
