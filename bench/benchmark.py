"""Benchmark the consumer write path and the cached read path.

Runs against real PostgreSQL and Redis (no Kafka needed: it drives the same
handlers the consumers call for each message).

    DATABASE_URL=postgresql://... REDIS_URL=redis://... python -m bench.benchmark

Measures:
  1. Ingest: events/sec through the price and moving-average handlers
     (insert + commit + cache write), one transaction per event vs one per
     Kafka poll batch, including redelivered duplicates absorbed.
  2. Reads: GET /prices/latest latency, cache HIT vs MISS, p50/p99.
  3. Cache hit rate for a Zipf-like read workload over many symbols.
"""
import random
import statistics
import time
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.consumers.handlers import make_average_handler, make_price_handler
from app.core.database import Base, SessionLocal, engine
from app.models.price import Price
from app.schemas.events import PriceEvent
from app.services.cache import get_redis, latest_price_key
from app.services.processing import MovingAverageWindow
from main import app

SYMBOLS = [f"SYM{i:03d}" for i in range(100)]
EVENTS_PER_SYMBOL = 50
DUPLICATE_RATE = 0.10
READS = 2000


def pct(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * p / 100))]


def bench_ingest(cache, batch_size):
    t0 = datetime(2026, 1, 5, 14, 30)
    events = [
        PriceEvent(symbol=s, value=100 + random.random(), timestamp=t0 + timedelta(seconds=i))
        for i in range(EVENTS_PER_SYMBOL)
        for s in SYMBOLS
    ]
    # Simulate redelivery after consumer crashes.
    events += random.sample(events, int(len(events) * DUPLICATE_RATE))
    random.shuffle(events)
    events.sort(key=lambda e: (e.timestamp))  # per-symbol order, as Kafka keys guarantee

    prices = make_price_handler(SessionLocal, cache)
    averages = make_average_handler(SessionLocal, cache, MovingAverageWindow(5))
    start = time.perf_counter()
    for i in range(0, len(events), batch_size):
        batch = events[i : i + batch_size]
        prices(batch)
        averages(batch)
    elapsed = time.perf_counter() - start

    s = SessionLocal()
    rows = s.query(Price).count()
    s.close()
    return {
        "events": len(events),
        "unique": len(SYMBOLS) * EVENTS_PER_SYMBOL,
        "rows": rows,
        "events_per_sec": len(events) / elapsed,
    }


def bench_reads(client, cache):
    hit, miss = [], []
    for i in range(READS):
        sym = SYMBOLS[i % len(SYMBOLS)]
        cache.delete(latest_price_key(sym))
        t = time.perf_counter()
        r = client.get(f"/prices/latest?symbol={sym}")
        miss.append((time.perf_counter() - t) * 1000)
        assert r.headers["X-Cache"] == "MISS"
        t = time.perf_counter()
        r = client.get(f"/prices/latest?symbol={sym}")
        hit.append((time.perf_counter() - t) * 1000)
        assert r.headers["X-Cache"] == "HIT"
    return {
        "miss_p50_ms": statistics.median(miss),
        "miss_p99_ms": pct(miss, 99),
        "hit_p50_ms": statistics.median(hit),
        "hit_p99_ms": pct(hit, 99),
    }


def bench_hit_rate(client, cache):
    cache.flushdb()
    weights = [1 / (rank + 1) for rank in range(len(SYMBOLS))]  # Zipf-like popularity
    hits = 0
    for _ in range(READS):
        sym = random.choices(SYMBOLS, weights)[0]
        if client.get(f"/prices/latest?symbol={sym}").headers["X-Cache"] == "HIT":
            hits += 1
    return {"hit_rate": hits / READS}


def main():
    cache = get_redis()
    results = {}
    for batch_size in (1, 500):  # 500 = kafka-python's default max_poll_records
        random.seed(7)
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        cache.flushdb()
        results[batch_size] = bench_ingest(cache, batch_size)
    with TestClient(app) as client:
        reads = bench_reads(client, cache)
        hit_rate = bench_hit_rate(client, cache)

    for size, r in results.items():
        print(f"Ingest, {size:>3} event(s) per transaction: {r['events']} events "
              f"({r['events'] - r['unique']} duplicates) -> {r['rows']} rows, "
              f"{r['events_per_sec']:.0f} events/sec")
    print(f"Batching speedup: {results[500]['events_per_sec'] / results[1]['events_per_sec']:.1f}x")
    print(f"Reads /prices/latest: MISS p50 {reads['miss_p50_ms']:.2f} ms, "
          f"p99 {reads['miss_p99_ms']:.2f} ms | HIT p50 {reads['hit_p50_ms']:.2f} ms, "
          f"p99 {reads['hit_p99_ms']:.2f} ms")
    print(f"Cache hit rate (Zipf reads over {len(SYMBOLS)} symbols, "
          f"{READS} reads): {hit_rate['hit_rate']:.1%}")


if __name__ == "__main__":
    main()
