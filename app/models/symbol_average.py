from datetime import datetime

from sqlalchemy import Column, DateTime, Float, Integer, String, UniqueConstraint

from app.core.database import Base


class SymbolAverage(Base):
    __tablename__ = "symbol_averages"
    # The average is keyed to the price timestamp it was computed at, so a
    # replayed event cannot write a second average for the same point.
    __table_args__ = (UniqueConstraint("symbol", "timestamp", name="uq_averages_symbol_ts"),)

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True, nullable=False)
    moving_average = Column(Float, nullable=False)
    window = Column(Integer, nullable=False, default=5)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True, nullable=False)
