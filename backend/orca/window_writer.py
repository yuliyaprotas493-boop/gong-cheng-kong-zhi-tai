"""Stream unchanged ledger bytes around a checked, goal-local replacement plan."""
from hashlib import sha256
import os

from .snapshot_writer import _Writer


def _plan(core, size, ranges):
    batch = core.core_decisions.batch
    if batch is None:
        raise ValueError("ledger layout core unavailable")
    facts = {"size": str(size), "ranges": ranges}
    try:
        [result] = batch.run_batch(core._console_core_bin(), [("ledger-layout", facts)],
                                   {"ledger-layout"}, (), 2)
    except batch.BatchUnavailable as exc:
        raise ValueError("ledger layout unavailable") from exc
    layout = result.get("value")
    if (result.get("status") != "ok" or not isinstance(layout, dict)
            or set(layout) != {"offsets", "transfers", "tail", "size"}
            or type(layout["offsets"]) is not list or len(layout["offsets"]) != len(ranges)
            or type(layout["transfers"]) is not list):
        raise ValueError("invalid ledger layout")
    return layout


def _copy(source, output, length, original, published):
    while length:
        block = source.read(min(length, 131072))
        if not block:
            raise ValueError("truncated ledger while publishing")
        original.update(block)
        published.update(block)
        output.write(block)
        length -= len(block)


def splice(core, path, stream, rows, goal, revision, changes, stable, version):
    """Caller holds the canonical CAS lock and validated exact old and new rows.

    Keep the raw stream out of the Rust decision pipe. Check every returned
    range against the original value boundaries before using it. Text only
    reaches the local temporary file. No operation reopens the published file
    by offset after a cooperating publisher has acquired the lock.
    """
    encoder = _Writer(None, None, {}, None)
    blocks = {}
    facts = []
    for table, key, start, length, _ in rows:
        kind = "fixed"
        if table == "tasks":
            kind = "root" if key == goal else "step"
        elif table == "mobile_events":
            kind = "events"
        identity = table, key
        new_size = None
        if identity in changes:
            if kind == "fixed":
                raise ValueError("immutable field in ledger plan")
            block = encoder.row(changes[identity], "  ").encode("utf-8")
            blocks[identity] = block
            new_size = str(len(block))
        facts.append([kind, str(start), str(length), new_size])
    if set(changes) != set(blocks):
        raise ValueError("missing value in ledger index")

    original, published = sha256(), sha256()
    updated = []
    with path.open("rb") as source:
        st = os.fstat(source.fileno())
        before = version(st)
        size = st.st_size
        plan = _plan(core, size, facts)
        if len(plan["transfers"]) != len(blocks):
            raise ValueError("incorrect ledger transfer count")
        edits = iter(plan["transfers"])
        src = dst = end = 0
        for (table, key, start, length, digest), offset in zip(rows, plan["offsets"]):
            gap = start - src
            if start <= end or length <= 0 or start + length >= size or str(dst + gap) != offset:
                raise ValueError("invalid ledger boundary")
            end = start + length
            block = blocks.get((table, key))
            if block is None:
                updated.append((table, key, dst + gap, length, digest))
                continue
            if next(edits, None) != [str(gap), str(length)]:
                raise ValueError("invalid ledger transfer")
            _copy(source, stream, gap, original, published)
            old = source.read(length)
            if len(old) != length or sha256(old).digest() != digest:
                raise ValueError("selected ledger value changed")
            original.update(old)
            published.update(block)
            stream.write(block)
            updated.append((table, key, dst + gap, len(block), sha256(block).digest()))
            dst += gap + len(block)
            src = end
        tail = size - src
        if plan["tail"] != str(tail) or plan["size"] != str(dst + tail):
            raise ValueError("invalid ledger output extent")
        _copy(source, stream, tail, original, published)
        if stream.tell() != dst + tail or source.read(1) or original.hexdigest() != revision:
            raise ValueError("concurrent ledger change")
        stable(source, path, before)
    return published.hexdigest(), tuple(updated)
