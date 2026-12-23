"""Cross-process compare-and-swap for the existing task JSON snapshot.

No database or new task authority. All writers must use this primitive.
A stale writer gets a conflict before publishing a claim or terminal state.
"""
import fcntl
import hashlib
import os
import tempfile
from pathlib import Path


if __package__:
    from .durable_files import sync_directory
    from .snapshot_reader import read_json
    from .snapshot_writer import write_json
else:
    from durable_files import sync_directory
    from snapshot_reader import read_json
    from snapshot_writer import write_json


class SnapshotConflict(Exception):
    pass


class SnapshotCorrupt(Exception):
    pass


class JsonSnapshot:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self._validated = None
        self._segments = {}
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    def read(self):
        return self._read(retain=True)

    def _read(self, *, retain):
        self._segments = {}
        digest = hashlib.sha256()

        try:
            with self.path.open("rb") as stream:
                data = read_json(stream, digest, retain=retain)
            revision = digest.hexdigest()
        except FileNotFoundError:
            return None, None
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise SnapshotCorrupt("invalid task snapshot") from exc
        self._validated = revision
        return data, revision

    def _current_revision(self):
        # Rehash under the writer lock. Reuse validation only for identical
        # bytes. Changed or unknown snapshots must still surface corrupt JSON.
        if self._validated is not None:
            try:
                with self.path.open("rb") as stream:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: stream.read(131072), b""):
                        digest.update(chunk)
            except FileNotFoundError:
                return None
            current = digest.hexdigest()
            if current == self._validated:
                return current
        # A stale writer still holds its working set. Check syntax and hash
        # without materializing another full ledger before the caller reloads.
        return self._read(retain=False)[1]

    def _write(self, stream, data, tasks):
        return write_json(stream, data, tasks, self.path, self._segments)

    def commit(self, expected, data, *, _detached_tasks=None):
        # Only ChannelTasks supplies private detached rows. Ordinary callers
        # may mutate and resubmit the same objects and never use the index.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = self._current_revision()
            if current != expected:
                raise SnapshotConflict("task snapshot changed; reload before retrying")
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as stream:
                    revision, segments = self._write(stream, data, _detached_tasks)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, self.path)
                # A rename can be visible yet not durable. A failed directory
                # sync leaves an ambiguous claim; never signal permission to
                # send until it succeeds. ChannelTasks reloads on OSError.
                sync_directory(self.path.parent)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self._segments = segments
            self._validated = revision
            return revision
