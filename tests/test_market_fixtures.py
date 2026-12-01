import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain import MarketSnapshot
from thesis_system.market_data.validation import MarketDataValidator

FIXTURES = Path(__file__).parent / "fixtures" / "market_data"
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def _snapshot(name: str) -> MarketSnapshot:
    return MarketSnapshot.model_validate(json.loads((FIXTURES / name).read_text()))


@pytest.mark.parametrize(
    ("fixture", "snapshot_issue_codes", "contract_issue_codes"),
    [
        ("stale_chain.json", {"stale_live_quote"}, set()),
        ("crossed_contract.json", set(), {"option_locked_or_crossed"}),
        (
            "thin_mismatched_chain.json",
            set(),
            {
                "option_open_interest_too_low",
                "option_spread_too_wide",
                "option_underlying_mismatch",
            },
        ),
    ],
)
def test_frozen_market_snapshot_fixtures_are_rejected_as_expected(
    fixture: str, snapshot_issue_codes: set[str], contract_issue_codes: set[str]
) -> None:
    report = MarketDataValidator(MarketDataValidationConfig()).validate(
        _snapshot(fixture), now=NOW, market_is_open=True, purpose="pricing"
    )

    assert {issue.code for issue in report.snapshot_issues} == snapshot_issue_codes
    actual_contract_issues = {
        issue.code for contract in report.contracts for issue in contract.issues
    }
    assert actual_contract_issues == contract_issue_codes
