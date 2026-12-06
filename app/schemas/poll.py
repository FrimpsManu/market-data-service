from typing import List, Optional

from pydantic import BaseModel, field_validator

from app.core.config import MAX_SYMBOLS_PER_POLL
from app.services.providers import SUPPORTED_PROVIDERS


class PollRequest(BaseModel):
    symbols: List[str]
    interval: Optional[int] = 60  # seconds; reserved for scheduled polling
    provider: Optional[str] = "yfinance"

    @field_validator("symbols")
    @classmethod
    def _clean_symbols(cls, v: List[str]) -> List[str]:
        cleaned = list(dict.fromkeys(s.strip().upper() for s in v if s and s.strip()))
        if not cleaned:
            raise ValueError("at least one symbol is required")
        if len(cleaned) > MAX_SYMBOLS_PER_POLL:
            raise ValueError(f"at most {MAX_SYMBOLS_PER_POLL} symbols per request")
        return cleaned

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, v: Optional[str]) -> str:
        v = v or "yfinance"
        if v not in SUPPORTED_PROVIDERS:
            raise ValueError(f"unsupported provider {v!r}")
        return v
