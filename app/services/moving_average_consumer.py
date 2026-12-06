"""Consumer group `ma-consumers`: maintain a rolling moving average per symbol."""
import logging
import threading

from app.consumers.handlers import make_average_handler
from app.consumers.runner import install_shutdown_handler, run
from app.core.config import KAFKA_BOOTSTRAP_SERVERS, MOVING_AVERAGE_WINDOW, PRICE_TOPIC
from app.core.database import Base, SessionLocal, engine
from app.services.cache import get_redis
from app.services.kafka_producer import get_producer
from app.services.processing import MovingAverageWindow

logging.basicConfig(level=logging.INFO)


def main():
    from kafka import KafkaConsumer

    Base.metadata.create_all(bind=engine)
    consumer = KafkaConsumer(
        PRICE_TOPIC,
        bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS,
        group_id="ma-consumers",
        auto_offset_reset="earliest",
        enable_auto_commit=False,
    )
    stop = threading.Event()
    install_shutdown_handler(stop)
    window = MovingAverageWindow(MOVING_AVERAGE_WINDOW)
    run(consumer, make_average_handler(SessionLocal, get_redis(), window), get_producer(), stop)


if __name__ == "__main__":
    main()
