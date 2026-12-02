import asyncio
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from textual.widgets import Input

from tests.conftest import REPO_ROOT
from thesis_system.config import MarketDataValidationConfig, RiskConfig
from thesis_system.domain.ladder import ManualLadder, ReplayPriceReference
from thesis_system.domain.quant import VerticalComparison
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.manual_ladder import manual_preview, snapshot_digest
from thesis_system.replay import ReplayCase
from thesis_system.storage import Store
from thesis_system.tui import ThesisApp, main, render_ticket

FIXTURES = REPO_ROOT / "tests/fixtures/replay"


def test_vertical_reviewed_units_package_grid_and_stale_short(risk: RiskConfig) -> None:
    case = ReplayCase.model_validate_json((FIXTURES / "option_market.json").read_bytes())
    long = case.snapshot.option_chain[0]
    short = long.model_copy(
        deep=True, update={"contract_symbol": "upper", "strike": 105, "bid": 1.01, "ask": 1.10}
    )
    case.snapshot.option_chain.append(short)
    terms = dict(
        ticker="DEMO",
        quantity=4,
        limit_price=1.09,
        fees=2,
        shares="shares",
        no_trade="wait",
        options="debit",
        exit_plan="review",
        change_mind="risk",
        contract_symbol=long.contract_symbol,
        right="call",
        strike=100,
        expiry=long.expiry,
        multiplier=100,
        break_even=101.11,
        short_symbol="upper",
        short_strike=105,
        long_ask=2.10,
        short_bid=1.01,
    )
    decision = Decision(
        id="d",
        outcome="proceed_modified",
        objections=[],
        what_would_change_mind="risk",
        model="fixture",
        prompt_version="fixture",
        vertical_comparison=VerticalComparison.model_validate(terms),
    )
    ticket = Ticket(
        id="t",
        thesis_id="th",
        created_at=case.observed_at,
        decision=decision,
        ticker="DEMO",
        structure="call_debit_spread",
        quantity=2.0,
        limit_price=1.09,
        max_loss=210,
        equity_at_ticket=5000,
    )
    ref = ReplayPriceReference(
        snapshot_hash=snapshot_digest(case.snapshot),
        symbols=[long.contract_symbol, "upper"],
        as_of=case.observed_at,
        fair_upper=Decimal("1.09"),
        tick=Decimal(".05"),
        fees_per_unit=Decimal("5"),
        source="fixture:vertical",
    )

    def preview() -> ManualLadder:
        return manual_preview(
            ticket,
            case.snapshot,
            ref,
            risk.limits,
            MarketDataValidationConfig(),
            case.observed_at,
            risk.manual_walk,
            case.observed_at + timedelta(minutes=2),
        )

    ladder = preview()
    assert ladder.quantity == 2 and (ladder.bid, ladder.ask) == (Decimal(".90"), Decimal("1.09"))
    # True midpoint .995 rounds down. Two packages with $10 fees leave $1.00 per share.
    assert ladder.prices == [Decimal(".95"), Decimal("1.00")]
    ref.fair_upper = Decimal(".94")
    assert preview().prices == [Decimal(".90")]
    ref.fair_upper = Decimal(".89")
    assert "No trade" in str(preview().reason)
    short.provenance.as_of -= timedelta(minutes=5)
    ref.snapshot_hash = snapshot_digest(case.snapshot)
    assert "stale" in str(preview().reason)


def test_cli_replay_persists_and_reanchors_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fixture = FIXTURES / "supported_shares.json"
    case = ReplayCase.model_validate_json(fixture.read_bytes())
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").symlink_to(REPO_ROOT / "config", target_is_directory=True)

    def drive(app: ThesisApp) -> None:
        async def interact() -> None:
            async with app.run_test() as pilot:
                for message in (case.raw_thesis, "confirm", "approve"):
                    app.query_one(Input).value = message
                    await pilot.press("enter")
                    await app.workers.wait_for_complete()
                    await pilot.pause()

        asyncio.run(interact())

    monkeypatch.setattr(ThesisApp, "run", drive)
    monkeypatch.setattr(sys, "argv", ["thesis", "--replay", str(fixture)])
    main()
    workspace = tmp_path / ".replay-workspace"
    store = Store(workspace / "state.db")
    (ticket,) = store.reviewed_tickets()
    original = ticket.content_hash()
    ladder = ticket.manual_ladder
    assert ladder and ladder.ceiling == Decimal("99.85")
    assert ladder.display() in render_ticket(ticket)
    assert ladder.display() in (workspace / "journal" / f"{ticket.id}.md").read_text()
    captures: list[str] = []
    ref = case.price_reference
    assert ref
    for index, (bid, ask, fair) in enumerate(
        [(99, 100, 100), (99.2, 100.2, 101), (99.2, 100.2, 99.75)], 1
    ):
        case.observed_at += timedelta(seconds=15)
        quote = case.snapshot.underlying
        quote.bid, quote.ask = bid, ask
        quote.provenance.retrieved_at = quote.provenance.as_of = case.observed_at
        ref.snapshot_hash = snapshot_digest(case.snapshot)
        ref.as_of, ref.fair_upper = case.observed_at, Decimal(str(fair))
        path = tmp_path / f"capture-{index}.json"
        path.write_text(case.model_dump_json())
        captures.append(str(path))

    def walk() -> str:
        monkeypatch.setattr(
            sys, "argv", ["thesis", "--replay-ladder", str(workspace), ticket.id, *captures]
        )
        main()
        return capsys.readouterr().out

    output = walk().splitlines()
    assert len(output) == 3
    assert "99.60" in output[0] and "ceiling 99.85" in output[0]
    assert "99.70" in output[1] and "ceiling 99.85" in output[1]
    assert "ceiling 99.75" in output[2]
    case.observed_at += timedelta(seconds=15)
    ref.as_of = case.observed_at
    final = tmp_path / "last.json"
    final.write_text(case.model_dump_json())
    captures.append(str(final))
    assert "Attempts exhausted" in walk()
    captures.clear()
    quote = case.snapshot.underlying
    quote.bid, quote.ask = 102, 103
    quote.provenance.as_of = quote.provenance.retrieved_at = case.observed_at
    ref.snapshot_hash = snapshot_digest(case.snapshot)
    final.write_text(case.model_dump_json())
    captures.append(str(final))
    assert "Underlying moved beyond" in walk()
    ref.snapshot_hash = "0" * 64
    final.write_text(case.model_dump_json())
    assert "do not match this exact quote" in walk()
    assert store.reviewed_tickets()[0].content_hash() == original
    with store._connect() as connection:
        connection.execute("UPDATE ticket SET content_hash='mismatch' WHERE id=?", (ticket.id,))
    with pytest.raises(SystemExit):
        walk()
    assert "no eligible offline ladder" in capsys.readouterr().err


def test_invalid_tick_withholds_replay_reference() -> None:
    case = ReplayCase.model_validate_json((FIXTURES / "supported_shares.json").read_bytes())
    raw = case.model_dump()
    raw["price_reference"]["tick"] = 0
    assert ReplayCase.model_validate(raw).price_reference is None
