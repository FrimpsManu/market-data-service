from datetime import datetime

from pydantic import BaseModel, ConfigDict


class PriceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    symbol: str
    value: float
    timestamp: datetime
    provider: str
