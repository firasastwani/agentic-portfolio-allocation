from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from thesis_system.domain import (
    Claim,
    Condition,
    DataProvenance,
    MarketSnapshot,
    OptionQuote,
    UnderlyingQuote,
)
from thesis_system.domain.ticket import Decision, Objection


def test_claim_requires_an_invalidation_condition() -> None:
    with pytest.raises(ValidationError):
        Claim(id="C1", statement="Overreaction", kind="valuation", horizon="6m", invalidate_if=[])


def test_claim_defaults_to_untested() -> None:
    claim = Claim(
        id="C1",
        statement="Overreaction",
        kind="valuation",
        horizon="6m",
        invalidate_if=[Condition(description="Next quarter misses again", source="10-Q")],
    )
    assert claim.status == "untested"


def _provenance() -> DataProvenance:
    at = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    return DataProvenance(source="webull", retrieved_at=at, as_of=at, freshness="live")


def test_market_snapshot_rejects_an_option_for_another_underlying() -> None:
    snapshot = {
        "id": "snapshot_1",
        "ticker": "SNEX",
        "underlying": UnderlyingQuote(symbol="SNEX", bid=90, ask=91, provenance=_provenance()),
        "option_chain": [
            OptionQuote(
                contract_symbol="OTHER260117C00100000",
                underlying_symbol="OTHER",
                expiry="2026-01-17",
                strike=100,
                right="call",
                bid=1,
                ask=1.2,
                provenance=_provenance(),
            )
        ],
    }
    with pytest.raises(ValidationError, match="option quote must match snapshot ticker"):
        MarketSnapshot.model_validate(snapshot)


def test_market_data_provenance_requires_timezone_aware_timestamps() -> None:
    with pytest.raises(ValidationError, match="must include a timezone"):
        DataProvenance(
            source="webull",
            retrieved_at=datetime(2026, 11, 30, 15, 0),
            as_of=datetime(2026, 11, 30, 15, 0),
            freshness="live",
        )


def test_decision_requires_complete_objection_ledger() -> None:
    objection = Objection(id="o1", text="risk", severity="material", target="claim")
    with pytest.raises(ValidationError, match="no disposition"):
        Decision(
            id="d1",
            outcome="wait",
            objections=[objection],
            what_would_change_mind="x",
            model="x",
            prompt_version="x",
        )
    rebutted = objection.model_copy(update={"disposition": "rebutted", "rationale": "no"})
    with pytest.raises(ValidationError, match="must cite evidence"):
        Decision(
            id="d1",
            outcome="wait",
            objections=[rebutted],
            what_would_change_mind="x",
            model="x",
            prompt_version="x",
        )
