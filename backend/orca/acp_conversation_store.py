"""Private local mapping for explicitly opted-in ACP conversation resume.

Only opaque provider session IDs and scope fingerprints are stored; prompts and
conversation transcripts remain with the provider and are never written here.

判定单源 Rust（加速Rust33 工部施工待刑部独立审，本地未推
云端）：_safe_session_id 会话标识校验判定唯一来源
console-core session-id-check --stdin kind session_id
（backend/core-rust/src/session_id.rs）。本模块只提取
布尔/钳制数值事实并保 oracle 短路顺序（isStr→nonEmpty→
utf8Ok→byteSize→hasControl，短路未取事实标 null 且 Rust
校验一致性；byteSize 钳制 min(字节长,513)，合法域内即
真实字节长、域外映射 513 仍超限故钳制等价，超长标识
原文不入 stdin）：标识原文/路径、密钥不入 stdin，env 仅
PATH；私有目录/文件读写、状态校验与 Conversation 锁
逻辑留 Python 明标未迁。原判定留 _safe_session_id_python
作 oracle/回滚（SESSION_ID_RUST_CHECK=0 纯 Python 降级
非等价明标，只许限时应急）；二进制缺失/超时/畸形/假
verdict 全事实 expected 严格比对拒绝时 fail-closed：
raise StoreError('session_id_invalid')，绝不放行，记
LAST_SESSION_ID_RUST_ERROR，不造绿。
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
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


def _safe_session_id_python(value):
    if not isinstance(value, str) or not value:
        raise StoreError("session_id_invalid")
    try:
        raw = value.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise StoreError("session_id_invalid") from exc
    if len(raw) > SESSION_ID_MAX_BYTES or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise StoreError("session_id_invalid")
    return value


# ---- Rust 单判定薄壳（_safe_session_id）----
LAST_SESSION_ID_RUST_ERROR = None
_SESSION_ID_RUST_TIMEOUT_SEC = 5


class _SessionIdRustUnavailable(Exception):
    pass


def _session_id_rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("SESSION_ID_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parent.parent / "core-rust"
            / "target" / "release" / "console-core")


def _session_id_canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _session_id_expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    if not (case["isStr"] and case["nonEmpty"] is True):
        code, size = "required", None
    elif case["utf8Ok"] is not True:
        code, size = "invalid_utf8", None
    elif case["byteSize"] is None or case["byteSize"] > SESSION_ID_MAX_BYTES:
        code, size = "too_large", None
    elif case["hasControl"] is True:
        code, size = "control", None
    else:
        code, size = "ok", case["byteSize"]
    return _session_id_canon({"code": code, "size": size})


def _session_id_judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛不可用异常。"""
    global LAST_SESSION_ID_RUST_ERROR
    try:
        expected = _session_id_expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _SessionIdRustUnavailable(
            "binary_missing_or_not_executable")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _SessionIdRustUnavailable(
            f"encode_error: {type(exc).__name__}")
    try:
        proc = subprocess.run(
            [str(binp), "session-id-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_SESSION_ID_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _SessionIdRustUnavailable(
            f"timeout_{_SESSION_ID_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _SessionIdRustUnavailable(
            f"spawn_error: {type(exc).__name__}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _SessionIdRustUnavailable(
            "malformed_output: stdout 不是 JSON")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _SessionIdRustUnavailable(
            f"malformed_result: rc={proc.returncode}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _SessionIdRustUnavailable(
            "malformed_result: verdict contradicts facts")
    LAST_SESSION_ID_RUST_ERROR = None
    return json.loads(verdict)


def _safe_session_id(value):
    """会话标识校验判定唯一来源 Rust session-id-check
    kind session_id；Rust 不可用 fail-closed：raise
    StoreError('session_id_invalid')，绝不放行，记
    LAST_SESSION_ID_RUST_ERROR。事实提取保 oracle 短路
    顺序（isStr→nonEmpty→utf8Ok→钳制 byteSize→
    hasControl；oracle 超限 or 短路不扫控制字符）；
    标识原文不入 stdin，ok 时返回原 value。"""
    if _session_id_rust_disabled():
        return _safe_session_id_python(value)
    global LAST_SESSION_ID_RUST_ERROR
    is_str = isinstance(value, str)
    non_empty = bool(value) if is_str else None
    utf8_ok = None
    byte_size = None
    has_control = None
    if is_str and non_empty:
        try:
            raw = value.encode("utf-8", "strict")
        except UnicodeError:
            utf8_ok = False
        else:
            utf8_ok = True
            byte_size = min(len(raw), SESSION_ID_MAX_BYTES + 1)
            if byte_size <= SESSION_ID_MAX_BYTES:
                has_control = any(ord(ch) < 32 or ord(ch) == 127
                                  for ch in value)
    case = {"kind": "session_id", "isStr": is_str,
            "nonEmpty": non_empty, "utf8Ok": utf8_ok,
            "byteSize": byte_size, "hasControl": has_control}
    try:
        verdict = _session_id_judge(case)
    except _SessionIdRustUnavailable as exc:
        LAST_SESSION_ID_RUST_ERROR = str(exc)
        raise StoreError("session_id_invalid") from None
    if verdict["code"] != "ok":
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
