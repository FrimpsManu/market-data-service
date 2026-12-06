"""Redis cache for the hot read paths (latest price, latest moving average).

Reads are cache-aside with a TTL; consumers also write through after each
committed insert, so the cache is usually fresh before anyone asks. Redis
errors fail open: the API falls back to Postgres instead of returning 500.
"""
import json
import logging
from datetime import datetime

from app.core.config import CACHE_TTL_SECONDS, REDIS_URL

logger = logging.getLogger(__name__)

_client = None


def get_redis():
    global _client
    if _client is None:
        import redis

        _client = redis.Redis.from_url(
            REDIS_URL, decode_responses=True, socket_timeout=0.25, socket_connect_timeout=0.25
        )
    return _client


def latest_price_key(symbol: str) -> str:
    return f"price:latest:{symbol.upper()}"


def latest_average_key(symbol: str) -> str:
    return f"avg:latest:{symbol.upper()}"


def cache_get(client, key: str) -> dict | None:
    try:
        raw = client.get(key)
    except Exception as exc:
        logger.warning("redis get failed for %s: %s", key, exc)
        return None
    return json.loads(raw) if raw else None


def cache_set(client, key: str, value: dict, ttl: int = CACHE_TTL_SECONDS) -> None:
    try:
        client.set(key, json.dumps(value), ex=ttl)
    except Exception as exc:
        logger.warning("redis set failed for %s: %s", key, exc)


def write_through_if_newer(client, key: str, value: dict, ttl: int = CACHE_TTL_SECONDS) -> bool:
    """Update the cached 'latest' value only if this one is newer.

    Two consumer groups can finish out of order, so a late, older write must
    not overwrite a newer cached value.
    """
    current = cache_get(client, key)
    if current and datetime.fromisoformat(current["timestamp"]) >= datetime.fromisoformat(
        value["timestamp"]
    ):
        return False
    cache_set(client, key, value, ttl)
    return True
