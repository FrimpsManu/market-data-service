"""Shared consume loop with at-least-once delivery and a dead-letter queue.

Offsets are committed only after a batch's database writes commit. If the
process dies mid-batch, Kafka redelivers those messages, and the idempotent
inserts turn the repeats into no-ops. Messages that can't be decoded or fail
validation go to the DLQ topic instead of blocking the partition.
"""
import logging
import signal
import threading
from typing import Callable, Iterable

from app.core.config import DLQ_TOPIC
from app.schemas.events import InvalidEvent, PriceEvent, decode_event

logger = logging.getLogger(__name__)


def process_batch(
    messages: Iterable,
    handle: Callable[[list[PriceEvent]], None],
    dead_letter: Callable[[dict], None],
) -> dict:
    """Decode one poll batch and hand the valid events to `handle` in one call.

    Handler exceptions (e.g. the database is down) propagate, so the caller
    skips the offset commit and the batch is redelivered.
    """
    stats = {"handled": 0, "dead_lettered": 0}
    events = []
    for msg in messages:
        try:
            events.append(decode_event(msg.value))
        except InvalidEvent as exc:
            dead_letter(
                {
                    "error": str(exc),
                    "topic": getattr(msg, "topic", None),
                    "partition": getattr(msg, "partition", None),
                    "offset": getattr(msg, "offset", None),
                    "raw": msg.value.decode("utf-8", "replace")
                    if isinstance(msg.value, (bytes, bytearray))
                    else str(msg.value),
                }
            )
            stats["dead_lettered"] += 1
    if events:
        handle(events)
        stats["handled"] = len(events)
    return stats


def install_shutdown_handler(stop: threading.Event) -> None:
    def _stop(signum, _frame):
        logger.info("signal %s received; finishing current batch", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)


def run(consumer, handle, producer, stop: threading.Event | None = None, poll_ms: int = 1000):
    """Poll -> handle -> commit until stopped. The consumer must have auto-commit off."""
    stop = stop or threading.Event()

    def dead_letter(payload: dict) -> None:
        producer.send_raw(DLQ_TOPIC, payload)

    try:
        while not stop.is_set():
            batches = consumer.poll(timeout_ms=poll_ms)
            if not batches:
                continue
            for _partition, messages in batches.items():
                stats = process_batch(messages, handle, dead_letter)
                logger.info("batch done: %s", stats)
            producer.flush()
            consumer.commit()  # only after every write in the batch committed
    finally:
        consumer.close()
