# 📈 Market Data Microservice

An event-driven service that polls market prices, streams them through **Kafka**, persists them in **PostgreSQL**, maintains per-symbol moving averages, and serves both over a **Redis**-cached **FastAPI** REST API. Polling runs as **Celery** jobs; everything runs in **Docker Compose**.

## Architecture

```mermaid
flowchart LR
    C[Client] -->|POST /prices/poll| API[FastAPI]
    API -->|send_task| R[(Redis<br/>Celery broker)]
    R --> W[Celery worker<br/>poll_and_store_prices]
    W -->|fetch| P[Price provider<br/>yfinance]
    W -->|keyed by symbol| K{{Kafka<br/>market.prices}}
    K --> RC[price-consumers<br/>raw prices]
    K --> MC[ma-consumers<br/>moving averages]
    RC --> DB[(PostgreSQL)]
    MC --> DB
    RC -. write-through .-> RD[(Redis cache)]
    MC -. write-through .-> RD
    RC & MC -->|undecodable| DLQ{{market.prices.dlq}}
    C -->|GET /prices/latest| API
    API -->|cache-aside| RD
    API --> DB
```

## Design decisions

**Per-symbol ordering.** The producer keys every message by symbol, so all of a symbol's prices land on one partition and are consumed in order. `acks="all"`, retries and one in-flight request per connection mean a broker hiccup is retried without reordering events.

**At-least-once delivery, made safe by idempotent writes.** Consumers run with auto-commit off and commit offsets only after a batch's database writes commit. If a consumer dies mid-batch, Kafka redelivers the batch. Each table has a unique `(symbol, timestamp)` constraint and inserts use `ON CONFLICT DO NOTHING`, so a redelivered message is a no-op instead of a duplicate row.

**Dead-letter queue.** Messages that can't be decoded or fail validation (bad JSON, missing fields, non-positive price) are published to `market.prices.dlq` with their partition and offset, instead of blocking the partition or being silently dropped.

**Race-free moving averages.** The moving-average consumer keeps a rolling window per symbol from the event stream itself, rather than re-reading the last N prices from Postgres (which raced with the raw-price consumer writing them). Replayed or out-of-order events are skipped. On restart, each symbol's window is reseeded from Postgres.

**Caching.** `GET /prices/latest` and `GET /averages/latest` are cache-aside with a TTL, and consumers write through after each committed insert. A write only replaces the cached value if it's newer, so a late event can't roll the cache backwards. Redis errors fail open: reads fall back to Postgres, and `/health` reports `degraded` rather than failing.

**Retries.** The Celery polling task retries with exponential backoff and jitter when nothing could be published, and uses late acks so a worker crash returns the job to the queue. One bad symbol doesn't fail the batch.

## Services (`docker-compose up --build`)

| Service | Role |
|---|---|
| `api` | FastAPI REST API (port 8000, docs at `/docs`) |
| `worker` | Celery worker running `poll_and_store_prices` |
| `raw_price_consumer` | Kafka group `price-consumers` → `prices` table |
| `moving_average_consumer` | Kafka group `ma-consumers` → `symbol_averages` table |
| `kafka`, `zookeeper` | Event log (`market.prices`, `market.prices.dlq`) |
| `postgres` | System of record |
| `redis` | Celery broker/result backend (db 0) and read cache (db 1) |

## API

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | DB and Redis checks (`503` if the DB is down) |
| POST | `/prices/poll` | Start a polling job: `{"symbols": ["AAPL", "MSFT"]}` |
| GET | `/prices/status/{job_id}` | Job status and per-symbol results |
| GET | `/prices/latest?symbol=AAPL` | Latest price (cached; `X-Cache: HIT/MISS`) |
| GET | `/prices?symbol=AAPL&limit=5` | Recent prices, newest first |
| GET | `/averages/latest?symbol=AAPL` | Latest moving average (cached) |

## Setup

```bash
git clone https://github.com/FrimpsManu/market-data-service.git
cd market-data-service
cp .env.example .env   # or create .env with the values below
docker-compose up --build
```

```env
POSTGRES_USER=postgres
POSTGRES_PASSWORD=password
POSTGRES_DB=market_data
KAFKA_BOOTSTRAP_SERVERS=kafka:9092
```

## Tests

The suite needs no running infrastructure: SQLite stands in for Postgres, `fakeredis` for Redis, and a recording fake for the Kafka client. It covers the event contract, producer keying, task retries and partial failures, idempotent inserts, commit-after-write, the DLQ, the moving-average window (including replays and restarts), cache-aside and write-through ordering, and the API. CI runs lint and tests on every push and pull request.

```bash
pip install -r requirements.txt -r requirements-dev.txt
ruff check . && pytest -q
```
