"""Small process-local index of verified byte ranges, never decoded bodies."""
from collections import OrderedDict
import hashlib
import json
import threading


_lock = threading.Lock()
_recent = OrderedDict()
_TABLES = ("tasks", "channels", "attention", "mobile_events")
_MAX_ROWS = 256
_MAX_LENGTH = 262144


def _checksum(cache_key, revision, rows):
    # Detect damaged or misplaced metadata too (e.g. an omitted decision).
    # This checksum has no role in authorizing access.
    return hashlib.sha256(repr((cache_key, revision, rows)).encode("utf-8")).digest()


class Ranges:
    def __init__(self):
        self.rows = []

    def capture(self, section, key, base, text, start, end):
        rows = self.rows
        if rows is None:
            return
        if len(rows) >= _MAX_ROWS or len(key) > 128 or end - start > _MAX_LENGTH:
            self.rows = None
            return
        block = text[start:end].encode("utf-8")
        if len(block) > _MAX_LENGTH:
            self.rows = None
            return
        offset = base + len(text[:start].encode("utf-8"))
        rows.append((section, key, offset, len(block), hashlib.sha256(block).digest()))

    def remember(self, cache_key, revision, data):
        if self.rows is None:
            return
        # Duplicate or overwritten keys may invalidate an earlier range.
        for table in _TABLES:
            if [r[1] for r in self.rows if r[0] == table] != list(data[table]):
                return
        rows = tuple(self.rows)
        checksum = _checksum(cache_key, revision, rows)
        with _lock:
            _recent[cache_key] = (revision, rows, checksum)
            _recent.move_to_end(cache_key)
            while len(_recent) > 8:
                _recent.popitem(last=False)


def lookup(cache_key, stream, empty):
    with _lock:
        index = _recent.get(cache_key)
    if index is None:
        return None
    revision, rows, checksum = index
    if _checksum(cache_key, revision, rows) != checksum:
        return None
    # A byte-equivalent document has already passed the full schema/event
    # validation. Never infer that from a filesystem timestamp or inode.
    if hashlib.file_digest(stream, "sha256").digest() != revision:
        return None
    data = empty()
    for section, key, start, length, digest in rows:
        stream.seek(start)
        block = stream.read(length)
        if hashlib.sha256(block).digest() != digest:
            return None
        data[section][key] = json.loads(block.decode("utf-8"))
    return data
