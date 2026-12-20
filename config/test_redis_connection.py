"""Ein Redis-Ausfall darf Webworker nicht blockieren (Go-Live-Test 12/2026)."""
import socket
from unittest import mock

from django.core.cache.backends.redis import RedisCache
from django.test import SimpleTestCase
from redis.connection import Connection
from redis.exceptions import ConnectionError

from config.redis_connection import FailFastConnection


class FailFastConnectionTests(SimpleTestCase):
    def setUp(self):
        self.reset()
        self.addCleanup(self.reset)

    def reset(self):
        FailFastConnection._blocked_until = 0.0

    def cache(self, location):
        return RedisCache(location, {'OPTIONS': {
            'connection_class': FailFastConnection, 'socket_connect_timeout': 0.2, 'socket_timeout': 0.2}})

    def test_only_one_attempt_per_outage_then_retry_after_pause(self):
        cache = self.cache('redis://redis.invalid:6379/1')
        with mock.patch.object(Connection, '_connect', side_effect=socket.gaierror(-2, 'unknown')) as connect:
            for _ in range(10):
                with self.assertRaises(ConnectionError):
                    cache.get('key')
            self.assertEqual(connect.call_count, 1)
            FailFastConnection._blocked_until = 0.0  # Pause abgelaufen
            with self.assertRaises(ConnectionError):
                cache.get('key')
            self.assertEqual(connect.call_count, 2)

    def test_hanging_server_is_abandoned_after_the_timeout(self):
        # Nimmt Verbindungen an, antwortet aber nie (wie ein eingefrorener Redis-Prozess).
        with socket.create_server(('127.0.0.1', 0)) as server:
            cache = self.cache(f'redis://127.0.0.1:{server.getsockname()[1]}/1')
            with mock.patch.object(Connection, '_connect', autospec=True, side_effect=Connection._connect) as connect:
                for _ in range(5):
                    with self.assertRaises(Exception):
                        cache.get('key')
                self.assertEqual(connect.call_count, 1)
