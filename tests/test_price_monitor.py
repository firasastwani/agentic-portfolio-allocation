import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT
from thesis_system import tui
from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.quant import ExitRules, LongOptionComparison
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.monitor import EntryBaseline, MonitorResult, PriceObservation, monitor_price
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
    # Tickets issued before typed exit rules must retain their approval binding.
    legacy_json = ticket.model_dump_json(exclude={"decision": {"share_comparison": {"exit_rules"}}})
    assert ticket.content_hash() == hashlib.sha256(legacy_json.encode()).hexdigest()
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
    assert monitor_price(store, journal, observation, now, config) is None
    later = now + timedelta(seconds=1)
    case.snapshot.underlying.provenance.as_of = later
    case.snapshot.underlying.provenance.retrieved_at = later
    second = monitor_price(store, journal, observation, later, config)
    assert second and second.rule == "invalidation_bid"
    with store._connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM audit_event WHERE kind='price_notice'"
        ).fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM ticket").fetchone() == (1,)


def test_option_position_cli_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = REPO_ROOT / "tests/fixtures/replay"
    case = ReplayCase.model_validate_json((root / "option_market.json").read_bytes())
    proposal = LongOptionComparison.model_validate(
        json.loads((root / "option_recorded_output.json").read_text())["option_comparison"]
    )
    proposal.exit_rules = ExitRules(
        scale_out_bids=[2.2],
        earnings_days=0,
        expiry_days=46,
        premium_loss_fraction=0.2,
        absolute_iv_change=0.1,
    )
    proposal.target_bid = 2.2
    ticket = Ticket(
        id="option",
        thesis_id="test",
        created_at=case.observed_at - timedelta(hours=1),
        ticker="DEMO",
        structure="long_call",
        limit_price=2.1,
        decision=Decision(
            id="decision",
            outcome="proceed",
            option_comparison=proposal,
            objections=[],
            what_would_change_mind="test",
            model="fixture",
            prompt_version="test",
        ),
    )
    db = Store(tmp_path / "state.db")
    db.save_ticket(ticket)
    db.record_approval(ticket, "approved")
    clock = case.observed_at

    class Clock:
        @staticmethod
        def now(tz: object) -> datetime:
            return clock

    monkeypatch.setattr(tui, "datetime", Clock)
    path = tmp_path / "observation.json"
    monkeypatch.setattr(sys, "argv", ["thesis", "--monitor-price", str(tmp_path), str(path)])
    obs = PriceObservation(
        ticket_id=ticket.id,
        ticket_hash=ticket.content_hash(),
        opened_at=clock - timedelta(minutes=5),
        position_state="manual_open",
        entry=EntryBaseline(price=2.5, iv=0.35),
        snapshot=case.snapshot,
        next_earnings=clock.date(),
        earnings_as_of=clock,
    )

    def run() -> MonitorResult:
        path.write_text(obs.model_dump_json())
        tui.main()
        return MonitorResult.model_validate_json(capsys.readouterr().out)

    quote = case.snapshot.option_chain[0]
    quote.contract_symbol = "other"
    assert run().reasons == ["missing_or_unusable_contract"]
    quote.contract_symbol = proposal.contract_symbol
    clock += timedelta(hours=1)
    assert run().status == "invalid"
    clock = case.observed_at
    assert {n.rule for n in run().notices} == {
        "premium_loss_fraction",
        "absolute_iv_change",
        "days_to_earnings",
        "days_to_expiry",
    }
    assert run().status == "duplicate"
    quote.bid = 2.01
    assert run().reasons == ["conflicting_quote"]
    quote.provenance.as_of -= timedelta(seconds=1)
    assert run().reasons == ["out_of_order_quote"]
    note = next((tmp_path / "journal/reviews").glob("*.md"))
    note.unlink()
    clock += timedelta(seconds=1)
    quote.provenance.as_of = quote.provenance.retrieved_at = clock
    assert run().notices == []
    assert note.exists()
    obs.position_state = "closed"
    obs.closed_at = clock
    assert run().status == "closed"
    obs.position_state = "manual_open"
    obs.closed_at = None
    assert run().reasons == ["position_closed"]
    clock += timedelta(seconds=1)
    obs.opened_at = clock
    quote.provenance.as_of = quote.provenance.retrieved_at = clock
    quote.bid, quote.ask = 2.2, 2.3
    assert {n.rule for n in run().notices} >= {"target_bid", "scale_out_bid_2.2", "days_to_expiry"}
