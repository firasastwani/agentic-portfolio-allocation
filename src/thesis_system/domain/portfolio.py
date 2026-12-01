from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class PortfolioContext(BaseModel):
    ticker: str
    retrieved_at: AwareDatetime
    currency: Literal["USD"]
    equity: float = Field(gt=0, allow_inf_nan=False)
    has_overlap: bool
    source: str
