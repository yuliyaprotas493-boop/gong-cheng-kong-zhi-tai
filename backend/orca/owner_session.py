"""Bind an owner HTTP server to one workspace and one enrollment per goal ID."""
from contextvars import ContextVar
from functools import wraps
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import threading

_current = ContextVar("owner_workspace", default=None)
_expected = ContextVar("owner_intake", default=None)


def fingerprint(policy):
    return hashlib.sha256(json.dumps(policy, sort_keys=True, allow_nan=False).encode()).digest()


def checked_policy(policy):
    expected = _expected.get()
    if expected is not None and fingerprint(policy) != expected:
        raise Changed("mobile policy changed")
    return policy


def read_policy(path):
    return checked_policy(json.loads(Path(path).read_text()))


def connection(session, policy):
    try:
        data = policy if policy is None or isinstance(policy, dict) else read_policy(policy)
        digest = fingerprint(data)
    except (OSError, ValueError, TypeError):
        raise Changed("mobile policy unavailable") from None
    _expected.set(digest)
    return hmac.digest(session.token.encode(), digest, "sha256").hex()


class Changed(ValueError):
    pass


def workspace(config):
    return tuple(str(Path(config[k]).resolve()) for k in ("db", "dataDir"))


def identity(row):
    # Pausing, resuming and scheduling hints do not transfer ownership.
    grant = {k: v for k, v in row.items() if k != "acceptedCostMicros"}
    if "delegation" in grant:
        grant["delegation"] = dict(grant["delegation"], mode=None)
    return hashlib.sha256(json.dumps(grant, sort_keys=True).encode()).digest()


class Session:
    def __init__(self, config):
        self.workspace = workspace(config)
        self.token = secrets.token_hex(24)
        self.enrolled = {}
        self.lock = threading.Lock()
        self.verify(config)

    def worker(self, function):
        """Background intake threads have no HTTP request context."""
        @wraps(function)
        def scoped(*args, **kwargs):
            context = _current.set(self)
            try:
                return function(*args, **kwargs)
            finally:
                _current.reset(context)
        return scoped

    def verify(self, config):
        if workspace(config) != self.workspace:
            raise Changed("owner workspace changed")
        rows = {r["id"]: identity(r) for r in config["goals"]}
        with self.lock:
            if any(self.enrolled.get(k, v) != v for k, v in rows.items()):
                raise Changed("owner enrollment changed")
            # A removed ID cannot be silently reused for a different project.
            self.enrolled.update(rows)


def checked(config):
    session = _current.get()
    if session:
        session.verify(config)
    return config


def bound(handler):
    @wraps(handler)
    def request(self):
        session = getattr(self.server, "owner_session", None)
        context = _current.set(session)
        scope = _expected.set(None)
        try:
            if session and self.path == "/api/goal-image":
                try:
                    if self.headers.get("X-Owner-Session") != connection(session, self.server.policy):
                        raise Changed
                except Changed:
                    return self.reply(412, b'{"error":"workspace_changed"}')
            return handler(self)
        finally:
            _expected.reset(scope)
            _current.reset(context)
    return request


def invoke(handler, dispatch, path, policy, body, *args, **kwargs):
    session = _current.get()
    if session is None:
        return dispatch(path, policy, body, *args, **kwargs)
    token = handler.headers.get("X-Owner-Session")
    listing = isinstance(body, dict) and body.get("action") == "list"
    current = connection(session, policy)
    if token != current and not (listing and token is None):
        raise Changed("reconnect to the owner workspace")
    result = dispatch(path, policy, body, *args, **kwargs)
    if listing:
        result = dict(result, ownerSession=current)
    return result
