"""Private durable queue for signed GitHub issue proposals; never enrolls goals."""
import base64
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time
from contextlib import contextmanager

import goal_intake
import issue_event
from channel_tasks import BlockedError

RETRY_DELAYS = (5, 30, 120, 600, 1800)
MAX_PENDING = 100


def _layout(path):
    root = Path(path)
    if not root.is_absolute():
        raise ValueError("absolute queue path required")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or not stat.S_ISDIR(root.lstat().st_mode) or root.stat().st_mode & 0o077:
        raise ValueError("private queue directory required")
    dirs = {}
    for name in ("pending", "processing", "processed", "failed"):
        folder = root / name
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or not stat.S_ISDIR(folder.lstat().st_mode) or folder.stat().st_mode & 0o077:
            raise ValueError("private queue subdirectory required")
        dirs[name] = folder
    return root, dirs


def initialize(path):
    return _layout(path)[0]


def status(path):
    """Return only safe per-state counts; never read or expose event contents."""
    root = Path(path)
    if not root.is_absolute():
        raise ValueError("absolute queue path required")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    root_fd = os.open(root, flags)
    try:
        if not stat.S_ISDIR(os.fstat(root_fd).st_mode) or os.fstat(root_fd).st_mode & 0o077:
            raise ValueError("private queue directory required")
        counts = {}
        for name in ("pending", "processing", "processed", "failed"):
            folder_fd = os.open(name, flags, dir_fd=root_fd)
            try:
                mode = os.fstat(folder_fd).st_mode
                if not stat.S_ISDIR(mode) or mode & 0o077:
                    raise ValueError("private queue subdirectory required")
                count = 0
                with os.scandir(folder_fd) as entries:
                    for entry in entries:
                        item = os.stat(entry.name, dir_fd=folder_fd, follow_symlinks=False)
                        if not stat.S_ISREG(item.st_mode) or item.st_mode & 0o077:
                            raise ValueError("private queue record required")
                        if entry.name.startswith(".pending-"):
                            continue
                        key = entry.name[:-5] if entry.name.endswith(".json") else ""
                        if (len(key) != 64 or any(c not in "0123456789abcdef" for c in key)):
                            raise ValueError("invalid queue record name")
                        count += 1
                counts[name] = count
            finally:
                os.close(folder_fd)
        return counts
    finally:
        os.close(root_fd)


@contextmanager
def _lock(root, name, nonblocking=False):
    path = root / name
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("regular queue lock required")
        with os.fdopen(fd, "a+") as stream:
            fd = -1
            fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            yield
    finally:
        if fd >= 0:
            os.close(fd)


def _read(path):
    if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_mode & 0o077:
        raise ValueError("private queue record required")
    return json.loads(path.read_text())


def _valid_digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(char in "0123456789abcdef" for char in value))


def _decoded_body(payload):
    body = payload.get("body") if isinstance(payload, dict) else None
    if not isinstance(body, str):
        return None
    try:
        return base64.b64decode(body, validate=True)
    except ValueError:
        return None


def _valid_pending_metadata(payload):
    if not isinstance(payload, dict) or not _valid_digest(payload.get("digest")):
        return False
    raw = _decoded_body(payload)
    if raw is None or hashlib.sha256(raw).hexdigest() != payload["digest"]:
        return False
    if (type(payload.get("version")) is not int or payload.get("version") != 1
            or type(payload.get("attempts")) is not int
            or not 0 <= payload["attempts"] <= len(RETRY_DELAYS)):
        return False
    next_attempt = payload.get("nextAttemptAt", 0)
    return (type(next_attempt) in (int, float) and next_attempt >= 0
            and (type(next_attempt) is not float or math.isfinite(next_attempt)))


def _quarantine_pending(dirs, path, payload):
    raw = _decoded_body(payload)
    digest = hashlib.sha256(raw if raw is not None else path.read_bytes()).hexdigest()
    failed = dirs["failed"] / path.name
    if failed.exists() or failed.is_symlink():
        raise ValueError("conflicting failed queue receipt")
    _atomic_json(path, {"version": 1, "digest": digest, "status": "failed"})
    os.replace(path, failed)


def _atomic_json(path, value):
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = -1
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def _identity(policy, raw):
    event = json.loads(raw)
    issue_id = event["issue"]["id"]
    if type(issue_id) is not int or issue_id < 1:
        raise ValueError("invalid issue identity")
    return hashlib.sha256((policy["repository"] + "\0" + str(issue_id)).encode()).hexdigest()


def enqueue(path, policy, raw, signature, secret, event_name):
    """Verify the event, persist the signed body privately, and return without model calls."""
    issue_event.verify(policy, raw, secret=secret, signature=signature, event_name=event_name)
    key = _identity(policy, raw)
    digest = hashlib.sha256(raw).hexdigest()
    root, dirs = _layout(path)
    with _lock(root, ".queue.lock"):
        locations = [(name, dirs[name] / (key + ".json"))
                     for name in ("pending", "processing", "processed", "failed")]
        for name, record_path in locations:
            if record_path.exists() or record_path.is_symlink():
                record = _read(record_path)
                if type(record.get("version")) is not int or record.get("version") != 1 or record.get("digest") != digest:
                    raise ValueError("issue identity already has different content")
                if name == "failed":
                    if len(list(dirs["pending"].glob("*.json"))) + len(list(dirs["processing"].glob("*.json"))) >= MAX_PENDING:
                        raise OverflowError("issue inbox is full")
                    payload = {"version": 1, "digest": digest, "body": base64.b64encode(raw).decode("ascii"),
                               "signature": signature, "eventName": event_name, "attempts": 0, "nextAttemptAt": 0}
                    _atomic_json(dirs["pending"] / (key + ".json"), payload)
                    record_path.unlink()
                    return "queued"
                return "duplicate" if name == "processed" else "queued"
        if len(list(dirs["pending"].glob("*.json"))) + len(list(dirs["processing"].glob("*.json"))) >= MAX_PENDING:
            raise OverflowError("issue inbox is full")
        payload = {"version": 1, "digest": digest, "body": base64.b64encode(raw).decode("ascii"),
                   "signature": signature, "eventName": event_name, "attempts": 0, "nextAttemptAt": 0}
        _atomic_json(dirs["pending"] / (key + ".json"), payload)
    return "queued"


def _recover_processing(dirs):
    for source in sorted(dirs["processing"].glob("*.json")):
        if source.is_symlink() or not stat.S_ISREG(source.lstat().st_mode):
            raise ValueError("invalid processing record")
        finals = [dirs[name] / source.name for name in ("processed", "failed")
                  if (dirs[name] / source.name).exists() or (dirs[name] / source.name).is_symlink()]
        if len(finals) > 1:
            raise ValueError("conflicting final queue receipts")
        if finals:
            active = _read(source)
            receipt = _read(finals[0])
            if (type(receipt.get("version")) is not int or receipt.get("version") != 1
                    or receipt.get("status") != ("processed" if finals[0].parent == dirs["processed"] else "failed")
                    or active.get("digest") != receipt.get("digest")):
                raise ValueError("conflicting interrupted queue records")
            source.unlink()
            continue
        target = dirs["pending"] / source.name
        if target.exists() or target.is_symlink():
            pending = _read(target)
            processing = _read(source)
            if pending.get("digest") != processing.get("digest"):
                raise ValueError("conflicting interrupted queue records")
            source.unlink()
        else:
            os.replace(source, target)


def process_one(path, policy, secret, *, process=None, now=None):
    """Process one pending event; transient errors receive bounded delayed retries."""
    root, dirs = _layout(path)
    current = time.time() if now is None else now
    try:
        with _lock(root, ".worker.lock", nonblocking=True):
            _recover_processing(dirs)
            for pending in sorted(dirs["pending"].glob("*.json")):
                try:
                    payload = _read(pending)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    _quarantine_pending(dirs, pending, None)
                    continue
                if not _valid_pending_metadata(payload):
                    _quarantine_pending(dirs, pending, payload)
                    continue
                if payload.get("nextAttemptAt", 0) > current:
                    continue
                active = dirs["processing"] / pending.name
                os.replace(pending, active)
                try:
                    raw = base64.b64decode(payload["body"], validate=True)
                    digest = hashlib.sha256(raw).hexdigest()
                    if digest != payload["digest"]:
                        raise ValueError("queue body digest mismatch")
                    issue_event.verify(policy, raw, secret=secret, signature=payload["signature"],
                                       event_name=payload["eventName"])
                    runner = process or goal_intake.process
                    result = runner(policy, "plan", raw.decode("utf-8"), event_secret=secret,
                                    event_signature=payload["signature"], event_name=payload["eventName"])
                    if result.get("state") != "proposal_ready":
                        raise RuntimeError("proposal is not ready")
                    _atomic_json(dirs["processed"] / active.name,
                                 {"version": 1, "digest": digest, "status": "processed"})
                    active.unlink()
                except (ValueError, KeyError, TypeError, BlockedError) as exc:
                    _atomic_json(dirs["failed"] / active.name,
                                 {"version": 1, "digest": payload.get("digest", ""), "status": "failed"})
                    active.unlink()
                except Exception:
                    attempts = payload["attempts"] + 1
                    if attempts > len(RETRY_DELAYS):
                        _atomic_json(dirs["failed"] / active.name,
                                     {"version": 1, "digest": payload["digest"], "status": "failed"})
                        active.unlink()
                    else:
                        payload["attempts"] = attempts
                        payload["nextAttemptAt"] = current + RETRY_DELAYS[attempts - 1]
                        _atomic_json(dirs["pending"] / active.name, payload)
                        active.unlink()
                return True
            return False
    except BlockingIOError:
        return False


def serve(path, policy, secret, stop):
    """Run as a daemon alongside the loopback HTTP server; the inbox survives restart."""
    while not stop.is_set():
        try:
            worked = process_one(path, policy, secret)
        except Exception:
            worked = False
        if not worked:
            stop.wait(1)
