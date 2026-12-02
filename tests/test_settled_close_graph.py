"""Exercise the regular and closed-session graph with synthetic Webull responses."""

from dataclasses import replace
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.conftest import REPO_ROOT
from thesis_system.config import RiskConfig, load_app_config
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


@pytest.mark.parametrize(
    ("instant", "day", "fault"),
    [
        ("2026-11-26T18:00", "2026-11-25", ""),
        ("2026-11-29T16:00", "2026-11-27", ""),
        ("2026-11-30T12:00", "2026-11-27", ""),
        ("2026-12-01T22:00", "2026-12-01", ""),
        ("2026-12-01T22:00", "2026-12-01", "no_evidence"),
        ("2026-12-01T22:00", "2026-11-30", "stale"),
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
                            "time": day + "T00:00:00" + ("" if fault == "naive" else "Z"),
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
    graph = build_graph(InMemorySaver(), review_claims=True)
    config: RunnableConfig = {"configurable": {"thread_id": "session"}}
    graph.invoke({"raw_thesis": case.raw_thesis}, config, context=ctx)
    result = graph.invoke(Command(resume="confirm"), config, context=ctx)
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket and ticket.snapshot_id
    report = store.get_record("market_validation", ticket.snapshot_id, MarketDataValidationReport)
    if fault == "regular":
        assert report.usable_for_pricing and "__interrupt__" in result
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
