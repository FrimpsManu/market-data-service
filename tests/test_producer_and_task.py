import pytest

from app.services.kafka_producer import PriceProducer
from app.services.providers import StaticProvider
from app.tasks import PollError, poll_symbols
from tests.conftest import FakeKafkaProducer, event


def test_publish_keys_by_symbol_for_per_symbol_ordering():
    fake = FakeKafkaProducer()
    PriceProducer(fake, topic="market.prices").publish(event("MSFT", 410.0))
    topic, key, value = fake.sent[0]
    assert topic == "market.prices"
    assert key == "MSFT"
    assert value["symbol"] == "MSFT" and value["value"] == 410.0
    assert value["timestamp"] == "2026-01-05T14:30:00"


def test_poll_publishes_every_symbol_and_flushes():
    fake = FakeKafkaProducer()
    result = poll_symbols(
        ["AAPL", "MSFT"], StaticProvider({"AAPL": 190.0, "MSFT": 410.0}), PriceProducer(fake)
    )
    assert result == {"published": ["AAPL", "MSFT"], "failed": {}}
    assert [k for _, k, _ in fake.sent] == ["AAPL", "MSFT"]
    assert fake.flushed == 1


def test_one_bad_symbol_does_not_fail_the_batch():
    fake = FakeKafkaProducer()
    result = poll_symbols(["AAPL", "NOPE"], StaticProvider({"AAPL": 190.0}), PriceProducer(fake))
    assert result["published"] == ["AAPL"]
    assert "NOPE" in result["failed"]


def test_nothing_published_raises_so_celery_retries():
    with pytest.raises(PollError):
        poll_symbols(["NOPE"], StaticProvider({}), PriceProducer(FakeKafkaProducer()))


def test_broker_failure_surfaces_through_the_send_future():
    fake = FakeKafkaProducer(fail_with=ConnectionError("broker down"))
    with pytest.raises(PollError):
        poll_symbols(["AAPL"], StaticProvider({"AAPL": 190.0}), PriceProducer(fake))
