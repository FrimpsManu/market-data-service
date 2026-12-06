"""The price event contract shared by the producer, consumers and dead-letter queue."""
import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError, field_validator


class PriceEvent(BaseModel):
    symbol: str
    value: float
    timestamp: datetime
    provider: str = "yfinance"

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, v: str) -> str:
        v = v.strip().upper()
        if not v:
            raise ValueError("symbol must not be empty")
        return v

    @field_validator("value")
    @classmethod
    def _positive_price(cls, v: float) -> float:
        if not v > 0:
            raise ValueError("price must be positive")
        return v

    def to_message(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class InvalidEvent(Exception):
    """Raised when a Kafka message cannot be decoded into a PriceEvent."""


def decode_event(raw: bytes | str | dict) -> PriceEvent:
    """Decode raw Kafka bytes into a validated PriceEvent, or raise InvalidEvent."""
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        data = json.loads(raw) if isinstance(raw, str) else raw
        return PriceEvent.model_validate(data)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise InvalidEvent(str(exc)) from exc
