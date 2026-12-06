"""Central configuration, read once from the environment (and .env if present)."""
import os

from dotenv import load_dotenv

load_dotenv()


def _database_url() -> str:
    explicit = os.getenv("DATABASE_URL")
    if explicit:
        return explicit
    user = os.getenv("POSTGRES_USER", "postgres")
    password = os.getenv("POSTGRES_PASSWORD", "password")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "market_data")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def _with_driver(url: str) -> str:
    # requirements.txt installs psycopg2; newer SQLAlchemy defaults plain
    # postgresql:// URLs to psycopg 3, so name the driver explicitly.
    if url.startswith("postgresql://"):
        return "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _with_driver(_database_url())

KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
PRICE_TOPIC = os.getenv("PRICE_TOPIC", "market.prices")
DLQ_TOPIC = os.getenv("DLQ_TOPIC", "market.prices.dlq")

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/1")
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "30"))

MOVING_AVERAGE_WINDOW = int(os.getenv("MOVING_AVERAGE_WINDOW", "5"))
MAX_SYMBOLS_PER_POLL = int(os.getenv("MAX_SYMBOLS_PER_POLL", "50"))
