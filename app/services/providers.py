"""Price providers. Each turns a symbol into a validated PriceEvent."""
from datetime import datetime, timezone
from typing import Protocol

from app.schemas.events import PriceEvent


class PriceProvider(Protocol):
    name: str

    def fetch(self, symbol: str) -> PriceEvent: ...


class YFinanceProvider:
    name = "yfinance"

    def fetch(self, symbol: str) -> PriceEvent:
        import yfinance as yf  # imported lazily so tests and the API don't need it

        history = yf.Ticker(symbol).history(period="1d", interval="1m")
        if history.empty:
            raise LookupError(f"no price data for {symbol}")
        last = history.tail(1)
        ts = last.index[0].to_pydatetime().astimezone(timezone.utc).replace(tzinfo=None)
        return PriceEvent(
            symbol=symbol, value=float(last["Close"].iloc[0]), timestamp=ts, provider=self.name
        )


class StaticProvider:
    """Deterministic provider for local development and tests."""

    name = "static"

    def __init__(self, prices: dict[str, float] | None = None):
        self.prices = prices or {}

    def fetch(self, symbol: str) -> PriceEvent:
        if symbol not in self.prices:
            raise LookupError(f"no price data for {symbol}")
        return PriceEvent(
            symbol=symbol,
            value=self.prices[symbol],
            timestamp=datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None),
            provider=self.name,
        )


_PROVIDERS = {"yfinance": YFinanceProvider}


def get_provider(name: str) -> PriceProvider:
    try:
        return _PROVIDERS[name]()
    except KeyError:
        raise ValueError(f"unknown provider {name!r}; supported: {sorted(_PROVIDERS)}") from None


SUPPORTED_PROVIDERS = frozenset(_PROVIDERS)
