"""Consumer group `price-consumers`: persist every price event to Postgres."""
import logging
import threading

from app.consumers.handlers import make_price_handler
from app.consumers.runner import install_shutdown_handler, run
from app.core.config import KAFKA_BOOTSTRAP_SERVERS, PRICE_TOPIC
from app.core.database import Base, SessionLocal, engine
from app.services.cache import get_redis
from app.services.kafka_producer import get_producer

logging.basicConfig(level=logging.INFO)


def main():
    from kafka import KafkaConsumer

    Base.metadata.create_all(bind=engine)
    consumer = KafkaConsumer(
        PRICE_TOPIC,
        bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS,
        group_id="price-consumers",
        auto_offset_reset="earliest",
        enable_auto_commit=False,  # commit only after the DB write (at-least-once)
    )
    stop = threading.Event()
    install_shutdown_handler(stop)
    run(consumer, make_price_handler(SessionLocal, get_redis()), get_producer(), stop)


if __name__ == "__main__":
    main()
