"""Bounded UTF-8 decoding for task tables and arrays of records.

Only frame the outer collections. The standard JSON decoder handles each
record (including arbitrary nested objects, strings and numeric tokens).
"""
import codecs
import json
import re

_BLOCK = 131072
_SPACE = re.compile(r"[ \t\n\r]*")


class _Reader:
    def __init__(self, parts, retain, select, index):
        self.index = index
        self.base = 0
        self.select = select
        self.retain = retain
        self.parts = parts
        self.text = ""
        self.pos = 0
        self.eof = False
        keys = {}
        labels = {}
        fields = {"state", "owner", "channel_id", "root", "parent", "created_at", "updated_at"}

        def share_keys(row):
            # raw_decode resets its memo after each record. Preserve key
            # sharing across rows without retaining a reference to self.
            if len(keys) > 2048:
                keys.clear()
            shared = {}
            for key, value in row.items():
                if (key in fields and type(value) is str and len(value) < 64
                        and len(labels) < 2048):
                    value = labels.setdefault(value, value)
                shared[keys.setdefault(key, key) if len(key) < 128 else key] = value
            return shared

        self.decoder = json.JSONDecoder(object_hook=share_keys if retain and select is None else None)

    def _fill(self):
        if self.index is not None:
            self.base += len(self.text[:self.pos].encode("utf-8"))
        text = self.text[self.pos:]
        self.text = ""
        self.pos = 0
        # Geometric growth for a single unusually large record.
        target = max(1, len(text) * 2)
        while len(text) < target:
            part = next(self.parts, None)
            if part is None:
                self.eof = True
                break
            text += part
        self.text = text

    def peek(self):
        while True:
            self.pos = _SPACE.match(self.text, self.pos).end()
            if self.pos < len(self.text):
                return self.text[self.pos]
            if self.eof:
                return ""
            self._fill()

    def take(self, token):
        if self.peek() == token:
            self.pos += 1
            return True
        return False

    def record(self):
        initial = self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.text, self.pos)
            except json.JSONDecodeError:
                if self.eof:
                    raise
                self._fill()
                continue
            # raw_decode accepts a numeric prefix even when the decimal or
            # exponent is split across blocks (e.g. "42e" followed by "-2").
            if (initial in "-0123456789" and not self.eof
                    and (end == len(self.text) or self.text[end] in ".eE")):
                self._fill()
                continue
            self.start = self.pos
            self.pos = end
            return value

    def collection(self, outer, section=None):
        if self.take("{"):
            result, close = {}, "}"
        elif self.take("["):
            result, close = [], "]"
        else:
            return self.record()
        if self.take(close):
            return result
        while True:
            if close == "}":
                if self.peek() != '"':
                    raise ValueError("expected object key")
                key = self.record()
                if not self.take(":"):
                    raise ValueError("expected colon")
                value = self.collection(False, key) if outer else self.record()
                if self.select is not None and not self.select(section, key, value):
                    # Last duplicate wins, even if it leaves the projection.
                    result.pop(key, None)
                elif self.retain:
                    result[key] = value
                    if not outer and self.index is not None:
                        self.index.capture(section, key, self.base, self.text, self.start, self.pos)
            elif self.retain and self.select is None:
                result.append(self.record())
            else:
                self.record()
            if self.take(close):
                return result
            if not self.take(","):
                raise ValueError("expected comma")


def read_json(stream, digest, *, retain=True, select=None, index=None):
    """With select(table, key, row), filter object members after decoding.

    A selector sees all rows and root fields (table=None). Outer arrays
    are still parsed but discarded. Arrays inside a row remain intact.
    """
    def chunks():
        for block in iter(lambda: stream.read(_BLOCK), b""):
            digest.update(block)
            yield block

    parts = codecs.iterdecode(chunks(), "utf-8")
    first = next(parts, "")
    second = next(parts, "")
    if not second and select is None:
        return json.loads(first)
    reader = _Reader(parts, retain, select, index)
    reader.text = first + second
    value = reader.collection(True)
    if reader.peek():
        raise ValueError("trailing data")
    return value
