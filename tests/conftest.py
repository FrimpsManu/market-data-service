import os

# Must be set before the app imports its database configuration.
os.environ["DATABASE_URL"] = "sqlite://"

from dataclasses import dataclass  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import fakeredis  # noqa: E402
import pytest  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.schemas.events import PriceEvent  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def cache():
    return fakeredis.FakeRedis(decode_responses=True)


class FakeFuture:
    def __init__(self, error: Exception | None = None):
        self.error = error

    def get(self, timeout=None):
        if self.error:
            raise self.error
        return "ok"


class FakeKafkaProducer:
    """Records sends the way kafka-python's KafkaProducer would receive them."""

    def __init__(self, fail_with: Exception | None = None):
        self.sent = []
        self.flushed = 0
        self.fail_with = fail_with

    def send(self, topic, key=None, value=None):
        self.sent.append((topic, key, value))
        return FakeFuture(self.fail_with)

    def flush(self, timeout=None):
        self.flushed += 1


@dataclass
class FakeMessage:
    value: bytes
    topic: str = "market.prices"
    partition: int = 0
    offset: int = 0


T0 = datetime(2026, 1, 5, 14, 30, 0)


def event(symbol="AAPL", value=100.0, minutes=0, provider="yfinance") -> PriceEvent:
    return PriceEvent(
        symbol=symbol, value=value, timestamp=T0 + timedelta(minutes=minutes), provider=provider
    )
