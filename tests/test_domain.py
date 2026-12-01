import pytest
from pydantic import ValidationError

from thesis_system.domain import Claim, Condition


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
