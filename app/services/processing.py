"""Event handlers used by the Kafka consumers. Pure functions over a DB session,
so they're tested without a broker."""
from collections import deque

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.models.price import Price
from app.models.symbol_average import SymbolAverage
from app.schemas.events import PriceEvent


def _insert_ignore_duplicates(db: Session, model, values: dict) -> bool:
    """INSERT ... ON CONFLICT DO NOTHING on Postgres (and SQLite in tests).

    Returns True if a row was written, False if it already existed. This is what
    makes at-least-once delivery safe: a redelivered message is a no-op.
    """
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:  # pragma: no cover - other databases aren't used
        dialect_insert = insert
    stmt = dialect_insert(model).values(**values)
    if hasattr(stmt, "on_conflict_do_nothing"):
        stmt = stmt.on_conflict_do_nothing(index_elements=["symbol", "timestamp"])
    result = db.execute(stmt)
    return result.rowcount == 1


def store_price(db: Session, event: PriceEvent) -> bool:
    return _insert_ignore_duplicates(
        db,
        Price,
        {
            "symbol": event.symbol,
            "value": event.value,
            "timestamp": event.timestamp.replace(tzinfo=None),
            "provider": event.provider,
        },
    )


def store_average(db: Session, symbol: str, value: float, window: int, timestamp) -> bool:
    return _insert_ignore_duplicates(
        db,
        SymbolAverage,
        {"symbol": symbol, "moving_average": value, "window": window, "timestamp": timestamp},
    )


class MovingAverageWindow:
    """Per-symbol rolling window computed from the event stream itself.

    The old consumer re-read the last N prices from Postgres on every event,
    which raced with the raw-price consumer writing them. Keeping the window in
    memory removes that race; on restart each symbol is reseeded from Postgres.
    """

    def __init__(self, size: int = 5):
        self.size = size
        self._prices: dict[str, deque] = {}
        self._last_ts: dict[str, object] = {}

    def seed(self, db: Session, symbol: str, before=None) -> None:
        """Load the last N stored prices strictly older than `before`.

        The raw-price consumer may already have stored the event being
        processed; seeding only older rows keeps it from being counted as a
        replay and skipped.
        """
        query = db.query(Price).filter(Price.symbol == symbol)
        if before is not None:
            query = query.filter(Price.timestamp < before)
        rows = (
            query
            .order_by(Price.timestamp.desc())
            .limit(self.size)
            .all()
        )
        window = deque((r.value for r in reversed(rows)), maxlen=self.size)
        self._prices[symbol] = window
        if rows:
            self._last_ts[symbol] = rows[0].timestamp

    def snapshot(self):
        return (
            {k: deque(v, maxlen=self.size) for k, v in self._prices.items()},
            dict(self._last_ts),
        )

    def restore(self, snap) -> None:
        self._prices, self._last_ts = snap

    def add(self, event: PriceEvent, db: Session | None = None) -> float | None:
        """Add an event; return the new average, or None for a stale/duplicate event."""
        ts = event.timestamp.replace(tzinfo=None)
        if event.symbol not in self._prices:
            if db is not None:
                self.seed(db, event.symbol, before=ts)
            else:
                self._prices[event.symbol] = deque(maxlen=self.size)
        last = self._last_ts.get(event.symbol)
        if last is not None and ts <= last:
            return None  # replayed or out-of-order event: already counted
        self._prices[event.symbol].append(event.value)
        self._last_ts[event.symbol] = ts
        window = self._prices[event.symbol]
        return sum(window) / len(window)
