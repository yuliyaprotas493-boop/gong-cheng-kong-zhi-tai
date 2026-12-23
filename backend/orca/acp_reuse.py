"""Bounded opt-in ACP transport reuse; never reuse a task session."""
import atexit
import contextlib
from functools import cache
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time


@cache
def _warn_close():
    logging.getLogger(__name__).warning("ACP cleanup failed; discarded connection")


def close_discarded(t):
    """Cleanup must never replace a prompt outcome or mask the original error."""
    try:
        t.close()
    except Exception:
        _warn_close()


class Transport:
    def __init__(self, client, directory):
        self.client, self.directory = client, directory
        self.init = None
        self.sessions = set()
        self.uses = 0
        self.idle_since = 0

    def alive(self):
        done = getattr(self.client, '_reader_done', None)
        return (self.client.p.poll() is None and (done is None or not done.is_set()) and
                not getattr(self.client, 'cancel_requested', False) and
                not getattr(self.client, '_reader_error', None))

    def park(self):
        # No previous task body, ledger callback or session is needed to
        # establish the next fresh session on an opted-in transport.
        client = self.client
        client.bound_session_id = ''
        client.cancel_check = None
        client.config_guard = None
        client.text_parts.clear()
        client.updates.clear()
        if hasattr(client, 'stderr_tail'):
            client.stderr_tail = []

    def close(self):
        try:
            self.client.close()
        finally:
            self.directory.cleanup()


class Lease:
    def __init__(self, transport):
        object.__setattr__(self, 'transport', transport)
        object.__setattr__(self, 'clean', False)
        client = transport.client
        client.bound_session_id = ''  # Ignore late updates before the next session/new.
        client.config_guard = None
        client.config_violation = False
        client.permission_requests = 0
        client.text_parts.clear()
        client.updates.clear()

    def __getattr__(self, key):
        return getattr(self.transport.client, key)

    def __setattr__(self, key, value):
        setattr(self.transport.client, key, value)

    def call(self, method, params, timeout):
        t = self.transport
        if method == 'initialize' and t.init is not None:
            old_params, response = t.init
            if old_params != json.dumps(params, sort_keys=True):
                raise ValueError('ACP initialization changed')
            return json.loads(response)
        if method == 'session/prompt':
            t.client.text_parts.clear()
            if t.client.permission_requests or t.client.config_violation:
                raise ValueError('ACP session not clean')
        reply = t.client.call(method, params, timeout)
        result = reply.get('result') if isinstance(reply, dict) and not reply.get('error') else None
        if method == 'initialize' and isinstance(result, dict) and result.get('protocolVersion') == 1:
            t.init = (json.dumps(params, sort_keys=True), json.dumps(reply))
        if method == 'session/new' and isinstance(result, dict):
            sid = result.get('sessionId')
            if not isinstance(sid, str) or not sid or sid in t.sessions:
                raise ValueError('ACP session identity not fresh')
            t.sessions.add(sid)
            t.client.bound_session_id = sid
        return reply

    def mark_reusable(self):
        if (self.transport.init and not self.permission_requests and
                not self.config_violation and
                not getattr(self.transport.client, '_reader_error', None)):
            object.__setattr__(self, 'clean', True)


class TransportPool:
    def __init__(self, *, capacity=4, max_uses=4, ttl=60, clock=time.monotonic):
        self.capacity, self.max_uses, self.ttl, self.clock = capacity, max_uses, ttl, clock
        self.idle = {}
        self.lock = threading.Condition()
        self._retirer = None
        self._generation = 0

    def _retire(self):
        # Only the idle dictionary is shared. Never close a leased transport
        # or wait for a process exit while holding the pool lock.
        try:
            while True:
                with self.lock:
                    if not self.idle:
                        self._retirer = None
                        return
                    key = min(self.idle, key=lambda k: self.idle[k].idle_since)
                    left = self.ttl - (self.clock() - self.idle[key].idle_since)
                    if left > 0:
                        self.lock.wait(left)
                        continue
                    expired = self.idle.pop(key)
                self.dispose(expired)
        finally:
            with self.lock:
                if self._retirer is threading.current_thread():
                    self._retirer = None
                    orphaned, self.idle = self.idle, {}
                else:
                    orphaned = {}
            for t in orphaned.values():
                self.dispose(t)

    def _return(self, key, transport, generation):
        with self.lock:
            if generation != self._generation or self.capacity <= 0 or self.ttl <= 0:
                return [transport]
            if self._retirer is None:
                thread = threading.Thread(target=self._retire, name="acp-idle", daemon=True)
                try:
                    thread.start()
                except (RuntimeError, MemoryError):
                    return [transport]
                self._retirer = thread
            old = self.idle.pop(key, None)
            evicted = self.idle.pop(next(iter(self.idle))) if len(self.idle) >= self.capacity else None
            self.idle[key] = transport
            self.lock.notify_all()
            return [item for item in (old, evicted) if item is not None]

    dispose = staticmethod(close_discarded)

    @contextlib.contextmanager
    def lease(self, key, source, factory, directory_root=None):
        discarded = []
        with self.lock:
            for k, t in list(self.idle.items()):
                if self.clock() - t.idle_since >= self.ttl or not t.alive():
                    discarded.append(self.idle.pop(k))
            t = self.idle.pop(key, None)
            generation = self._generation
            self.lock.notify_all()
        for old in discarded:
            self.dispose(old)
        if t is None:
            directory = tempfile.TemporaryDirectory(dir=directory_root, prefix='console-acp-transport-')
            try:
                t = Transport(factory(source, directory.name), directory)
            except BaseException:
                directory.cleanup()
                raise
        lease = None
        try:
            lease = Lease(t)
            with tempfile.TemporaryDirectory(dir=directory_root, prefix='console-acp-text-') as cwd:
                yield lease, cwd
        except BaseException:
            self.dispose(t)
            raise
        else:
            t.uses += 1
            if not lease.clean or t.uses >= self.max_uses or not t.alive():
                self.dispose(t)
                return
            try:
                t.park()
                t.idle_since = self.clock()
                discarded = self._return(key, t, generation)
            except Exception:
                self.dispose(t)
                return
            for item in discarded:
                self.dispose(item)

    def close(self):
        with self.lock:
            self._generation += 1
            idle, self.idle = self.idle, {}
            self.lock.notify_all()
        for t in idle.values():
            self.dispose(t)


def reuse_key(root, source, binding, *, seat, action, author, effort, enabled, temporary):
    """Explicit adapter opt-in, stable resource/role scope, no temporary agents."""
    if not enabled or temporary is not None or source.get('funding') != 'free':
        return None
    adapters = {v.strip() for v in os.environ.get('CONSOLE_ACP_REUSE_ADAPTERS', '').split(',') if v.strip()}
    if source.get('adapter') not in adapters:
        return None
    return json.dumps([str(Path(root).resolve()), source, binding, seat, action, author, effort],
                      ensure_ascii=False, sort_keys=True)


POOL = TransportPool()
atexit.register(POOL.close)


@contextlib.contextmanager
def connect(source, factory, *, key=None, directory_root=None, working_directory=None):
    if working_directory is not None:
        if key is not None:
            raise ValueError('persistent session cannot use pooled transport')
        cwd = Path(working_directory).resolve(strict=True)
        if not cwd.is_dir():
            raise ValueError('persistent session working directory is not a directory')
        client = factory(source, str(cwd))
        try:
            yield client, str(cwd)
        finally:
            close_discarded(client)
        return
    if key is not None:
        with POOL.lease(key, source, factory, directory_root) as pair:
            yield pair
    else:
        with tempfile.TemporaryDirectory(dir=directory_root, prefix='console-acp-text-') as cwd:
            client = factory(source, cwd)
            try:
                yield client, cwd
            finally:
                close_discarded(client)
