import json
import threading

import pytest

from app.consumers.handlers import make_average_handler, make_price_handler
from app.consumers.runner import process_batch, run
from app.core.database import SessionLocal
from app.models.price import Price
from app.models.symbol_average import SymbolAverage
from app.services.cache import cache_get, latest_average_key, latest_price_key
from app.services.processing import MovingAverageWindow, store_price
from tests.conftest import FakeKafkaProducer, FakeMessage, event


def msg(ev) -> FakeMessage:
    return FakeMessage(value=json.dumps(ev.to_message()).encode())


# --- idempotent storage -------------------------------------------------------


def test_duplicate_event_is_stored_once(db):
    assert store_price(db, event()) is True
    db.commit()
    assert store_price(db, event()) is False  # redelivery after a crash
    db.commit()
    assert db.query(Price).count() == 1


def test_price_handler_writes_db_then_cache(cache):
    handle = make_price_handler(SessionLocal, cache)
    handle([event(value=101.0)])
    handle([event(value=101.0)])  # duplicate
    s = SessionLocal()
    assert s.query(Price).count() == 1
    s.close()
    assert cache_get(cache, latest_price_key("AAPL"))["value"] == 101.0


def test_cache_write_through_never_goes_backwards(cache):
    handle = make_price_handler(SessionLocal, cache)
    handle([event(value=105.0, minutes=5)])
    handle([event(value=100.0, minutes=1)])  # older event arrives late
    assert cache_get(cache, latest_price_key("AAPL"))["value"] == 105.0


# --- moving-average window ----------------------------------------------------


def test_window_averages_last_n_prices():
    w = MovingAverageWindow(size=3)
    averages = [w.add(event(value=v, minutes=i)) for i, v in enumerate([10, 20, 30, 40])]
    assert averages == [10, 15, 20, 30]


def test_window_ignores_replayed_and_out_of_order_events():
    w = MovingAverageWindow(size=3)
    w.add(event(value=10, minutes=1))
    w.add(event(value=20, minutes=2))
    assert w.add(event(value=20, minutes=2)) is None  # replay
    assert w.add(event(value=99, minutes=0)) is None  # older than last seen
    assert w.add(event(value=30, minutes=3)) == 20


def test_window_reseeds_from_postgres_after_restart(db):
    for i, v in enumerate([10, 20, 30]):
        store_price(db, event(value=v, minutes=i))
    db.commit()
    fresh = MovingAverageWindow(size=3)  # simulates a restarted consumer
    assert fresh.add(event(value=40, minutes=3), db) == 30  # (20+30+40)/3


def test_first_event_counts_even_if_raw_consumer_stored_it_first(cache):
    # Both consumer groups read the same event; the raw one may win the race.
    prices = make_price_handler(SessionLocal, cache)
    averages = make_average_handler(SessionLocal, cache, MovingAverageWindow(size=3))
    for i, v in enumerate([10, 20]):
        prices([event(value=v, minutes=i)])
        averages([event(value=v, minutes=i)])
    s = SessionLocal()
    stored = [a.moving_average for a in s.query(SymbolAverage).order_by(SymbolAverage.timestamp)]
    s.close()
    assert stored == [10, 15]


def test_average_handler_persists_and_caches(cache):
    handle = make_average_handler(SessionLocal, cache, MovingAverageWindow(size=2))
    handle([event(value=10, minutes=0), event(value=20, minutes=1)])
    handle([event(value=20, minutes=1)])  # replay: no second row
    s = SessionLocal()
    assert [a.moving_average for a in s.query(SymbolAverage).order_by(SymbolAverage.timestamp)] == [
        10,
        15,
    ]
    s.close()
    assert cache_get(cache, latest_average_key("AAPL"))["moving_average"] == 15


# --- consume loop: DLQ and commit-after-write ---------------------------------


def test_malformed_messages_go_to_dead_letter_queue():
    handled, dlq = [], []
    stats = process_batch(
        [msg(event()), FakeMessage(value=b"{broken", offset=7)], handled.extend, dlq.append
    )
    assert stats == {"handled": 1, "dead_lettered": 1}
    assert dlq[0]["offset"] == 7 and dlq[0]["raw"] == "{broken"


class FakeConsumer:
    def __init__(self, batches, stop):
        self.batches = list(batches)
        self.stop = stop
        self.commits = 0
        self.closed = False

    def poll(self, timeout_ms=0):
        if not self.batches:
            self.stop.set()
            return {}
        return {"tp0": self.batches.pop(0)}

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


def test_offsets_commit_only_after_successful_writes(cache):
    stop = threading.Event()
    consumer = FakeConsumer([[msg(event(minutes=0)), msg(event(minutes=1))]], stop)
    producer = FakeKafkaProducer()
    from app.services.kafka_producer import PriceProducer

    run(consumer, make_price_handler(SessionLocal, cache), PriceProducer(producer), stop, 0)
    assert consumer.commits == 1 and consumer.closed


def test_failed_write_skips_commit_so_kafka_redelivers():
    stop = threading.Event()
    consumer = FakeConsumer([[msg(event())]], stop)

    def broken_handler(_event):
        raise RuntimeError("database unavailable")

    from app.services.kafka_producer import PriceProducer

    with pytest.raises(RuntimeError):
        run(consumer, broken_handler, PriceProducer(FakeKafkaProducer()), stop, 0)
    assert consumer.commits == 0  # batch will be redelivered
    assert consumer.closed


def test_dead_letters_are_published_to_dlq_topic(cache):
    stop = threading.Event()
    consumer = FakeConsumer([[FakeMessage(value=b"garbage")]], stop)
    fake = FakeKafkaProducer()
    from app.services.kafka_producer import PriceProducer

    run(consumer, make_price_handler(SessionLocal, cache), PriceProducer(fake), stop, 0)
    assert fake.sent[0][0] == "market.prices.dlq"
    assert consumer.commits == 1  # poison message no longer blocks the partition


def test_batch_is_one_transaction_and_rolls_back_together(cache):
    handle = make_price_handler(SessionLocal, cache)
    bad = event(minutes=1)
    object.__setattr__(bad, "value", None)  # violates NOT NULL inside the batch
    with pytest.raises(Exception):
        handle([event(minutes=0), bad])
    s = SessionLocal()
    assert s.query(Price).count() == 0  # nothing partially committed
    s.close()
    assert cache_get(cache, latest_price_key("AAPL")) is None


def test_failed_average_batch_does_not_advance_window(cache):
    window = MovingAverageWindow(size=3)
    handle = make_average_handler(SessionLocal, cache, window)
    bad = event(minutes=1)
    object.__setattr__(bad, "symbol", None)  # violates NOT NULL on insert
    with pytest.raises(Exception):
        handle([event(value=10, minutes=0), bad])
    handle([event(value=10, minutes=0)])  # redelivery after the failure
    s = SessionLocal()
    assert [a.moving_average for a in s.query(SymbolAverage)] == [10]
    s.close()
