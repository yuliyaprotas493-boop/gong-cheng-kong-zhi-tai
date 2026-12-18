"""Private local mapping for explicitly opted-in ACP conversation resume.

Only opaque provider session IDs and scope fingerprints are stored; prompts and
conversation transcripts remain with the provider and are never written here.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

ALIAS_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
DIGEST_RE = re.compile(r"[0-9a-f]{64}\Z")
WORKSPACE_RE = re.compile(r"[0-9a-f]{64}\.[0-9a-f]{32}\Z")
SESSION_ID_MAX_BYTES = 512


class StoreError(ValueError):
    def __init__(self, stage):
        super().__init__(stage)
        self.stage = stage


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8", "strict")
    return hashlib.sha256(raw).hexdigest()


def _safe_session_id(value):
    if not isinstance(value, str) or not value:
        raise StoreError("session_id_invalid")
    try:
        raw = value.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise StoreError("session_id_invalid") from exc
    if len(raw) > SESSION_ID_MAX_BYTES or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise StoreError("session_id_invalid")
    return value


def _private_directory(path):
    try:
        st = path.lstat()
    except OSError as exc:
        raise StoreError("conversation_storage_unavailable") from exc
    if (stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o077
            or path.resolve(strict=True) != path):
        raise StoreError("conversation_storage_unsafe")
    return path


def _safe_root(path):
    try:
        st = path.lstat()
    except OSError as exc:
        raise StoreError("conversation_storage_unavailable") from exc
    if (stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o022
            or path.resolve(strict=True) != path):
        raise StoreError("conversation_storage_unsafe")
    return path


def _read_state(path, scope_digest):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StoreError("conversation_state_unavailable") from exc
    if (stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o077
            or st.st_nlink != 1 or st.st_size > 4096):
        raise StoreError("conversation_state_unsafe")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise StoreError("conversation_state_unsafe") from exc
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid()
                or opened.st_mode & 0o077 or opened.st_nlink != 1 or opened.st_size > 4096):
            raise StoreError("conversation_state_unsafe")
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            fd = -1
            state = json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StoreError("conversation_state_invalid") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    expected = {"version", "scopeDigest", "bindingDigest", "sessionId", "workspace"}
    if (not isinstance(state, dict) or set(state) != expected or state.get("version") != 1
            or state.get("scopeDigest") != scope_digest
            or not isinstance(state.get("bindingDigest"), str)
            or not DIGEST_RE.fullmatch(state["bindingDigest"])
            or not isinstance(state.get("workspace"), str)
            or not WORKSPACE_RE.fullmatch(state["workspace"])):
        raise StoreError("conversation_state_invalid")
    _safe_session_id(state.get("sessionId"))
    return state


def _write_state(path, state):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".acp-session-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = -1
            json.dump(state, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        dir_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


class Conversation:
    """Serialize one explicitly named conversation and pin it to one binding."""

    def __init__(self, root, conversation_id, seat, action, author, source, binding):
        if not isinstance(conversation_id, str) or not ALIAS_RE.fullmatch(conversation_id):
            raise StoreError("conversation_id_invalid")
        self.root = Path(os.path.abspath(os.fspath(root)))
        self.scope_digest = _digest([conversation_id, seat, action, author])
        self.binding_digest = _digest([source, binding])
        self.session_root = self.root / "acp-conversations"
        self.workspace_root = self.session_root / "workspaces"
        self.state_path = self.session_root / (self.scope_digest + ".json")
        self.lock_path = self.session_root / (self.scope_digest + ".lock")
        self.lock_fd = None
        self.state = None
        self.session_id = None
        self.workspace_name = None
        self.cwd = None

    def __enter__(self):
        try:
            try:
                resolved_root = self.root.resolve(strict=False)
            except (OSError, RuntimeError, ValueError) as exc:
                raise StoreError("conversation_storage_unsafe") from exc
            if resolved_root != self.root:
                raise StoreError("conversation_storage_unsafe")
            self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
            _safe_root(self.root)
            self.session_root.mkdir(parents=True, mode=0o700, exist_ok=True)
            _private_directory(self.session_root)
            self.workspace_root.mkdir(mode=0o700, exist_ok=True)
            _private_directory(self.workspace_root)
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
            self.lock_fd = os.open(self.lock_path, flags, 0o600)
            lock_stat = os.fstat(self.lock_fd)
            if (not stat.S_ISREG(lock_stat.st_mode) or lock_stat.st_uid != os.getuid()
                    or lock_stat.st_mode & 0o077 or lock_stat.st_nlink != 1):
                raise StoreError("conversation_lock_unsafe")
            try:
                fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StoreError("conversation_busy") from exc
            self.state = _read_state(self.state_path, self.scope_digest)
            if self.state is None:
                self.workspace_name = self.scope_digest + "." + secrets.token_hex(16)
                self.cwd = self.workspace_root / self.workspace_name
                self.cwd.mkdir(mode=0o700)
            else:
                if self.state["bindingDigest"] != self.binding_digest:
                    raise StoreError("conversation_binding_changed")
                self.session_id = _safe_session_id(self.state["sessionId"])
                self.workspace_name = self.state["workspace"]
                self.cwd = self.workspace_root / self.workspace_name
                _private_directory(self.cwd)
            _private_directory(self.cwd)
            return self
        except BaseException:
            self._release()
            raise

    def persist(self, session_id):
        session_id = _safe_session_id(session_id)
        if self.state is not None and self.state["sessionId"] != session_id:
            raise StoreError("conversation_session_changed")
        state = {"version": 1, "scopeDigest": self.scope_digest,
                 "bindingDigest": self.binding_digest, "sessionId": session_id,
                 "workspace": self.workspace_name}
        _write_state(self.state_path, state)
        self.state = state
        self.session_id = session_id

    def _release(self):
        if self.lock_fd is not None:
            try:
                fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self.lock_fd)
                self.lock_fd = None

    def __exit__(self, exc_type, exc, tb):
        self._release()
        return False
