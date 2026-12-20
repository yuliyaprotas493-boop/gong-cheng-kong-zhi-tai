"""Private, bounded context messages for explicitly opted-in terminal programs.

The payload is data, never shell/PTY input. A host menu may poll read_request()
and answer the exact sequence with write_reply().

判定单源 Rust（加速Rust32 工部施工待刑部独立审，本地未推
云端）：validate_text 上下文文本校验判定唯一来源
console-core context-text-check --stdin kind context_text
（backend/core-rust/src/context_text.rs）。本模块只提取
布尔/钳制数值事实并保 oracle 短路顺序（isStr→nonEmpty→
utf8Ok→byteSize→hasControl，短路未取事实标 null 且 Rust
校验一致性；byteSize 钳制 min(字节长,16385)，合法域内即
真实字节长、域外映射 16385 仍超限故钳制等价，超大文本
原文不入 stdin）：文本原文/路径、密钥不入 stdin，env 仅
PATH；session 校验、私有目录/文件读写与 packet 校验留
Python 明标未迁。原判定留 validate_text_python 作
oracle/回滚（CONTEXT_TEXT_RUST_CHECK=0 纯 Python 降级非
等价明标，只许限时应急）；二进制缺失/超时/畸形/假
verdict 全事实 expected 严格比对拒绝时 fail-closed：
raise ValueError('context text required')，绝不放行，记
LAST_CONTEXT_TEXT_RUST_ERROR，不造绿。
"""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

MAX_TEXT_BYTES = 16 * 1024
SESSION_RE = re.compile(r"[0-9a-f]{32}\Z")


def validate_text_python(value):
    if not isinstance(value, str) or not value:
        raise ValueError("context text required")
    try:
        raw = value.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise ValueError("invalid UTF-8 context") from exc
    if len(raw) > MAX_TEXT_BYTES:
        raise ValueError("context text too large")
    if any((ord(char) < 32 and char not in "\n\t") or ord(char) == 127
           for char in value):
        raise ValueError("control characters are not allowed")
    return len(raw)


# ---- Rust 单判定薄壳（validate_text）----
LAST_CONTEXT_TEXT_RUST_ERROR = None
_CONTEXT_TEXT_RUST_TIMEOUT_SEC = 5
_CONTEXT_TEXT_MESSAGES = {
    "required": "context text required",
    "invalid_utf8": "invalid UTF-8 context",
    "too_large": "context text too large",
    "control": "control characters are not allowed",
}


class _ContextTextRustUnavailable(Exception):
    pass


def _context_text_rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("CONTEXT_TEXT_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parent.parent / "core-rust"
            / "target" / "release" / "console-core")


def _context_text_canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _context_text_expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    if not (case["isStr"] and case["nonEmpty"] is True):
        code, size = "required", None
    elif case["utf8Ok"] is not True:
        code, size = "invalid_utf8", None
    elif case["byteSize"] is None or case["byteSize"] > MAX_TEXT_BYTES:
        code, size = "too_large", None
    elif case["hasControl"] is True:
        code, size = "control", None
    else:
        code, size = "ok", case["byteSize"]
    return _context_text_canon({"code": code, "size": size})


def _context_text_judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛不可用异常。"""
    global LAST_CONTEXT_TEXT_RUST_ERROR
    try:
        expected = _context_text_expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _ContextTextRustUnavailable(
            "binary_missing_or_not_executable")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _ContextTextRustUnavailable(
            f"encode_error: {type(exc).__name__}")
    try:
        proc = subprocess.run(
            [str(binp), "context-text-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_CONTEXT_TEXT_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _ContextTextRustUnavailable(
            f"timeout_{_CONTEXT_TEXT_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _ContextTextRustUnavailable(
            f"spawn_error: {type(exc).__name__}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _ContextTextRustUnavailable(
            "malformed_output: stdout 不是 JSON")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _ContextTextRustUnavailable(
            f"malformed_result: rc={proc.returncode}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _ContextTextRustUnavailable(
            "malformed_result: verdict contradicts facts")
    LAST_CONTEXT_TEXT_RUST_ERROR = None
    return json.loads(verdict)


def validate_text(value):
    """上下文文本校验判定唯一来源 Rust context-text-check
    kind context_text；Rust 不可用 fail-closed：raise
    ValueError('context text required')，绝不放行，记
    LAST_CONTEXT_TEXT_RUST_ERROR。事实提取保 oracle 短路
    顺序（isStr→nonEmpty→utf8Ok→钳制 byteSize→
    hasControl）；文本原文不入 stdin。"""
    if _context_text_rust_disabled():
        return validate_text_python(value)
    global LAST_CONTEXT_TEXT_RUST_ERROR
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
            byte_size = min(len(raw), MAX_TEXT_BYTES + 1)
            if byte_size <= MAX_TEXT_BYTES:
                has_control = any(
                    (ord(char) < 32 and char not in "\n\t")
                    or ord(char) == 127 for char in value)
    case = {"kind": "context_text", "isStr": is_str,
            "nonEmpty": non_empty, "utf8Ok": utf8_ok,
            "byteSize": byte_size, "hasControl": has_control}
    try:
        verdict = _context_text_judge(case)
    except _ContextTextRustUnavailable as exc:
        LAST_CONTEXT_TEXT_RUST_ERROR = str(exc)
        raise ValueError("context text required") from None
    if verdict["code"] != "ok":
        raise ValueError(_CONTEXT_TEXT_MESSAGES[verdict["code"]])
    return verdict["size"]


def _session_id(value):
    if not isinstance(value, str) or not SESSION_RE.fullmatch(value):
        raise ValueError("invalid terminal context session")
    return value


def _private_parent(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("absolute private context path required")
    parent = path.parent
    st = parent.lstat()
    if (stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o077
            or parent.resolve(strict=True) != parent):
        raise ValueError("private context directory required")
    return path


def _read_json(path, max_bytes=MAX_TEXT_BYTES + 4096):
    path = _private_parent(path)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o077
            or st.st_nlink != 1 or st.st_size > max_bytes):
        raise ValueError("unsafe context file")
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0))
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid()
                or opened.st_mode & 0o077 or opened.st_nlink != 1
                or opened.st_size > max_bytes):
            raise ValueError("unsafe context file")
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            fd = -1
            return json.load(stream)
    finally:
        if fd >= 0:
            os.close(fd)


def _atomic_json(path, value):
    path = _private_parent(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".context-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = -1
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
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


def write_request(inbox_path, session_id, sequence, text):
    session_id = _session_id(session_id)
    if type(sequence) is not int or sequence < 1:
        raise ValueError("invalid context sequence")
    size = validate_text(text)
    packet = {"version": 1, "sessionId": session_id,
              "sequence": sequence, "text": text}
    _atomic_json(inbox_path, packet)
    return size


def _valid_packet(packet, session_id, *, reply=False):
    if not isinstance(packet, dict):
        raise ValueError("invalid context packet")
    expected = ({"version", "sessionId", "sequence", "text"}
                if not reply else {"version", "sessionId", "sequence", "text"})
    if set(packet) != expected or packet.get("version") != 1:
        raise ValueError("invalid context packet")
    if packet.get("sessionId") != session_id or type(packet.get("sequence")) is not int or packet["sequence"] < 1:
        raise ValueError("context session mismatch")
    validate_text(packet.get("text"))
    return packet


def read_request():
    """Return the latest request packet, or None when no request is pending.

    The host program should remember the last handled sequence; reading does not
    consume or delete the message, so transient restarts cannot silently lose it.
    """
    session_id = _session_id(os.environ.get("ORCA_TERMINAL_CONTEXT_SESSION"))
    path = os.environ.get("ORCA_TERMINAL_CONTEXT_INBOX")
    if not path:
        raise ValueError("terminal context inbox is unavailable")
    packet = _read_json(path)
    return None if packet is None else _valid_packet(packet, session_id)


def write_reply(sequence, text):
    """Write one bounded reply, bound to the current request sequence."""
    session_id = _session_id(os.environ.get("ORCA_TERMINAL_CONTEXT_SESSION"))
    inbox = os.environ.get("ORCA_TERMINAL_CONTEXT_INBOX")
    outbox = os.environ.get("ORCA_TERMINAL_CONTEXT_OUTBOX")
    if not inbox or not outbox:
        raise ValueError("terminal context channel is unavailable")
    request = _read_json(inbox)
    request = None if request is None else _valid_packet(request, session_id)
    if request is None or type(sequence) is not int or request["sequence"] != sequence:
        raise ValueError("stale context request")
    size = validate_text(text)
    _atomic_json(outbox, {"version": 1, "sessionId": session_id,
                          "sequence": sequence, "text": text})
    return size


def read_reply(inbox_path, outbox_path, session_id, sequence):
    """Read a reply only when it matches the current session/request."""
    session_id = _session_id(session_id)
    if type(sequence) is not int or sequence < 1:
        return None
    request = _read_json(inbox_path)
    reply = _read_json(outbox_path)
    if request is None or reply is None:
        return None
    request = _valid_packet(request, session_id)
    reply = _valid_packet(reply, session_id, reply=True)
    if request["sequence"] != sequence or reply["sequence"] != sequence:
        return None
    return {"sequence": sequence, "text": reply["text"]}
