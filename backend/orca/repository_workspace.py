"""Explicit, local-only repository workspaces for review-only schedules.

A workspace is copied from one administrator-configured Git checkout whose
GitHub origin must match the configured OWNER/REPO. Creation never fetches,
executes project code, runs tests, commits, or publishes.
"""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager

import goal_schedule

SCHEMA = "orca-repository-workspace/v1"
FIELDS = {"schema", "scheduleId", "repository", "source", "sourceIdentity",
          "gitDir", "gitDirIdentity", "baseCommit", "sourceBranch", "workspace",
          "branch", "phase", "createdAt"}
MAX_RECORD_BYTES = 65536
MAX_REPOSITORY_KIB = 1024 * 1024
SLUG_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
SHA_PATTERN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class WorkspaceError(ValueError):
    """A repository workspace request or on-disk record failed validation."""


def _env(home):
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
            "GIT_OPTIONAL_LOCKS": "0"}


def _git(cwd, *args, timeout=30, check=True):
    cwd = Path(cwd)
    try:
        result = subprocess.run(
            ["git", "--literal-pathspecs", "--no-replace-objects",
             "-c", "core.hooksPath=/dev/null", *args], cwd=cwd,
            env=_env(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkspaceError("Git workspace operation failed") from exc
    if check and result.returncode:
        raise WorkspaceError("Git workspace operation failed")
    return result


def _identity(path):
    info = Path(path).stat()
    return [info.st_dev, info.st_ino]


def _github_slug(remote):
    patterns = (
        r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?",
        r"git@github\.com:([^/]+)/([^/]+?)(?:\.git)?/?",
        r"ssh://git@github\.com/([^/]+)/([^/]+?)(?:\.git)?/?",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, remote, flags=re.IGNORECASE)
        if match:
            slug = match.group(1) + "/" + match.group(2)
            if SLUG_PATTERN.fullmatch(slug):
                return slug
    return None


def inspect_source(repo_path, repository):
    """Validate a local checkout and return identity pinned for future use."""
    if not isinstance(repository, str) or not SLUG_PATTERN.fullmatch(repository):
        raise WorkspaceError("configured OWNER/REPO is invalid")
    if not isinstance(repo_path, (str, Path)):
        raise WorkspaceError("local repository source is not configured")
    raw = Path(repo_path)
    if not raw.is_absolute() or raw.is_symlink():
        raise WorkspaceError("an absolute, non-symlink repository source is required")
    try:
        root = raw.resolve(strict=True)
        info = root.stat()
    except OSError as exc:
        raise WorkspaceError("configured local repository source is unavailable") from exc
    if (root != raw or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022):
        raise WorkspaceError("repository source must be an owner-controlled directory")
    git_dir = root / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        raise WorkspaceError("a regular Git checkout is required")
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.decode().strip()
    try:
        common_path = Path(common).resolve(strict=True)
    except OSError as exc:
        raise WorkspaceError("repository Git metadata is unavailable") from exc
    if common_path != git_dir.resolve(strict=True):
        raise WorkspaceError("linked worktrees and shared Git directories are not supported as sources")
    alternates = git_dir / "objects" / "info" / "alternates"
    if alternates.exists() or alternates.is_symlink():
        raise WorkspaceError("repository object alternates are not supported as sources")
    top = _git(root, "rev-parse", "--show-toplevel").stdout.decode().strip()
    if Path(top).resolve(strict=True) != root:
        raise WorkspaceError("repository root changed during validation")
    remote = _git(root, "remote", "get-url", "origin").stdout.decode().strip()
    actual_slug = _github_slug(remote)
    if actual_slug is None or actual_slug.casefold() != repository.casefold():
        raise WorkspaceError("local repository origin does not match the configured OWNER/REPO")
    branch_result = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    branch = branch_result.stdout.decode().strip()
    if branch_result.returncode or not branch or _git(root, "check-ref-format", "--branch", branch, check=False).returncode:
        raise WorkspaceError("repository source must have a valid checked-out branch")
    commit = _git(root, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode().strip()
    if not SHA_PATTERN.fullmatch(commit):
        raise WorkspaceError("repository source HEAD is invalid")
    object_size = _git(root, "count-objects", "-v").stdout.decode("ascii", "strict")
    sizes = {}
    for line in object_size.splitlines():
        name, sep, value = line.partition(": ")
        if sep and name in ("size", "size-pack") and value.isdigit():
            sizes[name] = int(value)
    if sum(sizes.values()) > MAX_REPOSITORY_KIB:
        raise WorkspaceError("configured repository exceeds the 1 GiB local clone limit")
    return {"root": root, "gitDir": git_dir.resolve(strict=True), "repository": repository,
            "sourceIdentity": _identity(root), "gitDirIdentity": _identity(git_dir),
            "baseCommit": commit, "sourceBranch": branch,
            "origin": "https://github.com/" + repository + ".git"}


def _private_dir(path, *, create=False):
    path = Path(path)
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = path.lstat()
    except OSError as exc:
        raise WorkspaceError("private repository workspace directory is unavailable") from exc
    if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise WorkspaceError("private owner-only repository workspace directory required")
    return path


def _manager(data_dir, *, create=False):
    root = Path(data_dir)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise WorkspaceError("absolute data directory required")
    return _private_dir(root / ".orca-repository-workspaces", create=create)


def _assert_separate(manager, source_root):
    manager = Path(manager).resolve(strict=True)
    source_root = Path(source_root).resolve(strict=True)
    if manager.is_relative_to(source_root) or source_root.is_relative_to(manager):
        raise WorkspaceError("repository workspace storage and source must be separate")


@contextmanager
def _lock(manager, schedule_id):
    manager = Path(manager)
    locks = _private_dir(manager / ".locks", create=True)
    lock_path = locks / (schedule_id + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
            raise WorkspaceError("private workspace lock required")
        with os.fdopen(fd, "a+") as stream:
            fd = -1
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield
    finally:
        if fd >= 0:
            os.close(fd)


def _record_path(container):
    return Path(container) / "record.json"


def _write_record(container, value):
    if set(value) != FIELDS or value.get("schema") != SCHEMA:
        raise WorkspaceError("invalid repository workspace record")
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > MAX_RECORD_BYTES:
        raise WorkspaceError("repository workspace record exceeds size limit")
    fd, temporary = tempfile.mkstemp(prefix=".record-", suffix=".tmp", dir=container)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, _record_path(container))
        dfd = os.open(container, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _read_record(container):
    path = _record_path(container)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise WorkspaceError("repository workspace record is unavailable") from exc
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > MAX_RECORD_BYTES):
            raise WorkspaceError("private regular repository workspace record required")
        data = bytearray()
        while len(data) <= MAX_RECORD_BYTES:
            chunk = os.read(fd, min(65536, MAX_RECORD_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_RECORD_BYTES:
            raise WorkspaceError("repository workspace record exceeds size limit")
        value = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise WorkspaceError("repository workspace record is corrupt") from exc
    finally:
        os.close(fd)
    if (not isinstance(value, dict) or set(value) != FIELDS or value.get("schema") != SCHEMA
            or not isinstance(value.get("scheduleId"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", value["scheduleId"])
            or not isinstance(value.get("repository"), str) or not SLUG_PATTERN.fullmatch(value["repository"])
            or not isinstance(value.get("source"), str) or not Path(value["source"]).is_absolute()
            or not isinstance(value.get("sourceIdentity"), list) or len(value["sourceIdentity"]) != 2
            or any(type(item) is not int or item < 0 for item in value["sourceIdentity"])
            or not isinstance(value.get("gitDir"), str) or not Path(value["gitDir"]).is_absolute()
            or not isinstance(value.get("gitDirIdentity"), list) or len(value["gitDirIdentity"]) != 2
            or any(type(item) is not int or item < 0 for item in value["gitDirIdentity"])
            or not isinstance(value.get("baseCommit"), str) or not SHA_PATTERN.fullmatch(value["baseCommit"])
            or not isinstance(value.get("sourceBranch"), str) or not value["sourceBranch"]
            or not isinstance(value.get("workspace"), str) or not Path(value["workspace"]).is_absolute()
            or not isinstance(value.get("branch"), str) or not value["branch"]
            or value.get("phase") not in ("creating", "ready")
            or type(value.get("createdAt")) not in (int, float) or value["createdAt"] < 0):
        raise WorkspaceError("repository workspace record failed validation")
    return value


def _matches_source(record, source, schedule_id, repository, container):
    return (record["scheduleId"] == schedule_id and record["repository"].casefold() == repository.casefold()
            and record["source"] == str(source["root"])
            and record["sourceIdentity"] == source["sourceIdentity"]
            and record["gitDir"] == str(source["gitDir"])
            and record["gitDirIdentity"] == source["gitDirIdentity"]
            and Path(record["workspace"]) == Path(container) / "workspace"
            and record["branch"] == "orca/schedule-" + schedule_id[:16])


def _view(container, record):
    workspace = Path(record["workspace"])
    result = {"enabled": True, "exists": True, "repository": record["repository"],
              "path": str(workspace), "baseCommit": record["baseCommit"],
              "branch": record["branch"], "phase": record["phase"]}
    if record["phase"] != "ready":
        result["state"] = "创建中断，目录已保留；不会自动覆盖"
        return result
    if workspace.is_symlink() or not workspace.is_dir():
        result["state"] = "工作区目录缺失或类型异常，保留记录待核对"
        return result
    try:
        git_dir = workspace / ".git"
        if git_dir.is_symlink() or not git_dir.is_dir():
            raise WorkspaceError("workspace Git directory changed")
        top = _git(workspace, "rev-parse", "--show-toplevel").stdout.decode().strip()
        if Path(top).resolve(strict=True) != workspace.resolve(strict=True):
            raise WorkspaceError("workspace root changed")
        remote = _git(workspace, "remote", "get-url", "origin").stdout.decode().strip()
        expected_origin = "https://github.com/" + record["repository"] + ".git"
        if remote != expected_origin:
            result["state"] = "工作区远端配置已改变，请人工核对"
            return result
        head = _git(workspace, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode().strip()
        branch = _git(workspace, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        result.update(head=head, currentBranch=branch.stdout.decode().strip() if branch.returncode == 0 else None,
                      dirty=bool(_git(workspace, "status", "--porcelain=v1", "-z",
                                      "--untracked-files=all", "--ignored=matching").stdout))
        result["state"] = "工作区可用，含本地修改" if result["dirty"] else "工作区可用，当前干净"
    except (OSError, WorkspaceError):
        result["state"] = "工作区状态无法验证，请人工核对；目录保留"
    return result


def list_workspace(data_dir, repo_path, repository, schedule_id):
    if not isinstance(schedule_id, str) or not re.fullmatch(r"[0-9a-f]{64}", schedule_id):
        raise WorkspaceError("valid schedule ID required")
    source = inspect_source(repo_path, repository)
    manager = Path(data_dir) / ".orca-repository-workspaces"
    if not manager.exists() and not manager.is_symlink():
        return {"enabled": True, "exists": False, "repository": repository,
                "state": "尚未创建本机工作区"}
    manager = _manager(data_dir)
    _assert_separate(manager, source["root"])
    container = manager / schedule_id
    if not container.exists() and not container.is_symlink():
        return {"enabled": True, "exists": False, "repository": repository,
                "state": "尚未创建本机工作区"}
    container = _private_dir(container)
    with _lock(manager, schedule_id):
        record = _read_record(container)
        if not _matches_source(record, source, schedule_id, repository, container):
            raise WorkspaceError("workspace record no longer matches its configured repository")
        return _view(container, record)


def create_workspace(data_dir, repo_path, repository, schedule_id, *, now=None):
    if not isinstance(schedule_id, str) or not re.fullmatch(r"[0-9a-f]{64}", schedule_id):
        raise WorkspaceError("valid schedule ID required")
    source = inspect_source(repo_path, repository)
    manager = _manager(data_dir, create=True)
    _assert_separate(manager, source["root"])
    container = manager / schedule_id
    with _lock(manager, schedule_id):
        if container.exists() or container.is_symlink():
            container = _private_dir(container)
            record = _read_record(container)
            if not _matches_source(record, source, schedule_id, repository, container):
                raise WorkspaceError("existing workspace belongs to different repository evidence")
            return _view(container, record)
        container.mkdir(mode=0o700)
        workspace = container / "workspace"
        record = {"schema": SCHEMA, "scheduleId": schedule_id, "repository": repository,
                  "source": str(source["root"]), "sourceIdentity": source["sourceIdentity"],
                  "gitDir": str(source["gitDir"]), "gitDirIdentity": source["gitDirIdentity"],
                  "baseCommit": source["baseCommit"], "sourceBranch": source["sourceBranch"],
                  "workspace": str(workspace), "branch": "orca/schedule-" + schedule_id[:16],
                  "phase": "creating", "createdAt": time.time() if now is None else now}
        _write_record(container, record)
        try:
            latest = inspect_source(repo_path, repository)
            if (latest["sourceIdentity"] != source["sourceIdentity"]
                    or latest["gitDirIdentity"] != source["gitDirIdentity"]
                    or latest["baseCommit"] != source["baseCommit"]
                    or latest["sourceBranch"] != source["sourceBranch"]):
                raise WorkspaceError("source repository changed before workspace creation")
            _git(source["root"], "clone", "--no-hardlinks", "--no-checkout", "--single-branch",
                 "--branch", source["sourceBranch"], "--", str(source["root"]), str(workspace), timeout=120)
            os.chmod(workspace, 0o700)
            local_config = _git(workspace, "config", "--local", "--name-only", "--list").stdout.decode().splitlines()
            unsafe_prefixes = ("filter.", "include.", "url.", "credential.")
            unsafe_exact = {"core.sshcommand", "core.hooksPath".casefold(), "core.fsmonitor"}
            if any(key.casefold().startswith(unsafe_prefixes) or key.casefold() in unsafe_exact
                   for key in local_config):
                raise WorkspaceError("cloned Git configuration contains executable or redirect rules")
            _git(workspace, "config", "--local", "core.hooksPath", os.devnull)
            _git(workspace, "config", "--local", "core.fsmonitor", "false")
            available = _git(workspace, "cat-file", "-e", source["baseCommit"] + "^{commit}", check=False)
            if available.returncode:
                raise WorkspaceError("configured source commit was not included in the clone")
            _git(workspace, "remote", "set-url", "origin", source["origin"])
            _git(workspace, "-c", "core.fsmonitor=false", "checkout", "--detach", source["baseCommit"])
            _git(workspace, "-c", "core.fsmonitor=false", "switch", "--create", record["branch"])
            if _git(workspace, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode().strip() != source["baseCommit"]:
                raise WorkspaceError("created workspace did not match its recorded base commit")
            record["phase"] = "ready"
            _write_record(container, record)
        except BaseException as exc:
            if isinstance(exc, WorkspaceError):
                raise
            raise WorkspaceError("workspace creation failed; partial files were preserved") from exc
        return _view(container, record)


def workspace_for_schedule(data_dir, repo_path, configured_repository, schedule_id,
                           requested_repository, operation):
    if operation not in ("list", "create"):
        raise WorkspaceError("unsupported repository workspace operation")
    if repo_path is None or configured_repository is None:
        return {"enabled": False, "exists": False, "state": "本机尚未配置可信仓库来源"}
    if (not isinstance(requested_repository, str)
            or requested_repository.casefold() != configured_repository.casefold()):
        return {"enabled": False, "exists": False, "state": "计划仓库与本机已配置的唯一仓库不匹配"}
    if operation == "create":
        return create_workspace(data_dir, repo_path, configured_repository, schedule_id)
    return list_workspace(data_dir, repo_path, configured_repository, schedule_id)
