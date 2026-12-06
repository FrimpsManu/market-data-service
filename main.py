from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router as api_router
from app.core.database import Base, engine


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Market Data Service",
    description="Polls market prices, streams them through Kafka, computes moving averages, "
    "and serves them over a cached REST API",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(api_router)
