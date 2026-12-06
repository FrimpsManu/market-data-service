"""Kafka producer for price events.

Messages are keyed by symbol, so every event for a symbol lands on the same
partition and consumers see each symbol's prices in order. acks="all" plus
retries with a single in-flight request means a broker hiccup is retried
without reordering events.
"""
import json
import threading
from typing import Any

from app.core.config import KAFKA_BOOTSTRAP_SERVERS, PRICE_TOPIC
from app.schemas.events import PriceEvent


class PriceProducer:
    def __init__(self, producer: Any, topic: str = PRICE_TOPIC):
        self._producer = producer
        self.topic = topic

    @classmethod
    def from_config(cls) -> "PriceProducer":
        from kafka import KafkaProducer

        producer = KafkaProducer(
            bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS,
            acks="all",
            retries=5,
            max_in_flight_requests_per_connection=1,
            linger_ms=5,
            key_serializer=lambda k: k.encode("utf-8"),
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
        )
        return cls(producer)

    def publish(self, event: PriceEvent):
        """Send one event; returns the client's future so callers can wait on it."""
        return self._producer.send(self.topic, key=event.symbol, value=event.to_message())

    def send_raw(self, topic: str, value: dict, key: str | None = None):
        return self._producer.send(topic, key=key, value=value)

    def flush(self, timeout: float = 10.0) -> None:
        self._producer.flush(timeout=timeout)


_lock = threading.Lock()
_instance: PriceProducer | None = None


def get_producer() -> PriceProducer:
    """Process-wide producer, created on first use (Kafka clients are thread-safe)."""
    global _instance
    with _lock:
        if _instance is None:
            _instance = PriceProducer.from_config()
        return _instance
