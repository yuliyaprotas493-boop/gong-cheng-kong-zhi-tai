"""Fetch a pinned result via an existing owner SSH profile, with safe resume."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

import artifact_policy


def fetch(call, name, digest, destination):
    if not artifact_policy.valid_attachment_name(name) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("invalid file selection")
    target = Path(destination)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    partial = target.with_name("." + target.name + "." + digest + ".part")
    with os.fdopen(os.open(partial, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), "r+b") as stream:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 8 * 1024 * 1024):
            raise ValueError("unsafe partial file")
        data = stream.read()
        if hashlib.sha256(data).hexdigest() != digest:
            offset = len(data) // 49152 * 49152
            stream.seek(offset)
            while True:
                row = call(f"file {name} {digest} {offset}")
                chunk = base64.b64decode(row["base64"], validate=True)
                size = row["size"]
                if (row["name"] != name or row["sha256"] != digest or row["offset"] != offset
                        or not offset < size <= 8388608 or len(chunk) != min(49152, size-offset)):
                    raise ValueError("invalid chunk")
                stream.write(chunk)
                offset += len(chunk)
                if offset == size:
                    break
            stream.truncate()
            stream.flush()
            os.fsync(stream.fileno())
            stream.seek(0)
            if hashlib.sha256(stream.read()).hexdigest() != digest:
                raise ValueError("checksum mismatch; inspect partial file")
        os.link(partial, target)
        partial.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("profile", "name", "digest", "destination"):
        parser.add_argument(field)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.profile):
        parser.error("expected SSH host alias")

    def remote(command):
        return json.loads(subprocess.check_output(["ssh", "-T", "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes", args.profile, command], timeout=60))

    fetch(remote, args.name, args.digest, args.destination)
