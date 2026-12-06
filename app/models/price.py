from datetime import datetime

from sqlalchemy import Column, DateTime, Float, Integer, String, UniqueConstraint

from app.core.database import Base


class Price(Base):
    __tablename__ = "prices"
    # One row per (symbol, timestamp): replayed or duplicated Kafka messages
    # become no-ops instead of duplicate rows.
    __table_args__ = (UniqueConstraint("symbol", "timestamp", name="uq_prices_symbol_ts"),)

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True, nullable=False)
    value = Column(Float, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True, nullable=False)
    provider = Column(String, default="yfinance", nullable=False)
