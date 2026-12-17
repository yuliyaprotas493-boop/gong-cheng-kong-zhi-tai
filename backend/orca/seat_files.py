"""Private, immutable Markdown memories and host-approved result downloads."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import bot_continuity
import model_resources as mr

HEX = re.compile(r"[0-9a-f]{64}")
LIMIT = 8 * 1024 * 1024
CHUNK = 48 * 1024
MEMORY_FILE = re.compile(r"([0-9a-f]{64})-([0-9a-f]{64})\.md")
MEMORY_PREVIEW = 240
MEMORY_CHOICES_PER_SEAT = 12
MEMORY_SCAN_LIMIT = 10000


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


def memory_path(config, channel, seat, digest):
    if not HEX.fullmatch(digest):
        raise ValueError("invalid memory digest")
    key = memory_key(config, channel)
    return bot_continuity.workspace(config["dataDir"], seat) / (key + "-" + digest + ".md")


def remember(config, root, task, expected):
    import task_text
    if root["state"] != "completed" or not root["goalContract"].get("acceptanceEvidence"):
        raise ValueError("user acceptance required")
    output = task_text.read_output(Path(config["dataDir"]), task)
    content = output.encode()
    if (len(content) > 65536 or not output.strip() or output != task["result"]
            or hashlib.sha256(content).hexdigest() != expected):
        raise ValueError("accepted text changed or too large")
    path = memory_path(config, root["channel_id"], task["owner"], expected)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(content)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if read(path, 65536) != content:
                raise ValueError("memory conflict")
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
    return result


def read_memory(config, channel, seat, digest):
    path = memory_path(config, channel, seat, digest)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError("unsafe seat memory")
    content = read(path, 65536)
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("memory digest changed")
    return content


def list_memories(config, channel, selected=None):
    """List recent same-channel memories without exposing host paths."""
    if selected is None:
        selected = {}
    if not isinstance(selected, dict) or len(selected) > 16:
        raise ValueError("invalid seat memory list")
    selected_content = {}
    for seat, digest in selected.items():
        if seat not in mr.org.SEATS:
            raise ValueError("unknown seat")
        selected_content[(seat, digest)] = read_memory(config, channel, seat, digest)

    root = Path(config["dataDir"]).resolve() / "bot-workspaces"
    try:
        root_info = root.lstat()
    except FileNotFoundError:
        root_info = None
    if root_info is not None and (not stat.S_ISDIR(root_info.st_mode)
                                  or root_info.st_uid != os.getuid() or root_info.st_mode & 0o077):
        raise ValueError("unsafe seat workspace")

    scope = memory_key(config, channel)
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
                    if not match or match.group(1) != scope:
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
            path = memory_path(config, channel, seat, digest)
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077):
                raise ValueError("invalid seat memory")
            choices[(seat, digest)] = dict(seat=seat, sha256=digest, bytes=len(content),
                savedAt=int(info.st_mtime),
                preview=" ".join(content.decode().split())[:MEMORY_PREVIEW])
    return dict(items=sorted(choices.values(), key=lambda row: (row["savedAt"], row["seat"]), reverse=True),
                truncated=truncated)


def validate(files):
    if not isinstance(files, dict) or len(files) > 16:
        raise ValueError("invalid attachment list")
    for name, spec in files.items():
        if (not re.fullmatch(r"[\w-]{1,80}\.(pdf|png|jpg|jpeg|md|txt)", name)
                or not isinstance(spec, dict) or set(spec) != {"step", "path", "sha256", "outputDigest"}
                or not isinstance(spec["step"], str) or not Path(spec["path"]).is_absolute()
                or not HEX.fullmatch(spec["outputDigest"]) or not HEX.fullmatch(spec["sha256"])):
            raise ValueError("invalid attachment")


def download(files, accepted, command):
    validate(files)
    visible = {k:v for k,v in files.items() if v["step"] in accepted
               and accepted[v["step"]]["textExecution"]["outputDigest"] == v["outputDigest"]}
    if command == "files":
        return {"files": [{"name": k, "step": v["step"], "sha256": v["sha256"]}
                          for k,v in visible.items()]}
    _, name, digest, position = command.split(" ")
    spec = visible[name]
    if digest != spec["sha256"] or not re.fullmatch(r"0|[1-9][0-9]{0,7}", position):
        raise ValueError("stale download")
    data = read(spec["path"], LIMIT)
    offset = int(position)
    if hashlib.sha256(data).hexdigest() != digest or offset >= len(data) or offset % CHUNK:
        raise ValueError("invalid attachment or offset")
    part = data[offset:offset+CHUNK]
    end = offset + len(part)
    return {"name": name, "sha256": digest, "size": len(data), "offset": offset,
            "next": end if end < len(data) else None, "base64": base64.b64encode(part).decode()}
