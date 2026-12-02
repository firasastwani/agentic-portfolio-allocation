"""Explicitly scoped macro observations supplied by an offline data source."""

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from thesis_system.domain.thesis import Thesis

Sector = Literal["financials", "biotech"]
MODULES = {
    "financials": {"rates", "credit", "funding"},
    "biotech": {"regulatory", "funding", "risk_appetite"},
}


class MacroObservation(BaseModel):
    source_id: str = Field(min_length=1, max_length=180)
    finding: str = Field(min_length=1, max_length=360)
    as_of: AwareDatetime
    expires_at: AwareDatetime


class MacroProfile(BaseModel):
    ticker: str
    sector: Sector
    geography: Literal["US"]
    instrument: str = Field(min_length=1, max_length=200)
    horizon: str = Field(min_length=1, max_length=200)
    observations: dict[str, MacroObservation] = Field(max_length=8)

    def validate_for(self, thesis: Thesis, now: datetime) -> None:
        if (
            thesis.tickers != [self.ticker]
            or thesis.horizon != self.horizon
            or self.instrument != (thesis.stated_instrument or "unspecified")
        ):
            raise ValueError("Macro profile scope differs from the active thesis.")
        if set(self.observations) != MODULES[self.sector]:
            raise ValueError("Refresh missing or mismatched sector macro modules.")
        for module, row in self.observations.items():
            if not row.as_of <= now < row.expires_at:
                raise ValueError(f"Refresh stale or future-dated macro observation: {module}.")


def check_current(
    prior: MacroProfile, current: MacroProfile, thesis: Thesis, now: datetime
) -> None:
    current.validate_for(thesis, now)
    if current != prior:
        raise ValueError("Macro inputs changed. Reassess the thesis before reusing its draft.")
