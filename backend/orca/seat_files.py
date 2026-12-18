"""Private, immutable Markdown memories and host-approved result downloads."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from contextlib import contextmanager

import artifact_policy
import bot_continuity
import model_resources as mr

HEX = re.compile(r"[0-9a-f]{64}")
LIMIT = 8 * 1024 * 1024
CHUNK = 48 * 1024
MEMORY_FILE = re.compile(r"([0-9a-f]{64})-([0-9a-f]{64})\.md")
MEMORY_PREVIEW = 240
MEMORY_CHOICES_PER_SEAT = 12
MEMORY_SCAN_LIMIT = 10000
CURATED_DOCUMENTS = ("MEMORY.md", "SOUL.md")


class MemoryConflict(ValueError):
    """The caller's edited revision is no longer the current memory."""


def read(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("bounded regular file required")
        content = f.read(limit + 1)
        if len(content) > limit:
            raise ValueError("file grew")
        return content


def memory_key(config, channel):
    if not isinstance(channel, str) or not channel or len(channel) > 256 or "\x00" in channel:
        raise ValueError("invalid memory channel")
    scope = json.dumps([str(Path(config["db"]).resolve()), channel], ensure_ascii=False)
    return hashlib.sha256(scope.encode()).hexdigest()


def _document(document):
    if document not in CURATED_DOCUMENTS:
        raise ValueError("unknown curated document")
    return document


def curated_scope(config, channel, seat, document="MEMORY.md"):
    if not isinstance(seat, str) or seat not in mr.org.SEATS:
        raise ValueError("unknown memory seat")
    document = _document(document)
    scope = memory_key(config, channel) + "\x00" + seat
    if document == "SOUL.md":
        scope += "\x00" + document
    return hashlib.sha256(scope.encode()).hexdigest()


def _snapshot_key(config, channel, seat, document):
    document = _document(document)
    key = memory_key(config, channel)
    if document == "SOUL.md":
        key = hashlib.sha256((key + "\x00" + seat + "\x00" + document).encode()).hexdigest()
    return key


def memory_path(config, channel, seat, digest, document="MEMORY.md"):
    if not HEX.fullmatch(digest):
        raise ValueError("invalid memory digest")
    key = _snapshot_key(config, channel, seat, document)
    return bot_continuity.workspace(config["dataDir"], seat) / (key + "-" + digest + ".md")


def _private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError("private memory directory required")


def _curated_paths(config, channel, seat, document="MEMORY.md"):
    document = _document(document)
    base = bot_continuity.workspace(config["dataDir"], seat)
    channels = base / "channels"
    _private_directory(channels)
    directory = channels / memory_key(config, channel)
    _private_directory(directory)
    return directory, directory / document


@contextmanager
def _curated_lock(directory, exclusive):
    path = directory / ".memory.lock"
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags, 0o600)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        os.close(fd)
        raise ValueError("private memory lock required")
    with os.fdopen(fd, "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


def _read_private_memory(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return b"", ""
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 65536):
            raise ValueError("unsafe curated memory")
        content = stream.read(65537)
        if len(content) > 65536:
            raise ValueError("curated memory exceeds size limit")
    return content, hashlib.sha256(content).hexdigest()


def _store_snapshot(config, channel, seat, content, document="MEMORY.md"):
    if len(content) > 65536:
        raise ValueError("memory exceeds size limit")
    digest = hashlib.sha256(content).hexdigest()
    path = memory_path(config, channel, seat, digest, document)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(content)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if read_memory(config, channel, seat, digest, document) != content:
                raise ValueError("memory conflict")
    return digest


def read_curated_memory(config, channel, seat, document="MEMORY.md"):
    document = _document(document)
    directory, path = _curated_paths(config, channel, seat, document)
    with _curated_lock(directory, exclusive=False):
        content, digest = _read_private_memory(path)
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("curated memory must be UTF-8") from exc
    return {"seat": seat, "content": text, "digest": digest,
            "document": document, "scope": curated_scope(config, channel, seat, document)}


def save_curated_memory(config, channel, seat, content, expected_digest, expected_scope,
                        document="MEMORY.md"):
    document = _document(document)
    scope = curated_scope(config, channel, seat, document)
    if not isinstance(expected_scope, str) or not HEX.fullmatch(expected_scope):
        raise ValueError("invalid curated memory scope")
    if expected_scope != scope:
        raise MemoryConflict("curated memory scope changed; reload before saving")
    if not isinstance(content, str) or "\x00" in content:
        raise ValueError("invalid curated memory text")
    try:
        encoded = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("curated memory must be UTF-8") from exc
    if len(encoded) > 65536 or not isinstance(expected_digest, str) or (expected_digest and not HEX.fullmatch(expected_digest)):
        raise ValueError("invalid curated memory revision or size")
    directory, path = _curated_paths(config, channel, seat, document)
    with _curated_lock(directory, exclusive=True):
        previous, current_digest = _read_private_memory(path)
        if current_digest != expected_digest:
            raise MemoryConflict("curated memory changed; reload before saving")
        if previous == encoded:
            return {"seat": seat, "document": document, "digest": current_digest,
                    "bytes": len(encoded), "changed": False}
        if previous:
            _store_snapshot(config, channel, seat, previous, document)
        if encoded:
            digest = _store_snapshot(config, channel, seat, encoded, document)
        else:
            digest = hashlib.sha256(encoded).hexdigest()
        fd, temporary = tempfile.mkstemp(prefix="." + document + "-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            temporary = None
            dir_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
    return {"seat": seat, "document": document, "digest": digest,
            "bytes": len(encoded), "changed": True}


def remember(config, root, task, expected):
    import task_text
    if root["state"] != "completed" or not root["goalContract"].get("acceptanceEvidence"):
        raise ValueError("user acceptance required")
    output = task_text.read_output(Path(config["dataDir"]), task)
    content = output.encode()
    if (len(content) > 65536 or not output.strip() or output != task["result"]
            or hashlib.sha256(content).hexdigest() != expected):
        raise ValueError("accepted text changed or too large")
    _store_snapshot(config, root["channel_id"], task["owner"], content)
    return {"seat": task["owner"], "sha256": expected}


def recall(config, policy):
    memories = policy.get("memories", {})
    if not isinstance(memories, dict) or len(memories) > 16:
        raise ValueError("invalid seat memory list")
    result = {}
    for seat, digest in memories.items():
        if seat not in mr.org.SEATS:
            raise ValueError("unknown seat")
        content = read_memory(config, policy["channel"], seat, digest)
        result[seat + "/MEMORY.md"] = content.decode()
    souls = policy.get("souls", {})
    if not isinstance(souls, dict) or len(souls) > 16:
        raise ValueError("invalid seat soul list")
    for seat, digest in souls.items():
        if not isinstance(seat, str) or seat not in mr.org.SEATS:
            raise ValueError("unknown soul seat")
        content = read_memory(config, policy["channel"], seat, digest, "SOUL.md")
        result[seat + "/SOUL.md"] = content.decode()
    return result


def read_memory(config, channel, seat, digest, document="MEMORY.md"):
    path = memory_path(config, channel, seat, digest, document)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError("unsafe seat memory")
    content = read(path, 65536)
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("memory digest changed")
    return content


def list_curated(config, channel, selected=None, document="MEMORY.md"):
    """List recent same-channel curated snapshots without exposing host paths."""
    document = _document(document)
    if selected is None:
        selected = {}
    if not isinstance(selected, dict) or len(selected) > 16:
        raise ValueError("invalid seat memory list")
    selected_content = {}
    for seat, digest in selected.items():
        if seat not in mr.org.SEATS:
            raise ValueError("unknown seat")
        selected_content[(seat, digest)] = read_memory(config, channel, seat, digest, document)

    root = Path(config["dataDir"]).resolve() / "bot-workspaces"
    try:
        root_info = root.lstat()
    except FileNotFoundError:
        root_info = None
    if root_info is not None and (not stat.S_ISDIR(root_info.st_mode)
                                  or root_info.st_uid != os.getuid() or root_info.st_mode & 0o077):
        raise ValueError("unsafe seat workspace")

    candidates = {seat: [] for seat in mr.org.SEATS}
    scanned = 0
    truncated = False
    if root_info is not None:
        for seat in mr.org.SEATS:
            directory = root / seat
            try:
                directory_info = directory.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_uid != os.getuid()
                    or directory_info.st_mode & 0o077):
                raise ValueError("unsafe seat workspace")
            with os.scandir(directory) as entries:
                for entry in entries:
                    scanned += 1
                    if scanned > MEMORY_SCAN_LIMIT:
                        truncated = True
                        break
                    match = MEMORY_FILE.fullmatch(entry.name)
                    if not match or match.group(1) != _snapshot_key(config, channel, seat, document):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                            or info.st_mode & 0o077 or info.st_size > 65536):
                        continue
                    candidates[seat].append((info.st_mtime_ns, match.group(2), Path(entry.path)))
            if truncated:
                break

    choices = {}
    for seat, rows in candidates.items():
        if len(rows) > MEMORY_CHOICES_PER_SEAT:
            truncated = True
        for saved_at, digest, path in sorted(rows, reverse=True)[:MEMORY_CHOICES_PER_SEAT]:
            try:
                content = read(path, 65536)
                if hashlib.sha256(content).hexdigest() != digest:
                    continue
                choices[(seat, digest)] = dict(seat=seat, sha256=digest, bytes=len(content),
                    savedAt=int(saved_at / 1_000_000_000),
                    preview=" ".join(content.decode().split())[:MEMORY_PREVIEW])
            except (OSError, ValueError, UnicodeDecodeError):
                continue
    for (seat, digest), content in selected_content.items():
        if (seat, digest) not in choices:
            path = memory_path(config, channel, seat, digest, document)
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077):
                raise ValueError("invalid seat memory")
            choices[(seat, digest)] = dict(seat=seat, sha256=digest, bytes=len(content),
                savedAt=int(info.st_mtime),
                preview=" ".join(content.decode().split())[:MEMORY_PREVIEW])
    return dict(items=sorted(choices.values(), key=lambda row: (row["savedAt"], row["seat"]), reverse=True),
                truncated=truncated)


def list_memories(config, channel, selected=None):
    """Compatibility wrapper for existing MEMORY.md callers."""
    return list_curated(config, channel, selected, "MEMORY.md")


def artifact_root(data_dir):
    if not isinstance(data_dir, (str, os.PathLike)) or not Path(data_dir).is_absolute():
        raise ValueError("absolute data directory required")
    return Path(os.path.abspath(os.fspath(data_dir))) / "goal-artifacts"


def _attachment_relative(path, trusted_root):
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("invalid attachment path")
    target = Path(path)
    if not target.is_absolute() or ".." in target.parts:
        raise ValueError("attachment must be inside the trusted artifact root")
    root = Path(os.path.abspath(os.fspath(trusted_root)))
    target = Path(os.path.abspath(path))
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise ValueError("attachment must be inside the trusted artifact root") from exc
    if not relative.parts:
        raise ValueError("attachment file required")
    return root, relative.parts


def validate(files, trusted_root):
    if not isinstance(files, dict) or len(files) > 16:
        raise ValueError("invalid attachment list")
    for name, spec in files.items():
        if (not artifact_policy.valid_attachment_name(name)
                or not isinstance(spec, dict) or set(spec) != {"step", "path", "sha256", "outputDigest"}
                or not isinstance(spec["step"], str)
                or not HEX.fullmatch(spec["outputDigest"]) or not HEX.fullmatch(spec["sha256"])):
            raise ValueError("invalid attachment")
        _attachment_relative(spec["path"], trusted_root)


def _private_dir(fd, *, data_dir=False):
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & (0o022 if data_dir else 0o077)):
        raise ValueError("unsafe artifact directory")


def _open_artifact(path, trusted_root, limit):
    root, parts = _attachment_relative(path, trusted_root)
    directory_flags = (os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                       | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    root_parts = root.parts
    fd = os.open(root_parts[0], directory_flags)
    try:
        for component in root_parts[1:-1]:
            child = os.open(component, directory_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        _private_dir(fd, data_dir=True)
        artifact_fd = os.open(root_parts[-1], directory_flags, dir_fd=fd)
    finally:
        os.close(fd)

    try:
        _private_dir(artifact_fd)
        for component in parts[:-1]:
            child = os.open(component, directory_flags, dir_fd=artifact_fd)
            os.close(artifact_fd)
            artifact_fd = child
            _private_dir(artifact_fd)
        file_flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                      | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0))
        file_fd = os.open(parts[-1], file_flags, dir_fd=artifact_fd)
    finally:
        os.close(artifact_fd)

    try:
        info = os.fstat(file_fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > limit):
            raise ValueError("private bounded artifact file required")
        with os.fdopen(file_fd, "rb") as stream:
            file_fd = None
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError("artifact file grew")
        return content
    finally:
        if file_fd is not None:
            os.close(file_fd)


def download(files, accepted, command, trusted_root):
    validate(files, trusted_root)
    visible = {k:v for k,v in files.items() if v["step"] in accepted
               and accepted[v["step"]]["textExecution"]["outputDigest"] == v["outputDigest"]}
    if command == "files":
        return {"files": [{"name": k, "step": v["step"], "sha256": v["sha256"]}
                          for k,v in visible.items()]}
    _, name, digest, position = command.split(" ")
    spec = visible[name]
    if digest != spec["sha256"] or not re.fullmatch(r"0|[1-9][0-9]{0,7}", position):
        raise ValueError("stale download")
    data = _open_artifact(spec["path"], trusted_root, LIMIT)
    offset = int(position)
    if hashlib.sha256(data).hexdigest() != digest or offset >= len(data) or offset % CHUNK:
        raise ValueError("invalid attachment or offset")
    part = data[offset:offset+CHUNK]
    end = offset + len(part)
    return {"name": name, "sha256": digest, "size": len(data), "offset": offset,
            "next": end if end < len(data) else None, "base64": base64.b64encode(part).decode()}
