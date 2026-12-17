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


def read(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("bounded regular file required")
        content = f.read(limit + 1)
        if len(content) > limit:
            raise ValueError("file grew")
        return content


def memory_path(config, channel, seat, digest):
    if not HEX.fullmatch(digest):
        raise ValueError("invalid memory digest")
    scope = json.dumps([str(Path(config["db"]).resolve()), channel], ensure_ascii=False)
    key = hashlib.sha256(scope.encode()).hexdigest()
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
        content = read(memory_path(config, policy["channel"], seat, digest), 65536)
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("memory digest changed")
        result[seat + "/MEMORY.md"] = content.decode()
    return result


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
