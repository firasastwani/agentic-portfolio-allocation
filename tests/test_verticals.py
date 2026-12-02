from datetime import UTC, datetime, timedelta

from tests.conftest import REPO_ROOT
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.replay import ReplayCase
from thesis_system.verticals import vertical_debit


def test_legacy_ticket_serializes_to_original_review_hash() -> None:
    decision = Decision(
        id="d",
        outcome="wait",
        objections=[],
        what_would_change_mind="Evidence",
        model="fixture",
        prompt_version="v1",
    )
    ticket = Ticket(
        id="t", thesis_id="th", created_at=datetime(2026, 1, 1, tzinfo=UTC), decision=decision
    )
    # Generated from the persisted-ticket model at 8a222be.
    assert (
        ticket.content_hash() == "ccd22567e3ddfa44f3438f40c04563bfddad3fa480b9757ab3bfa9d183021853"
    )


def test_pair_terms_and_conservative_debit() -> None:
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/option_market.json").read_bytes()
    )
    long = case.snapshot.option_chain[0]
    short = long.model_copy(update={"contract_symbol": "upper", "strike": 105, "bid": 1.1})
    assert vertical_debit(long, short, 1) == 1
    for invalid in (
        long,
        short.model_copy(update={"expiry": long.expiry + timedelta(days=1)}),
        short.model_copy(update={"underlying_symbol": "OTHER"}),
        short.model_copy(update={"multiplier": 50}),
        short.model_copy(update={"right": "put"}),
        short.model_copy(update={"strike": 99}),
        short.model_copy(update={"bid": long.ask}),
        short.model_copy(update={"bid": long.ask + 1}),
        short.model_copy(update={"strike": 101.02}),  # fees consume all potential profit
    ):
        assert vertical_debit(long, invalid, 1) is None
