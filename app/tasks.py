"""Celery tasks: poll a price provider and publish each price to Kafka."""
import logging

from app.services.kafka_producer import PriceProducer, get_producer
from app.services.providers import PriceProvider, get_provider
from worker import celery_app

logger = logging.getLogger(__name__)


class PollError(Exception):
    """Nothing could be published; Celery retries the task with backoff."""


def poll_symbols(symbols: list[str], provider: PriceProvider, producer: PriceProducer) -> dict:
    """Fetch and publish each symbol. One bad symbol doesn't fail the batch."""
    published, failed = [], {}
    futures = []
    for symbol in symbols:
        try:
            event = provider.fetch(symbol)
            futures.append((symbol, producer.publish(event)))
        except Exception as exc:  # provider or serialization error for this symbol only
            failed[symbol] = str(exc)
            logger.warning("poll failed for %s: %s", symbol, exc)

    producer.flush()
    for symbol, future in futures:
        try:
            if hasattr(future, "get"):
                future.get(timeout=10)  # surfaces broker errors after retries are exhausted
            published.append(symbol)
        except Exception as exc:
            failed[symbol] = f"publish failed: {exc}"

    if symbols and not published:
        raise PollError(f"no prices published; errors: {failed}")
    return {"published": published, "failed": failed}


@celery_app.task(
    name="poll_and_store_prices",
    bind=True,
    autoretry_for=(PollError,),
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=5,
)
def poll_and_store_prices(self, symbols: list[str], provider: str = "yfinance") -> dict:
    return poll_symbols(symbols, get_provider(provider), get_producer())
