"""Write the standard indent=1 JSON representation one task at a time.

JSONEncoder.iterencode yields each key, indent, separator and value as a
separate string. For many small records that means millions of Python calls
and UTF-8 encodes per commit. Assemble one row first and share key prefixes.
"""
from contextlib import nullcontext
from hashlib import sha256
import json
from json.encoder import encode_basestring


class _Writer:
    def __init__(self, stream, source, old, tasks):
        self.tasks = tasks
        self.source = source
        self.old = old
        self.offset = 0
        self.segments = {}
        self.stream = stream
        self.digest = sha256()
        self.pending = bytearray()
        self.prefixes = {}

    def add(self, text):
        self.append(text.encode("utf-8"))

    def append(self, block):
        self.pending.extend(block)
        self.offset += len(block)
        if len(self.pending) >= 65536:
            self.flush()

    def flush(self):
        self.stream.write(self.pending)
        self.digest.update(self.pending)
        self.pending.clear()

    def key(self, key):
        if type(key) is not str:
            # Delegate number/boolean/null conversions and invalid keys.
            return json.dumps({key: 0}, ensure_ascii=False)[1:-2]
        prefix = self.prefixes.get(key)
        if prefix is None:
            prefix = encode_basestring(key) + ": "
            if len(key) < 128 and len(self.prefixes) < 1024:
                self.prefixes[key] = prefix
        return prefix

    def row(self, value, pad):
        kind = type(value)
        if kind is str:
            return encode_basestring(value)
        if value is None:
            return "null"
        if kind is int:
            return str(value)
        if kind is bool:
            return "true" if value else "false"
        if kind is dict or kind is list:
            if not value:
                return "{}" if kind is dict else "[]"
            child = pad + " "
            sep = ",\n" + child
            if kind is dict:
                body = sep.join([self.key(k) + self.row(v, child) for k, v in value.items()])
                return "{\n" + child + body + "\n" + pad + "}"
            body = sep.join([self.row(v, child) for v in value])
            return "[\n" + child + body + "\n" + pad + "]"
        return json.dumps(value, ensure_ascii=False, indent=1).replace("\n", "\n" + pad)

    def task(self, key, value, pad):
        # Only private, detached task rows participate. Never rely on a task
        # revision or an id alone. A different object, missing offset or byte
        # mismatch takes the ordinary encoder path.
        old = self.old.get(key)
        if old and old[0] is value and len(self.segments) < 16384:
            _, start, size, digest = old
            self.source.seek(start)
            block = self.source.read(size)
            if sha256(block).digest() == digest:
                self.segments[key] = (value, self.offset, size, digest)
                self.append(block)
                return
        block = self.row(value, pad).encode("utf-8")
        if len(block) <= 262144 and len(self.segments) < 16384:
            self.segments[key] = (value, self.offset, len(block), sha256(block).digest())
        self.append(block)

    def collection(self, data, pad):
        mapping = type(data) is dict
        self.add("{" if mapping else "[")
        child = pad + " "
        first = True
        for key, value in (data.items() if mapping else enumerate(data)):
            self.add(("\n" if first else ",\n") + child)
            first = False
            if mapping:
                self.add(self.key(key))
            if data is self.tasks and type(key) is str:
                self.task(key, value, child)
            elif not pad and mapping and type(value) in (dict, list):
                self.collection(value, child)
            else:
                self.add(self.row(value, child))
        if not first:
            self.add("\n" + pad)
        self.add("}" if mapping else "]")


def write_json(stream, data, tasks, path, old):
    # Old offsets exist only after a successful commit by this instance.
    # The caller already verified the complete source under the CAS lock.
    if tasks is not None:
        data = {**data, "tasks": tasks}
    use_index = tasks is not None and len(tasks) >= 128
    with (path.open("rb", buffering=131072) if use_index and old else nullcontext()) as source:
        writer = _Writer(stream, source, old, tasks if use_index else None)
        if type(data) in (dict, list):
            try:
                writer.collection(data, "")
            except RecursionError as exc:
                raise ValueError("circular or deeply nested JSON") from exc
        else:
            for part in json.JSONEncoder(ensure_ascii=False, indent=1).iterencode(data):
                writer.add(part)
        writer.add("\n")
        writer.flush()
        return writer.digest.hexdigest(), writer.segments
