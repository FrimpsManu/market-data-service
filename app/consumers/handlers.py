"""Handlers that turn a batch of PriceEvents into committed DB rows plus cache updates.

Each Kafka poll batch is written in one transaction. The consume loop commits
offsets only after that transaction commits, so batching keeps at-least-once
delivery while replacing one database round-trip per event with one per batch.
"""
import logging
from typing import Iterable

from app.schemas.events import PriceEvent
from app.services.cache import latest_average_key, latest_price_key, write_through_if_newer
from app.services.processing import MovingAverageWindow, store_average, store_price

logger = logging.getLogger(__name__)


def make_price_handler(session_factory, cache):
    def handle(events: Iterable[PriceEvent]):
        events = list(events)
        db = session_factory()
        try:
            inserted = [e for e in events if store_price(db, e)]
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        if len(inserted) < len(events):
            logger.info("ignored %d duplicate price events", len(events) - len(inserted))
        for e in inserted:
            write_through_if_newer(
                cache,
                latest_price_key(e.symbol),
                {
                    "symbol": e.symbol,
                    "value": e.value,
                    "timestamp": e.timestamp.replace(tzinfo=None).isoformat(),
                    "provider": e.provider,
                },
            )

    return handle


def make_average_handler(session_factory, cache, window: MovingAverageWindow):
    def handle(events: Iterable[PriceEvent]):
        db = session_factory()
        written = []
        # Snapshot so a failed transaction doesn't leave the in-memory window ahead of the DB.
        snapshot = window.snapshot()
        try:
            for e in events:
                average = window.add(e, db)
                if average is None:
                    continue  # replayed/out-of-order event, already counted
                ts = e.timestamp.replace(tzinfo=None)
                store_average(db, e.symbol, average, window.size, ts)
                written.append((e.symbol, average, ts))
            db.commit()
        except Exception:
            db.rollback()
            window.restore(snapshot)
            raise
        finally:
            db.close()
        for symbol, average, ts in written:
            write_through_if_newer(
                cache,
                latest_average_key(symbol),
                {
                    "symbol": symbol,
                    "moving_average": average,
                    "window": window.size,
                    "timestamp": ts.isoformat(),
                },
            )

    return handle
