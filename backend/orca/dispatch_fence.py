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
    stamps = []
    for name in ("organization.json", "model-sources.json"):
        try:
            st = (Path(root) / name).stat()
            stamps.append((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        except FileNotFoundError:
            stamps.append(None)
    scope = getattr(guard, "receipt_scope", "guarded") if guard is not None else "manual"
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


@contextlib.contextmanager
def commit(root, runtime, config, generation, guard=None):
    """Fence resource writers, check the latest grant, then release after CAS."""
    with contextlib.ExitStack() as locks:
        locks.enter_context(runtime.lock(Path(root) / ".organization.lock"))
        path = getattr(guard, "enrollment_lock", None)
        if path is not None:
            locks.enter_context(runtime.lock(path))
        try:
            sources, registry, _ = config.read_locked(Path(root), runtime)
            revision = config.revision(sources, registry)
            # Guards that normally read the same resource lock provide an
            # equivalent local-only check. The lease already fences that read.
            check = getattr(guard, "locked_check", guard)
            valid = (generation == _generation(root, revision, guard)
                     and (check is None or check() is True))
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            valid = False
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
            yield
