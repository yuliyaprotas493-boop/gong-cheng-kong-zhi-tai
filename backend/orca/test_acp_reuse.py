import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from acp_reuse import TransportPool, connect, reuse_key


class Fake:
    def __init__(self):
        self.p = SimpleNamespace(poll=lambda: None if not self.closed else 0)
        self.closed = False
        self.text_parts = []
        self.updates = []
        self.calls = []
        self.n = 0

    def call(self, method, params, timeout):
        self.calls.append(method)
        if method == 'initialize':
            return {'result': {'protocolVersion': 1}}
        if method == 'session/new':
            self.n += 1
            return {'result': {'sessionId': 'sid-' + str(self.n)}}
        if method == 'session/prompt':
            self.text_parts.append('new output')
            return {'result': {'stopReason': 'end_turn'}}

    def close(self):
        self.closed = True


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.pool = TransportPool(clock=lambda: self.now)
        self.addCleanup(self.pool.close)
        self.clients = []

    def factory(self, source, cwd):
        self.assertTrue(Path(cwd).is_dir())
        c = Fake()
        self.clients.append(c)
        return c

    def run_call(self, key='seat-a', clean=True):
        with self.pool.lease(key, {}, self.factory) as (c, cwd):
            c.call('initialize', {'version': 1}, 30)
            sid = c.call('session/new', {'cwd': cwd}, 30)['result']['sessionId']
            c.text_parts.append('old output')
            c.call('session/prompt', {'sessionId': sid}, 30)
            self.assertEqual(c.text_parts, ['new output'])
            if clean:
                c.mark_reusable()
        self.assertFalse(Path(cwd).exists())
        return sid

    def test_reuses_transport_not_session(self):
        self.assertNotEqual(self.run_call(), self.run_call())
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(self.clients[0].calls.count('initialize'), 1)
        self.assertEqual(self.clients[0].calls.count('session/new'), 2)

    def test_different_keys_isolated(self):
        self.run_call('a'); self.run_call('b')
        self.assertEqual(len(self.clients), 2)

    def test_unclean_connection_closed(self):
        self.run_call(clean=False)
        self.assertTrue(self.clients[0].closed)
        self.run_call()
        self.assertEqual(len(self.clients), 2)

    def test_expired_transport_closed(self):
        self.run_call(); self.now = 61; self.run_call()
        self.assertTrue(self.clients[0].closed)
        self.assertEqual(len(self.clients), 2)

    def test_max_use_bound(self):
        for _ in range(4): self.run_call()
        self.assertTrue(self.clients[0].closed)
        self.run_call()
        self.assertEqual(len(self.clients), 2)

    def test_duplicate_session_identity_rejected(self):
        self.run_call()
        self.clients[0].n = 0
        with self.assertRaises(ValueError): self.run_call()
        self.assertTrue(self.clients[0].closed)

    def test_permission_request_prevents_reuse(self):
        with self.pool.lease('a', {}, self.factory) as (c, cwd):
            c.call('initialize', {'version': 1}, 30)
            c.call('session/new', {'cwd': cwd}, 30)
            c.permission_requests = 1
            c.mark_reusable()
        self.assertTrue(self.clients[0].closed)

    def test_stream_limit_error_prevents_reuse(self):
        with self.pool.lease('a', {}, self.factory) as (c, cwd):
            c.call('initialize', {'version': 1}, 30)
            c.call('session/new', {'cwd': cwd}, 30)
            c._reader_error = 'ACP response queue exceeded limit'
            c.mark_reusable()
        self.assertTrue(self.clients[0].closed)

    def test_active_leases_never_share_client(self):
        with self.pool.lease('a', {}, self.factory) as (a, _):
            with self.pool.lease('a', {}, self.factory) as (b, _):
                self.assertIsNot(a.transport.client, b.transport.client)

    def test_default_connection_closes(self):
        with connect({}, self.factory) as (c, cwd):
            self.assertFalse(c.closed)
        self.assertTrue(c.closed)
        self.assertFalse(Path(cwd).exists())

    def test_initialize_change_rejected(self):
        self.run_call()
        with self.assertRaises(ValueError):
            with self.pool.lease('seat-a', {}, self.factory) as (c, _):
                c.call('initialize', {'version': 2}, 30)
        self.assertTrue(self.clients[0].closed)

    def test_opt_in_scope_and_funding(self):
        source = {'adapter': 'opencode', 'funding': 'free'}
        def key(**kw):
            return reuse_key('/tmp', source, {'model': 'm'}, **{**dict(seat='a', action='research', author=None, effort='min', enabled=True, temporary=None), **kw})
        with patch.dict('os.environ', {}, clear=True):
            self.assertIsNone(key())
            with patch.dict('os.environ', {'CONSOLE_ACP_REUSE_ADAPTERS': 'opencode'}):
                self.assertIsNotNone(key())
                self.assertNotEqual(key(), key(seat='b'))
                self.assertIsNone(key(enabled=False))
                self.assertIsNone(key(temporary={}))
                source['funding'] = 'subscription'
                self.assertIsNone(key())

    def test_failed_lease_disposes_client(self):
        with self.assertRaises(RuntimeError):
            with self.pool.lease('a', {}, self.factory) as (c, _):
                raise RuntimeError('transport failure')
        self.assertTrue(self.clients[0].closed)


if __name__ == '__main__': unittest.main()
