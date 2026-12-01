from datetime import timedelta
from pathlib import Path

from tests.conftest import REPO_ROOT
from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.monitor import PriceObservation, monitor_price
from thesis_system.replay import ReplayCase
from thesis_system.storage import Store


def test_manual_price_monitor_requires_review_fresh_quote_and_deduplicates(tmp_path: Path) -> None:
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/supported_shares.json").read_bytes()
    )
    proposal = case.recorded_comparison
    assert proposal
    proposal.target_bid = 110
    proposal.invalidation_bid = 90
    now = case.observed_at
    store = Store(tmp_path / "state.db")
    ticket = Ticket(
        id="ticket_demo",
        thesis_id="fixture",
        created_at=now - timedelta(hours=1),
        ticker=proposal.ticker,
        structure="shares",
        limit_price=100,
        decision=Decision(
            id="decision_demo",
            outcome="proceed",
            share_comparison=proposal,
            objections=[],
            what_would_change_mind="failure",
            model="fixture",
            prompt_version="fixture",
        ),
    )
    store.save_ticket(ticket)
    case.snapshot.underlying.bid = 111
    case.snapshot.underlying.ask = 112
    observation = PriceObservation(
        ticket_id=ticket.id,
        ticket_hash=ticket.content_hash(),
        position_state="manual_open",
        opened_at=now - timedelta(minutes=10),
        snapshot=case.snapshot,
    )
    config = MarketDataValidationConfig()
    journal = tmp_path / "journal"
    assert monitor_price(store, journal, observation, now, config) is None
    store.record_approval(ticket, "approved")
    assert (
        monitor_price(
            store,
            journal,
            observation.model_copy(update={"position_state": "not_placed"}),
            now,
            config,
        )
        is None
    )
    assert monitor_price(store, journal, observation, now + timedelta(minutes=10), config) is None
    assert (
        monitor_price(
            store, journal, observation.model_copy(update={"ticket_hash": "changed"}), now, config
        )
        is None
    )
    first = monitor_price(store, journal, observation, now, config)
    assert first and first.rule == "target_bid" and first.bid == 111
    (note,) = (journal / "reviews").glob("*.md")
    note.unlink()
    assert monitor_price(store, journal, observation, now, config) is None
    assert note.exists()
    case.snapshot.underlying.bid = 89
    case.snapshot.underlying.ask = 90
    second = monitor_price(store, journal, observation, now, config)
    assert second and second.rule == "invalidation_bid"
    with store._connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM audit_event WHERE kind='price_notice'"
        ).fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM ticket").fetchone() == (1,)
