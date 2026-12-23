"""Drain local ACP stdout and stderr with one short-lived POSIX selector.

Queue admission and decoding are per client. No JSON parsing, disk I/O,
blocking writes or callbacks into the task ledger run on the reader.
"""
import codecs
import io
import os
import queue
import selectors
import sys
import threading
import time


# The hub holds _lock in both cases. Count backpressure in memory only:
# even a one-off log write could block readers for unrelated clients.
_backpressure = {"eof_event_only": 0, "wake_coalesced": 0}


class FrameQueue(queue.Queue):
    """Bound both small bursts and in-memory text, including wide Unicode."""
    def __init__(self, messages, max_bytes):
        super().__init__(maxsize=messages)
        self.max_bytes = max_bytes
        self.pending_bytes = 0

    # Queue calls both hooks under its own mutex. Only strings and EOF
    # enter the queue, never JSON objects or arbitrary callbacks.
    def _put(self, value):
        size = sys.getsizeof(value) if value is not None else 0
        if size + self.pending_bytes > self.max_bytes:
            raise queue.Full
        super()._put(value)
        self.pending_bytes += size

    def _get(self):
        value = super()._get()
        if value is not None:
            self.pending_bytes -= sys.getsizeof(value)
        return value


class _Pipe:
    def __init__(self, client, stream, limit, *, error=False):
        self.client, self.fd = client, stream.fileno()
        self.error, self.limit = error, limit
        decoder = codecs.getincrementaldecoder(stream.encoding)
        self.decoder = io.IncrementalNewlineDecoder(
            decoder(errors="replace" if error else stream.errors), translate=True)
        self.partial = io.StringIO()

    def _line(self):
        value = self.partial.getvalue()
        self.partial = io.StringIO()
        if self.error:
            self.client.stderr_tail = self.client.stderr_tail[-7:] + [value[:self.limit].rstrip()]
        else:
            self.client.q.put_nowait(value)

    def feed(self, raw, *, final=False):
        # Same newline and character boundaries as text-mode readline,
        # including UTF-8 and CRLF split across any number of kernel reads.
        text = self.decoder.decode(raw, final)
        start = 0
        while start < len(text):
            newline = text.find("\n", start)
            end = len(text) if newline == -1 else newline + 1
            remaining = self.limit + 1 - self.partial.tell()
            end = min(end, start + remaining)
            self.partial.write(text[start:end])
            if self.partial.tell() > self.limit:
                if not self.error:
                    raise OverflowError
                self._line()
            elif end == newline + 1:
                self._line()
            start = end
        if final and self.partial.tell():
            self._line()

    def read(self):
        # One bounded quantum, even when a client continuously emits stderr.
        try:
            block = os.read(self.fd, 16384)
            self.feed(block, final=not block)
            return bool(block)
        except BlockingIOError:
            return True
        except OverflowError:
            self.fail("ACP JSON-RPC frame exceeded limit")
        except queue.Full:
            self.fail("ACP response queue exceeded limit")
        except Exception:
            self.fail()
        return False

    def fail(self, reason="ACP stdout reader failed"):
        if not self.error:
            self.client._reader_error = reason

    def done(self):
        if not self.error:
            self.client._reader_done.set()
            try:
                self.client.q.put_nowait(None)
            except queue.Full:
                # The reader checks _reader_done after the queue drains.
                _backpressure["eof_event_only"] += 1


_lock = threading.Lock()
_current = None


class _Hub:
    def __init__(self):
        self.pipes = {}
        self.thread = threading.Thread(target=self._run, name="acp-pipes", daemon=True)
        self.selector = selectors.DefaultSelector()
        self.wake = ()
        try:
            self.wake = os.pipe()
            for fd in self.wake:
                os.set_blocking(fd, False)
            self.selector.register(self.wake[0], selectors.EVENT_READ)
        except BaseException:
            self._destroy()
            raise

    def _destroy(self):
        self.selector.close()
        for fd in self.wake:
            os.close(fd)

    def _notify(self):
        try:
            os.write(self.wake[1], b"+")
        except BlockingIOError:
            # A wake is already pending. Retrying here could deadlock.
            _backpressure["wake_coalesced"] += 1

    def _drop(self, pipe):
        if self.pipes.get(pipe.fd) is not pipe:
            return
        del self.pipes[pipe.fd]
        self.selector.unregister(pipe.fd)
        pipe.done()

    def _run(self):
        global _current
        try:
            while True:
                # Only select waits outside the mutex. detach() must be able
                # to unregister and close descriptors without stale reads.
                for key, _ in self.selector.select():
                    with _lock:
                        pipe = key.data
                        if pipe is None:
                            os.read(key.fd, 65536)
                        elif self.pipes.get(key.fd) is pipe and not pipe.read():
                            self._drop(pipe)
                with _lock:
                    if not self.pipes:
                        _current = None
                        return
        finally:
            with _lock:
                if _current is self:
                    _current = None
                for pipe in self.pipes.values():
                    pipe.fail()
                    pipe.done()
                self.pipes.clear()
                self._destroy()

    def register(self, pair):
        for pipe in pair:
            os.set_blocking(pipe.fd, False)
            self.selector.register(pipe.fd, selectors.EVENT_READ, pipe)
            self.pipes[pipe.fd] = pipe
        self._notify()

    def remove(self, pair):
        for pipe in pair:
            self._drop(pipe)
        if not self.pipes and _current is self:
            self._notify()


def attach(client, frame_limit, stderr_limit):
    global _current
    os.set_blocking(client.p.stdin.fileno(), False)
    pair = (_Pipe(client, client.p.stdout, frame_limit),
            _Pipe(client, client.p.stderr, stderr_limit, error=True))
    with _lock:
        fresh = _current is None
        hub = _Hub() if fresh else _current
        try:
            hub.register(pair)
            if fresh:
                hub.thread.start()
                _current = hub
        except BaseException:
            hub.remove(pair)
            if fresh:
                hub._destroy()
            raise
    return hub, pair


def detach(registration):
    hub, pair = registration
    with _lock:
        hub.remove(pair)


def _reset():
    # A fork inherits descriptors but no reader thread. Never modify the
    # parent's underlying epoll instance with unregister in the child.
    global _lock, _current
    _lock = threading.Lock()
    if _current is not None:
        _current._destroy()
        _current = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset)


def threaded(client, frame_limit, stderr_limit, degraded):
    """Compatibility path for platforms without selectable anonymous pipes."""
    def read():
        try:
            while line := client.p.stdout.readline(frame_limit + 1):
                if len(line) > frame_limit:
                    client._reader_error = "ACP JSON-RPC frame exceeded limit"
                    break
                client.q.put_nowait(line)
        except queue.Full:
            client._reader_error = "ACP response queue exceeded limit"
        except Exception:
            client._reader_error = "ACP stdout reader failed"
        finally:
            client._reader_done.set()
            try:
                client.q.put_nowait(None)
            except queue.Full as exc:
                degraded("acp_client._reader:210", exc)

    def errors():
        try:
            while line := client.p.stderr.readline(stderr_limit + 1):
                client.stderr_tail = client.stderr_tail[-7:] + [line[:stderr_limit].rstrip()]
        except Exception as exc:
            degraded("acp_client._err_reader:221", exc)

    threading.Thread(target=read, daemon=True).start()
    threading.Thread(target=errors, daemon=True).start()


def send(client, line, deadline, prompt):
    """Write on the calling lane, with a deadline even if a peer stops reading.

    A partial request cannot safely be followed by another JSON-RPC frame.
    Poison and terminate that transport. A submitted intent stays uncertain.
    """
    if deadline is None:
        deadline = time.monotonic() + 1
    buf = memoryview(line.encode("utf-8"))
    fd = client.p.stdin.fileno()
    poller = None
    try:
        while buf:
            if client._reader_done.is_set():
                raise BrokenPipeError("ACP response stream closed")
            if time.monotonic() >= deadline:
                raise TimeoutError("ACP write deadline")
            try:
                written = os.write(fd, buf)
            except BlockingIOError:
                if poller is None:
                    poller = selectors.DefaultSelector()
                    poller.register(fd, selectors.EVENT_WRITE)
                if prompt and client._cancelled():
                    client.cancel_requested = True
                    client.cancel_phase = "in_flight"
                    client.cancel_error = "send_failed"
                    raise InterruptedError("ACP write cancelled")
                if client._reader_error:
                    raise BrokenPipeError("ACP reader unavailable")
                poller.select(min(.2, max(0, deadline - time.monotonic())))
                continue
            if written <= 0:
                raise BrokenPipeError("ACP peer stopped reading")
            buf = buf[written:]
    except BaseException:
        client._reader_error = client._reader_error or "ACP request write failed"
        if client.p.poll() is None:
            client.p.terminate()
        raise
    finally:
        if poller is not None:
            poller.close()
