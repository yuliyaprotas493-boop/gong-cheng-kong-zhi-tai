"""Literal quotation checks on outgoing text. Never modify the reviewed artifact."""
from channel_tasks import BlockedError
from channels import goal_contract as gc


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _quotes(name, text):
    # Match complete file paths, trimmed documents and substantive whole lines.
    # A byte floor avoids treating a short common word as a provenance marker.
    # This cannot identify shorter fragments, paraphrases or encoded content.
    yield name
    body = text.strip()
    if len(body.encode()) >= 8:
        yield body
    for line in body.splitlines():
        line = line.strip()
        if line != body and len(line.encode()) >= 12:
            yield line


def require_scope(files, recipient, *payload):
    """Use the entire contract, including files hidden from a downstream author.

    A handoff has no source seat, even for source-internal shared files.
    Compare decoded fields so JSON escaping cannot hide a multiline quote.
    """
    if not files:
        return
    allowed = gc.scoped_files(files, recipient) if recipient is not None else {}
    if len(allowed) == len(files):
        return
    fields = tuple(_strings(payload))
    for name, text in files.items():
        if name in allowed:
            continue
        if any(quote in field for quote in _quotes(name, text) for field in fields):
            raise BlockedError("restricted context quoted outside recipient scope")
