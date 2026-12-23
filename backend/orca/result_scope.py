"""Literal quotation checks on outgoing text. Never modify the reviewed artifact."""
from channel_tasks import BlockedError, ChannelTaskError
from channels import goal_contract as gc


class RestrictedQuote(BlockedError):
    """A deterministic local refusal, before any invocation or reservation."""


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
            raise RestrictedQuote("restricted context quoted outside recipient scope")


def snapshot_dispatch(store, goal, directory):
    import step_history
    verify = step_history.snapshot_check(store, goal, directory)
    return lambda task, state: dispatch_state(store, task, goal, state, directory, verify=verify)


def dispatch_state(store, task, goal, state, directory, *, verify=None):
    """Exclude known refusals from scheduling. Never authorize a send here."""
    if (state in ("ready", "review_required", "ready_finalize") and task.get("goalStep")
            and getattr(store, "path", None)):
        import step_history
        try:
            if verify is None:
                step_history.verify_store(store, directory, task)
            else:
                verify(task)
        except BlockedError:
            return "reconciliation_required"
    files = goal["contract"].get("contextFiles")
    if not files or state not in ("ready", "review_required"):
        return state
    recipient = (task["owner"] if state == "ready" else
                 (task["textExecution"].get("autoReview") or {}).get("reviewer", "menxia.1"))
    if isinstance(recipient, str) and len(gc.scoped_files(files, recipient)) == len(files):
        return state
    try:
        if state == "ready":
            import json
            require_scope(files, task["owner"], json.loads(store.text_input(task["id"])))
        elif directory is not None:
            from task_text import read_output
            from review_execution import prompt_for
            run = task["textExecution"]
            # Legacy prompts are only reconstructed locally for recovery.
            prompt_for(store.text_input(task["id"]), read_output(directory, task, store), run, contract_files=files)
    except RestrictedQuote:
        return "requires_recheck"
    except (ChannelTaskError, ValueError, KeyError, OSError, TypeError):
        # Other failures still belong to the regular claim/reconciliation path.
        pass
    return state
