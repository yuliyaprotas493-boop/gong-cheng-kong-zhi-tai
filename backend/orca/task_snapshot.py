"""Cross-process compare-and-swap for the existing task JSON snapshot.

No database or new task authority. All writers must use this primitive.
A stale writer gets a conflict before publishing a claim or terminal state.
"""
import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path


class SnapshotConflict(Exception):
    pass


class SnapshotCorrupt(Exception):
    pass


class JsonSnapshot:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    def read(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return None, None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise SnapshotCorrupt("invalid task snapshot") from exc
        return data, hashlib.sha256(raw).hexdigest()

    def commit(self, expected, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            _, current = self.read()
            if current != expected:
                raise SnapshotConflict("task snapshot changed; reload before retrying")
            payload = (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, self.path)
                try:
                    dfd = os.open(self.path.parent, os.O_RDONLY)
                    try:
                        os.fsync(dfd)
                    finally:
                        os.close(dfd)
                except OSError:
                    pass
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            return hashlib.sha256(payload).hexdigest()
