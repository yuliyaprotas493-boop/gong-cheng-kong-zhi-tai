"""Private source bindings for delegated text. Only the lease digest leaves this store."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time

import decision_record as records
from intent_entry import digest
import seat_files

_SCHEMA = """CREATE TABLE IF NOT EXISTS delegated_materials(
    token TEXT PRIMARY KEY, nonce TEXT NOT NULL, source TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0) STRICT"""
_ERRORS = (ValueError, TypeError, KeyError, AttributeError, OSError, sqlite3.Error,
           OverflowError, RecursionError, RuntimeError)
_DENIED = "current delegated material grant required"


def validate(lease):
    if (type(lease) is not dict or set(lease) != {"token", "digest"}
            or any(type(v) is not str or not seat_files.HEX.fullmatch(v) for v in lease.values())):
        raise ValueError(_DENIED)


def _scope(config, rule):
    if (rule["ledger"] != str(Path(config["db"]).resolve())
            or rule["root"] != str(Path(config["dataDir"]).resolve())):
        raise ValueError(_DENIED)
    path, owner = records._partition(config["db"], rule["subject"], rule["project"])
    token = digest(["delegated-material-v1", owner, rule["channel"], rule["request"], rule["generation"]])
    return path, token


def _file(path, limit):
    """Read a private bounded file without following links. Detect replacements."""
    path = Path(path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError(_DENIED)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > limit):
            raise ValueError(_DENIED)
        data = stream.read(limit + 1)
        current = path.lstat()
        stamp = [info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size]
        if (len(data) != info.st_size
                or stamp != [current.st_dev, current.st_ino, current.st_ctime_ns, current.st_size]):
            raise ValueError(_DENIED)
        return data, stamp


def _snapshot(path, config, rule, envelope, selected, *, expected=None, descriptor=None):
    raw, _ = _file(path, 1024 * 1024)
    live = json.loads(raw)
    authority = {k: v for k, v in rule.items() if k != "materialLease"}
    if (live["source"] not in ("local", "mobile") or live["channel"] != rule["channel"]
            or live["decision"]["mode"] != "execute" or live["decision"]["mandate"] != authority
            or live["authorization"] != {k: v for k, v in envelope.items()
                                         if k not in ("contextFiles", "originalInput")}):
        raise ValueError(_DENIED)
    source = {k: live.get(k) for k in ("source", "config", "context", "mobileFiles", "memories", "souls")}
    if descriptor is not None and descriptor != digest(source):
        raise ValueError(_DENIED)
    if expected is not None:
        for key in ("config", "source", "channel", "authorization", "decision", "context", "mobileFiles"):
            if live.get(key) != expected.get(key):
                raise ValueError(_DENIED)
    from goal_wakeup import read_config
    host = read_config(live["config"])
    if any(host[k] != config[k] for k in ("db", "dataDir")):
        raise ValueError(_DENIED)
    # Mobile selection can override the host defaults. Bind both, without
    # silently including a snapshot the owner did not select for this request.
    if live["source"] != "mobile" and any(live.get(k, {}) != v for k, v in selected.items()):
        raise ValueError(_DENIED)
    files, stamps = {}, {}
    for key, item in live.get("context", {}).items():
        data, stamps[key] = _file(item["path"], 65536)
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(_DENIED)
        files[key] = data.decode()
    if live["source"] == "mobile":
        slots = live.get("mobileFiles", [])
        if (type(slots) is not list or len(set(slots)) != len(slots) or set(slots) & files.keys()):
            raise ValueError(_DENIED)
        for key in slots:
            value = envelope["contextFiles"][key]
            if not value.strip() or "\x00" in value:
                raise ValueError(_DENIED)
            files[key] = value
    memory = seat_files.recall(config, dict(channel=rule["channel"], **selected))
    if files.keys() & memory.keys():
        raise ValueError(_DENIED)
    for category, document in (("memories", "MEMORY.md"), ("souls", "SOUL.md")):
        for seat, sha in selected[category].items():
            key = seat + "/" + document
            location = seat_files.memory_path(config, rule["channel"], seat, sha, document)
            data, stamps[key] = _file(location, 65536)
            if data.decode() != memory[key]:
                raise ValueError(_DENIED)
    files.update(memory)
    if not files or files != envelope["contextFiles"]:
        raise ValueError(_DENIED)
    return digest(source), digest(stamps)


def _check_request(rule, envelope):
    if (rule["request"] != envelope["requestId"] or digest(envelope) != rule["envelope"]
            or rule["mode"] != "execute" or time.time() >= min(rule["expires"], envelope["expiresAt"])):
        raise ValueError(_DENIED)


def prepare(path, policy, config, envelope, rule):
    """Idempotent per owner, project, channel, request and generation."""
    try:
        if "materialLease" in rule or not envelope.get("contextFiles"):
            raise ValueError(_DENIED)
        _check_request(rule, envelope)
        db, token = _scope(config, rule)
        selected = {k: policy.get(k, {}) for k in ("memories", "souls")}
        descriptor, stamp = _snapshot(path, config, rule, envelope, selected, expected=policy)
        source = records._json(dict(path=str(path), config=policy["config"], selected=selected,
                                    authority=digest(rule), descriptor=descriptor, stamp=stamp))
        with records._open(db, create=True, write=True) as conn:
            conn.execute(_SCHEMA)
            conn.execute("INSERT OR IGNORE INTO delegated_materials(token,nonce,source) VALUES(?,?,?)",
                         (token, secrets.token_hex(32), source))
            nonce, original, revoked = conn.execute(
                "SELECT nonce,source,revoked FROM delegated_materials WHERE token=?", (token,)).fetchone()
            if source != original or revoked:
                raise ValueError(_DENIED)
        return {"token": token, "digest": digest([token, nonce, source])}
    except _ERRORS:
        raise ValueError(_DENIED) from None


def _load(config, rule):
    lease = rule["materialLease"]
    validate(lease)
    db, token = _scope(config, rule)
    with records._open(db) as conn:
        nonce, source, revoked = conn.execute(
            "SELECT nonce,source,revoked FROM delegated_materials WHERE token=?", (token,)).fetchone()
    if token != lease["token"] or digest([token, nonce, source]) != lease["digest"]:
        raise ValueError(_DENIED)
    row = json.loads(source)
    if row["authority"] != digest({k: v for k, v in rule.items() if k != "materialLease"}):
        raise ValueError(_DENIED)
    return db, token, row, revoked


def _retire(db, token):
    with records._open(db, write=True) as conn:
        conn.execute("UPDATE delegated_materials SET revoked=1 WHERE token=?", (token,))


def revoke(config, rule):
    """Durable local revocation, including across process restarts and policy restores."""
    try:
        import model_resources
        from task_snapshot import JsonSnapshot
        original = dict(rule, mode="execute") if rule.get("mode") == "pause" else rule
        db, token, source, _ = _load(config, original)
        with model_resources.lock(JsonSnapshot(source["config"]).lock_path):
            _retire(db, token)
    except _ERRORS:
        raise ValueError(_DENIED) from None


def require_current(config, rule, envelope, *, readonly=False):
    try:
        if not envelope.get("contextFiles") and "materialLease" not in rule:
            return
        _check_request(rule, envelope)
        db, token, source, revoked = _load(config, rule)
        if revoked:
            raise ValueError(_DENIED)
        try:
            _, stamp = _snapshot(source["path"], config, rule, envelope, source["selected"],
                                 descriptor=source["descriptor"])
            if stamp != source["stamp"]:
                raise ValueError(_DENIED)
        except _ERRORS:
            if not readonly:
                _retire(db, token)
            raise
        # Revocation can race filesystem reads. Recheck the durable flag last.
        if not _load(config, rule)[3]:
            return
    except _ERRORS:
        pass
    raise ValueError(_DENIED)


def main():
    import argparse
    from goal_wakeup import read_config
    parser = argparse.ArgumentParser(description="撤回本机委托的全部资料授权")
    parser.add_argument("command", choices=["revoke"])
    parser.add_argument("config", type=Path)
    parser.add_argument("goal")
    args = parser.parse_args()
    if os.environ.get("SSH_ORIGINAL_COMMAND") is not None or not args.config.is_absolute():
        raise ValueError("explicit local configuration required")
    config = read_config(args.config)
    rule = next(r["delegation"] for r in config["goals"] if r["id"] == args.goal)
    revoke(config, rule)


if __name__ == "__main__":
    try:
        main()
    except (*_ERRORS, StopIteration):
        raise SystemExit("无法核对本机委托资料授权") from None
