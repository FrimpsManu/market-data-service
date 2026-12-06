import json

import pytest

from app.schemas.events import InvalidEvent, decode_event


def test_decodes_valid_bytes_and_normalizes_symbol():
    raw = json.dumps({"symbol": " aapl ", "value": 190.5, "timestamp": "2026-01-05T14:30:00"})
    ev = decode_event(raw.encode())
    assert ev.symbol == "AAPL"
    assert ev.value == 190.5
    assert ev.provider == "yfinance"


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"\xff\xfe",
        json.dumps({"symbol": "AAPL", "value": -1, "timestamp": "2026-01-05T14:30:00"}).encode(),
        json.dumps({"symbol": "", "value": 10, "timestamp": "2026-01-05T14:30:00"}).encode(),
        json.dumps({"symbol": "AAPL", "timestamp": "2026-01-05T14:30:00"}).encode(),
        json.dumps({"symbol": "AAPL", "value": 10, "timestamp": "yesterday"}).encode(),
    ],
)
def test_rejects_malformed_events(raw):
    with pytest.raises(InvalidEvent):
        decode_event(raw)
