"""Persistent, task-bound Git worktrees for already-reviewed engineering deliveries.

Worktrees contain only an exact approved patch over its recorded base. This
module never executes project code, commits, publishes, or accepts a delivery.
"""
import json
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot_continuity
import engineering_artifact as ea
import engineering_patch as ep
import goal_runner as gr
import goal_wakeup as wake
import model_resources as mr
import task_text as tt
from channel_tasks import ChannelTasks

SCHEMA = "console-engineering-worktree/v1"
RECORD_FIELDS = {"schema", "goalId", "taskId", "deliveryId", "baseCommit", "repo",
                 "commonDir", "objectDir", "objectFormat", "repoIdentity",
                 "commonIdentity", "objectIdentity", "gitDir", "worktree", "branch",
                 "phase", "candidateTree", "cleanupCommit", "gitHead", "inventorySha256",
                 "gitConfigSha256", "refsShapeSha256", "objectStorageSha256",
                 "bareStableSha256", "createdAt"}


def _private_dir(path, *, create=False):
    path = Path(path)
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if (path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077):
        raise ValueError("private worktree directory required")
    return path


def _run(cwd, *args, env=None, data=None):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    clean.update(PATH=os.environ.get("PATH", ""), HOME=str(cwd),
                 GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                 GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    if env:
        clean.update(env)
    result = subprocess.run(["git", "--literal-pathspecs", "--no-replace-objects",
                             "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, env=clean,
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=30, check=True)
    return result.stdout


def _bare(cwd, git_dir, objects, *args, data=None, env=None):
    extra = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects)}
    if env:
        extra.update(env)
    return _run(cwd, "--git-dir=" + str(git_dir), *args,
                env=extra, data=data)


def _worktree_git(path, objects, *args, data=None):
    return _run(path, "-C", str(path), *args,
                env={"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects)}, data=data)


def _object_dir(repo):
    value = ea.git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
    if os.pathsep in value or not Path(value).is_absolute():
        raise ValueError("unsupported Git object directory")
    return Path(value).resolve(strict=True)


def _identity(path):
    st = Path(path).stat()
    return [st.st_dev, st.st_ino]


def _source(repo, base):
    repo = Path(ea.git(Path(repo).resolve(), "rev-parse", "--show-toplevel").decode().strip()).resolve(strict=True)
    common = Path(ea.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()).resolve(strict=True)
    objects = _object_dir(repo)
    object_format = ea.git(repo, "rev-parse", "--show-object-format").decode().strip()
    expected_format = "sha256" if len(base) == 64 else "sha1"
    if object_format != expected_format or ea.git(repo, "cat-file", "-t", base).strip() != b"commit":
        raise ValueError("worktree base or object format is invalid")
    reachable = ea.git(repo, "for-each-ref", "--format=%(refname)", "--contains", base).strip()
    if not reachable:
        raise ValueError("worktree base is not reachable from a source repository ref")
    return repo, common, objects, object_format


def _read_record(container):
    record_path = container / "record.json"
    if (record_path.is_symlink() or not record_path.is_file()
            or record_path.stat().st_uid != os.getuid() or record_path.stat().st_mode & 0o077
            or record_path.stat().st_size > 65536):
        raise ValueError("worktree record unavailable or unsafe")
    value = json.loads(record_path.read_text(encoding="utf-8"), object_pairs_hook=ea.unique)
    if not isinstance(value, dict) or set(value) != RECORD_FIELDS or value.get("schema") != SCHEMA:
        raise ValueError("invalid worktree record")
    return value


def _write_record(path, value):
    temp = path.with_name(".record.tmp")
    if temp.exists() or temp.is_symlink():
        st = temp.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077):
            raise ValueError("unsafe stale worktree record temporary file")
        temp.unlink()
    with temp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temp, 0o600)
    os.replace(temp, path)
    directory = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _record_file_matches(path, expected_record):
    try:
        path = Path(path)
        if _read_record(path.parent) != expected_record:
            return False
        canonical = (json.dumps(expected_record, ensure_ascii=False, sort_keys=True) + "\n").encode()
        return path.read_bytes() == canonical
    except (OSError, ValueError):
        return False


def _config_hash(bare):
    path = Path(bare) / "config"
    if path.is_symlink() or not path.is_file():
        raise ValueError("private Git config unavailable")
    return ea.sha(path.read_bytes())


def _inventory_hash(root):
    root = Path(root)
    entries = []
    def walk(folder):
        for item in sorted(os.scandir(folder), key=lambda row: row.name):
            path = Path(item.path)
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                entries.append([relative, "dir", stat.S_IMODE(mode)])
                walk(path)
            elif stat.S_ISREG(mode):
                entries.append([relative, "file", stat.S_IMODE(mode)])
            elif stat.S_ISLNK(mode):
                entries.append([relative, "symlink", os.readlink(path)])
            else:
                entries.append([relative, "special", stat.S_IFMT(mode)])
    walk(root)
    encoded = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode()
    return ea.sha(encoded)


def _bare_stable_hash(bare):
    bare = Path(bare)
    entries = []
    def walk(folder):
        for item in sorted(os.scandir(folder), key=lambda row: row.name):
            path = Path(item.path)
            relative = path.relative_to(bare).as_posix()
            if (relative == "worktrees" or relative.startswith("worktrees/")
                    or relative == "refs" or relative.startswith("refs/")
                    or relative == "objects" or relative.startswith("objects/")):
                continue
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                entries.append([relative, "dir", stat.S_IMODE(mode)])
                walk(path)
            elif stat.S_ISREG(mode):
                entries.append([relative, "file", stat.S_IMODE(mode), ea.sha(path.read_bytes())])
            elif stat.S_ISLNK(mode):
                entries.append([relative, "symlink", os.readlink(path)])
            else:
                entries.append([relative, "special", stat.S_IFMT(mode)])
    walk(bare)
    return ea.sha(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode())


def _refs_shape_hash(bare):
    root = Path(bare) / "refs"
    entries = []
    def walk(folder):
        for item in sorted(os.scandir(folder), key=lambda row: row.name):
            path = Path(item.path)
            relative = path.relative_to(Path(bare)).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                entries.append([relative, "dir", stat.S_IMODE(mode)])
                walk(path)
            elif stat.S_ISREG(mode):
                entries.append([relative, "file", stat.S_IMODE(mode)])
            elif stat.S_ISLNK(mode):
                entries.append([relative, "symlink", os.readlink(path)])
            else:
                entries.append([relative, "special", stat.S_IFMT(mode)])
    walk(root)
    return ea.sha(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode())


def _object_storage_hash(bare, omit_oid=None):
    root = Path(bare) / "objects"
    omitted = ("objects/" + omit_oid[:2] + "/" + omit_oid[2:]) if omit_oid else None
    entries = []
    def walk(folder):
        for item in sorted(os.scandir(folder), key=lambda row: row.name):
            path = Path(item.path)
            relative = path.relative_to(Path(bare)).as_posix()
            if relative == omitted:
                continue
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                walk(path)
            elif stat.S_ISREG(mode):
                entries.append([relative, "file", stat.S_IMODE(mode), ea.sha(path.read_bytes())])
            elif stat.S_ISLNK(mode):
                entries.append([relative, "symlink", os.readlink(path)])
            else:
                entries.append([relative, "special", stat.S_IFMT(mode)])
    walk(root)
    return ea.sha(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode())


def _cleanup_payload(record):
    stamp = str(record["createdAt"]) + " +0000"
    message = "Orca reviewed candidate cleanup: " + record["deliveryId"] + "\n"
    return ("tree " + record["candidateTree"] + "\n"
            + "parent " + record["baseCommit"] + "\n"
            + "author Orca Worktree Cleanup <orca-worktree@localhost> " + stamp + "\n"
            + "committer Orca Worktree Cleanup <orca-worktree@localhost> " + stamp + "\n\n"
            + message).encode()


def _cleanup_oid(record):
    payload = _cleanup_payload(record)
    algorithm = record["objectFormat"]
    digest = hashlib.new(algorithm, b"commit " + str(len(payload)).encode() + b"\0" + payload)
    return digest.hexdigest()


def _cleanup_object_valid(container, record, objects, *, required):
    bare = container / "repo.git"
    oid = record.get("cleanupCommit")
    if not oid or oid != _cleanup_oid(record):
        return False
    object_file = bare / "objects" / oid[:2] / oid[2:]
    try:
        if object_file.exists() or object_file.is_symlink():
            if object_file.is_symlink() or not object_file.is_file():
                return False
            raw = zlib.decompress(object_file.read_bytes())
            expected = b"commit " + str(len(_cleanup_payload(record))).encode() + b"\0" + _cleanup_payload(record)
            if raw != expected:
                return False
        try:
            actual = _bare(container, bare, objects, "cat-file", "commit", oid)
        except subprocess.CalledProcessError:
            return not required and not object_file.exists()
        return actual == _cleanup_payload(record)
    except (OSError, ValueError, zlib.error, subprocess.CalledProcessError):
        return False


def _branch_oid(container, record, objects):
    return _bare(container, container / "repo.git", objects, "rev-parse", "--verify",
                  "refs/heads/" + record["branch"]).decode().strip()


def _registration(container, record, base, objects):
    bare, tree = container / "repo.git", container / "worktree"
    if (set(p.name for p in container.iterdir()) != {"repo.git", "worktree", "record.json"}
            or bare.is_symlink() or not bare.is_dir() or tree.is_symlink() or not tree.is_dir()
            or Path(record.get("gitDir", "")) != bare
            or Path(record.get("worktree", "")) != tree
            or _config_hash(bare) != record.get("gitConfigSha256")
            or _bare_stable_hash(bare) != record.get("bareStableSha256")
            or _refs_shape_hash(bare) != record.get("refsShapeSha256")):
        return False
    if set(p.name for p in bare.iterdir()) != {"HEAD", "config", "objects", "refs", "worktrees"}:
        return False
    refs = _bare(container, bare, objects, "for-each-ref", "--format=%(refname) %(objectname)").decode().splitlines()
    ref_oid = _branch_oid(container, record, objects)
    allowed_oids = {base}
    if record.get("phase") == "cleanup" and record.get("cleanupCommit"):
        allowed_oids.add(record["cleanupCommit"])
    if refs != ["refs/heads/" + record.get("branch", "") + " " + ref_oid] or ref_oid not in allowed_oids:
        return False
    cleanup_oid = record.get("cleanupCommit") if record.get("phase") == "cleanup" else None
    storage_hash = _object_storage_hash(bare, omit_oid=cleanup_oid)
    if storage_hash != record.get("objectStorageSha256"):
        return False
    if cleanup_oid and not _cleanup_object_valid(
            container, record, objects, required=ref_oid == cleanup_oid):
        return False
    listing = _bare(container, bare, objects, "worktree", "list", "--porcelain").decode()
    head = _bare(container, bare, objects, "symbolic-ref", "HEAD").decode().strip()
    expected = ("worktree " + str(bare) + "\nbare\n\nworktree " + str(tree) + "\n"
                + "HEAD " + ref_oid + "\nbranch refs/heads/" + record.get("branch", "") + "\n")
    if listing.rstrip("\n") != expected.rstrip("\n") or head != record.get("gitHead"):
        return False
    return True


def _check_committed_candidate(container, record, files, base, objects):
    tree = container / "worktree"
    bare = container / "repo.git"
    try:
        commit = record.get("cleanupCommit")
        if not commit or _branch_oid(container, record, objects) != commit:
            return False
        parents = _bare(container, bare, objects, "rev-list", "--parents", "-n", "1", commit).decode().split()
        if (len(parents) != 2 or parents[0] != commit or parents[1] != base
                or _bare(container, bare, objects, "rev-parse", "--verify", commit + "^{tree}").decode().strip()
                   != record.get("candidateTree")):
            return False
        if (Path(_worktree_git(tree, objects, "rev-parse", "--show-toplevel").decode().strip()).resolve() != tree.resolve()
                or _worktree_git(tree, objects, "rev-parse", "HEAD").decode().strip() != commit
                or _worktree_git(tree, objects, "branch", "--show-current").decode().strip() != record["branch"]
                or _worktree_git(tree, objects, "write-tree").decode().strip() != record["candidateTree"]
                or _worktree_git(tree, objects, "diff", "--cached", "--no-renames", "--name-only", "-z")
                or _worktree_git(tree, objects, "diff", "--no-renames", "--name-only", "-z")
                or _worktree_git(tree, objects, "ls-files", "--others", "--exclude-standard", "-z")
                or _worktree_git(tree, objects, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
                or _worktree_git(tree, objects, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
                or any(not row or row[:1] != b"H" for row in _worktree_git(tree, objects, "ls-files", "-v", "-z").split(b"\0")[:-1])
                or _inventory_hash(tree) != record.get("inventorySha256")):
            return False
        for path, (_, content) in files.items():
            safe = ea.safe_path(path)
            file_path = tree / safe
            if (file_path.is_symlink() or not file_path.is_file() or file_path.read_bytes() != content
                    or _worktree_git(tree, objects, "show", ":" + safe) != content):
                return False
        return True
    except (OSError, ValueError, subprocess.CalledProcessError):
        return False


def _check_worktree(container, record, files, base, objects):
    tree = container / "worktree"
    try:
        if record.get("phase") == "creating":
            return False
        if not _registration(container, record, base, objects):
            return False
        if record.get("phase") == "cleanup" and _branch_oid(container, record, objects) == record.get("cleanupCommit"):
            return _check_committed_candidate(container, record, files, base, objects)
        root = Path(_worktree_git(tree, objects, "rev-parse", "--show-toplevel").decode().strip()).resolve()
        head = _worktree_git(tree, objects, "rev-parse", "HEAD").decode().strip()
        branch = _worktree_git(tree, objects, "branch", "--show-current").decode().strip()
        changed = _worktree_git(tree, objects, "diff", "--cached", "--no-renames", "--name-only", "-z", base)
        unstaged = _worktree_git(tree, objects, "diff", "--no-renames", "--name-only", "-z")
        untracked = _worktree_git(tree, objects, "ls-files", "--others", "--exclude-standard", "-z")
        ignored = _worktree_git(tree, objects, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
        status = _worktree_git(tree, objects, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
        flags = _worktree_git(tree, objects, "ls-files", "-v", "-z").split(b"\0")[:-1]
        tree_id = _worktree_git(tree, objects, "write-tree").decode().strip()
        if (root != tree.resolve() or head != base or branch != record.get("branch")
                or unstaged or untracked or ignored or tree_id != record.get("candidateTree")
                or _inventory_hash(tree) != record.get("inventorySha256")
                or any(not row or row[:1] != b"H" for row in flags)
                or set(changed.decode().split("\0")[:-1]) != set(files)):
            return False
        observed = {}
        for row in status.split(b"\0")[:-1]:
            if len(row) < 4:
                return False
            state, name = row[:2].decode(), row[3:].decode()
            if name.startswith('"') or state not in ("M ", "A "):
                return False
            observed[name] = state
        expected_status = {path: ("A " if before is None else "M ") for path, (before, _) in files.items()}
        if observed != expected_status:
            return False
        for path, (_, content) in files.items():
            safe = ea.safe_path(path)
            file_path = tree / safe
            if (file_path.is_symlink() or not file_path.is_file()
                    or file_path.read_bytes() != content
                    or _worktree_git(tree, objects, "show", ":" + safe) != content):
                return False
        return True
    except (OSError, ValueError, subprocess.CalledProcessError):
        return False


def _check_clean_base(container, record, base, objects):
    tree = Path(record["worktree"])
    try:
        if not _registration(container, record, base, objects):
            return False
        return (
            _worktree_git(tree, objects, "rev-parse", "HEAD").decode().strip() == base
            and _worktree_git(tree, objects, "branch", "--show-current").decode().strip() == record["branch"]
            and not _worktree_git(tree, objects, "diff", "--cached", "--no-renames", "--name-only", "-z", base)
            and not _worktree_git(tree, objects, "diff", "--no-renames", "--name-only", "-z")
            and not _worktree_git(tree, objects, "ls-files", "--others", "--exclude-standard", "-z")
            and not _worktree_git(tree, objects, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
            and not _worktree_git(tree, objects, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
            and all(row[:1] == b"H" for row in _worktree_git(tree, objects, "ls-files", "-v", "-z").split(b"\0")[:-1])
            and _inventory_hash(tree) == record["inventorySha256"]
        )
    except (OSError, ValueError, subprocess.CalledProcessError):
        return False


def _cleanup_already_removed(container, record, base, objects):
    bare = container / "repo.git"
    tree = container / "worktree"
    try:
        if (record.get("phase") != "cleanup" or not record.get("cleanupCommit")
                or tree.exists() or tree.is_symlink()
                or set(p.name for p in container.iterdir()) != {"repo.git", "record.json"}
                or not _record_file_matches(container / "record.json", record)
                or set(p.name for p in bare.iterdir()) != {"HEAD", "config", "objects", "refs"}
                or _config_hash(bare) != record.get("gitConfigSha256")
                or _bare_stable_hash(bare) != record.get("bareStableSha256")
                or _refs_shape_hash(bare) != record.get("refsShapeSha256")
                or _object_storage_hash(bare, omit_oid=record.get("cleanupCommit"))
                   != record.get("objectStorageSha256")
                or not _cleanup_object_valid(container, record, objects, required=True)
                or _bare(container, bare, objects, "for-each-ref", "--format=%(refname) %(objectname)").decode().splitlines()
                   != ["refs/heads/" + record["branch"] + " " + record["cleanupCommit"]]
                or _bare(container, bare, objects, "symbolic-ref", "HEAD").decode().strip() != record.get("gitHead")
                or _bare(container, bare, objects, "worktree", "list", "--porcelain").decode().rstrip("\n")
                   != "worktree " + str(bare) + "\nbare"):
            return False
        parents = _bare(container, bare, objects, "rev-list", "--parents", "-n", "1", record["cleanupCommit"]).decode().split()
        return (len(parents) == 2 and parents[0] == record["cleanupCommit"] and parents[1] == base
                and _bare(container, bare, objects, "rev-parse", "--verify", record["cleanupCommit"] + "^{tree}").decode().strip()
                    == record.get("candidateTree"))
    except (OSError, ValueError, subprocess.CalledProcessError):
        return False


def _discard_removed_container(container):
    import shutil
    shutil.rmtree(container)


def _view(record, intact):
    if record.get("phase") == "creating":
        state = "创建中断或状态不明，保留中"
    elif record.get("phase") == "unknown":
        state = "创建记录缺失或无效，状态不明，保留中"
    elif intact and record.get("phase") == "cleanup":
        state = "清理中断，可安全续试"
    elif intact:
        state = "候选完整"
    else:
        state = "检测到额外改动或状态不明，保留中"
    return {"exists": True, "goalId": record["goalId"], "taskId": record["taskId"],
            "deliveryId": record["deliveryId"], "baseCommit": record["baseCommit"],
            "path": record["worktree"], "branch": record["branch"],
            "phase": record["phase"], "candidateIntact": intact,
            "canRemove": intact, "state": state}


def _create(repo, home, *, goal_id, task_id, delivery_id, base, files, patch, guard):
    repo, common, objects, object_format = _source(repo, base)
    manager = _private_dir(Path(home) / "engineering-worktrees", create=True).resolve()
    if manager.is_relative_to(repo) or manager.is_relative_to(common):
        raise ValueError("worktree storage must be outside the source repository")
    container = manager / delivery_id
    tree, bare = container / "worktree", container / "repo.git"
    branch = "console/task-" + delivery_id[:16]
    if container.exists() or container.is_symlink():
        record = _read_record(container)
        if (record.get("goalId") != goal_id or record.get("taskId") != task_id
                or record.get("deliveryId") != delivery_id or record.get("baseCommit") != base
                or record.get("repo") != str(repo) or record.get("commonDir") != str(common)
                or record.get("objectDir") != str(objects) or record.get("objectFormat") != object_format
                or record.get("repoIdentity") != _identity(repo)
                or record.get("commonIdentity") != _identity(common)
                or record.get("objectIdentity") != _identity(objects)
                or record.get("branch") != branch):
            raise ValueError("existing worktree belongs to different evidence")
        intact = _check_worktree(container, record, files, base, objects)
        return _view(record, intact)
    if guard() is not True:
        raise ValueError("authorization changed before worktree creation")

    fmt = "--object-format=" + object_format
    container.mkdir(mode=0o700)
    record = {"schema": SCHEMA, "goalId": goal_id, "taskId": task_id,
              "deliveryId": delivery_id, "baseCommit": base, "repo": str(repo),
              "commonDir": str(common), "objectDir": str(objects), "objectFormat": object_format,
              "repoIdentity": _identity(repo), "commonIdentity": _identity(common),
              "objectIdentity": _identity(objects), "gitDir": str(bare), "worktree": str(tree),
              "branch": branch, "phase": "creating", "candidateTree": None,
              "cleanupCommit": None, "gitHead": None, "inventorySha256": None,
              "gitConfigSha256": None, "refsShapeSha256": None,
              "objectStorageSha256": None, "bareStableSha256": None,
              "createdAt": int(time.time())}
    _write_record(container / "record.json", record)
    try:
        _run(container, "init", "--bare", "--template=", fmt, str(bare))
        _bare(container, bare, objects, "worktree", "add", "-b", branch, str(tree), base)
        _worktree_git(tree, objects, "apply", "--index", "--check", "-p2", "-", data=patch)
        _worktree_git(tree, objects, "apply", "--index", "-p2", "-", data=patch)
        candidate_tree = _worktree_git(tree, objects, "write-tree").decode().strip()
        record.update(phase="candidate", candidateTree=candidate_tree,
                      gitHead=_bare(container, bare, objects, "symbolic-ref", "HEAD").decode().strip(),
                      inventorySha256=_inventory_hash(tree), gitConfigSha256=_config_hash(bare),
                      refsShapeSha256=_refs_shape_hash(bare),
                      objectStorageSha256=_object_storage_hash(bare),
                      bareStableSha256=_bare_stable_hash(bare))
        if not _check_worktree(container, record, files, base, objects):
            raise ValueError("worktree differs from approved patch")
        _write_record(container / "record.json", record)
        if guard() is not True:
            raise ValueError("authorization changed while creating worktree; the verified worktree was preserved")
        return _view(record, True)
    except BaseException:
        # Preserve failed/interrupted creations; never recursively delete an
        # unverified worktree or any unexpected content during rollback.
        raise


def _context(config_path, goal_id, delivery_id):
    if not isinstance(delivery_id, str) or not ea.HEX.fullmatch(delivery_id):
        raise ValueError("valid delivery ID required")
    path = Path(config_path).resolve(strict=True)
    cfg = wake.read_config(path)
    row = next((r for r in cfg["goals"] if r["id"] == goal_id), None)
    if not row or "engineering" not in row:
        raise ValueError("engineering-enabled goal required")
    policy = row["engineering"]
    import goal_engineering as ge
    store = ChannelTasks(cfg["db"])
    root, goal, children = gr.load_goal(store, goal_id)
    if wake.authorization_digest(cfg["db"], root) != row["authorizationDigest"]:
        raise ValueError("goal authorization changed")
    spec = None
    for item in ge.delivery_specs(policy):
        candidate = next((t for t in children if t["id"] == item.get("taskId")), None)
        proof = candidate.get("engineeringDelivery") if candidate else None
        if isinstance(proof, dict) and proof.get("deliveryId") == delivery_id:
            spec = item
            break
    task = next((t for t in children if spec and t["id"] == spec["taskId"]), None)
    if (task is None or task["root"] != goal_id or gr.step_state(store, task) != "accepted"
            or task.get("engineeringDelivery") is None):
        raise ValueError("independently reviewed engineering delivery required")
    proof = task["engineeringDelivery"]
    if (not ge._record_matches(policy, spec, task, goal_id)
            or proof.get("deliveryId") != delivery_id or proof.get("baseCommit") != policy["baseCommit"]
            or proof.get("patchApplyVerified") is not True or proof.get("published") is not False
            or proof.get("projectTestsVerified") is not False
            or proof.get("evidence", {}).get("goalId") != goal_id
            or proof.get("evidence", {}).get("taskId") != task["id"]
            or proof.get("evidence", {}).get("taskRevision") != task["revision"]
            or proof.get("evidence", {}).get("planDigest") != goal["digest"]
            or proof.get("outputDigest") != (task.get("textExecution") or {}).get("outputDigest")):
        raise ValueError("delivery evidence does not match current task")
    output = tt.read_output(cfg["dataDir"], task)
    files = ea.parse(output, policy["baseCommit"], spec["allowedPaths"])
    destination = Path(spec["destination"])
    if (destination.is_symlink() or not destination.is_dir()
            or set(p.name for p in destination.iterdir()) != {"candidate", "patch", "delivery.json"}):
        raise ValueError("complete verified delivery required")
    ep.verify_files(destination / "candidate", files, output, policy["baseCommit"], proof["evidence"])
    patch_dir = destination / "patch"
    if patch_dir.is_symlink() or not patch_dir.is_dir() or set(p.name for p in patch_dir.iterdir()) != {"candidate.patch", "verification.json"}:
        raise ValueError("verified patch directory changed")
    patch = ep.read_regular(patch_dir / "candidate.patch", 4 * ea.MAX_TOTAL)
    verification = json.loads(ep.read_regular(patch_dir / "verification.json", ea.MAX_TOTAL), object_pairs_hook=ea.unique)
    delivery = json.loads(ep.read_regular(destination / "delivery.json", ea.MAX_TOTAL), object_pairs_hook=ea.unique)
    if (delivery != proof or ea.sha(patch) != proof.get("patchSha256")
            or verification.get("patchSha256") != proof.get("patchSha256")
            or verification.get("baseCommit") != policy["baseCommit"]
            or verification.get("outputDigest") != proof.get("outputDigest")
            or verification.get("filesVerified") != len(files)
            or verification.get("patchApplyVerified") is not True
            or verification.get("published") is not False
            or {k: v for k, v in verification.get("evidence", {}).items() if k != "rootRevision"} != proof["evidence"]):
        raise ValueError("verified patch evidence changed")

    def guard():
        try:
            current = wake.read_config(path)
            fresh = ChannelTasks(current["db"])
            current_root, current_goal, current_children = gr.load_goal(fresh, goal_id)
            current_task = next(t for t in current_children if t["id"] == task["id"])
            return (current == cfg and wake.authorization_digest(current["db"], current_root) == row["authorizationDigest"]
                    and current_goal["digest"] == goal["digest"]
                    and gr.step_state(fresh, current_task) == "accepted"
                    and current_task.get("engineeringDelivery") == proof
                    and tt.read_output(current["dataDir"], current_task) == output)
        except Exception:
            return False
    return cfg, row, task, proof, files, patch, guard, spec


def manage(config_path, goal_id, delivery_id, operation):
    """List, create or safely remove the isolated worktree for one reviewed delivery."""
    if operation not in ("list", "create", "remove"):
        raise ValueError("unsupported worktree operation")
    cfg, row, task, proof, files, patch, guard, spec = _context(config_path, goal_id, delivery_id)
    task_locks = (tt.task_lock(cfg["db"], goal_id), tt.task_lock(cfg["db"], task["id"]))
    with mr.lock(task_locks[0]), mr.lock(task_locks[1]):
        cfg, row, task, proof, files, patch, guard, spec = _context(config_path, goal_id, delivery_id)
        if operation == "create" and not guard():
            raise ValueError("authorization changed before worktree creation")
        home = bot_continuity.workspace(cfg["dataDir"], task["owner"])
        manager_path = Path(home) / "engineering-worktrees"
        if manager_path.is_symlink():
            raise ValueError("worktree storage path must not be a symlink")
        if operation == "list" and not manager_path.exists():
            return {"exists": False, "deliveryId": delivery_id}
        manager = _private_dir(manager_path, create=operation != "list").resolve()
        source_repo, source_common, _, _ = _source(row["engineering"]["repo"], proof["baseCommit"])
        if manager.is_relative_to(source_repo) or manager.is_relative_to(source_common):
            raise ValueError("worktree storage must be outside the source repository")
        locks = _private_dir(manager / ".locks", create=True)
        with mr.lock(locks / (delivery_id + ".lock")):
            if operation == "create":
                return _create(row["engineering"]["repo"], home, goal_id=goal_id,
                               task_id=task["id"], delivery_id=delivery_id,
                               base=row["engineering"]["baseCommit"], files=files,
                               patch=patch, guard=guard)
            container = manager / delivery_id
            if not container.exists() and not container.is_symlink():
                return {"exists": False, "deliveryId": delivery_id}
            container = _private_dir(container)
            repo, common, objects, object_format = _source(row["engineering"]["repo"], proof["baseCommit"])
            try:
                record = _read_record(container)
            except (OSError, ValueError):
                if operation == "list":
                    return {"exists": True, "goalId": goal_id, "taskId": task["id"],
                            "deliveryId": delivery_id, "baseCommit": proof["baseCommit"],
                            "path": str(container / "worktree"),
                            "branch": "console/task-" + delivery_id[:16],
                            "phase": "unknown", "candidateIntact": False, "canRemove": False,
                            "state": "创建记录缺失或无效，状态不明，保留中"}
                raise
            if (record.get("goalId") != goal_id or record.get("taskId") != task["id"]
                    or record.get("deliveryId") != delivery_id
                    or record.get("baseCommit") != row["engineering"]["baseCommit"]
                    or record.get("repo") != str(repo) or record.get("commonDir") != str(common)
                    or record.get("objectDir") != str(objects) or record.get("objectFormat") != object_format
                    or record.get("repoIdentity") != _identity(repo)
                    or record.get("commonIdentity") != _identity(common)
                    or record.get("objectIdentity") != _identity(objects)
                    or record.get("branch") != "console/task-" + delivery_id[:16]
                    or Path(record.get("gitDir", "")) != container / "repo.git"
                    or Path(record.get("worktree", "")) != container / "worktree"):
                raise ValueError("worktree record no longer matches delivery")
            if record.get("phase") == "creating":
                if operation == "remove":
                    raise ValueError("creation is incomplete or unknown; preserve the private directory for manual recovery")
                return _view(record, False)
            if record.get("phase") not in ("candidate", "cleanup"):
                raise ValueError("unknown worktree phase; preserve the private directory for manual recovery")
            if record.get("phase") == "cleanup" and not (container / "worktree").exists():
                if operation == "list":
                    already_removed = _cleanup_already_removed(
                        container, record, record["baseCommit"], objects)
                    return {"exists": True, "goalId": goal_id, "taskId": task["id"],
                            "deliveryId": delivery_id, "baseCommit": record["baseCommit"],
                            "path": record["worktree"], "branch": record["branch"],
                            "phase": "cleanup", "candidateIntact": False,
                            "canRemove": already_removed,
                            "state": ("工作树已安全移除，待完成私有记录回收" if already_removed
                                      else "工作树状态不明，私有记录保留中")}
                if (not guard() or not _cleanup_already_removed(
                        container, record, record["baseCommit"], objects)):
                    raise ValueError("removed worktree state is not verifiable; preserve the private directory")
                _discard_removed_container(container)
                return {"exists": False, "removed": True, "deliveryId": delivery_id}
            intact = _check_worktree(container, record, files, record["baseCommit"], objects)
            if operation == "list":
                return _view(record, intact)
            if not guard():
                raise ValueError("authorization changed before worktree cleanup")
            if not intact:
                raise ValueError("worktree has changes beyond the approved patch; preserve it and reconcile manually")
            tree, bare = container / "worktree", container / "repo.git"
            if not _check_worktree(container, record, files, record["baseCommit"], objects) or not guard():
                raise ValueError("worktree or authorization changed before cleanup; preserved")
            if record["phase"] == "candidate":
                record.update(phase="cleanup", cleanupCommit=_cleanup_oid(record))
                _write_record(container / "record.json", record)
            branch_ref = "refs/heads/" + record["branch"]
            branch_oid = _branch_oid(container, record, objects)
            if branch_oid == record["baseCommit"]:
                timestamp = str(record["createdAt"]) + " +0000"
                cleanup_commit = _bare(
                    container, bare, objects, "commit-tree", record["candidateTree"],
                    "-p", record["baseCommit"], "-m", "Orca reviewed candidate cleanup: " + delivery_id,
                    env={"GIT_AUTHOR_NAME": "Orca Worktree Cleanup",
                         "GIT_AUTHOR_EMAIL": "orca-worktree@localhost", "GIT_AUTHOR_DATE": timestamp,
                         "GIT_COMMITTER_NAME": "Orca Worktree Cleanup",
                         "GIT_COMMITTER_EMAIL": "orca-worktree@localhost", "GIT_COMMITTER_DATE": timestamp}).decode().strip()
                if cleanup_commit != record["cleanupCommit"]:
                    raise ValueError("deterministic cleanup commit differs from its durable phase record")
                _bare(container, bare, objects, "update-ref", branch_ref,
                      record["cleanupCommit"], record["baseCommit"])
            elif branch_oid != record["cleanupCommit"]:
                raise ValueError("private cleanup branch changed; preserved")
            if (not _check_worktree(container, record, files, record["baseCommit"], objects)
                    or not guard()):
                raise ValueError("worktree or authorization changed before non-forced removal; preserved")
            # Never reset or force-remove: Git must refuse a dirty worktree.
            _bare(container, bare, objects, "worktree", "remove", str(tree))
            if (container.is_symlink() or not container.is_dir()
                    or set(p.name for p in container.iterdir()) != {"repo.git", "record.json"}
                    or set(p.name for p in bare.iterdir()) != {"HEAD", "config", "objects", "refs"}
                    or _config_hash(bare) != record["gitConfigSha256"]
                    or _bare_stable_hash(bare) != record["bareStableSha256"]
                    or _refs_shape_hash(bare) != record["refsShapeSha256"]
                    or _object_storage_hash(bare, omit_oid=record["cleanupCommit"])
                       != record["objectStorageSha256"]
                    or not _cleanup_object_valid(container, record, objects, required=True)
                    or not _record_file_matches(container / "record.json", record)
                    or _bare(container, bare, objects, "for-each-ref", "--format=%(refname) %(objectname)").decode().splitlines()
                       != [branch_ref + " " + record["cleanupCommit"]]
                    or _bare(container, bare, objects, "worktree", "list", "--porcelain").decode().rstrip("\n")
                       != "worktree " + str(bare) + "\nbare"):
                raise ValueError("worktree container contains unexpected files; preserved")
            if set(p.name for p in container.iterdir()) != {"repo.git", "record.json"}:
                raise ValueError("worktree container changed during cleanup; preserved")
            _discard_removed_container(container)
            return {"exists": False, "removed": True, "deliveryId": delivery_id}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("goal")
    parser.add_argument("delivery")
    parser.add_argument("operation", choices=("list", "create", "remove"))
    args = parser.parse_args(argv)
    print(json.dumps(manage(args.config, args.goal, args.delivery, args.operation), ensure_ascii=False))


if __name__ == "__main__":
    main()
