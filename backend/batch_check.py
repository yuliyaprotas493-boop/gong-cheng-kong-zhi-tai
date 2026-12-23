"""channel_tasks / goal_contract / issue_event 共用 Rust 批量判定。
复用仅限纯判定。默认首次仍走 CLI，10 秒内后续复用私有管道。
CONSOLE_CORE_STREAM=0 禁用复用，自定义二进制默认保留 CLI。
BATCH_RUST_CHECK=0 仍回滚逐条。协议与语义故障均不自动重试。
"""
import atexit
import json
import os
import select
import struct
import subprocess
import threading
import time

MAX_BATCH_CASES = 512


class BatchUnavailable(Exception):
    """信封/通道故障：整批拒绝，调用方按本面模式 fail-closed 收敛。"""


def batch_disabled():
    """批量回滚开关动态读 env（免重启）；BATCH_RUST_CHECK=0 时
    各面逐条单 spawn（性能降级明标，判定等价由矩阵守，与
    *_RUST_CHECK=0 纯 Python 非等价回滚区分）。"""
    return os.environ.get("BATCH_RUST_CHECK", "").strip() == "0"


def subprocess_env():
    """子进程最小 env：纯判定不需要任何 env，只留 PATH。

    父进程密钥类键（CONSOLE_EVENT_SECRET/LINEAR_EVENT_SECRET
    等）一律不继承传 Rust（stdin/事实同样不传 secret）。
    """
    path = os.environ.get("PATH")
    return {"PATH": path} if path else {}


def validate_entries(entries, allowed_checks):
    """编程错误先行拒绝（批量/回滚两路共用同一口径）：空批或超
    上限、未知 check、case 非 dict 均抛 BatchUnavailable，
    不 spawn。case 非 dict 用 batch.rs 条目层文案
    malformed_case: 条目 case 须为对象。未知 check 先于 case
    形状扫（保留加速Rust11 优先序）。生产工厂恒返回 dict，
    此档为编程错误 fail-closed，不造绿不落盘。"""
    if not entries or len(entries) > MAX_BATCH_CASES:
        raise BatchUnavailable(
            f"batch_size_out_of_range: {len(entries)}")
    for check, _case in entries:
        if check not in allowed_checks:
            raise BatchUnavailable(f"unknown_batch_check: {check}")
    for _check, case in entries:
        if not isinstance(case, dict):
            raise BatchUnavailable("malformed_case: 条目 case 须为对象")


def validate_result(result, error_types):
    """逐条 result 形状校验；形状错整批拒绝（假结果不部分采信）。
    error_types 为本面允许的语义异常类型名集合。"""
    if not isinstance(result, dict):
        raise BatchUnavailable(f"malformed_result: {str(result)[:200]}")
    status = result.get("status")
    if status == "ok":
        if "value" not in result:
            raise BatchUnavailable(
                f"malformed_result: {str(result)[:200]}")
    elif status == "error":
        if (not isinstance(result.get("errorType"), str)
                or result["errorType"] not in error_types
                or not isinstance(result.get("error"), str)):
            raise BatchUnavailable(
                f"malformed_result: {str(result)[:200]}")
    elif status == "malformed":
        if not isinstance(result.get("error"), str):
            raise BatchUnavailable(
                f"malformed_result: {str(result)[:200]}")
    else:
        raise BatchUnavailable(f"malformed_result: {str(result)[:200]}")
    return result


def _encode_batch(entries):
    payload = {"cases": [{"check": check, "case": case}
                         for check, case in entries]}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _results(doc, returncode, entries, error_types):
    if (returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != len(entries)):
        raise BatchUnavailable(f"rc={returncode}: {str(doc)[:200]}")
    return [validate_result(r, error_types) for r in doc["results"]]


# Pipe framing shared with core-rust/src/transport.rs. No endpoint, command
# selector, credentials, or retry. Only explicit batch checks pass.
_HEADER = struct.Struct("!4sQI")
_VERSION = b"CC01"
_MAX_FRAME = 8 * 1024 * 1024
_IDLE_SEC = 10
# Exact-wire reuse only for pure normalization and schema checks. Never
# retain task, approval, permission, quota, budget or subscription decisions.
# Both key and value are bounded. Caller-side guards still run on every use.
_REUSABLE = {
    "model-resources": {"option_values", "find_option", "confirm"},
    "org": {"validate_bindings", "reconcile"},
    "resource-config": {"pool_config"},
}


def _reusable(entries, data):
    if len(entries) != 1 or len(data) > 8192:
        return False
    check, case = entries[0]
    kind = case.get("kind") if isinstance(case, dict) else None
    return isinstance(kind, str) and kind in _REUSABLE.get(check, ())


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise BatchUnavailable("duplicate_stream_field")
    return value


def _invalid_number(_value):
    raise BatchUnavailable("invalid_stream_number")


def _ready(fd, event, deadline):
    poll = select.poll()
    poll.register(fd, event)
    left = deadline - time.monotonic()
    if left <= 0 or not poll.poll(left * 1000):
        raise TimeoutError


def _write(fd, data, deadline):
    view = memoryview(data)
    while view:
        if time.monotonic() >= deadline:
            raise TimeoutError
        try:
            count = os.write(fd, view)
        except BlockingIOError:
            _ready(fd, select.POLLOUT, deadline)
            continue
        if not count:
            raise BatchUnavailable("stream_write_closed")
        view = view[count:]


def _response(fd, sequence, deadline):
    # Usually both header and body are ready together. There is only one
    # request in flight. Any trailing byte belongs to an unsolicited reply.
    _ready(fd, select.POLLIN, deadline)
    data = bytearray()
    end = None
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError
        try:
            chunk = os.read(fd, 65536)
        except BlockingIOError:
            _ready(fd, select.POLLIN, deadline)
            continue
        if not chunk:
            raise BatchUnavailable("stream_eof")
        data.extend(chunk)
        if end is None and len(data) >= _HEADER.size:
            version, seq, size = _HEADER.unpack_from(data)
            if version != _VERSION or seq != sequence or not 0 < size <= _MAX_FRAME:
                raise BatchUnavailable("invalid_stream_header")
            end = _HEADER.size + size
        if end is not None and len(data) >= end:
            if len(data) != end:
                raise BatchUnavailable("unexpected_stream_data")
            del data[:_HEADER.size]
            return json.loads(data.decode("utf-8"), object_pairs_hook=_object,
                              parse_constant=_invalid_number)


class _BatchStream:
    """One in-flight request per host. The caller owns the pipe until all
    results validate. A cold CLI call needs neither a worker nor a timer.
    CONSOLE_CORE_STREAM=1 requires the stream even for a custom binary.
    =0 uses legacy CLI. BATCH_RUST_CHECK=0 keeps its single-check path.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.identity = None
        self.last = 0
        self.reaper = None
        self.normalized = {}

    def after_fork(self):
        # Never signal or reap the parent's worker. Discard duplicate pipe
        # ends so a surviving fork cannot mask EOF when its parent exits.
        if self.proc is not None:
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc.returncode = 0
        self.__init__()

    def close(self):
        with self.lock:
            self._stop()

    def _stop(self):
        self.normalized.clear()
        proc, self.proc = self.proc, None
        self.identity = None
        if proc is not None:
            proc.stdin.close()
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def _expire(self):
        while True:
            with self.lock:
                left = self.last + _IDLE_SEC - time.monotonic()
                if self.proc is None or left <= 0:
                    self._stop()
                    self.reaper = None
                    return
            time.sleep(left)

    def _start(self, path):
        self.proc = subprocess.Popen(
            [str(path), "batch-stream", "--stdin"], bufsize=0,
            env=subprocess_env(), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.sequence = 0
        os.set_blocking(self.proc.stdin.fileno(), False)
        os.set_blocking(self.proc.stdout.fileno(), False)
        if self.reaper is None:
            thread = threading.Thread(target=self._expire, daemon=True,
                                      name="console-core-idle")
            thread.start()
            self.reaper = thread

    def _exchange(self, data, deadline):
        self.sequence += 1
        fd = self.proc.stdin.fileno()
        header = _HEADER.pack(_VERSION, self.sequence, len(data))
        if len(data) <= 65536:
            _write(fd, header + data, deadline)
        else:
            _write(fd, header, deadline)
            _write(fd, data, deadline)
        return _response(self.proc.stdout.fileno(), self.sequence, deadline)

    def request(self, path, entries, error_types, timeout):
        mode = os.environ.get("CONSOLE_CORE_STREAM", "").strip()
        if mode not in ("", "0", "1"):
            raise BatchUnavailable("invalid_stream_mode")
        if (mode == "0" or batch_disabled() or
                (not mode and os.environ.get("CONSOLE_CORE_BIN", "").strip())):
            # Retire an idle worker on explicit rollback. In-flight requests
            # keep their pipe until completion and are covered by idle expiry.
            if self.proc is not None and self.lock.acquire(blocking=False):
                try:
                    self._stop()
                finally:
                    self.lock.release()
            return None
        if os.name != "posix" or not hasattr(select, "poll"):
            if mode:
                raise BatchUnavailable("stream_unsupported")
            return None  # Windows anonymous pipes use the legacy CLI.
        deadline = time.monotonic() + timeout
        if not self.lock.acquire(timeout=timeout):
            raise BatchUnavailable(f"stream_queue_timeout_{timeout}s")
        try:
            stat = path.stat()
            identity = (path.absolute(), stat.st_dev, stat.st_ino,
                        stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            now = time.monotonic()
            if self.identity != identity or now - self.last >= _IDLE_SEC:
                self._stop()
                self.identity = identity
                self.last = now
                if not mode:
                    return None
            data = _encode_batch(entries).encode("utf-8")
            if len(data) > _MAX_FRAME:
                raise BatchUnavailable("stream_request_too_large")
            if self.proc is None:
                self._start(path)
            reusable = _reusable(entries, data)
            saved = self.normalized.get(data) if reusable else None
            if saved is None:
                doc = self._exchange(data, deadline)
                results = _results(doc, 0, entries, error_types)
                if reusable and results[0]["status"] == "ok":
                    wire = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
                    if len(wire) <= 8192:
                        if len(self.normalized) >= 64:
                            self.normalized.pop(next(iter(self.normalized)))
                        self.normalized[data] = wire
            else:
                results = _results(json.loads(saved), 0, entries, error_types)
            if self.proc.poll() is not None:
                raise BatchUnavailable("stream_exited")
            self.last = time.monotonic()
            return results
        except BaseException as exc:
            self._stop()
            if isinstance(exc, TimeoutError):
                raise BatchUnavailable(f"stream_timeout_{timeout}s") from exc
            if isinstance(exc, (OSError, ValueError, RuntimeError)):
                raise BatchUnavailable(f"stream_error: {type(exc).__name__}") from exc
            raise
        finally:
            self.lock.release()


_stream = _BatchStream()
atexit.register(_stream.close)
if hasattr(os, "register_at_fork"):
    os.register_at_fork(before=lambda: _stream.lock.acquire(),
                        after_in_parent=lambda: _stream.lock.release(),
                        after_in_child=_stream.after_fork)


def stream_single(bin_path, check, case, error_types, timeout_sec=2):
    """Return None only when CLI was selected before any pipe I/O.
    An invalid or lost response is never replayed, even on the CLI.
    """
    results = _stream.request(bin_path, [(check, case)], error_types, timeout_sec)
    if results is None:
        return None
    result = results[0]
    if result["status"] == "malformed":
        raise BatchUnavailable(f"malformed_result: {result['error'][:200]}")
    return result


def run_batch(bin_path, entries, allowed_checks, error_types,
              timeout_sec):
    """批量判定：entries=[(check, case)]，返回等长同序
    results（逐条形状已校验）。信封/通道故障抛 BatchUnavailable
    整批拒绝；逐条 malformed 原样返回由调用方按序收敛。"""
    validate_entries(entries, allowed_checks)
    if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
        raise BatchUnavailable(
            f"binary_missing_or_not_executable: {bin_path}")
    results = _stream.request(bin_path, entries, error_types, timeout_sec)
    if results is not None:
        return results
    try:
        proc = subprocess.run(
            [str(bin_path), "batch-check", "--stdin"],
            input=_encode_batch(entries),
            capture_output=True, text=True, timeout=timeout_sec,
            env=subprocess_env())
    except subprocess.TimeoutExpired:
        raise BatchUnavailable(f"timeout_{timeout_sec}s")
    except UnicodeDecodeError as exc:
        raise BatchUnavailable(f"malformed_output: invalid_utf8: {exc}")
    except (OSError, UnicodeEncodeError) as exc:
        raise BatchUnavailable(f"spawn_error: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise BatchUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    return _results(doc, proc.returncode, entries, error_types)
