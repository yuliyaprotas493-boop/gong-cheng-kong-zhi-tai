"""Bind in-flight work to its actual resource configuration and enrollment.

The digest covers the validated configuration *and* file generation. Restoring
the same bindings after revocation must not revive a prior claim. Resource
writers take the same lock as a completed result's short commit section.
"""
import contextlib
import hashlib
import json
from pathlib import Path


def _generation(root, revision, guard):
    scope = getattr(guard, "receipt_scope", "guarded") if guard is not None else "manual"
    return generation_for_scope(root, revision, scope)


def generation_for_scope(root, revision, scope):
    stamps = []
    for name in ("organization.json", "model-sources.json"):
        try:
            st = (Path(root) / name).stat()
            stamps.append((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        except FileNotFoundError:
            stamps.append(None)
    return hashlib.sha256(json.dumps([revision, stamps, scope], sort_keys=True).encode()).hexdigest()


def snapshot(root, runtime, config, guard=None):
    with runtime.lock(Path(root) / ".organization.lock"):
        sources, registry, index = config.read_locked(Path(root), runtime)
        revision = config.revision(sources, registry)
        return registry, index, revision, _generation(root, revision, guard)


def current(root, revision, generation, guard=None):
    try:
        return ((guard is None or guard() is True)
                and generation == _generation(root, revision, guard))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return False


_STORE_CHECK = object()


def bind_store_check(guard, check):
    guard._store_guard = _STORE_CHECK
    guard.with_store = check


def shares_store(guard):
    return guard is None or getattr(guard, "_store_guard", None) is _STORE_CHECK


def tick_store(cls, db, goal_id, elastic, guard):
    if elastic is None or not shares_store(guard):
        return cls(db)
    from channel_tasks_window import open_for_tick
    return open_for_tick(cls, db, goal_id)


def granted(guard, snapshot=None):
    if guard is None:
        return True
    check = guard.with_store if shares_store(guard) else None
    return (check(snapshot) if snapshot is not None and check is not None else guard()) is True


def valid_locked(root, runtime, config, generation, guard=None, snapshot=None):
    """Caller holds both resource and enrollment locks."""
    try:
        sources, registry, _ = config.read_locked(Path(root), runtime)
        revision = config.revision(sources, registry)
        check = getattr(guard, "locked_check", guard)
        return (granted(check, snapshot)
                and generation == _generation(root, revision, guard))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return False


@contextlib.contextmanager
def commit(root, runtime, config, generation, guard=None, *, refresh=None):
    """Fence resource writers, check the latest grant, then release after CAS."""
    with contextlib.ExitStack() as locks:
        locks.enter_context(runtime.lock(Path(root) / ".organization.lock"))
        path = getattr(guard, "enrollment_lock", None)
        if path is not None:
            locks.enter_context(runtime.lock(path))
        # Read after potentially slow waits for configuration and enrollment.
        snapshot = refresh() if refresh is not None else None
        valid = valid_locked(root, runtime, config, generation, guard, snapshot)
        # Never catch exceptions thrown by the caller's commit.
        yield valid


def matches(root, runtime, config, generation, guard=None):
    """Check file generations again after any slow preflight or wait for locks."""
    with commit(root, runtime, config, generation, guard) as valid:
        return valid


@contextlib.contextmanager
def proposal_commit(root, runtime, config, path, contract):
    import time
    from channel_tasks import BlockedError
    with runtime.lock(path.with_suffix(".lock")):
        receipt = json.loads(path.read_text())
        if not isinstance(receipt, dict):
            raise BlockedError("invalid proposal receipt")
        with commit(root, runtime, config, receipt.get("dispatchGeneration")) as valid:
            if not valid or time.time() >= contract["expiresAt"]:
                raise BlockedError("planning authority expired or changed")
            yield receipt
