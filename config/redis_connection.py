"""Redis-Verbindung, die bei einem Ausfall schnell aufgibt statt Webworker zu blockieren."""
import time

from redis.connection import Connection
from redis.exceptions import ConnectionError, RedisError


class FailFastConnection(Connection):
    """Nach einem fehlgeschlagenen Aufbau scheitern weitere Versuche kurz ohne Netzwerkzugriff.

    Eine Seite greift vielfach auf den Cache zu. Socket-Timeouts allein reichen nicht: Ist der
    Redis-Container gestoppt, hängt jeder Versuch schon in der Namensauflösung, und dafür gibt
    es kein Timeout. Die Aufrufer behandeln den Fehler wie bisher (configuration/cache.py,
    users/rate_limits.py). Die Pause gilt je Prozess und ist kurz, damit der Cache nach einem
    Neustart von Redis gleich wieder genutzt wird.
    """
    RETRY_AFTER_SECONDS = 15
    _blocked_until = 0.0

    def connect(self):
        if self._sock:
            return
        if time.monotonic() < FailFastConnection._blocked_until:
            raise ConnectionError('Redis nicht erreichbar; nächster Verbindungsversuch in Kürze.')
        try:
            super().connect()
        except RedisError:
            FailFastConnection._blocked_until = time.monotonic() + self.RETRY_AFTER_SECONDS
            raise
