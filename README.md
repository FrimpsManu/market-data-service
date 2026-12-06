# market-data-service

[![CI](https://github.com/FrimpsManu/market-data-service/actions/workflows/ci.yml/badge.svg)](https://github.com/FrimpsManu/market-data-service/actions/workflows/ci.yml)

An event-driven market data pipeline. It polls stock prices, streams them through Kafka, stores them in PostgreSQL, maintains a rolling moving average per symbol, and serves both through a Redis-cached REST API.

Built with Python, FastAPI, Celery, Kafka, PostgreSQL, Redis and Docker Compose.

## Quickstart

Requires Docker with Compose.

```bash
git clone https://github.com/FrimpsManu/market-data-service.git
cd market-data-service
cp .env.example .env
docker compose up --build
```

Then start a polling job and read the results:

```bash
curl -X POST localhost:8000/prices/poll \
     -H 'Content-Type: application/json' \
     -d '{"symbols": ["AAPL", "MSFT"]}'
# {"job_id": "3f1c...", "status": "started", ...}

curl localhost:8000/prices/status/3f1c...
curl 'localhost:8000/prices/latest?symbol=AAPL'
curl 'localhost:8000/averages/latest?symbol=AAPL'
```

Interactive API docs are served at `http://localhost:8000/docs`.

## How it works

```mermaid
flowchart LR
    Client -->|POST /prices/poll| API[FastAPI]
    API -->|enqueue job| Broker[(Redis)]
    Broker --> Worker[Celery worker]
    Worker -->|fetch| Provider[yfinance]
    Worker -->|publish, keyed by symbol| Topic[[Kafka: market.prices]]
    Topic --> Raw[price-consumers]
    Topic --> MA[ma-consumers]
    Raw --> DB[(PostgreSQL)]
    MA --> DB
    Raw -.->|write-through| Cache[(Redis cache)]
    MA -.->|write-through| Cache
    Raw -->|invalid events| DLQ[[Kafka: market.prices.dlq]]
    MA -->|invalid events| DLQ
    Client -->|GET /prices/latest| API
    API -->|cache-aside| Cache
    API --> DB
```

1. `POST /prices/poll` validates the request and enqueues a Celery job.
2. The worker fetches each symbol's latest price and publishes it to `market.prices`, keyed by symbol.
3. Two independent consumer groups read the topic:
   - `price-consumers` stores every price in the `prices` table.
   - `ma-consumers` updates a rolling average per symbol and stores it in `symbol_averages`.
4. Both consumers update Redis after each committed write, so reads usually hit the cache.

## Guarantees

| Concern | How it is handled |
|---|---|
| Ordering | Messages are keyed by symbol, so each symbol's prices stay on one partition and are read in order. The producer uses `acks="all"` with one in-flight request, so retries cannot reorder events. |
| Delivery | At least once. Consumers run with auto-commit off. Each poll batch is written in one transaction, and offsets are committed only after it commits. A crash mid-batch means the whole batch is redelivered; a failed batch rolls back completely. |
| Duplicates | Each table has a unique `(symbol, timestamp)` constraint, and inserts use `ON CONFLICT DO NOTHING`. Redelivered messages are no-ops. |
| Bad messages | Events that fail to decode or validate are published to `market.prices.dlq` with their partition and offset, so one bad message cannot block a partition. |
| Moving-average correctness | The window is kept in memory from the event stream, not re-read from Postgres, which would race with the price consumer. Replayed and out-of-order events are ignored. After a restart, each symbol's window is rebuilt from stored prices older than the incoming event. |
| Cache freshness | Write-through updates only replace the cached value with a newer one, so a late event cannot roll the cache backwards. Cached reads also expire after a TTL. |
| Partial failures | A polling job publishes every symbol it can. If nothing could be published, the job retries with exponential backoff and jitter. Late acknowledgement returns the job to the queue if a worker dies. |
| Redis outage | Reads fall back to Postgres and `/health` reports `degraded`. Only a database outage returns `503`. |

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Status of Postgres and Redis |
| `POST` | `/prices/poll` | Start a polling job. Body: `{"symbols": [...], "provider": "yfinance"}` |
| `GET` | `/prices/status/{job_id}` | Job status and per-symbol results |
| `GET` | `/prices/latest?symbol=` | Latest price. Sets `X-Cache: HIT` or `MISS` |
| `GET` | `/prices?symbol=&limit=` | Recent prices, newest first (`limit` up to 500) |
| `GET` | `/averages/latest?symbol=` | Latest moving average. Sets `X-Cache` |

Symbols are case-insensitive and de-duplicated. A poll request accepts up to 50 symbols.

## Services

| Service | Purpose |
|---|---|
| `api` | FastAPI application on port 8000 |
| `worker` | Celery worker that runs polling jobs |
| `raw_price_consumer` | Kafka consumer group `price-consumers` |
| `moving_average_consumer` | Kafka consumer group `ma-consumers` |
| `kafka`, `zookeeper` | Event log |
| `postgres` | System of record |
| `redis` | Celery broker and result backend (db 0) and read cache (db 1) |

## Configuration

All settings are environment variables, read from `.env` when present.

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | built from `POSTGRES_*` | Full database URL; overrides the variables below |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `postgres`, `password`, `market_data` | Database credentials |
| `POSTGRES_HOST`, `POSTGRES_PORT` | `localhost`, `5432` | Database location |
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` | Kafka brokers |
| `PRICE_TOPIC` | `market.prices` | Topic for price events |
| `DLQ_TOPIC` | `market.prices.dlq` | Dead-letter topic |
| `REDIS_URL` | `redis://localhost:6379/1` | Read cache |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | `redis://redis:6379/0` | Celery |
| `CACHE_TTL_SECONDS` | `30` | TTL for cached reads |
| `MOVING_AVERAGE_WINDOW` | `5` | Prices per moving average |
| `MAX_SYMBOLS_PER_POLL` | `50` | Request limit for `/prices/poll` |

## Benchmarks

`bench/benchmark.py` drives the same handlers the Kafka consumers call, against real PostgreSQL and Redis. Results from three runs on a 2-vCPU Intel Xeon (2.1 GHz) with PostgreSQL 16 and Redis 7 on the same host:

| Measurement | Result |
|---|---|
| Ingest, one transaction per event | 282 to 299 events/sec |
| Ingest, one transaction per Kafka poll batch (500 events) | 837 to 924 events/sec, about 3.1x faster |
| Redelivered duplicates (500 of 5,500 events) | All dropped: 5,000 rows stored |
| `GET /prices/latest`, cache miss | p50 5.2 to 5.6 ms, p99 8.5 to 9.8 ms |
| `GET /prices/latest`, cache hit | p50 3.4 to 3.6 ms, p99 5.6 to 6.1 ms |
| Cache hit rate, 2,000 Zipf-distributed reads over 100 symbols | 95% |

Read latencies include the in-process ASGI test client, so they measure relative cost rather than network latency. To reproduce:

```bash
DATABASE_URL=postgresql://postgres@localhost/market_data REDIS_URL=redis://localhost:6379/1 \
  python -m bench.benchmark
```

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
pytest
```

The test suite needs no running services. SQLite stands in for PostgreSQL, `fakeredis` for Redis, and a recording fake for the Kafka client. It covers the event schema, producer keying, job retries and partial failures, duplicate-safe inserts, commit-after-write, the dead-letter queue, the moving-average window (including replays and restarts), cache behavior and the API. CI runs lint and tests on every push and pull request.

## Project layout

```
app/
  api/routes.py           HTTP endpoints
  consumers/runner.py     Consume loop: decode, handle, dead-letter, commit
  consumers/handlers.py   Per-event database writes and cache updates
  core/                   Configuration and database setup
  models/                 SQLAlchemy tables
  schemas/                Request, response and event schemas
  services/               Producer, providers, cache, processing, consumer entrypoints
  tasks.py                Celery polling task
bench/benchmark.py        Ingest and read benchmarks against real Postgres and Redis
tests/                    Test suite
worker.py                 Celery application
main.py                   FastAPI application
```

## Limitations

- Tables are created at startup with `create_all`. Schema changes need a migration tool such as Alembic.
- The test suite uses a fake Kafka client. The full pipeline against a real broker is exercised only through Docker Compose.
- `yfinance` is an unofficial data source and is rate limited. Adding a provider means implementing `fetch(symbol)` in `app/services/providers.py`.
- The Compose setup is a single-node development environment, not a production deployment.
