"""Exercise the regular and closed-session graph with synthetic Webull responses."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from textual.widgets import Input, RichLog, Static

from tests.conftest import REPO_ROOT
from thesis_system.config import RiskConfig, Settings, load_app_config
from thesis_system.domain.quant import QuantResult
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.market_data import webull
from thesis_system.market_data.cache import HistoricalCache
from thesis_system.market_data.pipeline import MarketDataPipeline
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.market_data.snapshots import SnapshotArchive
from thesis_system.market_data.validation import MarketDataValidationReport, MarketDataValidator
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store
from thesis_system.tui import ThesisApp


def fixture_market(
    tmp_path: Path,
    store: Store,
    risk: RiskConfig,
    monkeypatch: pytest.MonkeyPatch,
    instant: str,
    day: str,
    fault: str,
) -> tuple[RunContext, ReplayCase, Mock, datetime]:
    now = datetime.fromisoformat(instant).replace(tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> "Clock":
            return cls.fromtimestamp(now.timestamp(), tz)

    monkeypatch.setattr(webull, "datetime", Clock)
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/supported_shares.json").read_bytes()
    )
    case.observed_at = now
    case.portfolio.retrieved_at = now
    if fault == "no_evidence":
        case.evidence = []
    policy = load_app_config(REPO_ROOT / "config/app.toml").market_data.validation
    ctx = replay_context(RunContext(store=store, risk=risk), case, tmp_path, policy)

    def response(value: object) -> SimpleNamespace:
        return SimpleNamespace(status_code=200, json=lambda: value)

    client = Mock()
    client.market_data.get_snapshot.return_value = response(
        [
            {
                "symbol": "DEMO",
                "bid": 99,
                "ask": 100,
                "price": 202,
                "last_trade_time": now.isoformat(),
            }
        ]
    )
    symbol = "DEMO270319C00100000"
    client.instrument.list_option_contracts.return_value = response([{"symbol": symbol}])
    client.option_market_data.get_option_snapshot.return_value = response(
        [
            {
                "symbol": symbol,
                "contract_multiplier": 100,
                "bid": 2.5,
                "ask": 2.55,
                "last_trade_time": now.isoformat(),
                "open_interest": 500,
                "imp_vol": 0.2,
            }
        ]
    )
    if fault == "no_book":
        client.instrument.list_option_contracts.side_effect = OSError("offline")
    client.market_data.get_batch_history_bar.return_value = response(
        {
            "result": [
                {
                    "symbol": "BAD" if fault == "wrong_symbol" else "DEMO",
                    "result": [
                        {
                            "time": day
                            + ("T23:59:00" if fault == "future" else "T00:00:00")
                            + ("" if fault == "naive" else "Z"),
                            "open": 120,
                            "low": 110,
                            "high": 130,
                            "close": "NaN" if fault == "corrupt" else 127.35,
                        }
                    ],
                }
            ]
        }
    )
    if fault == "missing_history":
        client.market_data.get_batch_history_bar.return_value = response({"result": []})
    archive = SnapshotArchive(tmp_path)
    source = webull.WebullMarketData(client, HistoricalCache(tmp_path), archive)
    pipeline = MarketDataPipeline(
        source, MarketDataValidator(policy), archive, UsEquityMarketCalendar(), lambda: now
    )
    ctx = replace(ctx, market_data=pipeline)
    return ctx, case, client, now


@pytest.mark.parametrize(
    ("instant", "day", "fault"),
    [
        ("2026-11-26T18:00", "2026-11-25", ""),
        ("2026-11-29T16:00", "2026-11-27", ""),
        ("2026-11-30T12:00", "2026-11-27", ""),
        ("2026-12-01T22:00", "2026-12-01", ""),
        ("2026-12-01T22:00", "2026-12-01", "no_evidence"),
        ("2026-12-01T22:00", "2026-11-30", "stale"),
        ("2026-12-01T22:00", "2026-12-01", "future"),
        ("2026-12-01T22:00", "2026-12-01", "corrupt"),
        ("2026-12-01T22:00", "2026-12-01", "naive"),
        ("2026-12-01T22:00", "2026-12-01", "no_book"),
        ("2026-12-01T22:00", "2026-12-01", "missing_history"),
        ("2026-12-01T22:00", "2026-12-01", "wrong_symbol"),
        ("2026-12-01T21:05", "2026-12-01", "unfinished"),
        ("2026-12-01T16:00", "2026-11-30", "regular"),
    ],
)
def test_session_graph(
    tmp_path: Path,
    store: Store,
    risk: RiskConfig,
    monkeypatch: pytest.MonkeyPatch,
    instant: str,
    day: str,
    fault: str,
) -> None:
    ctx, case, client, now = fixture_market(tmp_path, store, risk, monkeypatch, instant, day, fault)
    graph = build_graph(InMemorySaver(), review_claims=True)
    config: RunnableConfig = {"configurable": {"thread_id": "session"}}
    graph.invoke({"raw_thesis": case.raw_thesis}, config, context=ctx)
    result = graph.invoke(Command(resume="confirm"), config, context=ctx)
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket and ticket.snapshot_id
    report = store.get_record("market_validation", ticket.snapshot_id, MarketDataValidationReport)
    if fault == "regular":
        assert report.usable_for_pricing and "__interrupt__" not in result
        client.market_data.get_batch_history_bar.assert_not_called()
        return
    assert not report.usable_for_pricing and not report.usable_contract_symbols
    assert ticket.structure is None and ticket.limit_price is None
    assert "__interrupt__" not in result and "approval" not in result
    assert store.latest_approval(ticket.id, now=now) != "approved"
    if fault not in ("", "no_evidence", "no_book"):
        assert "close unavailable" in result["preflight_reason"]
        assert not result.get("quant_result_ids")
        return
    assert not result["preflight_reason"]
    assert result["research_result_id"] and result["macro_result_id"]
    assert result["objection_ids"] or result["decision_id"]
    quant = store.get_record("quant_result", result["quant_result_ids"][0], QuantResult)
    assert quant.outputs["quote_status"] == "non_actionable"
    scenarios = quant.outputs["underlying_sensitivity"]
    assert isinstance(scenarios, list) and scenarios[1]["reference_price"] == 127.35
    assert report.settled_close
    assert report.settled_close.session_close.date().isoformat() == day
    assert report.settled_close.session_close.hour == (18 if day == "2026-11-27" else 21)
    assert ticket.decision.outcome == "wait"
    assert "non-actionable" in ticket.decision.what_would_change_mind
    assert report.settled_close.adjustment_basis == "forward_adjusted"
    if fault == "no_book":
        assert not report.contracts
    else:
        assert len(report.contracts) == 1 and not report.contracts[0].usable
    if instant == "2026-12-01T22:00" and fault != "no_evidence":
        assert "Watchlist" in ticket.decision.what_would_change_mind
    if fault == "no_evidence":
        assert "Insufficient primary evidence" in ticket.decision.what_would_change_mind


@pytest.mark.parametrize(
    "fault",
    [
        "",
        "missing_history",
        "no_positions",
        "regular",
        "outage",
        "early_expiry",
        "early_closed",
        "repriced",
    ],
)
def test_pilot_session_review(
    tmp_path: Path, store: Store, risk: RiskConfig, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    regular = fault in {"regular", "early_expiry", "early_closed", "repriced"}
    instant = "2026-12-01T16:00" if regular else "2026-12-01T22:00"
    if fault.startswith("early"):
        instant = "2026-11-27T17:59:55"
    ctx, case, client, now = fixture_market(
        tmp_path, store, risk, monkeypatch, instant, "2026-12-01", fault
    )
    if fault == "outage":
        client.market_data.get_snapshot.side_effect = OSError("offline")
    if fault.startswith("early"):
        for row in case.evidence:
            row.item.retrieved_at = now
            row.item.published_at = now.date()
    config = REPO_ROOT / "config"
    app = ThesisApp(Settings(tmp_path, config / "risk.toml", config / "app.toml"), replay=case)
    app.context = replace(app.context, market_data=ctx.market_data)

    if fault == "no_positions":
        app.context = replace(app.context, portfolio_source=None)

    async def run() -> str:
        async with app.run_test(size=(150, 45)) as pilot:
            for command in (case.raw_thesis, "confirm", "approve"):
                if command == "approve" and not regular:
                    footer = str(app.query_one("#action", Static).render())
                    if fault in ("outage", "missing_history"):
                        assert "Assessment unavailable" in footer and "complete" not in footer
                    elif fault == "no_positions":
                        assert "Public research complete" in footer
                        assert "Portfolio risk and sizing unavailable" in footer
                        assert "Refresh current positions" in footer
                    else:
                        assert "Research assessment complete" in footer
                    await pilot.press("ctrl+n", "ctrl+r", "enter")
                    assert str(app.query_one("#action", Static).render()) == footer
                if command == "approve" and fault in ("", "no_positions", "missing_history"):
                    await pilot.resize_terminal(100, 32)
                    await pilot.pause()
                    app.save_screenshot(
                        f"after-hours-{fault or 'complete'}.svg", path=str(tmp_path)
                    )
                if command == "approve" and fault == "early_closed":
                    app.context = replace(app.context, review_clock=lambda: now.replace(hour=18))
                if command == "approve" and fault == "repriced":
                    client.market_data.get_snapshot.return_value.json()[0]["ask"] = 101
                app.query_one(Input).value = command
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
            transcript = "\n".join(line.text for line in app.query_one(RichLog).lines)
            if not regular:
                if not fault:
                    assert "Dec 01, 2026 at 04:00 PM EST" in transcript
                    assert "T21:00:00+00:00" not in transcript
                assert "Hypothesis:" not in transcript
                await pilot.press("f2")
                for _ in app._sections:
                    transcript += "\n" + "\n".join(
                        line.text for line in app.screen.query_one(RichLog).lines
                    )
                    await pilot.press("down")
            return transcript

    transcript = asyncio.run(run())
    if regular:
        assert "approve or reject?" in transcript
        decision = "rejected" if fault in {"early_closed", "repriced"} else "approved"
        assert f"Run finished: {decision}" in transcript
        if fault == "early_expiry":
            with app.context.store._connect() as connection:
                (expires,) = connection.execute("SELECT expires_at FROM approval").fetchone()
            assert datetime.fromisoformat(expires) == now.replace(hour=18, minute=0, second=0)
        return
    assert "approve or reject?" not in transcript and "No ticket is awaiting review" in transcript
    assert "Trade:" not in transcript and "at limit" not in transcript
    with app.context.store._connect() as connection:
        assert connection.execute("SELECT count(*) FROM approval").fetchone() == (0,)
    if fault == "":
        for label in (
            "Research assessment complete",
            "regular close: 127.35",
            "webull:regular:D",
            "forward adjusted",
            "2026-12-01T21:00:00",
            "Hypothesis:",
            "Evidence (",
            "Critic",
            "+5% → 133.72",
            "Research verdict: Watchlist",
            "No action",
        ):
            assert label in transcript
    elif fault == "outage":
        assert "MARKET CLOSED" in transcript and "Assessment unavailable" in transcript
    elif fault == "missing_history":
        assert "Assessment unavailable" in transcript and "close unavailable" in transcript
