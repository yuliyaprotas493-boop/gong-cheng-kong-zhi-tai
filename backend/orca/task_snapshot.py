"""Cross-process compare-and-swap for the existing task JSON snapshot.

No database or new task authority. All writers must use this primitive.
A stale writer gets a conflict before publishing a claim or terminal state.
"""
import codecs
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
        self._validated = None
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    def read(self):
        digest = hashlib.sha256()

        def chunks(stream):
            for block in iter(lambda: stream.read(131072), b""):
                digest.update(block)
                yield block

        try:
            with self.path.open("rb") as stream:
                # Decode across UTF-8 boundaries without retaining a second
                # whole-file byte buffer alongside the JSON text.
                text = ""
                for part in codecs.iterdecode(chunks(stream), "utf-8"):
                    text += part
            revision = digest.hexdigest()
            data = json.loads(text)
        except FileNotFoundError:
            return None, None
        except (UnicodeError, ValueError) as exc:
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
        return self.read()[1]

    @staticmethod
    def _write(stream, data):
        # Preserve the exact on-disk format, including Unicode and final LF.
        # Never retain the full encoded string and its UTF-8 copy together.
        digest = hashlib.sha256()
        pending = bytearray()
        for part in json.JSONEncoder(ensure_ascii=False, indent=1).iterencode(data):
            pending.extend(part.encode("utf-8"))
            if len(pending) >= 65536:
                stream.write(pending)
                digest.update(pending)
                pending.clear()
        pending.extend(b"\n")
        stream.write(pending)
        digest.update(pending)
        return digest.hexdigest()

    def commit(self, expected, data):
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
                    revision = self._write(stream, data)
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
            self._validated = revision
            return revision
