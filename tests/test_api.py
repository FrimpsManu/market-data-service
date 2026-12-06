import pytest
from fastapi.testclient import TestClient

from app.api.routes import get_cache
from app.core.database import SessionLocal
from app.services.processing import store_average, store_price
from main import app
from tests.conftest import T0, event


@pytest.fixture
def client(cache):
    app.dependency_overrides[get_cache] = lambda: cache
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def seed_prices(*values):
    s = SessionLocal()
    for i, v in enumerate(values):
        store_price(s, event(value=v, minutes=i))
    s.commit()
    s.close()


def test_health_reports_db_and_redis(client):
    assert client.get("/health").json() == {"status": "ok", "db": "ok", "redis": "ok"}


def test_latest_price_is_cache_aside(client):
    assert client.get("/prices/latest?symbol=AAPL").status_code == 404
    seed_prices(100.0, 101.5)
    first = client.get("/prices/latest?symbol=aapl")
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["value"] == 101.5
    second = client.get("/prices/latest?symbol=AAPL")
    assert second.headers["X-Cache"] == "HIT"
    assert second.json() == first.json()


def test_price_history_respects_limit(client):
    seed_prices(1, 2, 3, 4, 5, 6)
    body = client.get("/prices?symbol=AAPL&limit=3").json()
    assert [p["value"] for p in body] == [6, 5, 4]


def test_latest_average(client):
    s = SessionLocal()
    store_average(s, "AAPL", 150.0, 5, T0)
    s.commit()
    s.close()
    body = client.get("/averages/latest?symbol=AAPL").json()
    assert body["moving_average"] == 150.0 and body["window"] == 5


def test_poll_dispatches_celery_job(client, monkeypatch):
    sent = {}

    class FakeTask:
        id = "job-123"

    def fake_send_task(name, args, kwargs):
        sent.update(name=name, args=args, kwargs=kwargs)
        return FakeTask()

    from worker import celery_app

    monkeypatch.setattr(celery_app, "send_task", fake_send_task)
    resp = client.post("/prices/poll", json={"symbols": ["aapl", "AAPL", " msft "]})
    assert resp.status_code == 202
    assert resp.json()["job_id"] == "job-123"
    assert sent == {
        "name": "poll_and_store_prices",
        "args": [["AAPL", "MSFT"]],
        "kwargs": {"provider": "yfinance"},
    }


@pytest.mark.parametrize(
    "payload",
    [{"symbols": []}, {"symbols": ["  "]}, {"symbols": ["AAPL"], "provider": "bloomberg"}],
)
def test_poll_rejects_bad_requests(client, payload):
    assert client.post("/prices/poll", json=payload).status_code == 422
