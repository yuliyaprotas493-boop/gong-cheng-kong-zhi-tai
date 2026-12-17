"""Private, bounded context messages for explicitly opted-in terminal programs.

The payload is data, never shell/PTY input. A host menu may poll read_request()
and answer the exact sequence with write_reply().
"""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

MAX_TEXT_BYTES = 16 * 1024
SESSION_RE = re.compile(r"[0-9a-f]{32}\Z")


def validate_text(value):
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
