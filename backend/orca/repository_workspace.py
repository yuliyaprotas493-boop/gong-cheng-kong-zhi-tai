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
import selectors
import shutil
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
MAX_CHECKOUT_ALLOCATION_BYTES = 1024 * 1024 * 1024
MAX_WORKSPACE_ENTRIES = 100_000
MIN_WORKSPACE_FREE_BYTES = 64 * 1024 * 1024
MIN_WORKSPACE_FREE_INODES = 1024
MAX_TREE_RECORD_BYTES = 8192
TREE_SCAN_TIMEOUT = 120
SLUG_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
SHA_PATTERN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class WorkspaceError(ValueError):
    """A repository workspace request or on-disk record failed validation."""


def _env(home):
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
            "GIT_OPTIONAL_LOCKS": "0"}


def _git(cwd, *args, timeout=30, check=True, data=None):
    cwd = Path(cwd)
    try:
        result = subprocess.run(
            ["git", "--literal-pathspecs", "--no-replace-objects",
             "-c", "core.hooksPath=/dev/null", *args], cwd=cwd,
            env=_env(cwd), input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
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
        if sep and name in ("size", "size-pack", "count", "packs") and value.isdigit():
            sizes[name] = int(value)
    if sum(sizes.values()) > MAX_REPOSITORY_KIB:
        raise WorkspaceError("configured repository exceeds the 1 GiB local clone limit")
    return {"root": root, "gitDir": git_dir.resolve(strict=True), "repository": repository,
            "sourceIdentity": _identity(root), "gitDirIdentity": _identity(git_dir),
            "baseCommit": commit, "sourceBranch": branch,
            "objectStoreBytes": (sizes.get("size", 0) + sizes.get("size-pack", 0)) * 1024,
            "looseObjectCount": sizes.get("count", 0), "packCount": sizes.get("packs", 0),
            "origin": "https://github.com/" + repository + ".git"}


def _tree_inventory(repo_root, commit):
    """Boundedly inspect the recorded commit tree without materializing files."""
    command = ["git", "--literal-pathspecs", "--no-replace-objects",
               "-c", "core.hooksPath=/dev/null", "ls-tree", "--full-tree", "-r", "-l", "-z", commit]
    try:
        process = subprocess.Popen(command, cwd=repo_root, env=_env(repo_root),
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise WorkspaceError("repository checkout tree cannot be inspected") from exc
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    partial = bytearray()
    entries = {}
    gitlinks = set()
    directories = set()
    logical_bytes = 0
    started = time.monotonic()

    def accept(record):
        nonlocal logical_bytes
        header, separator, path = record.partition(b"\t")
        fields = header.split()
        if (not separator or len(fields) not in (3, 4) or not path or len(path) > 4096
                or path.startswith(b"/") or any(part in (b"", b".", b"..") for part in path.split(b"/"))):
            raise WorkspaceError("repository checkout tree contains an unsupported path")
        kind = fields[1]
        if kind == b"blob" and len(fields) == 4 and fields[3].isdigit():
            size = int(fields[3])
        elif kind == b"commit" and (len(fields) == 3 or fields[3] == b"-"):
            size = 0
            gitlinks.add(path)
        else:
            raise WorkspaceError("repository checkout tree contains an unsupported entry")
        if path in entries or path in directories:
            raise WorkspaceError("repository checkout tree contains conflicting paths")
        entries[path] = size
        logical_bytes += size
        if logical_bytes > MAX_CHECKOUT_ALLOCATION_BYTES:
            raise WorkspaceError("repository expanded checkout exceeds the 1 GiB local limit")
        parts = path.split(b"/")
        for index in range(1, len(parts)):
            parent = b"/".join(parts[:index])
            if parent in entries:
                raise WorkspaceError("repository checkout tree contains conflicting paths")
            directories.add(parent)
        if path in gitlinks:
            directories.add(path)
        if len(entries) - len(gitlinks) + len(directories) > MAX_WORKSPACE_ENTRIES:
            raise WorkspaceError("repository checkout exceeds the tracked file/directory count limit")

    try:
        while True:
            remaining = TREE_SCAN_TIMEOUT - (time.monotonic() - started)
            if remaining <= 0:
                raise WorkspaceError("repository checkout tree inspection timed out")
            events = selector.select(min(remaining, 1.0))
            if not events:
                if process.poll() is not None:
                    break
                continue
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                selector.unregister(process.stdout)
                break
            partial.extend(chunk)
            while True:
                boundary = partial.find(b"\0")
                if boundary < 0:
                    break
                record = bytes(partial[:boundary])
                del partial[:boundary + 1]
                accept(record)
            if len(partial) > MAX_TREE_RECORD_BYTES:
                raise WorkspaceError("repository checkout tree entry exceeds the path limit")
        returncode = process.wait(timeout=max(1.0, TREE_SCAN_TIMEOUT - (time.monotonic() - started)))
        if returncode or partial:
            raise WorkspaceError("repository checkout tree cannot be inspected")
    except BaseException:
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise
    finally:
        selector.close()
        if process.stdout is not None:
            process.stdout.close()
    return {"entries": entries, "gitlinks": gitlinks, "directories": directories,
            "logicalBytes": logical_bytes}


def _filesystem_capacity(path):
    try:
        usage = shutil.disk_usage(path)
        stats = os.statvfs(path)
    except OSError as exc:
        raise WorkspaceError("target filesystem capacity cannot be verified") from exc
    block_size = max(4096, int(getattr(stats, "f_frsize", 0)), int(getattr(stats, "f_bsize", 0)))
    return usage.free, getattr(stats, "f_favail", -1), block_size


def _round_allocation(size, block_size):
    return max(block_size, ((size + block_size - 1) // block_size) * block_size)


def _checkout_allocation(inventory, block_size, *, missing=None, workspace=None):
    if missing is None:
        files = [path for path in inventory["entries"] if path not in inventory["gitlinks"]]
        allocated = sum(_round_allocation(inventory["entries"][path], block_size) for path in files)
        directories = inventory["directories"]
        return allocated + len(directories) * block_size, len(files) + len(directories)

    paths = set(missing)
    if any(path not in inventory["entries"] for path in paths):
        raise WorkspaceError("missing checkout path is not in the recorded commit")
    files = [path for path in paths if path not in inventory["gitlinks"]]
    directories = set()
    for path in paths:
        parts = path.split(b"/")
        directories.update(b"/".join(parts[:index]) for index in range(1, len(parts)))
        if path in inventory["gitlinks"]:
            directories.add(path)
    allocated = sum(_round_allocation(inventory["entries"][path], block_size) for path in files)
    missing_directories = 0
    if workspace is None:
        missing_directories = len(directories)
    else:
        for relative in directories:
            path = Path(workspace) / os.fsdecode(relative)
            try:
                info = path.lstat()
            except FileNotFoundError:
                missing_directories += 1
            except OSError as exc:
                raise WorkspaceError("workspace directory capacity cannot be verified") from exc
            else:
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                    raise WorkspaceError("workspace contains an unsafe directory path")
    return allocated + missing_directories * block_size, len(files) + missing_directories


def _require_workspace_capacity(path, source, inventory, *, missing=None, workspace=None, clone=False):
    free_bytes, free_inodes, block_size = _filesystem_capacity(path)
    full_checkout_bytes, _ = _checkout_allocation(inventory, block_size)
    if full_checkout_bytes > MAX_CHECKOUT_ALLOCATION_BYTES:
        raise WorkspaceError("repository expanded checkout exceeds the 1 GiB local limit")
    checkout_bytes, checkout_nodes = _checkout_allocation(
        inventory, block_size, missing=missing, workspace=workspace)
    object_bytes = source["objectStoreBytes"] if clone else 0
    object_inodes = (source["looseObjectCount"] + 2 * source["packCount"] + 512) if clone else 0
    required_bytes = checkout_bytes + object_bytes + MIN_WORKSPACE_FREE_BYTES
    required_inodes = checkout_nodes + object_inodes + MIN_WORKSPACE_FREE_INODES
    if free_bytes < required_bytes:
        raise WorkspaceError("insufficient free disk space for repository workspace")
    if type(free_inodes) is int and free_inodes >= 0 and free_inodes < required_inodes:
        raise WorkspaceError("insufficient free inodes for repository workspace")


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


def _assert_same_source(before, after):
    fields = ("sourceIdentity", "gitDirIdentity", "baseCommit", "sourceBranch")
    if any(before[field] != after[field] for field in fields):
        raise WorkspaceError("source repository changed during workspace recovery")


def _config_values(workspace, key):
    result = _git(workspace, "config", "--local", "--null", "--get-all", key, check=False)
    if result.returncode not in (0, 1):
        raise WorkspaceError("workspace Git configuration cannot be read")
    return [value for value in result.stdout.split(b"\0") if value]


def _validate_workspace_git(workspace, record, source):
    if workspace.is_symlink() or not workspace.is_dir():
        raise WorkspaceError("partial workspace path is missing or unsafe")
    info = workspace.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022):
        raise WorkspaceError("partial workspace must remain an owner-controlled directory")
    git_dir = workspace / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        raise WorkspaceError("partial workspace Git directory is missing or unsafe")
    git_info = git_dir.lstat()
    config_path = git_dir / "config"
    alternates = git_dir / "objects" / "info" / "alternates"
    head_path = git_dir / "HEAD"
    index_path = git_dir / "index"
    try:
        config_info = config_path.lstat()
        head_info = head_path.lstat()
    except OSError as exc:
        raise WorkspaceError("partial workspace Git metadata is missing or unsafe") from exc
    if (not stat.S_ISDIR(git_info.st_mode) or git_info.st_uid != os.geteuid()
            or not stat.S_ISREG(config_info.st_mode) or config_info.st_uid != os.geteuid()
            or config_info.st_mode & 0o022
            or not stat.S_ISREG(head_info.st_mode) or head_info.st_uid != os.geteuid()
            or head_info.st_mode & 0o022
            or alternates.exists() or alternates.is_symlink()):
        raise WorkspaceError("partial workspace Git metadata is unsafe")
    if index_path.exists() or index_path.is_symlink():
        index_info = index_path.lstat()
        if (not stat.S_ISREG(index_info.st_mode) or index_info.st_uid != os.geteuid()
                or index_info.st_mode & 0o022):
            raise WorkspaceError("partial workspace Git index is unsafe")
    refs_dir = git_dir / "refs"
    if refs_dir.exists() or refs_dir.is_symlink():
        if refs_dir.is_symlink() or not refs_dir.is_dir():
            raise WorkspaceError("partial workspace Git refs directory is unsafe")
        for current, directories, files in os.walk(refs_dir, followlinks=False):
            for name in directories:
                info = (Path(current) / name).lstat()
                if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                        or info.st_uid != os.geteuid() or info.st_mode & 0o022):
                    raise WorkspaceError("partial workspace Git refs contain an unsafe directory")
            for name in files:
                info = (Path(current) / name).lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_mode & 0o022):
                    raise WorkspaceError("partial workspace Git refs contain an unsafe file")
    packed_refs = git_dir / "packed-refs"
    if packed_refs.exists() or packed_refs.is_symlink():
        packed_info = packed_refs.lstat()
        if (not stat.S_ISREG(packed_info.st_mode) or packed_info.st_uid != os.geteuid()
                or packed_info.st_mode & 0o022):
            raise WorkspaceError("partial workspace packed refs are unsafe")
    common = _git(workspace, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.decode().strip()
    if Path(common).resolve(strict=True) != git_dir.resolve(strict=True):
        raise WorkspaceError("shared Git directories are not supported for recovery")
    top = _git(workspace, "rev-parse", "--show-toplevel").stdout.decode().strip()
    if Path(top).resolve(strict=True) != workspace.resolve(strict=True):
        raise WorkspaceError("partial workspace root changed")

    keys = {line.casefold() for line in _git(
        workspace, "config", "--local", "--name-only", "--list").stdout.decode("utf-8", "strict").splitlines()}
    source_branch_key = record["sourceBranch"].casefold()
    allowed_keys = {"core.repositoryformatversion", "core.filemode", "core.bare",
                    "core.logallrefupdates", "core.hookspath", "core.fsmonitor",
                    "remote.origin.url", "remote.origin.fetch", "remote.origin.tagopt",
                    "branch." + source_branch_key + ".remote",
                    "branch." + source_branch_key + ".merge", "extensions.objectformat"}
    if keys - allowed_keys:
        raise WorkspaceError("partial workspace Git configuration contains unexpected keys")

    def config_is(key, expected, *, required=False):
        values = _config_values(workspace, key)
        allowed_values = {value.encode("utf-8") for value in expected}
        if (required and not values) or (values and (len(values) != 1 or values[0] not in allowed_values)):
            raise WorkspaceError("partial workspace Git configuration differs from the expected clone")

    config_is("core.repositoryformatversion", ("0", "1"), required=True)
    config_is("core.filemode", ("true", "false"), required=True)
    config_is("core.bare", ("false",), required=True)
    config_is("core.logallrefupdates", ("true", "false"), required=True)
    config_is("core.hooksPath", (os.devnull,))
    config_is("core.fsmonitor", ("false",))
    config_is("extensions.objectformat", ("sha1", "sha256"))
    object_format = _config_values(workspace, "extensions.objectformat")
    if ((len(record["baseCommit"]) == 64 and object_format != [b"sha256"])
            or (len(record["baseCommit"]) == 40 and object_format not in ([], [b"sha1"]))):
        raise WorkspaceError("partial workspace Git object format differs from its recorded base")
    config_is("remote.origin.url", (str(source["root"]), source["origin"]), required=True)
    config_is("remote.origin.fetch",
              ("+refs/heads/" + record["sourceBranch"] + ":refs/remotes/origin/" + record["sourceBranch"],),
              required=True)
    config_is("remote.origin.tagopt", ("--no-tags",))
    config_is("branch." + record["sourceBranch"] + ".remote", ("origin",), required=True)
    config_is("branch." + record["sourceBranch"] + ".merge",
              ("refs/heads/" + record["sourceBranch"],), required=True)

    remotes = _git(workspace, "remote").stdout.decode("utf-8", "strict").splitlines()
    if remotes != ["origin"]:
        raise WorkspaceError("partial workspace has unexpected Git remotes")
    origin_values = _config_values(workspace, "remote.origin.url")
    allowed_origins = {str(source["root"]).encode("utf-8"), source["origin"].encode("utf-8")}
    if len(origin_values) != 1 or origin_values[0] not in allowed_origins:
        raise WorkspaceError("partial workspace origin no longer matches the configured repository")
    if _config_values(workspace, "remote.origin.pushurl"):
        raise WorkspaceError("partial workspace has an unexpected push URL")

    head = _git(workspace, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode().strip()
    if head != record["baseCommit"]:
        raise WorkspaceError("partial workspace HEAD differs from its recorded base")
    branch_result = _git(workspace, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if branch_result.returncode not in (0, 1):
        raise WorkspaceError("partial workspace branch state cannot be verified")
    branch = branch_result.stdout.decode("utf-8", "strict").strip() if branch_result.returncode == 0 else None
    if branch not in (None, record["sourceBranch"], record["branch"]):
        raise WorkspaceError("partial workspace is on an unexpected branch")
    refs_output = _git(workspace, "for-each-ref", "--format=%(refname) %(objectname)").stdout
    refs = {}
    for line in refs_output.decode("utf-8", "strict").splitlines():
        name, separator, commit = line.partition(" ")
        if not separator or name in refs:
            raise WorkspaceError("partial workspace references are ambiguous")
        refs[name] = commit
    source_head = "refs/heads/" + record["sourceBranch"]
    remote_head = "refs/remotes/origin/" + record["sourceBranch"]
    remote_default = refs.get("refs/remotes/origin/HEAD")
    remote_head_symbolic = _git(workspace, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False)
    if (remote_head_symbolic.returncode != 0
            or remote_head_symbolic.stdout.decode("utf-8", "strict").strip() != remote_head):
        raise WorkspaceError("partial workspace origin HEAD no longer matches its source branch")
    branch_refs = {source_head, remote_head}
    if record["branch"] in {name.removeprefix("refs/heads/") for name in refs}:
        branch_refs.add("refs/heads/" + record["branch"])
    tag_refs = {name for name in refs if name.startswith("refs/tags/")}
    accepted_refs = branch_refs | tag_refs
    if "refs/remotes/origin/HEAD" in refs:
        accepted_refs.add("refs/remotes/origin/HEAD")
    source_branches = _git(source["root"], "for-each-ref", "--format=%(objectname)", "refs/heads").stdout
    source_branch_heads = set(source_branches.decode("ascii", "strict").splitlines())
    source_tags_output = _git(source["root"], "for-each-ref", "--format=%(refname) %(objectname)", "refs/tags").stdout
    source_tags = {}
    for line in source_tags_output.decode("utf-8", "strict").splitlines():
        name, separator, object_id = line.partition(" ")
        if not separator:
            raise WorkspaceError("source tag references are ambiguous")
        source_tags[name] = object_id
    if (set(refs) - accepted_refs or source_head not in refs or remote_head not in refs
            or "refs/remotes/origin/HEAD" not in refs
            or refs[source_head] != record["baseCommit"] or refs[remote_head] != record["baseCommit"]
            or (record["branch"] in {name.removeprefix("refs/heads/") for name in refs}
                and refs["refs/heads/" + record["branch"]] != record["baseCommit"])
            or (remote_default is not None and remote_default not in source_branch_heads)
            or any(name not in source_tags or source_tags[name] != refs[name] for name in tag_refs)
            or "--no-tags" in [value.decode("utf-8", "strict")
                               for value in _config_values(workspace, "remote.origin.tagopt")]
            and tag_refs):
        raise WorkspaceError("partial workspace Git references differ from its recorded base")
    return branch, refs


def _missing_tracked_paths(workspace, record):
    index_flags = _git(workspace, "ls-files", "-v", "-z").stdout
    if any(not entry.startswith(b"H ") for entry in index_flags.split(b"\0") if entry):
        raise WorkspaceError("partial workspace index contains hidden or assumed-unchanged paths")
    status = _git(workspace, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                  "--ignored=matching").stdout
    entries = [entry for entry in status.split(b"\0") if entry]
    staged_deletions = []
    for entry in entries:
        if len(entry) < 4 or entry[:2] not in (b"D ", b" D"):
            raise WorkspaceError("partial workspace contains changes or extra files; contents were preserved")
        raw_path = entry[3:]
        if not raw_path:
            raise WorkspaceError("partial workspace deletion path is invalid")
        if entry[:2] == b"D ":
            staged_deletions.append(raw_path)

    tracked = {path for path in _git(workspace, "ls-tree", "-r", "--name-only", "-z", "HEAD").stdout.split(b"\0") if path}
    if any(path not in tracked for path in (entry[3:] for entry in entries)):
        raise WorkspaceError("partial workspace deletion does not match the recorded commit")
    missing = []
    for entry in entries:
        raw_path = entry[3:]
        relative = os.fsdecode(raw_path)
        parts = relative.split("/")
        if relative.startswith("/") or any(part in ("", ".", "..") for part in parts):
            raise WorkspaceError("partial workspace path is invalid")
        current = Path(workspace)
        absent = False
        for index, part in enumerate(parts):
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                absent = True
                break
            if index < len(parts) - 1 and (stat.S_ISLNK(info.st_mode)
                                           or not stat.S_ISDIR(info.st_mode)
                                           or info.st_uid != os.geteuid()):
                raise WorkspaceError("partial workspace contains an unsafe parent path")
        if not absent:
            raise WorkspaceError("deleted tracked path still exists; contents were preserved")
        missing.append(raw_path)
    if staged_deletions:
        # In a fresh --no-checkout clone, Git stages absent tree paths as deletions.
        # Reset only after confirming every such path is still absent.
        _git(workspace, "reset", "--mixed", "HEAD")
        status = _git(workspace, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                      "--ignored=matching").stdout
        entries = [entry for entry in status.split(b"\0") if entry]
        if any(len(entry) < 4 or entry[:2] != b" D" or entry[3:] not in tracked for entry in entries):
            raise WorkspaceError("partial workspace index could not be safely restored")
    return missing


def _complete_workspace(container, record, source, *, inventory=None):
    # 宿主机 umask 可能为 007，git clone/config/restore 建出的文件带 group 写位，
    # 会被 owner-controlled 检查误拒。施工期间收紧 umask，结束恢复。
    old_umask = os.umask(0o077)
    try:
        return _complete_workspace_inner(container, record, source, inventory=inventory)
    finally:
        os.umask(old_umask)


def _complete_workspace_inner(container, record, source, *, inventory=None):
    if (record["baseCommit"] != source["baseCommit"]
            or record["sourceBranch"] != source["sourceBranch"]):
        raise WorkspaceError("source repository no longer matches the interrupted workspace baseline")
    if inventory is None:
        inventory = _tree_inventory(source["root"], record["baseCommit"])
    workspace = Path(record["workspace"])
    if workspace.is_symlink():
        raise WorkspaceError("partial workspace path is a symlink")
    if not workspace.exists():
        _require_workspace_capacity(workspace.parent, source, inventory, clone=True)
        latest = inspect_source(source["root"], source["repository"])
        _assert_same_source(source, latest)
        _git(source["root"], "clone", "--no-hardlinks", "--no-checkout", "--single-branch", "--no-tags",
             "--branch", source["sourceBranch"], "--", str(source["root"]), str(workspace), timeout=120)
        # git clone 按宿主机 umask 建目录（umask 007 时为 0770/0660，带 group
        # 写位），会被 _validate_workspace_git 的 owner-controlled 检查误拒。
        # 只在自己刚 clone 完时收紧权限；恢复路径不改权限，unsafe 仍照常拒绝。
        os.chmod(workspace, 0o700)
        for current, directories, files in os.walk(workspace / ".git"):
            os.chmod(current, 0o700)
            for name in files:
                os.chmod(Path(current) / name, 0o600)
        _git(workspace, "symbolic-ref", "refs/remotes/origin/HEAD",
             "refs/remotes/origin/" + source["sourceBranch"])
    branch, refs = _validate_workspace_git(workspace, record, source)
    missing = _missing_tracked_paths(workspace, record)
    _require_workspace_capacity(workspace.parent, source, inventory, missing=missing,
                                workspace=workspace)
    os.chmod(workspace, 0o700)
    _git(workspace, "config", "--local", "core.hooksPath", os.devnull)
    _git(workspace, "config", "--local", "core.fsmonitor", "false")
    _git(workspace, "remote", "set-url", "origin", source["origin"])

    if missing:
        _git(workspace, "restore", "--worktree", "--source=HEAD", "--pathspec-from-file=-",
             "--pathspec-file-nul", data=b"\0".join(missing) + b"\0")
    target_ref = "refs/heads/" + record["branch"]
    if target_ref in refs:
        if branch != record["branch"]:
            _git(workspace, "switch", record["branch"])
    else:
        if branch not in (None, record["sourceBranch"]):
            raise WorkspaceError("partial workspace branch cannot be resumed safely")
        if branch is not None:
            _git(workspace, "checkout", "--detach", record["baseCommit"])
        _git(workspace, "switch", "--create", record["branch"])

    head = _git(workspace, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode().strip()
    current_branch = _git(workspace, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.decode().strip()
    if head != record["baseCommit"] or current_branch != record["branch"]:
        raise WorkspaceError("recovered workspace differs from its recorded base")
    if _git(workspace, "status", "--porcelain=v1", "-z", "--untracked-files=all",
            "--ignored=matching").stdout:
        raise WorkspaceError("recovered workspace is not clean; contents were preserved")
    latest = inspect_source(source["root"], source["repository"])
    _assert_same_source(source, latest)
    record["phase"] = "ready"
    _write_record(container, record)
    return _view(container, record)


def _view(container, record):
    workspace = Path(record["workspace"])
    result = {"enabled": True, "exists": True, "repository": record["repository"],
              "path": str(workspace), "baseCommit": record["baseCommit"],
              "branch": record["branch"], "phase": record["phase"]}
    if record["phase"] != "ready":
        result["recoveryAvailable"] = True
        result["state"] = "创建中断，目录已保留；可显式尝试安全续建"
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
        inventory = _tree_inventory(source["root"], source["baseCommit"])
        _require_workspace_capacity(manager, source, inventory, clone=True)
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
            return _complete_workspace(container, record, source, inventory=inventory)
        except BaseException as exc:
            if isinstance(exc, WorkspaceError):
                raise
            raise WorkspaceError("workspace creation failed; partial files were preserved") from exc


def recover_workspace(data_dir, repo_path, repository, schedule_id):
    if not isinstance(schedule_id, str) or not re.fullmatch(r"[0-9a-f]{64}", schedule_id):
        raise WorkspaceError("valid schedule ID required")
    source = inspect_source(repo_path, repository)
    manager = Path(data_dir) / ".orca-repository-workspaces"
    if not manager.exists() and not manager.is_symlink():
        raise WorkspaceError("no interrupted workspace is available to recover")
    manager = _manager(data_dir)
    _assert_separate(manager, source["root"])
    container = manager / schedule_id
    if not container.exists() and not container.is_symlink():
        raise WorkspaceError("no interrupted workspace is available to recover")
    container = _private_dir(container)
    with _lock(manager, schedule_id):
        record = _read_record(container)
        if not _matches_source(record, source, schedule_id, repository, container):
            raise WorkspaceError("workspace record no longer matches its configured repository")
        if record["phase"] == "ready":
            return _view(container, record)
        return _complete_workspace(container, record, source)


def workspace_for_schedule(data_dir, repo_path, configured_repository, schedule_id,
                           requested_repository, operation):
    if operation not in ("list", "create", "recover"):
        raise WorkspaceError("unsupported repository workspace operation")
    if repo_path is None or configured_repository is None:
        return {"enabled": False, "exists": False, "state": "本机尚未配置可信仓库来源"}
    if (not isinstance(requested_repository, str)
            or requested_repository.casefold() != configured_repository.casefold()):
        return {"enabled": False, "exists": False, "state": "计划仓库与本机已配置的唯一仓库不匹配"}
    if operation == "create":
        return create_workspace(data_dir, repo_path, configured_repository, schedule_id)
    if operation == "recover":
        return recover_workspace(data_dir, repo_path, configured_repository, schedule_id)
    return list_workspace(data_dir, repo_path, configured_repository, schedule_id)
