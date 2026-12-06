from celery.result import AsyncResult
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.price import Price
from app.models.symbol_average import SymbolAverage
from app.schemas.poll import PollRequest
from app.schemas.price import PriceResponse
from app.services import crud
from app.services.cache import (
    cache_get,
    cache_set,
    get_redis,
    latest_average_key,
    latest_price_key,
)
from worker import celery_app

router = APIRouter()


def get_cache():
    return get_redis()


@router.get("/health")
def health(response: Response, db: Session = Depends(get_db), cache=Depends(get_cache)):
    checks = {}
    try:
        db.execute(text("SELECT 1"))
        checks["db"] = "ok"
    except Exception:
        checks["db"] = "down"
    try:
        cache.ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "down"  # degraded, not fatal: reads fall back to Postgres
    status = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
    if checks["db"] != "ok":
        response.status_code = 503
    return {"status": status, **checks}


@router.post("/prices/poll", status_code=202)
def poll_prices(request: PollRequest):
    task = celery_app.send_task(
        "poll_and_store_prices",
        args=[request.symbols],
        kwargs={"provider": request.provider},
    )
    return {
        "job_id": task.id,
        "status": "started",
        "config": {
            "symbols": request.symbols,
            "interval": request.interval,
            "provider": request.provider,
        },
    }


@router.get("/prices/status/{job_id}")
def get_poll_status(job_id: str):
    result = AsyncResult(job_id, app=celery_app)
    return {
        "job_id": job_id,
        "status": result.status,
        "result": result.result if result.successful() else None,
    }


@router.get("/prices/latest", response_model=PriceResponse)
def get_latest_price(
    symbol: str, response: Response, db: Session = Depends(get_db), cache=Depends(get_cache)
):
    symbol = symbol.upper()
    key = latest_price_key(symbol)
    cached = cache_get(cache, key)
    if cached:
        response.headers["X-Cache"] = "HIT"
        return cached
    price = crud.get_latest_price(db, symbol=symbol)
    if not price:
        raise HTTPException(status_code=404, detail="Price not found")
    body = {
        "symbol": price.symbol,
        "value": price.value,
        "timestamp": price.timestamp.isoformat(),
        "provider": price.provider,
    }
    cache_set(cache, key, body)
    response.headers["X-Cache"] = "MISS"
    return body


@router.get("/prices")
def get_prices(symbol: str, limit: int = 5, db: Session = Depends(get_db)):
    limit = max(1, min(limit, 500))
    prices = (
        db.query(Price)
        .filter(Price.symbol == symbol.upper())
        .order_by(Price.timestamp.desc())
        .limit(limit)
        .all()
    )
    return [
        {"symbol": p.symbol, "value": p.value, "timestamp": p.timestamp.isoformat()}
        for p in prices
    ]


@router.get("/averages/latest")
def get_latest_moving_average(
    symbol: str, response: Response, db: Session = Depends(get_db), cache=Depends(get_cache)
):
    symbol = symbol.upper()
    key = latest_average_key(symbol)
    cached = cache_get(cache, key)
    if cached:
        response.headers["X-Cache"] = "HIT"
        return cached
    avg = (
        db.query(SymbolAverage)
        .filter(SymbolAverage.symbol == symbol)
        .order_by(SymbolAverage.timestamp.desc())
        .first()
    )
    if not avg:
        raise HTTPException(status_code=404, detail="No moving average found for symbol")
    body = {
        "symbol": avg.symbol,
        "moving_average": avg.moving_average,
        "window": avg.window,
        "timestamp": avg.timestamp.isoformat(),
    }
    cache_set(cache, key, body)
    response.headers["X-Cache"] = "MISS"
    return body
