"""Materialize reviewed text changes as real files, outside the source repository.

Trusted local host only. No model calls, checkout, shell, deployment or acceptance.
The manifest is written last; an incomplete directory is never a valid artifact.

判定单源 Rust（加速Rust30，工部施工待刑部独立审）：
safe_path 相对路径安全闸判定唯一来源 console-core
safe-path-check --stdin kind safe_path（backend/core-rust/
src/safe_path.rs）。本模块只提取布尔/数值事实并保 oracle
访问/短路顺序（isinstance→len→not value→split 逐段
PART.fullmatch/lower、首个坏段短路，病态 str 子类覆盖
行为逐字保真）：路径原文/分段、密钥不入 stdin，env 仅
PATH；分段正则与 lower 检查、split 迭代留 Python 明标
未迁。原判定留 safe_path_python 作 oracle/回滚
（SAFE_PATH_RUST_CHECK=0 纯 Python 降级非等价明标，
只许限时应急）；二进制缺失/超时/畸形/假 verdict 全事实
expected 严格比对拒绝时 fail-closed：raise 同一
ValueError('unsafe relative path')，绝不放行，记
LAST_SAFE_PATH_RUST_ERROR，不造绿。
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


def safe_path_python(value):
    if (not isinstance(value, str) or len(value) > 512 or not value
            or any(not PART.fullmatch(p) or p.lower() in ('.', '..', '.git')
                   for p in value.split('/'))):
        raise ValueError('unsafe relative path')
    return value


# ---- Rust 单判定薄壳（safe_path）----
LAST_SAFE_PATH_RUST_ERROR = None
_SAFE_PATH_RUST_TIMEOUT_SEC = 5


class _SafePathRustUnavailable(Exception):
    pass


def _safe_path_rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("SAFE_PATH_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parent.parent / "core-rust"
            / "target" / "release" / "console-core")


def _safe_path_canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _safe_path_expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    safe = bool(case["isStr"] and case["length"] is not None
                and case["length"] <= 512
                and case["isEmpty"] is False
                and case["badPartCount"] == 0)
    return _safe_path_canon({"safe": safe})


def _safe_path_judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛不可用异常。"""
    global LAST_SAFE_PATH_RUST_ERROR
    try:
        expected = _safe_path_expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _SafePathRustUnavailable(
            "binary_missing_or_not_executable")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _SafePathRustUnavailable(
            f"encode_error: {type(exc).__name__}")
    try:
        proc = subprocess.run(
            [str(binp), "safe-path-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_SAFE_PATH_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _SafePathRustUnavailable(
            f"timeout_{_SAFE_PATH_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _SafePathRustUnavailable(
            f"spawn_error: {type(exc).__name__}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _SafePathRustUnavailable(
            "malformed_output: stdout 不是 JSON")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _SafePathRustUnavailable(
            f"malformed_result: rc={proc.returncode}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _SafePathRustUnavailable(
            "malformed_result: verdict contradicts facts")
    LAST_SAFE_PATH_RUST_ERROR = None
    return json.loads(verdict)


def safe_path(value):
    """相对路径安全闸判定唯一来源 Rust safe-path-check
    kind safe_path；Rust 不可用 fail-closed：raise 同一
    ValueError('unsafe relative path')，绝不放行，记
    LAST_SAFE_PATH_RUST_ERROR。事实提取保 oracle 访问/
    短路顺序，异常原样抛出；路径原文/分段不入 stdin。"""
    if _safe_path_rust_disabled():
        return safe_path_python(value)
    global LAST_SAFE_PATH_RUST_ERROR
    is_str = isinstance(value, str)
    length = len(value) if is_str else None
    is_empty = None
    part_count = None
    bad_count = None
    if is_str and length <= 512:
        is_empty = not value
        if not is_empty:
            part_count = 0
            bad_count = 0
            for part in value.split('/'):
                part_count += 1
                if not PART.fullmatch(part) or \
                        part.lower() in ('.', '..', '.git'):
                    bad_count = 1
                    break
    case = {"kind": "safe_path", "isStr": is_str,
            "length": length, "isEmpty": is_empty,
            "partCount": part_count, "badPartCount": bad_count}
    try:
        verdict = _safe_path_judge(case)
    except _SafePathRustUnavailable as exc:
        LAST_SAFE_PATH_RUST_ERROR = str(exc)
        raise ValueError('unsafe relative path') from None
    if not verdict["safe"]:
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
            from channels import goal_origin
            goal_origin.require(db, goal)
            if "delegationBinding" in goal or "intentOwner" in goal:
                raise ValueError("text-only goal cannot authorize engineering work")
            if (task['root'] != root_id or task_id not in {t['id'] for t in children}
                    or type(revision) is not int or task['revision'] != revision
                    or root['state'] not in ('queued', 'waiting') or goal['contract']['expiresAt'] <= time.time()
                    or gr.step_state(store, task) != 'accepted'):
                raise ValueError('current accepted task and active goal required')
            store._require_unblocked_ancestry(task)
            output = tt.read_output(data_dir, task, store)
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
