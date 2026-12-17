"""Bounded local schedules that create review-only goal proposals.

Schedules reuse the configured mobile intake's authorization envelope. They never
activate or dispatch the proposals they create.
"""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from contextlib import contextmanager

import goal_intake

MAX_INTERVAL = 30 * 24 * 60 * 60
MAX_COUNT = 100
MAX_ACTIVE = 20
MAX_TOTAL_REMAINING = 100
MAX_REGISTRY_BYTES = 2 * 1024 * 1024
MAX_POLICY_BYTES = 256 * 1024
REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
RETRY_DELAYS = (5, 30, 120, 600, 1800)
STATES = {"active", "processing", "resource_waiting", "paused", "disabled", "completed",
          "failed", "authorization_changed", "authorization_expired"}


class ScheduleError(ValueError):
    """A schedule request or private registry failed validation."""


def registry_path(data_dir):
    root = Path(data_dir)
    if not root.is_absolute():
        raise ScheduleError("absolute data directory required")
    return root / ".orca-schedules.json"


def _safe_number(value):
    return type(value) in (int, float) and (type(value) is not float or math.isfinite(value))


def _validate_row(row, *, version=2):
    expected = {"id", "policyDigest", "prompt", "startAt", "intervalSeconds", "count", "createdAt",
                "enabled", "nextSlot", "inFlight", "attempts", "retryAt", "state", "skippedSlots",
                "lastProposalAt"}
    if version == 2:
        expected.add("repository")
    if not isinstance(row, dict) or set(row) != expected:
        raise ScheduleError("invalid schedule record")
    if (not isinstance(row["id"], str) or len(row["id"]) != 64
            or any(ch not in "0123456789abcdef" for ch in row["id"])
            or not isinstance(row["policyDigest"], str) or len(row["policyDigest"]) != 64
            or any(ch not in "0123456789abcdef" for ch in row["policyDigest"])
            or not isinstance(row["prompt"], str) or not row["prompt"].strip()
            or "\x00" in row["prompt"] or len(row["prompt"].encode("utf-8")) > 65536
            or type(row["startAt"]) is not int or row["startAt"] < 0
            or type(row["intervalSeconds"]) is not int or not 60 <= row["intervalSeconds"] <= MAX_INTERVAL
            or type(row["count"]) is not int or not 1 <= row["count"] <= MAX_COUNT
            or not _safe_number(row["createdAt"]) or row["createdAt"] < 0
            or type(row["enabled"]) is not bool
            or type(row["nextSlot"]) is not int or not 0 <= row["nextSlot"] <= row["count"]
            or (row["inFlight"] is not None and (type(row["inFlight"]) is not int
                                                   or not 0 <= row["inFlight"] < row["count"]))
            or type(row["attempts"]) is not int or not 0 <= row["attempts"] <= len(RETRY_DELAYS)
            or not _safe_number(row["retryAt"]) or row["retryAt"] < 0
            or row["state"] not in STATES
            or (row["state"] == "paused" and (row["enabled"] or row["inFlight"] is not None))
            or type(row["skippedSlots"]) is not int or row["skippedSlots"] < 0
            or (version == 2 and row["repository"] is not None and
                (not isinstance(row["repository"], str)
                 or not REPOSITORY_PATTERN.fullmatch(row["repository"])))
            or (row["lastProposalAt"] is not None and
                (not _safe_number(row["lastProposalAt"]) or row["lastProposalAt"] < 0))):
        raise ScheduleError("invalid schedule record")


def _validate_registry(value):
    if not isinstance(value, dict) or set(value) != {"version", "schedules"}:
        raise ScheduleError("invalid schedule registry")
    if type(value["version"]) is not int or value["version"] not in (1, 2) or not isinstance(value["schedules"], list):
        raise ScheduleError("invalid schedule registry")
    seen = set()
    for row in value["schedules"]:
        _validate_row(row, version=value["version"])
        if row["id"] in seen:
            raise ScheduleError("duplicate schedule identity")
        seen.add(row["id"])


def _read(path):
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return {"version": 2, "schedules": []}
    except OSError as exc:
        raise ScheduleError("schedule registry cannot be opened safely") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ScheduleError("private regular schedule registry required")
        if info.st_size > MAX_REGISTRY_BYTES:
            raise ScheduleError("schedule registry exceeds size limit")
        data = bytearray()
        while len(data) <= MAX_REGISTRY_BYTES:
            chunk = os.read(fd, min(65536, MAX_REGISTRY_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_REGISTRY_BYTES:
            raise ScheduleError("schedule registry exceeds size limit")
        value = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ScheduleError("schedule registry is corrupt") from exc
    except OSError as exc:
        raise ScheduleError("schedule registry cannot be read safely") from exc
    finally:
        os.close(fd)
    _validate_registry(value)
    if value["version"] == 1:
        return {"version": 2, "schedules": [dict(row, repository=None) for row in value["schedules"]]}
    return value


@contextmanager
def _lock(path, *, nonblocking=False):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ScheduleError("private regular schedule lock required")
        with os.fdopen(fd, "a+") as stream:
            fd = -1
            fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            yield
    finally:
        if fd >= 0:
            os.close(fd)


def _write(path, value):
    _validate_registry(value)
    if value["version"] != 2:
        raise ScheduleError("schedule registry must be migrated before writing")
    path = Path(path)
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > MAX_REGISTRY_BYTES:
        raise ScheduleError("schedule registry exceeds size limit")
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        dfd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _policy_digest(policy):
    fixed = {key: policy[key] for key in ("config", "channel", "authorization")}
    if "context" in policy:
        fixed["context"] = policy["context"]
    raw = json.dumps(fixed, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _validate_intake(policy, now):
    if (not isinstance(policy, dict) or policy.get("source") != "mobile"
            or not isinstance(policy.get("config"), str) or not Path(policy["config"]).is_absolute()
            or not isinstance(policy.get("channel"), str) or not policy["channel"]
            or not isinstance(policy.get("authorization"), dict)):
        raise ScheduleError("current mobile intake policy required")
    expires = policy["authorization"].get("expiresAt")
    if not _safe_number(expires) or expires <= now:
        raise ScheduleError("mobile intake authorization expired")
    try:
        goal_intake.request(policy, "mobile", "schedule authorization validation", now)
    except Exception as exc:
        raise ScheduleError("mobile intake authorization is invalid") from exc
    return _policy_digest(policy)


def load_policy(policy_source, config_path, *, now=None):
    if isinstance(policy_source, dict):
        policy = policy_source
    else:
        source = Path(policy_source)
        if not source.is_absolute():
            raise ScheduleError("private mobile intake policy required")
        try:
            fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError as exc:
            raise ScheduleError("mobile intake policy unavailable") from exc
        except OSError as exc:
            raise ScheduleError("mobile intake policy cannot be opened safely") from exc
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                    or info.st_uid != os.geteuid() or info.st_size > MAX_POLICY_BYTES):
                raise ScheduleError("private regular mobile intake policy required")
            data = bytearray()
            while len(data) <= MAX_POLICY_BYTES:
                chunk = os.read(fd, min(65536, MAX_POLICY_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) > MAX_POLICY_BYTES:
                raise ScheduleError("mobile intake policy exceeds size limit")
        except OSError as exc:
            raise ScheduleError("mobile intake policy cannot be read safely") from exc
        finally:
            os.close(fd)
        try:
            policy = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ScheduleError("mobile intake policy is corrupt") from exc
    if (not isinstance(policy, dict) or policy.get("source") != "mobile"
            or policy.get("config") != str(Path(config_path).resolve())
            or not isinstance(policy.get("channel"), str) or not policy["channel"]
            or not isinstance(policy.get("authorization"), dict)):
        raise ScheduleError("intake config changed")
    config = goal_intake.wake.read_config(config_path)
    goal_intake.ChannelTasks(config["db"]).get_channel(policy["channel"])
    return policy


def policy_available(policy_source, config_path, *, now=None):
    current = time.time() if now is None else now
    try:
        _validate_intake(load_policy(policy_source, config_path), current)
        return True
    except Exception:
        return False


def _public(row, now):
    next_at = row["startAt"] + row["nextSlot"] * row["intervalSeconds"]
    return {"id": row["id"], "prompt": row["prompt"], "repository": row["repository"], "startAt": row["startAt"],
            "intervalSeconds": row["intervalSeconds"], "count": row["count"],
            "enabled": row["enabled"], "state": row["state"], "nextSlot": row["nextSlot"],
            "skippedSlots": row["skippedSlots"], "inProgress": row["inFlight"] is not None,
            "nextAt": next_at if row["enabled"] and row["nextSlot"] < row["count"] else None,
            "retryAt": row["retryAt"] or None, "createdAt": row["createdAt"],
            "lastProposalAt": row["lastProposalAt"]}


def list_schedules(path, *, now=None):
    current = time.time() if now is None else now
    with _lock(path):
        rows = _read(Path(path))["schedules"]
    return {"enabled": True, "schedules": [_public(row, current) for row in rows]}


def create(path, policy, *, prompt, start_at, interval_seconds, count, repository=None, now=None):
    current = time.time() if now is None else now
    policy_digest = _validate_intake(policy, current)
    auth = policy["authorization"]
    expires = auth.get("expiresAt")
    if (not isinstance(prompt, str) or not prompt.strip() or "\x00" in prompt
            or len(prompt.encode("utf-8")) > 65536
            or (repository is not None and (not isinstance(repository, str)
                                             or not REPOSITORY_PATTERN.fullmatch(repository)))
            or type(start_at) is not int
            or type(interval_seconds) is not int or not 60 <= interval_seconds <= MAX_INTERVAL
            or type(count) is not int or not 1 <= count <= MAX_COUNT
            or not _safe_number(expires) or start_at + (count - 1) * interval_seconds >= expires):
        raise ScheduleError("invalid or out-of-authorization schedule")
    identity = {"policyDigest": policy_digest, "prompt": prompt, "repository": repository, "startAt": start_at,
                "intervalSeconds": interval_seconds, "count": count}
    schedule_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        existing = next((row for row in registry["schedules"] if row["id"] == schedule_id), None)
        if existing is not None:
            return {"created": False, "schedule": _public(existing, current)}
        if start_at < current + 60:
            raise ScheduleError("schedule must start at least 60 seconds in the future")
        active = [row for row in registry["schedules"] if row["enabled"]]
        if len(active) >= MAX_ACTIVE or sum(row["count"] - row["nextSlot"] for row in active) + count > MAX_TOTAL_REMAINING:
            raise ScheduleError("active schedule capacity reached")
        row = {"id": schedule_id, "policyDigest": policy_digest, "prompt": prompt, "repository": repository,
               "startAt": start_at, "intervalSeconds": interval_seconds, "count": count,
               "createdAt": current, "enabled": True, "nextSlot": 0, "inFlight": None,
               "attempts": 0, "retryAt": 0, "state": "active", "skippedSlots": 0,
               "lastProposalAt": None}
        registry["schedules"].append(row)
        _write(path, registry)
    return {"created": True, "schedule": _public(row, current)}


def disable(path, schedule_id, *, now=None):
    current = time.time() if now is None else now
    if not isinstance(schedule_id, str) or len(schedule_id) != 64 or any(ch not in "0123456789abcdef" for ch in schedule_id):
        raise ScheduleError("invalid schedule id")
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None:
            raise ScheduleError("schedule not found")
        if row["enabled"]:
            row["enabled"] = False
            row["state"] = "disabled"
            _write(path, registry)
    return {"disabled": True, "schedule": _public(row, current)}


def pause(path, schedule_id, *, now=None):
    current = time.time() if now is None else now
    if not isinstance(schedule_id, str) or len(schedule_id) != 64 or any(ch not in "0123456789abcdef" for ch in schedule_id):
        raise ScheduleError("invalid schedule id")
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None:
            raise ScheduleError("schedule not found")
        if row["state"] == "paused":
            return {"paused": False, "schedule": _public(row, current)}
        if not row["enabled"]:
            raise ScheduleError("only an active schedule can be paused")
        if row["inFlight"] is not None:
            raise ScheduleError("wait for the claimed slot to finish before pausing")
        row["enabled"] = False
        row["state"] = "paused"
        row["retryAt"] = 0
        _write(path, registry)
    return {"paused": True, "schedule": _public(row, current)}


def resume(path, schedule_id, policy, *, now=None):
    current = time.time() if now is None else now
    policy_digest = _validate_intake(policy, current)
    if not isinstance(schedule_id, str) or len(schedule_id) != 64 or any(ch not in "0123456789abcdef" for ch in schedule_id):
        raise ScheduleError("invalid schedule id")
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None:
            raise ScheduleError("schedule not found")
        if row["state"] != "paused":
            raise ScheduleError("only a paused schedule can be resumed")
        if row["policyDigest"] != policy_digest:
            raise ScheduleError("schedule authorization changed")
        if row["inFlight"] is not None:
            raise ScheduleError("schedule has a claimed slot")
        if current >= row["startAt"] + row["count"] * row["intervalSeconds"]:
            row["skippedSlots"] += row["count"] - row["nextSlot"]
            row["nextSlot"] = row["count"]
            row["state"] = "completed"
            _write(path, registry)
            return {"resumed": False, "schedule": _public(row, current)}
        if current >= row["startAt"]:
            current_slot = int((current - row["startAt"]) // row["intervalSeconds"])
            row["skippedSlots"] += max(0, current_slot - row["nextSlot"])
            row["nextSlot"] = max(row["nextSlot"], current_slot)
        active = [item for item in registry["schedules"] if item["enabled"]]
        if (len(active) >= MAX_ACTIVE
                or sum(item["count"] - item["nextSlot"] for item in active)
                + row["count"] - row["nextSlot"] > MAX_TOTAL_REMAINING):
            raise ScheduleError("active schedule capacity reached")
        row["enabled"] = True
        row["state"] = "active"
        _write(path, registry)
    return {"resumed": True, "schedule": _public(row, current)}


def _update(path, schedule_id, slot, *, success=None, retry_at=None, terminal=None, now):
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None or row["inFlight"] != slot:
            return
        was_enabled = row["enabled"]
        row["inFlight"] = None
        row["retryAt"] = 0
        if success:
            row["nextSlot"] = max(row["nextSlot"], slot + 1)
            row["attempts"] = 0
            row["lastProposalAt"] = now
            if was_enabled:
                row["enabled"] = row["nextSlot"] < row["count"]
                row["state"] = "active" if row["enabled"] else "completed"
            else:
                row["state"] = "disabled"
        elif retry_at is not None:
            row["attempts"] += 1
            if row["attempts"] > len(RETRY_DELAYS):
                row["enabled"] = False
                row["state"] = "failed"
            else:
                row["retryAt"] = retry_at
                row["state"] = "resource_waiting"
                row["inFlight"] = slot
        else:
            row["enabled"] = False
            row["state"] = terminal or "failed"
        _write(path, registry)


def _stop_active(path, state):
    with _lock(path):
        registry = _read(Path(path))
        changed = False
        for row in registry["schedules"]:
            if row["enabled"] or row["inFlight"] is not None:
                row["enabled"] = False
                row["inFlight"] = None
                row["retryAt"] = 0
                row["state"] = state
                changed = True
        if changed:
            _write(path, registry)


def process_due(path, policy, *, now=None, process=None):
    """Run at most one due slot; missed slots are skipped, never burst-replayed."""
    current = time.time() if now is None else now
    path = Path(path)
    try:
        with _lock(path.with_name(path.name + ".worker"), nonblocking=True):
            try:
                digest = _validate_intake(policy, current)
            except ScheduleError:
                expires = policy.get("authorization", {}).get("expiresAt") if isinstance(policy, dict) else None
                state = "authorization_expired" if _safe_number(expires) and expires <= current else "authorization_changed"
                _stop_active(path, state)
                return True
            with _lock(path):
                registry = _read(path)
                claimed = None
                changed = False
                for row in registry["schedules"]:
                    if not row["enabled"] and row["inFlight"] is None:
                        continue
                    if row["policyDigest"] != digest:
                        row["enabled"] = False
                        row["inFlight"] = None
                        row["retryAt"] = 0
                        row["state"] = "authorization_changed"
                        changed = True
                        continue
                    if row["inFlight"] is not None:
                        if row["retryAt"] > current:
                            continue
                        claimed = dict(row)
                        break
                    if not row["enabled"]:
                        continue
                    if current < row["startAt"]:
                        continue
                    if current >= row["startAt"] + row["count"] * row["intervalSeconds"]:
                        row["enabled"] = False
                        row["skippedSlots"] += row["count"] - row["nextSlot"]
                        row["nextSlot"] = row["count"]
                        row["state"] = "completed"
                        changed = True
                        continue
                    slot = int((current - row["startAt"]) // row["intervalSeconds"])
                    if slot < row["nextSlot"]:
                        continue
                    row["skippedSlots"] += slot - row["nextSlot"]
                    row["inFlight"] = slot
                    row["retryAt"] = 0
                    row["state"] = "processing"
                    claimed = dict(row)
                    changed = True
                    break
                if changed:
                    _write(path, registry)
            if claimed is None:
                return False
            expires = policy["authorization"].get("expiresAt")
            if not _safe_number(expires) or expires <= current:
                _update(path, claimed["id"], claimed["inFlight"], terminal="authorization_expired", now=current)
                return True
            try:
                digest = _validate_intake(policy, current)
            except ScheduleError:
                _update(path, claimed["id"], claimed["inFlight"], terminal="authorization_changed", now=current)
                return True
            if digest != claimed["policyDigest"]:
                _update(path, claimed["id"], claimed["inFlight"], terminal="authorization_changed", now=current)
                return True
            slot = claimed["inFlight"]
            scheduled_policy = {"source": "schedule", "config": policy["config"], "channel": policy["channel"],
                                "authorization": dict(policy["authorization"]), "prompt": claimed["prompt"],
                                "start": claimed["startAt"], "intervalSeconds": claimed["intervalSeconds"],
                                "count": claimed["count"]}
            if claimed["repository"] is not None:
                scheduled_policy["repository"] = claimed["repository"]
            if "context" in policy:
                scheduled_policy["context"] = policy["context"]
            auth = scheduled_policy["authorization"]
            auth["requestId"] = "sched_" + claimed["id"][:50]
            auth["authorizationRef"] = "schedule-" + claimed["id"][:16]
            scheduled_at = claimed["startAt"] + slot * claimed["intervalSeconds"]
            runner = process or goal_intake.process
            try:
                result = runner(scheduled_policy, "plan", claimed["prompt"], now=scheduled_at)
                if result.get("state") == "proposal_ready":
                    _update(path, claimed["id"], slot, success=True, now=current)
                elif result.get("state") == "resource_waiting":
                    _update(path, claimed["id"], slot, retry_at=current + 60, now=current)
                else:
                    _update(path, claimed["id"], slot, terminal="failed", now=current)
            except Exception:
                attempts = claimed["attempts"] + 1
                if attempts > len(RETRY_DELAYS):
                    _update(path, claimed["id"], slot, terminal="failed", now=current)
                else:
                    _update(path, claimed["id"], slot,
                            retry_at=current + RETRY_DELAYS[attempts - 1], now=current)
            return True
    except BlockingIOError:
        return False


def _load_policy(policy_path, config_path):
    return load_policy(policy_path, config_path)


def serve(path, policy_path, config_path, stop, *, poll_seconds=5):
    """Poll active schedules while the local goal web server remains online."""
    while not stop.is_set():
        try:
            policy = _load_policy(policy_path, config_path)
        except Exception:
            try:
                _stop_active(path, "authorization_changed")
            except Exception:
                pass
        else:
            try:
                process_due(path, policy)
            except Exception:
                pass
        stop.wait(poll_seconds)
