"""Handlers that turn one PriceEvent into committed DB rows plus a cache update."""
import logging

from app.services.cache import (
    latest_average_key,
    latest_price_key,
    write_through_if_newer,
)
from app.services.processing import MovingAverageWindow, store_average, store_price

logger = logging.getLogger(__name__)


def make_price_handler(session_factory, cache):
    def handle(event):
        db = session_factory()
        try:
            inserted = store_price(db, event)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        if inserted:
            write_through_if_newer(
                cache,
                latest_price_key(event.symbol),
                {
                    "symbol": event.symbol,
                    "value": event.value,
                    "timestamp": event.timestamp.replace(tzinfo=None).isoformat(),
                    "provider": event.provider,
                },
            )
        else:
            logger.info("duplicate price for %s at %s ignored", event.symbol, event.timestamp)

    return handle


def make_average_handler(session_factory, cache, window: MovingAverageWindow):
    def handle(event):
        db = session_factory()
        try:
            average = window.add(event, db)
            if average is None:
                return  # replayed/out-of-order event, already counted
            ts = event.timestamp.replace(tzinfo=None)
            store_average(db, event.symbol, average, window.size, ts)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        write_through_if_newer(
            cache,
            latest_average_key(event.symbol),
            {
                "symbol": event.symbol,
                "moving_average": average,
                "window": window.size,
                "timestamp": ts.isoformat(),
            },
        )

    return handle
